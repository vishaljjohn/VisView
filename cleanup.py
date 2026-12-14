"""Clean up: duplicates (exact copies and the same picture saved again: `facegroups dupes`, src/Dupes.swift), similar shots
(best shot of each moment), screenshots & documents, blurry photos.
Photos are never touched here; deleting is done by the page via the Recently-deleted API."""
import os
import subprocess
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS file_quality (file_id INTEGER PRIMARY KEY, score REAL, utility INTEGER, sharp REAL);
CREATE TABLE IF NOT EXISTS similar_groups (file_id INTEGER PRIMARY KEY, grp INTEGER, best INTEGER);
CREATE INDEX IF NOT EXISTS similar_groups_grp ON similar_groups(grp);
CREATE TABLE IF NOT EXISTS cleanup_dismissed (kind TEXT, key TEXT, PRIMARY KEY(kind, key));
"""

DOC_LABELS = ("document", "receipt", "ticket", "credit_card", "passport", "newspaper")
SHOT_LABELS = ("screenshot",)
BLUR_PERCENTILE = 4      # sharpness below this percentile of all photos ...
BLUR_SCORE = 0.0         # ... and aesthetics score below this (or unknown)

_BIN = None
_DATA = None
_state = {"running": False, "phase": "", "last": None}
_lock = threading.Lock()


def init(bin_path, data):
    global _BIN, _DATA
    _BIN, _DATA = bin_path, data


def _run(wait):
    try:
        if wait:
            t0 = time.time()
            _state["phase"] = "Waiting for search index"
            while time.time() - t0 < 7200 and wait():
                time.sleep(10)
        with open(os.path.join(_DATA, "cleanup.log"), "a") as log:
            for cmd in ("quality", "moments"):
                _state["phase"] = cmd
                log.write("\n=== %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), cmd))
                log.flush()
                subprocess.run([*_BIN, cmd], stdout=log, stderr=subprocess.STDOUT, env=os.environ.copy())
        _state["last"] = time.time()
    except Exception as e:
        _state["last"] = "error: %s" % e
    finally:
        _state["running"] = False
        _state["phase"] = ""


def refresh(wait=None):
    """Start the background check (one at a time); returns at once."""
    with _lock:
        if _state["running"] or not _BIN:
            return False
        _state["running"] = True
    threading.Thread(target=_run, args=(wait,), daemon=True).start()
    return True


# ------------------------------------------------------------------ queries
OK = "f.kind='photo' AND f.status='ok' AND f.id NOT IN (SELECT file_id FROM edit_hidden)"   # not hidden or replaced by an edit
NOT_DISMISSED = "NOT EXISTS (SELECT 1 FROM cleanup_dismissed d WHERE d.kind='junk' AND d.key=CAST(f.id AS TEXT))"


def _in(labels):
    return "(" + ",".join("'%s'" % x for x in labels) + ")"


def _has_label(labels):
    return "EXISTS (SELECT 1 FROM file_labels l WHERE l.file_id=f.id AND l.label IN %s)" % _in(labels)


def _blur_cut(c):
    n = c.execute("SELECT COUNT(*) FROM file_quality WHERE sharp IS NOT NULL").fetchone()[0]
    if not n:
        return 0.0
    return c.execute("SELECT sharp FROM file_quality WHERE sharp IS NOT NULL ORDER BY sharp LIMIT 1 OFFSET ?",
                     (n * BLUR_PERCENTILE // 100,)).fetchone()[0]


def _kind_where(c, kind):
    # screenshots: labelled, or a "utility" PNG (the Mac and phones save screenshots as PNG)
    shot = "(%s OR (q.utility=1 AND lower(f.path) LIKE '%%.png'))" % _has_label(SHOT_LABELS)
    if kind == "screenshots":
        return shot, ()
    if kind == "documents":
        return "%s AND NOT %s" % (_has_label(DOC_LABELS), shot), ()   # a real document label: utility alone also catches whiteboards and hallways
    if kind == "blurry":
        return "q.sharp IS NOT NULL AND q.sharp < ? AND (q.score IS NULL OR q.score < ?)", (_blur_cut(c), BLUR_SCORE)
    return None, ()


def _list_sql(c, kind):
    w, args = _kind_where(c, kind)
    if w is None:
        return None, ()
    return ("FROM files f JOIN file_quality q ON q.file_id=f.id WHERE %s AND %s AND (%s)" % (OK, NOT_DISMISSED, w)), args


_GROUPS = """(SELECT s.grp, (SELECT MIN(file_id) FROM similar_groups WHERE grp=s.grp) AS k,
                     COUNT(*) AS n, MAX(f.taken) AS t
              FROM similar_groups s JOIN files f ON f.id=s.file_id AND f.status='ok' AND f.id NOT IN (SELECT file_id FROM edit_hidden)
              GROUP BY s.grp HAVING n>=2)"""
_ACTIVE = _GROUPS + " g WHERE NOT EXISTS (SELECT 1 FROM cleanup_dismissed d WHERE d.kind='group' AND d.key=CAST(g.k AS TEXT))"


_DUPES = """(SELECT d.grp, COUNT(*) AS n, MAX(d.kind) AS kind FROM dupe_groups d JOIN files f ON f.id=d.file_id AND f.status='ok'
             WHERE NOT EXISTS (SELECT 1 FROM cleanup_dismissed x WHERE x.kind='dupe' AND x.key=CAST(d.grp AS TEXT))
             GROUP BY d.grp HAVING n>=2)"""


def _has_dupes(c):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name='dupe_groups'").fetchone() is not None


# ------------------------------------------------------------------ the same shot in other files (docs/duplicates.md)
SETTING = lambda k, default=None: default   # noqa: E731  (server.py sets the real one: settings.json in the index folder)
_ss_cache = {"key": None, "v": []}
_SS_MOMENT = 14 * 3600 + 5
SAME_PICTURE = 9.0


def _norm(g):
    g = list(g)
    m = sum(g) / len(g)
    sd = (sum((x - m) ** 2 for x in g) / len(g)) ** .5 or 1.0
    return [(x - m) / sd * 50 for x in g]


def _turns(g):
    """the 16x16 grid turned and flipped every way (a copy whose rotation is stored differently)"""
    rows = [g[i * 16:(i + 1) * 16] for i in range(16)]
    out = []
    for _ in range(4):
        rows = [list(r) for r in zip(*rows[::-1])]
        out.append([x for r in rows for x in r])
        out.append([x for r in rows[::-1] for x in r])
    return out


def picture_gap(a, b, turns=False):
    """how different two 16x16 grey thumbnails look, brightness and contrast evened out (0 = the same)"""
    if not a or not b or len(a) != 256 or len(b) != 256:
        return 999.0
    na = _norm(a)
    return min(sum(abs(p - q) for p, q in zip(na, nb)) / 256 for nb in ([_norm(b)] if not turns else map(_norm, _turns(list(b)))))


def _shot_stem(path):
    """IMG_1234 for IMG_1234.HEIC, IMG_1234_Original.jpeg, IMG_1234 (1).JPG and IMG_1234(0).jpg; "" for names that
    different pictures share (Google's lp_image, image000000, Attachment-1, Asset0013, "PNG image"...), which never count"""
    import re
    s = os.path.splitext(os.path.basename(path))[0].lower().strip()
    s = re.sub(r"\s*\(\d+\)$", "", s)
    s = re.sub(r"_original$", "", s)
    if re.fullmatch(r"(lp_image|image|images|attachment|asset|png image|jpeg image|photo|picture|pic|video|untitled|download|"
                    r"unknown|file|temp|tmp|cm-chat-media-video|media|share|received)[-_ ]?\d*(_[0-9a-f-]+)?", s):
        return ""
    return s


def keeper_rank(path):
    """like Dupes.swift: an original folder beats a Google album, which beats Takeout's Photos from YYYY folders"""
    import re
    if re.search(r"(^|/)Photos from \d{4}/", path):
        return 0
    return 1 if path.startswith("Google Photos/") or "Takeout/" in path else 2


def _same_shots(c):
    """Copies the scan's finder (Dupes.swift: same second, same shape, near-identical pixels) misses: the same name
    (IMG_1234.HEIC, IMG_1234_Original.jpeg, IMG_1234 (1).JPG, IMG_1234(0).jpg, any folders), photos only, taken at the
    same moment (to 2 s, or whole quarter hours apart: another time zone) AND the same picture (picture_gap of the
    16x16 grey thumbnails <= SAME_PICTURE): Google's export gives different photos one name and time, and burst frames
    a second apart look alike. Same shape: "another copy", extras ticked; another shape (a crop): "Different versions",
    nothing ticked. Settings > Automation can turn it off. [{key, kind, items}], cached until files change."""
    if not SETTING("dupes_sameshot", True):
        return []
    key = c.execute("SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(SUM(status='ok'),0), (SELECT COUNT(*) FROM edit_hidden) FROM files").fetchone()
    key = tuple(key) + (c.execute("SELECT COUNT(*) FROM cleanup_dismissed WHERE kind='dupe'").fetchone()[0],)
    if _ss_cache["key"] == key:
        return _ss_cache["v"]
    ingrp = dict(c.execute("SELECT file_id, grp FROM dupe_groups")) if _has_dupes(c) else {}
    has_tiny = c.execute("SELECT 1 FROM sqlite_master WHERE name='file_tiny'").fetchone() is not None
    tiny = lambda i: (c.execute("SELECT g FROM file_tiny WHERE file_id=?", (i,)).fetchone() or [None])[0] if has_tiny else None  # noqa: E731
    gone = {r[0] for r in c.execute("SELECT key FROM cleanup_dismissed WHERE kind='dupe'")}
    by = {}
    for r in c.execute("""SELECT id, path, taken, kind, COALESCE(width,0), COALESCE(height,0), COALESCE(size,0),
                                 CAST(COALESCE(scanned_at,0) AS INTEGER) FROM files
                          WHERE status='ok' AND taken>0 AND id NOT IN (SELECT file_id FROM edit_hidden)"""):
        if "-edited" in r[1].lower() or r[3] == "video":   # videos: only identical files (the scan's finder)
            continue
        st = _shot_stem(r[1])
        if len(st) >= 4:
            by.setdefault((st, r[3]), []).append(r)
    out = []
    for fs in by.values():
        if len(fs) < 2:
            continue
        fs.sort(key=lambda r: r[2])
        used = set()
        for a in fs:
            if a[0] in used:
                continue
            g = [a]
            ta = None
            for b in fs:
                if b[0] in used or b is a or b[0] in {x[0] for x in g}:
                    continue
                d = abs(b[2] - a[2])
                off = d % 900
                if d <= _SS_MOMENT and min(off, 900 - off) <= 2:
                    ta = ta or tiny(a[0])
                    if picture_gap(ta, tiny(b[0])) <= SAME_PICTURE:
                        g.append(b)
            if len(g) < 2:
                continue
            used.update(x[0] for x in g)
            if len({ingrp.get(x[0], -x[0]) for x in g}) == 1:
                continue   # already one group of the scan's duplicate finder
            gkey = "ss:%d" % min(x[0] for x in g)
            if gkey in gone:
                continue
            shapes = {round(max(x[4], x[5]) / max(1, min(x[4], x[5])), 2) for x in g}
            best = max(g, key=lambda x: (keeper_rank(x[1]), x[4] * x[5], x[6], -len(os.path.basename(x[1]))))
            items = [{"id": x[0], "path": x[1], "size": x[6], "width": x[4], "height": x[5], "media": x[3], "taken": x[2],
                      "keep": int(x is best), "v": x[7]} for x in sorted(g, key=lambda x: (x is not best, x[1]))]
            out.append({"key": gkey, "kind": "sameshot" if len(shapes) == 1 else "versions", "items": items})
    out.sort(key=lambda g: -max(i["taken"] for i in g["items"]))
    _ss_cache.update(key=key, v=out)
    return out


def _summary(c):
    out = {"running": _state["running"], "similar": {"groups": 0, "extra": 0}}
    out["dupes"] = c.execute("SELECT COUNT(*), COALESCE(SUM(n-1),0) FROM " + _DUPES).fetchone() if _has_dupes(c) else (0, 0)
    ss = _same_shots(c)
    out["dupes"] = {"groups": out["dupes"][0] + len(ss), "extra": out["dupes"][1] + sum(len(g["items"]) - 1 for g in ss)}
    out["ready"] = c.execute("SELECT EXISTS(SELECT 1 FROM file_quality)").fetchone()[0] == 1
    r = c.execute("SELECT COUNT(*), COALESCE(SUM(n-1),0) FROM " + _ACTIVE).fetchone()
    out["similar"] = {"groups": r[0], "extra": r[1]}
    for kind in ("screenshots", "documents", "blurry"):
        sql, args = _list_sql(c, kind)
        out[kind] = c.execute("SELECT COUNT(*) " + sql, args).fetchone()[0] if out["ready"] else 0
    return out


def _int(q, name, default, hi):
    try:
        return max(0, min(hi, int(q.get(name, [default])[0])))
    except ValueError:
        return default


def handle_get(path, q, c):
    if path == "/api/cleanup/summary":
        return _summary(c)
    if path == "/api/cleanup/dupes":
        gs = c.execute("SELECT grp, kind FROM " + _DUPES + " ORDER BY grp DESC").fetchall() if _has_dupes(c) else []
        groups = []
        for g in gs:
            items = [dict(r) for r in c.execute("""SELECT f.id, f.path, f.size, f.width, f.height, f.kind AS media, f.taken, d.keep,
                                                     CAST(f.scanned_at AS INTEGER) AS v FROM dupe_groups d JOIN files f ON f.id=d.file_id
                                                     WHERE d.grp=? AND f.status='ok' ORDER BY d.keep DESC, f.path""", (g[0],))]
            groups.append({"key": g[0], "kind": g[1], "items": items})
        groups += _same_shots(c)
        return {"groups": groups, "total": len(groups)}
    if path == "/api/cleanup/similar":
        off, lim = _int(q, "offset", 0, 10 ** 7), _int(q, "limit", 30, 100)
        total = c.execute("SELECT COUNT(*) FROM " + _ACTIVE).fetchone()[0]
        gs = c.execute("SELECT g.grp, g.k FROM " + _ACTIVE + " ORDER BY g.t DESC, g.k LIMIT ? OFFSET ?", (lim, off)).fetchall()
        groups = []
        for g in gs:
            items = [{"id": r["id"], "taken": r["taken"], "width": r["width"], "height": r["height"], "best": bool(r["best"]),
                      "score": r["score"], "sharp": r["sharp"], "v": r["v"]}
                     for r in c.execute("""SELECT f.id, f.taken, f.width, f.height, s.best, q.score, q.sharp, CAST(f.scanned_at AS INTEGER) AS v
                                           FROM similar_groups s JOIN files f ON f.id=s.file_id AND f.status='ok' AND f.id NOT IN (SELECT file_id FROM edit_hidden)
                                           LEFT JOIN file_quality q ON q.file_id=f.id WHERE s.grp=? ORDER BY f.taken, f.id""", (g["grp"],))]
            groups.append({"key": g["k"], "items": items})
        return {"groups": groups, "total": total}
    if path == "/api/cleanup/list":
        kind = (q.get("kind", [""])[0])
        sql, args = _list_sql(c, kind)
        if sql is None:
            return {"error": "unknown kind"}
        off, lim = _int(q, "offset", 0, 10 ** 7), _int(q, "limit", 200, 2000)
        total = c.execute("SELECT COUNT(*) " + sql, args).fetchone()[0]
        rows = c.execute("SELECT f.id, f.taken, f.width, f.height, CAST(f.scanned_at AS INTEGER) AS v " + sql +
                         " ORDER BY f.taken DESC, f.id DESC LIMIT ? OFFSET ?", args + (lim, off)).fetchall()
        return {"items": [dict(r) for r in rows], "total": total}
    return None


def handle_post(path, body, c):
    if path == "/api/cleanup/dismiss":
        kind = body.get("kind")
        if kind not in ("group", "junk", "dupe"):
            return {"error": "bad kind"}
        for k in body.get("keys") or []:
            c.execute("INSERT OR IGNORE INTO cleanup_dismissed (kind, key) VALUES (?,?)", (kind, str(k)))
        return {"ok": True}
    if path == "/api/cleanup/refresh":
        return {"ok": True, "started": refresh(None)}
    return None
