"""File management for VisView (imported by server.py): delete, Recently deleted, move, rename.

Deleting never destroys a file straight away: it goes to the macOS Trash (on the same drive, so it's instant) and is listed
in Recently deleted, where it can be restored. The index keeps its row (status 'deleted'), so faces, names, albums and
favourites come back with it. Only "Delete permanently" (always confirmed in the app) removes the file from the Trash.
A Live Photo's video, Google Takeout's .json sidecar and the app's edited copies go with the photo.
"""
import os
import re
import shutil
import subprocess
import time
import uuid

CFG = {}   # init(): photos, store, bin, safe_path, tdb

SCHEMA = """
CREATE TABLE IF NOT EXISTS deleted (id INTEGER PRIMARY KEY, grp TEXT, file_id INTEGER, path TEXT NOT NULL, trash_path TEXT NOT NULL,
  deleted_at REAL, main INTEGER DEFAULT 1);
CREATE INDEX IF NOT EXISTS deleted_grp ON deleted(grp);
"""


def init(photos, store, bin_path, safe_path, tdb):
    CFG.update(photos=os.path.realpath(photos), store=os.path.realpath(store), bin=bin_path, safe_path=safe_path, tdb=tdb)


def _inside_library(fp):
    rp = os.path.realpath(fp)
    return rp.startswith(CFG["photos"] + os.sep) and not rp.startswith(CFG["store"] + os.sep)


def _in_trash(fp):
    rp = os.path.realpath(fp)
    return ("/.Trash/" in rp or "/.Trashes/" in rp) and os.path.basename(rp) not in (".Trash", ".Trashes")


def _trash(fp):
    """move to the Trash; returns the absolute Trash path, or "" when macOS didn't say where it went (then the row is kept
    but can't be restored from the app)"""
    r = subprocess.run([*CFG["bin"], "trash", fp], capture_output=True, text=True, timeout=60)
    out = (r.stdout or "").strip().splitlines()
    if r.returncode != 0 or not out or out[-1].startswith("error"):
        raise OSError((out[-1] if out else r.stderr.strip()) or "Couldn't move to the Trash")
    last = out[-1].strip()
    return last if os.path.isabs(last) else ""


def _state(p):
    """'here', 'gone' (positively absent: its folder is readable and it isn't in it) or 'unknown' (can't see: permissions, drive)"""
    if not p or not os.path.isabs(p):
        return "unknown"
    try:
        os.lstat(p)
        return "here"
    except FileNotFoundError:
        pass
    except OSError:
        return "unknown"
    try:
        names = os.listdir(os.path.dirname(p))
    except PermissionError:
        # macOS doesn't let apps list the Trash (Full Disk Access), but looking up one file in it works. So when the
        # Trash folder itself is there (the drive is connected) and the file isn't, it was emptied from the Trash.
        try:
            return "gone" if _in_trash(p) and os.path.isdir(os.path.dirname(p)) else "unknown"
        except OSError:
            return "unknown"
    except OSError:
        return "unknown"
    return "gone" if os.path.basename(p) not in names else "unknown"


def _sidecar(c, fid):
    try:
        r = c.execute("SELECT sidecar FROM files WHERE id=?", (fid,)).fetchone()
        return r[0] if r and r[0] else None
    except Exception:
        return None


def _family(c, fid):
    """the file plus what belongs with it: a Live Photo's clip, and the edited copies of an original. Deleting an edited copy
    removes only that copy (never the original or the other edits)."""
    ids, todo = set(), [fid]
    while todo:
        f = todo.pop()
        if f in ids:
            continue
        ids.add(f)
        for (v,) in c.execute("SELECT video_id FROM live_pairs WHERE photo_id=?", (f,)):
            todo.append(v)
        row = c.execute("SELECT path FROM files WHERE id=?", (f,)).fetchone()
        if not row:
            continue
        for (e,) in c.execute("SELECT f.id FROM edits e JOIN files f ON f.path=e.edit_path WHERE e.orig_path=?", (row[0],)):
            todo.append(e)
    return ids


def delete(c, ids):
    """move files (and what belongs with them) to the Trash; returns the groups for Undo"""
    groups, errors, warnings, n = [], [], [], 0
    done = set()
    for fid in ids:
        if fid in done:
            continue
        fam = _family(c, int(fid))
        done |= fam
        grp = uuid.uuid4().hex[:12]
        now = time.time()
        moved = 0
        for f in sorted(fam, key=lambda x: x != int(fid)):   # the chosen file first
            row = c.execute("SELECT path, status FROM files WHERE id=?", (f,)).fetchone()
            if not row or row[1] == "deleted":
                continue
            fp = CFG["safe_path"](row[0])
            if not _inside_library(fp) or not os.path.exists(fp):
                continue
            try:
                tp = _trash(fp)
            except Exception as e:
                errors.append("%s: %s" % (row[0], e))
                continue
            if not tp:
                warnings.append("%s is in the Trash, but macOS didn't say where, so it can't be restored from the app" % row[0])
            c.execute("INSERT INTO deleted (grp, file_id, path, trash_path, deleted_at, main) VALUES (?,?,?,?,?,?)",
                      (grp, f, row[0], tp, now, 1 if moved == 0 else 0))   # the first one moved is the group's main item
            c.execute("UPDATE files SET status='deleted' WHERE id=?", (f,))
            moved += 1
            side = _sidecar(c, f)
            if side:
                sp = CFG["safe_path"](side)
                if _inside_library(sp) and os.path.exists(sp) and not c.execute(
                        "SELECT 1 FROM files WHERE sidecar=? AND status='ok' AND id<>?", (side, f)).fetchone():
                    try:
                        c.execute("INSERT INTO deleted (grp, file_id, path, trash_path, deleted_at, main) VALUES (?,?,?,?,?,0)",
                                  (grp, None, side, _trash(sp), now))
                    except Exception:
                        pass
        c.commit()
        if moved:
            groups.append(grp)
            n += 1
    return {"ok": not errors, "count": n, "groups": groups, "errors": errors[:5], "warnings": warnings[:5]}


def _heal(c):
    """entries put back from the Finder's Trash, or emptied from it, are tidied up. Only act on what we positively know:
    a Trash we can't read (permissions) never counts as emptied."""
    for (eid, fid, path, tp) in c.execute("SELECT id, file_id, path, trash_path FROM deleted").fetchall():
        if tp and _state(tp) != "gone":
            continue
        orig = _state(CFG["safe_path"](path))
        if orig == "here":   # "Put Back" in the Finder
            if fid:
                c.execute("UPDATE files SET status='ok' WHERE id=? AND status='deleted'", (fid,))
        elif orig == "gone" and tp:   # the Trash was emptied (its folder is readable and the file isn't there): gone for good
            if fid:
                _forget(c, fid)
        else:
            continue   # unknown, or we never knew where the Trash copy went: keep the row
        c.execute("DELETE FROM deleted WHERE id=?", (eid,))
    c.commit()


def _forget(c, fid):
    row = c.execute("SELECT status, path FROM files WHERE id=?", (fid,)).fetchone()
    if not row or row[0] != "deleted":
        return   # the scanner has since put a different file at that path: don't touch it
    c.execute("DELETE FROM files WHERE id=?", (fid,))
    try:
        c.execute("DELETE FROM edits WHERE edit_path=?", (row[1],))   # an edited copy deleted for good
    except Exception:  # noqa: BLE001
        pass
    try:
        t = CFG["tdb"]()
        t.execute("DELETE FROM thumbs WHERE file_id=?", (fid,))
        t.commit()
        t.close()
    except Exception:
        pass


def listing(c):
    _heal(c)
    rows = c.execute("""SELECT d.grp, d.file_id, d.path, d.deleted_at, f.kind, f.taken, f.width, f.height, f.duration,
                        CAST(f.scanned_at AS INTEGER) AS v,
                        (SELECT count(*) FROM deleted d2 WHERE d2.grp=d.grp AND d2.file_id IS NOT NULL) AS n
                        FROM deleted d LEFT JOIN files f ON f.id=d.file_id WHERE d.main=1 ORDER BY d.deleted_at DESC""").fetchall()
    items = [{"grp": r[0], "id": r[1], "path": r[2], "deleted_at": r[3], "kind": r[4] or "photo", "taken": r[5], "width": r[6],
              "height": r[7], "duration": r[8], "v": r[9], "n": r[10]} for r in rows]
    size = 0
    for (tp,) in c.execute("SELECT trash_path FROM deleted WHERE trash_path<>''"):
        try:
            size += os.path.getsize(tp)
        except OSError:
            pass
    return {"items": items, "bytes": size}


def _free_target(fp):
    if not os.path.exists(fp):
        return fp
    stem, ext = os.path.splitext(fp)
    k = 1
    while os.path.exists("%s (restored%s)%s" % (stem, "" if k == 1 else " %d" % k, ext)):
        k += 1
    return "%s (restored%s)%s" % (stem, "" if k == 1 else " %d" % k, ext)


def restore(c, groups):
    n, errors = 0, []
    for g in groups:
        for (eid, fid, path, tp) in c.execute("SELECT id, file_id, path, trash_path FROM deleted WHERE grp=?", (g,)).fetchall():
            dst = CFG["safe_path"](path)
            if not _inside_library(dst):
                continue
            try:
                frow = c.execute("SELECT status FROM files WHERE id=?", (fid,)).fetchone() if fid else None
                if fid and (not frow or frow[0] != "deleted"):
                    raise OSError("a different file is now at this place, so this can't be restored automatically")
                st = _state(tp) if tp else "unknown"
                if st == "here":
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    real = _free_target(dst)
                    shutil.move(tp, real)
                    if _state(real) != "here":
                        raise OSError("couldn't move it back out of the Trash")
                    if real != dst and fid:
                        _set_path(c, path, os.path.relpath(real, CFG["photos"]).replace(os.sep, "/"), fid)
                elif _state(dst) == "here":
                    pass   # already put back (Finder's Put Back)
                elif not tp:
                    raise OSError("the app doesn't know where macOS put it: use Put Back in the Finder's Trash")
                elif st == "gone":
                    raise OSError("it is no longer in the Trash")
                else:
                    raise OSError("can't see the Trash (check the app's file access permissions)")
                if fid:
                    c.execute("UPDATE files SET status='ok' WHERE id=?", (fid,))
                c.execute("DELETE FROM deleted WHERE id=?", (eid,))
                n += 1 if fid else 0
            except Exception as e:
                errors.append("%s: %s" % (os.path.basename(path), e))
        c.commit()
    return {"ok": not errors, "count": n, "errors": errors[:5]}


def purge(c, groups=None):
    """Delete permanently (the app always asks first). Only files this app moved to the Trash."""
    q = "SELECT id, file_id, trash_path FROM deleted" + ("" if groups is None else " WHERE grp IN (%s)" % ",".join("?" * len(groups)))
    n, errors = 0, []
    for (eid, fid, tp) in c.execute(q, list(groups or [])).fetchall():
        if tp:
            st = _state(tp)
            if st == "unknown":
                errors.append("%s: can't see the Trash" % os.path.basename(tp))
                continue
            if st == "here":
                if not _in_trash(tp) or os.path.isdir(tp):
                    continue   # never delete anything that isn't a file this app put in the Trash
                try:
                    os.remove(tp)
                except OSError as e:
                    errors.append("%s: %s" % (os.path.basename(tp), e.strerror or e))
                    continue
        if fid:
            _forget(c, fid)
            n += 1
        c.execute("DELETE FROM deleted WHERE id=?", (eid,))
    c.commit()
    return {"ok": not errors, "count": n, "errors": errors[:5]}


SETTING = lambda k, default=None: default   # noqa: E731  (server.py sets the real one)
AUTO_EMPTY_DAYS = 30


def auto_empty(c):
    """Settings › Automation › "Empty Recently deleted after 30 days": what's waited that long is deleted for good"""
    if not SETTING("trash_autoempty", False):
        return 0
    old = [r[0] for r in c.execute("SELECT DISTINCT grp FROM deleted WHERE deleted_at < ?", (time.time() - AUTO_EMPTY_DAYS * 86400,))]
    if not old:
        return 0
    r = purge(c, old)
    if r["count"]:
        print("Recently deleted: %d item(s) older than %d days deleted for good" % (r["count"], AUTO_EMPTY_DAYS))
    return r["count"]


# ------------------------------------------------------------------ moving and renaming
def _set_path(c, old, new, fid=None):
    folder = new.split("/", 1)[0] if "/" in new else ""
    if fid:
        c.execute("UPDATE files SET path=?, folder=? WHERE id=?", (new, folder, fid))
    else:
        c.execute("UPDATE files SET path=?, folder=? WHERE path=?", (new, folder, old))
    c.execute("UPDATE OR IGNORE favorites SET path=? WHERE path=?", (new, old))
    c.execute("UPDATE OR IGNORE private_files SET path=? WHERE path=?", (new, old))
    c.execute("UPDATE OR IGNORE album_items SET path=? WHERE path=?", (new, old))
    c.execute("UPDATE albums SET cover_path=? WHERE cover_path=?", (new, old))
    c.execute("UPDATE edits SET orig_path=? WHERE orig_path=?", (new, old))
    c.execute("UPDATE OR IGNORE edits SET edit_path=? WHERE edit_path=?", (new, old))


def _clean_rel(folder):
    folder = (folder or "").strip().strip("/")
    parts = [p for p in folder.split("/") if p]
    if any(p in (".", "..") or p.startswith(".") for p in parts):
        raise ValueError("That folder name isn't allowed")
    if parts and (parts[0] in ("Duplicates", "_FaceGroups") or os.path.realpath(os.path.join(CFG["photos"], parts[0])) == CFG["store"]):
        raise ValueError("That folder is reserved")
    if any(len(p.encode("utf-8")) > 255 for p in parts):
        raise ValueError("That name is too long")
    return "/".join(parts)


def _same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _move_group(c, fids, dest_rel, new_stem=None):
    """move a photo and its Live clip together to dest_rel (optionally renaming). All members get the same " 2"/" 3" suffix, so
    the pair keeps matching names. Returns {file_id: new_rel}."""
    members = []
    for fid in fids:
        row = c.execute("SELECT path FROM files WHERE id=? AND status='ok'", (fid,)).fetchone()
        if row:
            members.append((fid, row[0], CFG["safe_path"](row[0])))
    if not members:
        return {}
    ddir = os.path.join(CFG["photos"], dest_rel) if dest_rel else CFG["photos"]
    k = 1
    while True:
        plan, clash = [], False
        for fid, old, src in members:
            base, ext = os.path.splitext(os.path.basename(old))
            stem = (new_stem or base) + ("" if k == 1 else " %d" % k)
            name = stem + ext
            if len(name.encode("utf-8")) > 255:
                raise ValueError("That name is too long")
            dst = os.path.join(ddir, name)
            if not _inside_library(src) or not _inside_library(dst):
                raise ValueError("Can't move outside the photos folder")
            if os.path.lexists(dst) and not _same_file(src, dst):
                clash = True
                break
            plan.append((fid, old, src, dst, (dest_rel + "/" if dest_rel else "") + name))
        if not clash:
            break
        k += 1
    os.makedirs(ddir, exist_ok=True)
    out = {}
    for fid, old, src, dst, new_rel in plan:
        if new_rel == old:
            out[fid] = old
            continue
        if os.path.lexists(dst):   # same file, only the capitalisation differs: go through a temporary name
            tmp = os.path.join(os.path.dirname(src), ".fg-rename-%s" % uuid.uuid4().hex[:8])
            os.rename(src, tmp)
            os.rename(tmp, dst)
        else:
            shutil.move(src, dst)
        _set_path(c, old, new_rel, fid)
        out[fid] = new_rel
        side = _sidecar(c, fid)
        if side and os.path.exists(CFG["safe_path"](side)) and not c.execute(
                "SELECT 1 FROM files WHERE sidecar=? AND id<>?", (side, fid)).fetchone():   # keep the Takeout details next to it
            sdst = os.path.join(os.path.dirname(dst), os.path.basename(side) if not new_stem else os.path.basename(dst) + ".json")
            if not os.path.exists(sdst):
                shutil.move(CFG["safe_path"](side), sdst)
                c.execute("UPDATE files SET sidecar=? WHERE id=?", (os.path.relpath(sdst, CFG["photos"]).replace(os.sep, "/"), fid))
    return out


def _live_family(c, fid):
    return [fid] + [v for (v,) in c.execute("SELECT video_id FROM live_pairs WHERE photo_id=?", (fid,))]


def move(c, ids, folder):
    dest = _clean_rel(folder)
    n, errors = 0, []
    for fid in ids:
        try:
            if _move_group(c, _live_family(c, fid), dest).get(fid):
                n += 1
        except Exception as e:
            errors.append(str(e))
    c.commit()
    return {"ok": not errors, "count": n, "folder": dest, "errors": errors[:5]}


def rename(c, fid, name):
    stem = re.sub(r'[/:\x00-\x1f]', "-", (name or "").strip())
    stem = os.path.splitext(stem)[0] if os.path.splitext(stem)[1].lower() in (".jpg", ".jpeg", ".heic", ".png", ".mov", ".mp4") else stem
    if not stem or stem.startswith("."):
        raise ValueError("Please type a name")
    row = c.execute("SELECT path FROM files WHERE id=? AND status='ok'", (fid,)).fetchone()
    if not row:
        raise ValueError("Not found")
    folder = os.path.dirname(row[0])
    try:
        res = _move_group(c, _live_family(c, fid), folder, stem)
    except OSError as e:
        raise ValueError(e.strerror or str(e))
    c.commit()
    if not res.get(fid):
        raise ValueError("Couldn't rename it")
    return {"ok": True, "path": res[fid]}


def folders(c):
    """every folder in the library (for the Move to… picker)"""
    out = set()
    for (p,) in c.execute("SELECT DISTINCT path FROM files WHERE status='ok'"):
        d = os.path.dirname(p)
        while d:
            out.add(d)
            d = os.path.dirname(d)
    return sorted(out, key=str.lower)


def handle_post(path, body, c):
    if path == "/api/files/delete":
        return delete(c, [int(i) for i in body.get("ids", [])])
    if path == "/api/deleted/restore":
        return restore(c, [str(g) for g in body.get("groups", [])])
    if path == "/api/deleted/purge":
        return purge(c, None if body.get("all") else [str(g) for g in body.get("groups", [])])
    if path == "/api/files/move":
        return move(c, [int(i) for i in body.get("ids", [])], body.get("folder", ""))
    if path == "/api/files/rename":
        return rename(c, int(body["id"]), body.get("name", ""))
    return None


def handle_get(path, c):
    if path == "/api/deleted":
        out = listing(c)
        out["auto_empty"] = AUTO_EMPTY_DAYS if SETTING("trash_autoempty", False) else 0
        return out
    if path == "/api/folders/all":
        return {"folders": folders(c)}
    return None
