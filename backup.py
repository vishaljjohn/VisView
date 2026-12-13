"""Backups of everything you did in the app (imported by server.py): names, faces you fixed or confirmed, answers, hidden
people and photos, albums, favourites, edits, birthdays, pets' names, Clean up choices and nudity-check answers.
Photos and anything the scanner can redo (thumbnails, faces, search data) are not in it, so a backup is ~1 MB.

- Automatic: when the server starts, after every scan and every 20 minutes, if something changed since the last one.
- Kept in <index folder>/backups (newest 15) and copied to <photos folder>/.photoviewer/backups (newest 5), so the
  photos folder carries its own names to another Mac or a fresh index.
- Optionally also copied to a second place you pick (another drive, iCloud Drive): <that folder>/Photo Viewer backups/
  <photos folder name>-<id> (newest 15). Skipped while that drive is unplugged. Set in <index folder>/backup_extra.txt.
- Restore matches faces by file path + face box (not by internal ids), so it also works after "Rescan everything" or a
  rebuilt index. A backup of the current state is made first, so a restore can itself be undone.
GET /api/backup/list · POST /api/backup/extra {path} ("" = none) · POST /api/backup/now · POST /api/backup/restore {file} · POST /api/backup/reveal"""
import glob
import gzip
import hashlib
import json
import os
import subprocess
import threading
import time

CFG = {}   # init(): db, photos, store, refresh_person, after_change
KEEP, KEEP_MIRROR, EVERY_S = 15, 5, 1200
_lock = threading.Lock()
# tables keyed by file path: restored as they were
PATH_TABLES = {
    "favorites": ["path", "at"],
    "albums": ["id", "name", "created", "cover_path"],
    "album_items": ["album_id", "path", "added"],
    "private_files": ["path", "added"],
    "archived": ["path", "added"],     # Archive (plugins/collections.py)
    "edits": None,              # every column (schema lives in server.py)
    "sensitive_review": ["path", "score", "state", "at", "seen"],
    "sensitive_settings": ["k", "v"],
}


def init(**kw):
    CFG.update(kw)
    threading.Thread(target=_loop, daemon=True).start()


def extra_base():
    """the second backup place the user picked (a folder on another drive, iCloud Drive…), or None"""
    try:
        with open(os.path.join(CFG["store"], "backup_extra.txt")) as f:
            return f.read().strip() or None
    except OSError:
        return None


def _extra_dir(base):
    tag = hashlib.sha1(os.path.realpath(CFG["photos"]).encode()).hexdigest()[:8]
    name = "".join(ch if ch.isalnum() or ch in " ._-" else "_" for ch in os.path.basename(os.path.realpath(CFG["photos"])) or "Photos")[:40]
    return os.path.join(base, "Photo Viewer backups", "%s-%s" % (name, tag))


def labelled_dirs():
    """[(folder, label, how many to keep)]: the index folder first"""
    main = os.path.join(CFG["store"], "backups")
    mirror = os.path.join(CFG["photos"], ".photoviewer", "backups")
    out = [(main, "index folder", KEEP)]
    if os.environ.get("FG_BACKUP_MIRROR") != "0" and os.path.realpath(mirror) != os.path.realpath(main):   # 0: tests
        out.append((mirror, "photos folder", KEEP_MIRROR))
    base = extra_base()
    # only while that place is there: writing under an unplugged drive's /Volumes path would fill the internal disk
    if base and os.path.isdir(base):
        out.append((_extra_dir(base), _place_name(base), KEEP))
    return out


def dirs():
    return [d for d, _, _ in labelled_dirs()]


def _place_name(base):
    home = os.path.expanduser("~")
    if base.startswith(os.path.join(home, "Library", "Mobile Documents")):
        return "iCloud Drive"
    if base.startswith("/Volumes/"):
        return base.split("/")[2]
    return os.path.basename(base.rstrip("/")) or base


def extra_choices():
    """places to suggest for the second copy: iCloud Drive and other drives (not the one the photos are on)"""
    out = []
    icloud = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
    if os.path.isdir(icloud):
        out.append({"label": "iCloud Drive", "path": icloud})
    photos_vol = os.path.realpath(CFG["photos"]).split("/")[2] if os.path.realpath(CFG["photos"]).startswith("/Volumes/") else None
    try:
        vols = sorted(os.listdir("/Volumes"))
    except OSError:
        vols = []
    for v in vols:
        p = os.path.join("/Volumes", v)
        if v == photos_vol or v.startswith(".") or os.path.realpath(p) == "/" or not os.path.isdir(p) or not os.access(p, os.W_OK):
            continue
        out.append({"label": v, "path": p})
    return out


def set_extra(path):
    path = os.path.realpath(os.path.expanduser(path.strip())) if path and path.strip() else ""
    if path:
        if not os.path.isdir(path):
            return {"error": "That folder doesn't exist (is the drive connected?)"}
        if not os.access(path, os.W_OK):
            return {"error": "Can't write to that folder"}
        store = os.path.realpath(CFG["store"])
        if path == store or path.startswith(store + "/"):
            return {"error": "That is inside the index folder — pick another drive or iCloud Drive"}
    f = os.path.join(CFG["store"], "backup_extra.txt")
    with open(f + ".tmp", "w") as fh:
        fh.write(path)
    os.replace(f + ".tmp", f)
    if path:
        make("manual", force=True)
    return {"ok": True, "extra": path or None}


def _has(c, t):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone() is not None


def _cols(c, t):
    return [r[1] for r in c.execute("PRAGMA table_info(%s)" % t)]


def snapshot(c):
    """everything user-made, with faces identified by (path, time, box) so it survives a rebuilt index"""
    faces, fkey = [], {}
    for r in c.execute("""SELECT f.id, fi.path, COALESCE(f.t,0), f.x, f.y, f.w, f.h, f.person_id, COALESCE(f.locked,0), COALESCE(f.ignored,0),
                                 COALESCE(f.manual,0), f.rejected
                          FROM faces f JOIN files fi ON fi.id=f.file_id
                          WHERE f.person_id IS NOT NULL OR f.ignored=1 OR f.locked=1 OR f.manual=1 OR (f.rejected IS NOT NULL AND f.rejected NOT IN ('', '[]'))"""):
        fkey[r[0]] = len(faces)
        faces.append([r[1], round(r[2], 2), round(r[3], 4), round(r[4], 4), round(r[5], 4), round(r[6], 4), r[7], r[8], r[9], r[10], r[11]])
    persons = [{"id": r[0], "name": r[1], "suggested": r[2], "hidden": r[3], "auto": r[4], "cover": fkey.get(r[5]), "created": r[6]}
               for r in c.execute("SELECT id, name, suggested, hidden, auto, cover_face, created FROM persons WHERE nfaces>0")]
    snap = {"version": 1, "created": time.time(), "photos": CFG["photos"], "faces": faces, "persons": persons,
            "not_same": [list(r) for r in c.execute("SELECT a, b FROM not_same")],
            "answers": [list(r) for r in c.execute("SELECT at, kind, a, b, answer FROM answers")],
            "tables": {}}
    if _has(c, "person_birthdays"):
        snap["birthdays"] = [list(r) for r in c.execute("SELECT person_id, birthday FROM person_birthdays")]
    if _has(c, "file_fixes"):   # dates and locations you set (plugins/filefixes.py), by path
        snap["file_fixes"] = [list(r) for r in c.execute(
            "SELECT path, taken, lat, lon, at, was_taken, was_taken_src, was_lat, was_lon, was_geo_src FROM file_fixes")]
    if _has(c, "memory_hidden"):   # memories you removed (plugins/memories.py)
        snap["memory_hidden"] = [list(r) for r in c.execute("SELECT key, title, subtitle, cover, at FROM memory_hidden")]
        snap["memory_hidden_people"] = [list(r) for r in c.execute("SELECT person_id, at FROM memory_hidden_people")]
    if _has(c, "pets") and _has(c, "pets_seen"):   # pets are re-found by the scanner; keep names by one of their photos
        snap["pets"] = [list(r) for r in c.execute("""SELECT p.name, (SELECT fi.path FROM pets_seen s JOIN files fi ON fi.id=s.file_id
                                                       WHERE s.pet_id=p.id LIMIT 1) FROM pets p WHERE p.name IS NOT NULL""")]
    if _has(c, "cleanup_dismissed"):   # "Not junk" / "Keep all" choices, by path
        snap["dismissed"] = [list(r) for r in c.execute("""SELECT d.kind, fi.path FROM cleanup_dismissed d JOIN files fi ON CAST(fi.id AS TEXT)=d.key
                                                            WHERE d.kind IN ('junk','group','dupe')""")]
    for t, cols in PATH_TABLES.items():
        if _has(c, t):
            cols = cols or _cols(c, t)
            snap["tables"][t] = {"cols": cols, "rows": [list(r) for r in c.execute("SELECT %s FROM %s" % (",".join(cols), t))]}
    pf = os.path.join(CFG["store"], "data", "edit_presets.json")
    if os.path.exists(pf):
        try:
            snap["edit_presets"] = json.load(open(pf))
        except Exception:  # noqa: BLE001
            pass
    return snap


def _digest(snap):
    s = dict(snap); s.pop("created", None)
    return hashlib.sha1(json.dumps(s, sort_keys=True, default=str).encode()).hexdigest()


def make(reason="auto", force=False):
    """write a backup if anything changed (or force); returns its file name or None"""
    with _lock:
        c = CFG["db"]()
        try:
            snap = snapshot(c)
        finally:
            c.close()
        dig = _digest(snap)
        snap["digest"], snap["reason"] = dig, reason
        last = listing()
        if not force and last and last[0].get("digest") == dig:
            return None
        name = "userdata-%s-%s.json.gz" % (time.strftime("%Y%m%d-%H%M%S"), reason)
        data = gzip.compress(json.dumps(snap, separators=(",", ":"), default=str).encode())
        written = None
        for d, _, keep in labelled_dirs():
            try:
                os.makedirs(d, exist_ok=True)
                tmp = os.path.join(d, "." + name + ".tmp")
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, os.path.join(d, name))
                written = written or name
                _prune(d, keep)
            except OSError:
                pass   # e.g. a read-only photos folder: the main copy is enough
        return written


def _prune(d, keep):
    fs = sorted(glob.glob(os.path.join(d, "userdata-*.json.gz")), key=lambda f: (os.path.basename(f)[:24], os.path.getmtime(f)), reverse=True)
    for f in fs[keep:]:
        try:
            os.remove(f)   # only this app's own backup files
        except OSError:
            pass


def _head(path):
    try:
        with gzip.open(path, "rb") as f:
            j = json.loads(f.read())
        return {"digest": j.get("digest"), "faces": len(j.get("faces", [])),
                "named": sum(1 for p in j.get("persons", []) if p.get("name")),
                "albums": len(j.get("tables", {}).get("albums", {}).get("rows", [])),
                "answers": len(j.get("answers", [])), "photos": j.get("photos")}
    except Exception:  # noqa: BLE001
        return None


_head_cache = {}


def listing():
    out, seen = [], set()
    for d, label, _ in labelled_dirs():
        for f in sorted(glob.glob(os.path.join(d, "userdata-*.json.gz")), reverse=True):
            n = os.path.basename(f)
            if n in seen:
                for o in out:   # the same backup in another place: list where else it is
                    if o["file"] == n and label not in o["copies"]:
                        o["copies"].append(label)
                continue
            seen.add(n)
            st = os.stat(f)
            k = (f, st.st_mtime)
            if k not in _head_cache:
                _head_cache[k] = _head(f)
            h = _head_cache[k]
            if h:
                out.append(dict(h, file=n, where=label, copies=[label], at=st.st_mtime, bytes=st.st_size,
                                reason=n.split(".")[0].split("-", 3)[-1]))
    # newest first: by the time in the name, then by when the file was written (two in the same second sort by
    # their reason's spelling otherwise, and "newest" would be wrong)
    out.sort(key=lambda x: (x["file"][:len("userdata-YYYYmmdd-HHMMSS")], x["at"]), reverse=True)
    return out


def _find(name):
    if "/" in name or not name.startswith("userdata-"):
        return None
    for d in dirs():
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


def _iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    i = max(0, x2 - x1) * max(0, y2 - y1)
    u = a[2] * a[3] + b[2] * b[3] - i
    return i / u if u > 0 else 0


def restore(name):
    p = _find(name)
    if not p:
        raise ValueError("backup not found")
    with gzip.open(p, "rb") as f:
        snap = json.loads(f.read())
    make("before-restore", force=True)
    with _lock:
        c = CFG["db"]()
        try:
            out = _apply(c, snap)
            c.commit()
        finally:
            c.close()
    if CFG.get("after_change"):
        CFG["after_change"]()
    return out


def _apply(c, snap):
    # 1. faces: saved face -> face in this index (same file, same video time, overlapping box)
    byfile = {}
    for r in c.execute("SELECT f.id, fi.path, COALESCE(f.t,0), f.x, f.y, f.w, f.h FROM faces f JOIN files fi ON fi.id=f.file_id"):
        byfile.setdefault(r[1], []).append(r)
    fmap = {}   # saved index -> face id
    for i, sf in enumerate(snap["faces"]):
        best, bi = 0.5, None
        for r in byfile.get(sf[0], ()):
            if abs(r[2] - sf[1]) > 0.6:
                continue
            v = _iou((r[3], r[4], r[5], r[6]), sf[2:6])
            if v >= best:
                best, bi = v, r[0]
        if bi is not None:
            fmap[i] = bi
    # 2. people: each saved person -> the current person most of its faces are in (each claimed once), else a new one
    cur = {fid: pid for fid, pid in c.execute("SELECT id, person_id FROM faces")}
    members = {}
    for i, sf in enumerate(snap["faces"]):
        if sf[6] is not None and i in fmap:
            members.setdefault(sf[6], []).append(i)
    pmap, claimed, created = {}, set(), 0
    people = sorted(snap["persons"], key=lambda p: -len(members.get(p["id"], [])))
    for sp in people:
        votes = {}
        for i in members.get(sp["id"], []):
            pid = cur.get(fmap[i])
            if pid is not None:
                votes[pid] = votes.get(pid, 0) + 1
        target = None
        for pid, n in sorted(votes.items(), key=lambda x: -x[1]):
            if pid not in claimed and n * 2 >= len(members.get(sp["id"], [])):
                target = pid
                break
        if target is None:
            if not members.get(sp["id"]):
                continue   # none of its faces are in this index
            target = c.execute("INSERT INTO persons (auto, created) VALUES (?,?)", (sp.get("auto", 1), sp.get("created") or time.time())).lastrowid
            created += 1
        claimed.add(target)
        pmap[sp["id"]] = target
    touched = set(cur.values()) - {None}

    def mp(x):
        return pmap.get(x)
    # 3. put every matched face back where it was
    n = 0
    for i, fid in fmap.items():
        sf = snap["faces"][i]
        rej = json.dumps(sorted({mp(x) for x in json.loads(sf[10] or "[]") if mp(x)})) if sf[10] else None
        pid = mp(sf[6]) if sf[6] is not None else None
        c.execute("UPDATE faces SET person_id=?, locked=?, ignored=?, manual=?, rejected=? WHERE id=?", (pid, sf[7], sf[8], sf[9], rej, fid))
        n += 1
    for sp in snap["persons"]:
        if sp["id"] in pmap:
            cov = fmap.get(sp["cover"]) if sp.get("cover") is not None else None
            c.execute("UPDATE persons SET name=?, suggested=?, hidden=?, auto=?, cover_face=COALESCE(?, cover_face) WHERE id=?",
                      (sp["name"], sp["suggested"], sp["hidden"], sp["auto"], cov, pmap[sp["id"]]))
    # a name only lives on its restored person (no duplicates from people formed since)
    for sp in snap["persons"]:
        if sp["name"] and sp["id"] in pmap:
            c.execute("UPDATE persons SET name=NULL WHERE lower(name)=lower(?) AND id<>?", (sp["name"], pmap[sp["id"]]))
    for pid in touched | set(pmap.values()):
        CFG["refresh_person"](c, pid)
    # 4. answers and "not the same person"
    c.execute("DELETE FROM not_same")
    for a, b in snap.get("not_same", []):
        if mp(a) and mp(b):
            c.execute("INSERT OR IGNORE INTO not_same (a, b) VALUES (?,?)", (min(mp(a), mp(b)), max(mp(a), mp(b))))
    c.execute("DELETE FROM answers")
    for at, kind, a, b, ans in snap.get("answers", []):
        if kind in ("pair", "merge"):
            a, b = mp(a), mp(b)
        elif kind == "split":
            a = mp(a)
        c.execute("INSERT INTO answers (at, kind, a, b, answer) VALUES (?,?,?,?,?)", (at, kind, a, b, ans))
    if snap.get("birthdays") is not None and _has(c, "person_birthdays"):
        c.execute("DELETE FROM person_birthdays")
        for pid, bd in snap["birthdays"]:
            if mp(pid):
                c.execute("INSERT OR REPLACE INTO person_birthdays (person_id, birthday) VALUES (?,?)", (mp(pid), bd))
    if snap.get("memory_hidden") is not None and _has(c, "memory_hidden"):
        c.execute("DELETE FROM memory_hidden")
        c.executemany("INSERT OR REPLACE INTO memory_hidden (key, title, subtitle, cover, at) VALUES (?,?,?,?,?)", snap["memory_hidden"])
        c.execute("DELETE FROM memory_hidden_people")
        for pid, at in snap.get("memory_hidden_people") or []:
            if mp(pid):
                c.execute("INSERT OR REPLACE INTO memory_hidden_people (person_id, at) VALUES (?,?)", (mp(pid), at))
    if snap.get("file_fixes") is not None and _has(c, "file_fixes"):
        c.execute("DELETE FROM file_fixes")
        for row in snap["file_fixes"]:
            r = c.execute("SELECT id FROM files WHERE path=?", (row[0],)).fetchone()
            if r:
                c.execute("""INSERT OR REPLACE INTO file_fixes (file_id, path, taken, lat, lon, at, was_taken, was_taken_src, was_lat,
                             was_lon, was_geo_src) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", [r[0]] + list(row))
        try:
            import plugins.filefixes as ff
            ff._apply(c)
        except Exception as e:  # noqa: BLE001
            print("dates and locations:", e)
    # 5. path-keyed tables, as they were
    for t, d in snap.get("tables", {}).items():
        if not _has(c, t):
            continue
        cols = [x for x in d["cols"] if x in set(_cols(c, t))]
        idx = [d["cols"].index(x) for x in cols]
        c.execute("DELETE FROM %s" % t)
        for row in d["rows"]:
            c.execute("INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (t, ",".join(cols), ",".join("?" * len(cols))), [row[k] for k in idx])
    if snap.get("pets") and _has(c, "pets_seen"):
        for name, path in snap["pets"]:
            r = c.execute("SELECT s.pet_id FROM pets_seen s JOIN files fi ON fi.id=s.file_id WHERE fi.path=? LIMIT 1", (path,)).fetchone()
            if r:
                c.execute("UPDATE pets SET name=? WHERE id=?", (name, r[0]))
    if snap.get("dismissed") is not None and _has(c, "cleanup_dismissed"):
        c.execute("DELETE FROM cleanup_dismissed WHERE kind IN ('junk','group','dupe')")
        for kind, path in snap["dismissed"]:
            r = c.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
            if r:
                c.execute("INSERT OR IGNORE INTO cleanup_dismissed (kind, key) VALUES (?,?)", (kind, str(r[0])))
    if snap.get("edit_presets") is not None:
        try:
            pf = os.path.join(CFG["store"], "data", "edit_presets.json")
            with open(pf + ".tmp", "w") as f:
                json.dump(snap["edit_presets"], f)
            os.replace(pf + ".tmp", pf)
        except OSError:
            pass
    return {"ok": True, "faces": n, "of": len(snap["faces"]), "people": len(pmap), "new_people": created,
            "named": sum(1 for p in snap["persons"] if p["name"] and p["id"] in pmap)}


def _loop():
    time.sleep(30)
    while True:
        try:
            make("auto")
        except Exception as e:  # noqa: BLE001
            print("backup:", e)
        time.sleep(EVERY_S)


def handle_get(path, c):
    if path == "/api/backup/list":
        base = extra_base()
        return {"items": listing(), "dirs": dirs(), "extra": base, "extra_name": _place_name(base) if base else None,
                "extra_ok": bool(base and os.path.isdir(base)), "choices": extra_choices()}
    return None


def handle_post(path, body, c):
    if path == "/api/backup/now":
        n = make("manual", force=True)
        return {"ok": bool(n), "file": n}
    if path == "/api/backup/extra":
        return set_extra(str(body.get("path") or ""))
    if path == "/api/backup/restore":
        return restore(str(body.get("file", "")))
    if path == "/api/backup/reveal":
        p = _find(str(body.get("file", ""))) if body.get("file") else None
        d = dirs()[0]
        import osutil
        osutil.reveal(p) if p else osutil.open_path(d if os.path.isdir(d) else CFG["store"])
        return {"ok": True}
    return None
