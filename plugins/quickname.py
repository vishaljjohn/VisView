"""Quick naming (page #/quickname, web/plugins/quickname.js): faces in no group, bundled with look-alikes, each bundle with
the person it most likely is; and tiny groups (≤ 5 faces) with the person they most look like. Suggestions come from the
scanner after every regroup (src/QuickName.swift → quick_faces, quick_persons). Answers use the usual APIs
(/api/faces/move, /api/person/new, /api/faces/ignore, /api/review/answer). After answers the page asks for a refresh: a few
seconds after the last answer `facegroups quicknames` (~3 s) runs again, so a newly named person pulls in more faces.
GET /api/quick/summary · GET /api/quick/faces?offset=&limit= · GET /api/quick/groups?offset=&limit= · POST /api/quick/refresh"""
import subprocess
import threading
import time

# checked on contact sheets of this library: ≥ 0.80 mostly right ("Is this …?"), 0.75–0.80 about half ("Maybe …?"), below: no guess
SURE, MAYBE = 0.80, 0.75
CTX = {}
DELAY = 6   # seconds after the last answer
_st = {"due": 0, "running": False, "version": 0, "error": None}
_lock = threading.Lock()


def _worker():
    while True:
        with _lock:
            wait = _st["due"] - time.time()
            if wait <= 0 and _st["due"]:
                _st["due"] = 0
            elif not _st["due"]:
                _st["running"] = False
                return
        if wait > 0:
            time.sleep(min(wait, 2))
            continue
        try:
            p = subprocess.run([*CTX["bincmd"], "quicknames"], capture_output=True, text=True, timeout=300)
            _st["error"] = None if p.returncode == 0 else (p.stderr.strip()[-200:] or "exit %d" % p.returncode)
        except (OSError, subprocess.SubprocessError) as e:
            _st["error"] = str(e)
        _st["version"] += 1


def refresh():
    """run the suggestions again shortly; answers that come in meanwhile push it back, so one run covers a burst of them"""
    with _lock:
        _st["due"] = time.time() + DELAY
        if _st["running"]:
            return
        _st["running"] = True
    threading.Thread(target=_worker, daemon=True).start()


def init(ctx):
    CTX.update(ctx)


def _has(c):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name='quick_faces'").fetchone() is not None


def _person(c, pid):
    r = c.execute("SELECT id, name, suggested, cover_face, nfiles FROM persons WHERE id=? AND nfaces>0 AND hidden=0", (pid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["label"] = CTX["person_label"](d)
    return d


def _bundles(c):
    rows = c.execute("""SELECT q.face_id, q.grp, q.person_id, q.sim, COALESCE(f.quality,0) FROM quick_faces q JOIN faces f ON f.id=q.face_id
                        JOIN files fi ON fi.id=f.file_id
                        WHERE f.person_id IS NULL AND f.ignored=0 AND fi.status='ok'""").fetchall()
    by = {}
    for fid, g, pid, sim, q in rows:
        by.setdefault(g, []).append((fid, pid, sim or 0, q))
    out = []
    for g, fs in by.items():
        votes = {}
        for _, pid, sim, _ in fs:
            if pid is not None and sim >= MAYBE:
                votes[pid] = max(votes.get(pid, 0), sim)
        best = max(votes.items(), key=lambda x: x[1]) if votes else (None, 0)
        # faces that themselves point at that person come first and start selected; the rest only look like the bundle
        fs.sort(key=lambda x: (not (best[0] is not None and x[1] == best[0] and x[2] >= MAYBE), -x[3]))
        out.append({"key": g, "faces": [x[0] for x in fs], "person": best[0], "sim": round(best[1], 3),
                    "pre": [x[0] for x in fs if best[0] is None or (x[1] == best[0] and x[2] >= MAYBE)]})
    out.sort(key=lambda b: (-(b["sim"] or 0), -len(b["faces"])))
    return out


def _int(q, k, d, hi):
    try:
        return max(0, min(hi, int(q.get(k, [d])[0])))
    except ValueError:
        return d


def handle_get(path, q, c):
    if path.startswith("/api/quick/where/"):   # the photo a face is in and where (for the zoom view)
        r = c.execute("""SELECT f.file_id, f.x, f.y, f.w, f.h, f.t, fi.kind, fi.width, fi.height FROM faces f JOIN files fi ON fi.id=f.file_id
                         WHERE f.id=?""", (int(path.rsplit("/", 1)[1]),)).fetchone()
        return dict(zip(("file", "x", "y", "w", "h", "t", "kind", "width", "height"), r)) if r else {"error": "No such face"}
    if not path.startswith("/api/quick/"):
        return None
    if not _has(c):
        return {"items": [], "total": 0, "faces": 0, "groups": 0}
    if path == "/api/quick/summary":
        nf = c.execute("""SELECT COUNT(*) FROM quick_faces q JOIN faces f ON f.id=q.face_id WHERE f.person_id IS NULL AND f.ignored=0""").fetchone()[0]
        ng = c.execute("""SELECT COUNT(*) FROM quick_persons q JOIN persons p ON p.id=q.person_id WHERE p.nfaces>0 AND p.name IS NULL""").fetchone()[0]
        return {"faces": nf, "groups": ng, "version": _st["version"], "refreshing": _st["running"]}
    off, lim = _int(q, "offset", 0, 10 ** 6), _int(q, "limit", 20, 100)
    if path == "/api/quick/faces":
        bs = _bundles(c)
        page = bs[off:off + lim]
        for b in page:
            b["who"] = _person(c, b["person"]) if b["person"] else None
            b["sure"] = b["sim"] >= SURE
        return {"items": page, "total": len(bs), "nfaces": sum(len(b["faces"]) for b in bs), "version": _st["version"]}
    if path == "/api/quick/groups":
        rs = c.execute("""SELECT q.person_id, q.target, q.sim FROM quick_persons q JOIN persons p ON p.id=q.person_id
                          JOIN persons t ON t.id=q.target
                          WHERE p.nfaces>0 AND p.name IS NULL AND p.hidden=0 AND t.nfaces>0 AND t.hidden=0
                          AND NOT EXISTS (SELECT 1 FROM not_same n WHERE n.a=MIN(q.person_id, q.target) AND n.b=MAX(q.person_id, q.target))
                          ORDER BY q.sim DESC""").fetchall()
        items = []
        for pid, tgt, sim in rs[off:off + lim]:
            faces = [r[0] for r in c.execute("""SELECT f.id FROM faces f JOIN files fi ON fi.id=f.file_id WHERE f.person_id=? AND fi.status='ok'
                                                ORDER BY f.quality DESC LIMIT 8""", (pid,))]
            show = sim >= MAYBE
            tf = [r[0] for r in c.execute("""SELECT f.id FROM faces f JOIN files fi ON fi.id=f.file_id WHERE f.person_id=? AND fi.status='ok'
                                             ORDER BY f.locked DESC, f.quality DESC LIMIT 6""", (tgt,))] if show else []
            items.append({"person": pid, "faces": faces, "target": _person(c, tgt) if show else None, "target_faces": tf,
                          "sim": round(sim, 3), "sure": sim >= SURE})
        return {"items": items, "total": len(rs), "version": _st["version"]}
    return None


def handle_post(path, body, c):
    if path == "/api/quick/refresh":
        refresh()
        return {"ok": True, "version": _st["version"]}
    return None
