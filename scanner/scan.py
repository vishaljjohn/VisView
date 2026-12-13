"""Incremental library scan: the same rules as src/Scan.swift (walk, moved-file detection, safety guards, faces kept
with your names when a file is re-analysed, thumbnails)."""
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor


from . import faces as F
from . import media as M
from .common import MIN_OK_VERSION, SCAN_VERSION, Progress, Tx, emb_bytes, emb_from, log, open_dbs

SKIP_TOP = {"Duplicates", "_FaceGroups"}
SKIP_PKG = {"app", "photoslibrary", "aplibrary", "migratedphotolibrary", "photolibrary", "lrdata", "lrcat-data",
            "fcpbundle", "imovielibrary", "tvlibrary", "musiclibrary", "bundle", "framework", "xcarchive"}
UNSUPPORTED_EXT = {"avi", "wmv", "vob", "3gp", "3gpp", "mkv", "webm", "flv", "asf", "mpg", "mpeg"}


def _hidden(entry):
    if entry.name.startswith("."):
        return True
    if os.name == "nt":
        try:
            return bool(entry.stat(follow_symlinks=False).st_file_attributes & 2)   # FILE_ATTRIBUTE_HIDDEN
        except (OSError, AttributeError):
            return False
    return False


def walk(p, only=None):
    out, unreadable = [], []
    app_real = os.path.realpath(p.app)

    def visit(d, rel):
        try:
            items = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            unreadable.append(rel)
            return
        side = M.SidecarIndex([e.name for e in items if e.name.lower().endswith(".json")])
        for e in items:
            if _hidden(e):
                continue
            r = e.name if not rel else rel + "/" + e.name
            try:
                isdir = e.is_dir()
            except OSError:
                continue
            if isdir:
                if not rel and e.name in SKIP_TOP:
                    continue
                if os.path.realpath(e.path) == app_real:
                    continue
                if e.name.rsplit(".", 1)[-1].lower() in SKIP_PKG and "." in e.name:
                    continue
                visit(e.path, r)
                continue
            ext = e.name.rsplit(".", 1)[-1].lower() if "." in e.name else ""
            kind = "photo" if ext in M.PHOTO_EXTS else "video" if ext in M.VIDEO_EXTS else None
            if not kind:
                continue
            try:
                st = e.stat()
            except OSError:
                continue
            sc = side.find(e.name)
            out.append({"rel": r, "path": e.path, "size": st.st_size, "mtime": st.st_mtime, "kind": kind,
                        "sidecar": (sc if not rel else rel + "/" + sc) if sc else None,
                        "dataless": _dataless(st)})
    o = (only or "").strip("/")
    if o and ".." not in o.split("/"):
        visit(os.path.join(p.photos, *o.split("/")), o)
    else:
        visit(p.photos, "")
    return out, unreadable


def _dataless(st):
    """online-only placeholders (OneDrive / iCloud for Windows: FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS; macOS SF_DATALESS)"""
    a = getattr(st, "st_file_attributes", 0)
    if a & 0x400000 or a & 0x40000:
        return True
    return bool(getattr(st, "st_flags", 0) & 0x40000000)


def process(c, photos):
    r = {"c": c, "status": "ok", "error": None, "meta": {}, "takeout": None, "faces": [], "thumb": None, "tw": 0, "th": 0}
    if c["sidecar"]:
        r["takeout"] = M.read_takeout(os.path.join(photos, *c["sidecar"].split("/")))
    if c["kind"] == "photo":
        got = M.load_image(c["path"])
        if not got:
            r["status"], r["error"] = "error", "could not decode image"
            return r
        im, exif, full = got
        r["meta"] = M.photo_meta(exif, full)
        r["faces"] = F.detect(im, 0)
        r["thumb"], (r["tw"], r["th"]) = M.grid_thumb(im)
    else:
        try:
            v = M.read_video(c["path"], 1280)
            r["meta"] = v["meta"]
            kept = []
            for t, im in v["frames"]:
                for f in F.detect(im, t):
                    j = next((k for k, o in enumerate(kept) if float(o["emb"] @ f["emb"]) > 0.88), None)
                    if j is not None:
                        if f["quality"] > kept[j]["quality"] + 0.1:
                            kept[j] = f
                    else:
                        kept.append(f)
            r["faces"] = kept
            r["thumb"], (r["tw"], r["th"]) = M.grid_thumb(v["frames"][0][1])
        except Exception as e:  # noqa: BLE001
            ext = c["path"].rsplit(".", 1)[-1].lower()
            r["status"] = "unsupported" if ext in UNSUPPORTED_EXT else "error"
            r["error"] = str(e)
            r["meta"] = {}
    m = r["meta"]
    for k in ("taken", "taken_src", "lat", "lon", "geo_src", "camera", "width", "height", "duration"):
        m.setdefault(k, None)
    if m["taken"] is not None and not M.plausible(m["taken"]):
        m["taken"] = m["taken_src"] = None
    to = r["takeout"]
    if m["taken"] is None and to and to["taken"] and M.plausible(to["taken"]):
        m["taken"], m["taken_src"] = to["taken"], "takeout"
    if m["taken"] is None:
        t = M.date_from_filename(os.path.basename(c["path"]))
        if t and M.plausible(t):
            m["taken"], m["taken_src"] = t, "filename"
    if m["taken"] is None and c["mtime"] > 0 and M.plausible(c["mtime"]):
        m["taken"], m["taken_src"] = c["mtime"], "mtime"
    if m["lat"] is None and to and to["lat"] is not None:
        m["lat"], m["lon"], m["geo_src"] = to["lat"], to["lon"], "takeout"
    return r


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = a[2] * a[3] + b[2] * b[3] - i
    return i / u if u > 0 else 0


_store_lock = threading.Lock()


def store(r, db, tdb):
    c = r["c"]
    folder = c["rel"].split("/")[0]
    to = r["takeout"]
    gp = json.dumps(to["people"]) if to and to["people"] else None
    with _store_lock, Tx(db):
        row = db.execute("SELECT id, nfaces FROM files WHERE path=?", (c["rel"],)).fetchone()
        fid = row[0] if row else None
        keep_faces = r["status"] != "ok" and fid is not None
        old = []
        if fid is not None and not keep_faces:
            for x, y, w, h, t, e, pid, lk, rej, ig in db.execute(
                    "SELECT x,y,w,h,t,emb,person_id,locked,rejected,ignored FROM faces WHERE file_id=? AND COALESCE(manual,0)=0", (fid,)):
                old.append({"box": (x, y, w, h), "t": t or 0, "emb": emb_from(e) if e else None, "person": pid, "locked": lk,
                            "rejected": rej, "ignored": ig})
            db.execute("DELETE FROM faces WHERE file_id=? AND COALESCE(manual,0)=0", (fid,))
        m = r["meta"]
        nf = (row[1] or 0) if keep_faces else len(r["faces"])
        args = (c["rel"], folder, c["size"], c["mtime"], c["kind"], r["status"], r["error"], m["width"], m["height"], m["duration"],
                m["taken"], m["taken_src"], m["lat"], m["lon"], m["geo_src"], m["camera"], c["sidecar"], gp, to["desc"] if to else None,
                nf, SCAN_VERSION, time.time())
        if fid is not None:
            db.execute("""UPDATE files SET path=?,folder=?,size=?,mtime=?,kind=?,status=?,error=?,width=?,height=?,duration=?,taken=?,
                taken_src=?,lat=?,lon=?,geo_src=?,camera=?,sidecar=?,gp_people=?,gp_desc=?,nfaces=?,scan_version=?,scanned_at=?,place_id=NULL
                WHERE id=?""", args + (fid,))
        else:
            fid = db.execute("""INSERT INTO files (path,folder,size,mtime,kind,status,error,width,height,duration,taken,taken_src,lat,lon,
                geo_src,camera,sidecar,gp_people,gp_desc,nfaces,scan_version,scanned_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             args).lastrowid
        used = set()
        for f in r["faces"]:
            inh = None
            if old:
                best, bs = -1, 0.0
                for k, o in enumerate(old):
                    if k in used:
                        continue
                    s = _iou(o["box"], f["box"]) if abs(o["t"] - f["t"]) < 0.6 else 0
                    e = float(o["emb"] @ f["emb"]) if o["emb"] is not None and len(o["emb"]) == len(f["emb"]) else 0
                    sc = max(s + 1 if s >= 0.5 else 0, e + 1 if e >= 0.85 else 0)
                    if sc > bs:
                        bs, best = sc, k
                if best >= 0:
                    used.add(best)
                    inh = old[best]
            b = f["box"]
            face_id = db.execute("""INSERT INTO faces (file_id,t,x,y,w,h,px,conf,quality,yaw,roll,model,emb,person_id,locked,rejected,ignored)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                 (fid, f["t"], b[0], b[1], b[2], b[3], f["px"], f["conf"], f["quality"], f["yaw"], f["roll"], F.MODEL,
                                  emb_bytes(f["emb"]), inh["person"] if inh else None, inh["locked"] if inh else 0,
                                  inh["rejected"] if inh else None, inh["ignored"] if inh else 0)).lastrowid
            if f["thumb"]:
                db.execute("INSERT OR REPLACE INTO face_thumbs (face_id,jpg) VALUES (?,?)", (face_id, f["thumb"]))
    if r["thumb"]:
        with _store_lock:
            tdb.execute("INSERT OR REPLACE INTO thumbs (file_id,w,h,jpg) VALUES (?,?,?,?)", (fid, r["tw"], r["th"], r["thumb"]))


def run(p, only=None, everything=False, limit=None, workers=None):
    db, tdb = open_dbs(p)
    prog = Progress(p.progress)
    prog.phase = "Listing files"
    prog.write(force=True)
    log("Listing files in %s …" % p.photos)
    cands, unreadable = walk(p, only)
    log("Found %d photos/videos" % len(cands))
    if not F.available():
        log("Face models not found — photos are indexed without faces (see docs/cross-platform.md)")
    existing = {r[1]: list(r) for r in db.execute("SELECT id, path, size, mtime, COALESCE(scan_version,0), COALESCE(status,'') FROM files")}
    if not only:
        present = {c["rel"] for c in cands}
        gone = {k: v for k, v in existing.items() if k not in present and v[5] != "deleted"}
        if "" in unreadable or not os.path.isdir(p.photos):
            log("The library folder can't be read (is the drive connected?) — nothing removed from the index")
            gone = {}
        elif unreadable:
            gone = {k: v for k, v in gone.items() if not any(k.startswith(u + "/") for u in unreadable)}
        if gone:
            def mkey(s, mt):
                return "%d|%d" % (s or 0, round(mt or 0))
            goneBy, freshBy = {}, {}
            for rel, v in gone.items():
                goneBy.setdefault(mkey(v[2], v[3]), []).append(rel)
            for c in cands:
                if c["rel"] not in existing:
                    freshBy.setdefault(mkey(c["size"], c["mtime"]), []).append(c)
            moves = []
            for k, olds in goneBy.items():
                news = freshBy.get(k)
                if not news:
                    continue
                used, leftOld = set(), []
                for o in sorted(olds):
                    nm = o.rsplit("/", 1)[-1]
                    n = next((x for x in news if x["rel"] not in used and x["rel"].rsplit("/", 1)[-1] == nm), None)
                    if n:
                        used.add(n["rel"])
                        moves.append((o, n))
                    else:
                        leftOld.append(o)
                leftNew = [x for x in news if x["rel"] not in used]
                if len(leftOld) == 1 and len(leftNew) == 1:
                    moves.append((leftOld[0], leftNew[0]))
            if moves:
                log("Keeping %d moved or renamed files (no re-analysis needed)" % len(moves))
                with Tx(db):
                    for o, n in moves:
                        v = gone[o]
                        db.execute("UPDATE files SET path=?, folder=?, sidecar=COALESCE(?, sidecar) WHERE id=?",
                                   (n["rel"], n["rel"].split("/")[0], n["sidecar"], v[0]))
                        for sql in ("UPDATE favorites SET path=? WHERE path=?", "UPDATE OR IGNORE album_items SET path=? WHERE path=?",
                                    "UPDATE albums SET cover_path=? WHERE cover_path=?"):
                            try:
                                db.execute(sql, (n["rel"], o))
                            except Exception:  # noqa: BLE001
                                pass
                        existing.pop(o)
                        existing[n["rel"]] = v
                        gone.pop(o)
        live = sum(1 for v in existing.values() if v[5] != "deleted")
        if len(gone) > 500 and len(gone) * 2 > live and "--allow-mass-removal" not in sys.argv:
            log("%d of %d files seem to be missing — that looks like a disconnected drive or a moved library, so nothing was removed from the index" % (len(gone), live))
            gone = {}
        if gone:
            log("Removing %d files no longer in the library from the index" % len(gone))
            with Tx(db):
                for v in gone.values():
                    db.execute("DELETE FROM files WHERE id=?", (v[0],))
            with Tx(tdb):
                for v in gone.values():
                    tdb.execute("DELETE FROM thumbs WHERE file_id=?", (v[0],))
        for sql in ["DELETE FROM file_labels WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM file_text WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM file_colors WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM color_scan WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM review_faces WHERE face_id NOT IN (SELECT id FROM faces)"]:
            db.execute(sql)
    cloud = 0
    todo = []
    for c in cands:
        e = existing.get(c["rel"])
        if c["dataless"]:
            if e is None or e[2] != c["size"] or abs((e[3] or 0) - c["mtime"]) > 1 or e[5] != "ok":
                cloud += 1
            continue
        if everything or e is None:
            todo.append(c)
            continue
        if (e[2] != c["size"] or abs((e[3] or 0) - c["mtime"]) > 1 or e[4] < MIN_OK_VERSION or (e[5] != "ok" and e[4] < SCAN_VERSION)
                or e[5] == "error"):
            todo.append(c)
    todo.sort(key=lambda c: (0 if c["kind"] == "photo" else 1, c["rel"]))
    if limit:
        todo = todo[:limit]
    if cloud:
        log("%d files are online-only (not downloaded) — left alone until they are downloaded" % cloud)
    log("%d new or changed files to analyse (%d already up to date)" % (len(todo), len(cands) - len(todo) - cloud))
    prog.phase = "Analysing photos & videos"
    prog.total, prog.done, prog.started = len(todo), 0, time.time()
    prog.write(force=True)

    def report(stopped, errors):
        o = {"finished": time.time(), "files": len(cands), "analysed": prog.done, "cloud_only": cloud, "stopped": stopped,
             "errors": errors, "only": only or ""}
        try:
            with open(os.path.join(p.data, "scan_report.json"), "w") as fh:
                json.dump(o, fh)
        except OSError:
            pass
    if not todo:
        report(False, 0)
        return
    lock = threading.Lock()
    state = {"stopped": False, "vanished": 0}

    def one(c):
        if state["stopped"]:
            return
        try:
            r = process(c, p.photos)
        except Exception as e:  # noqa: BLE001  (one odd file must not stop the scan)
            r = {"c": c, "status": "error", "error": "%s: %s" % (type(e).__name__, e), "meta": {k: None for k in (
                "taken", "taken_src", "lat", "lon", "geo_src", "camera", "width", "height", "duration")}, "takeout": None,
                 "faces": [], "thumb": None, "tw": 0, "th": 0}
        if r["status"] != "ok" and not os.path.exists(c["path"]):
            with lock:
                state["vanished"] += 1
                if not os.path.isdir(p.photos) and not state["stopped"]:
                    state["stopped"] = True
                    log("The library folder went away during the scan (drive unplugged?) — stopped; the rest is analysed next time")
            return
        try:
            store(r, db, tdb)
        except Exception as e:  # noqa: BLE001
            log("DB error for %s: %s" % (c["rel"], e))
        with lock:
            prog.done += 1
            prog.faces += len(r["faces"])
            prog.current = c["rel"]
            if r["status"] != "ok":
                prog.errors += 1
                log("%s: %s — %s" % (r["status"], c["rel"], r["error"] or ""))
            if prog.done % 100 == 0:
                log("%d/%d files, %d faces, %.1f files/s" % (prog.done, prog.total, prog.faces, prog.done / max(0.1, time.time() - prog.started)))
            prog.write()
    n = workers or max(2, min(6, (os.cpu_count() or 4) - 2))
    with ThreadPoolExecutor(max_workers=n) as ex:   # OpenCV and Pillow release the GIL while decoding and running the nets
        list(ex.map(one, todo))
    prog.write(force=True)
    report(state["stopped"], prog.errors)
    log("Scan %s: %d files, %d faces, %d errors/unsupported" % ("stopped" if state["stopped"] else "finished", prog.done, prog.faces, prog.errors))


def add_face(p, file_id, box):
    db, _ = open_dbs(p)
    row = db.execute("SELECT path, kind FROM files WHERE id=?", (file_id,)).fetchone()
    if not row or row[1] != "photo":
        raise SystemExit("only photos are supported")
    got = M.load_image(os.path.join(p.photos, *row[0].split("/")))
    if not got:
        raise SystemExit("cannot read image")
    im = got[0]
    e, q = F.embed_box(im, box)
    if e is None:
        raise SystemExit("could not compute a face print")
    px = int(min(box[2] * im.size[0], box[3] * im.size[1]))
    fid = db.execute("INSERT INTO faces (file_id,t,x,y,w,h,px,conf,quality,model,emb,locked,manual) VALUES (?,0,?,?,?,?,?,1,0.5,?,?,0,1)",
                     (file_id, box[0], box[1], box[2], box[3], px, F.MODEL, emb_bytes(e))).lastrowid
    db.execute("INSERT OR REPLACE INTO face_thumbs (face_id,jpg) VALUES (?,?)", (fid, F.thumb(im, box)))
    db.execute("UPDATE files SET nfaces=(SELECT COUNT(*) FROM faces WHERE file_id=?) WHERE id=?", (file_id, file_id))
    return fid

