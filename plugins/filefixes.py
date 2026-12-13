"""Fix a photo's date or location (like Google Photos' "Edit date & time" / "Edit location"), in the index only: the
photo file is never changed.

- Table file_fixes(file_id, path, taken, lat, lon, at). A fix is applied to files at once and again after every scan
  (a rescan of the file would otherwise bring back what the file says). Kept in backups (by path), so a rebuilt index
  gets them back.
- taken_src / geo_src become 'set' so the info panel can say "Set by you · Undo". Undo puts back what the photo said
  (kept with the fix; a scan of a changed file refreshes it).
- A new location gets its place name from the usual lookup (bin/facegroups places, run when no scan is running;
  otherwise the scan does it).

POST /api/fix {ids:[...], taken: unix | shift: seconds | lat, lon | clear: "date"|"location"|"all"}
GET  /api/fix/places?q=  place suggestions: places in this library, then the offline world list's cities
"""
import json
import os
import subprocess
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS file_fixes (
  file_id INTEGER PRIMARY KEY, path TEXT, taken REAL, lat REAL, lon REAL, at REAL,
  was_taken REAL, was_taken_src TEXT, was_lat REAL, was_lon REAL, was_geo_src TEXT   -- what the photo said, for Undo
);
"""
CTX = {}
_cities = None


def init(ctx):
    CTX.update(ctx)


def _apply(c, ids=None):
    """put the fixes back on the files (all, or these ids); returns how many files changed"""
    q = "SELECT x.file_id, x.taken, x.lat, x.lon, f.taken, f.lat, f.lon, f.geo_src FROM file_fixes x JOIN files f ON f.id = x.file_id"
    args = []
    if ids:
        q += " WHERE x.file_id IN (%s)" % ",".join("?" * len(ids))
        args = list(ids)
    n = 0
    for fid, t, la, lo, ft, fla, flo, gs in c.execute(q, args).fetchall():
        if t is not None and t != ft:
            c.execute("UPDATE files SET taken=?, taken_src='set' WHERE id=?", (t, fid)); n += 1
        if la is not None and (la != fla or lo != flo or gs != "set"):
            c.execute("UPDATE files SET lat=?, lon=?, geo_src='set', place_id=NULL WHERE id=?", (la, lo, fid)); n += 1
    return n


def _scanning():
    try:
        with open(os.path.join(CTX["data"], "progress.json")) as fh:
            return bool(json.load(fh).get("running"))
    except (OSError, ValueError):
        return False


def _name_places():
    """look up place names for new locations (needs the internet once per area, like a scan)"""
    if _scanning():
        return
    binp = CTX.get("bincmd") or [CTX["bin"]]
    if not os.path.exists(binp[-1]):
        return

    def run():
        try:
            subprocess.run([*binp, "places"], cwd=CTX["app"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, timeout=300)
        except (OSError, subprocess.SubprocessError):
            pass
    threading.Thread(target=run, daemon=True).start()


def _restore_file(c, fid, what):
    """Undo: put back what the photo itself says"""
    row = c.execute("SELECT was_taken, was_taken_src, was_lat, was_lon, was_geo_src FROM file_fixes WHERE file_id=?", (fid,)).fetchone()
    if not row:
        return
    wt, wts, wla, wlo, wgs = row
    if what in ("date", "all"):
        c.execute("UPDATE file_fixes SET taken=NULL WHERE file_id=?", (fid,))
        c.execute("UPDATE files SET taken=?, taken_src=? WHERE id=? AND taken_src='set'", (wt, wts, fid))
    if what in ("location", "all"):
        c.execute("UPDATE file_fixes SET lat=NULL, lon=NULL WHERE file_id=?", (fid,))
        c.execute("UPDATE files SET lat=?, lon=?, geo_src=?, place_id=NULL WHERE id=? AND geo_src='set'", (wla, wlo, wgs, fid))
    c.execute("DELETE FROM file_fixes WHERE file_id=? AND taken IS NULL AND lat IS NULL", (fid,))


def fix(c, body):
    ids = [int(i) for i in body.get("ids") or []][:20000]
    if not ids:
        return {"error": "No photos chosen"}
    ph = ",".join("?" * len(ids))
    rows = c.execute("SELECT id, path, taken FROM files WHERE id IN (%s)" % ph, ids).fetchall()
    # remember what the photo said, the first time it's fixed
    c.execute("""INSERT OR IGNORE INTO file_fixes (file_id, path, at, was_taken, was_taken_src, was_lat, was_lon, was_geo_src)
                 SELECT id, path, ?, taken, taken_src, lat, lon, geo_src FROM files WHERE id IN (%s)""" % ph, [time.time()] + ids)
    now = time.time()
    if body.get("clear"):
        for fid, _, _ in rows:
            _restore_file(c, fid, body["clear"])
        c.commit()
        _name_places()
        return {"ok": True, "n": len(rows)}
    new_loc = False
    for fid, path, taken in rows:
        t = la = lo = None
        if body.get("taken") is not None:
            t = float(body["taken"])
        elif body.get("shift") is not None and taken is not None:
            t = taken + float(body["shift"])
        if body.get("lat") is not None and body.get("lon") is not None:
            la, lo = float(body["lat"]), float(body["lon"])
            if not (-90 <= la <= 90 and -180 <= lo <= 180):
                return {"error": "That location isn't on the map"}
            new_loc = True
        if t is None and la is None:
            continue
        c.execute("""UPDATE file_fixes SET path=?, taken=COALESCE(?, taken), lat=COALESCE(?, lat), lon=COALESCE(?, lon), at=?
                     WHERE file_id=?""", (path, t, la, lo, now, fid))
    c.execute("DELETE FROM file_fixes WHERE taken IS NULL AND lat IS NULL")   # chosen but nothing set
    n = _apply(c, [r[0] for r in rows])
    c.commit()
    try:   # the XMP sidecars, when that setting is on (plugins/ratings.py)
        from plugins import ratings
        if ratings.settings().get("xmp"):
            for r in rows:
                ratings.sync_sidecar(c, r[0], (["taken"] if body.get("taken") is not None or body.get("shift") is not None else []) +
                                     (["gps"] if body.get("lat") is not None else []))
    except Exception as e:  # noqa: BLE001
        print("xmp:", e)
    if new_loc:
        _name_places()
    return {"ok": True, "n": len(rows), "changed": n}


def _world_cities():
    global _cities
    if _cities is None:
        try:
            with open(os.path.join(CTX["code"], "web", "vendor", "world.json")) as fh:
                w = json.load(fh)
            # biggest first (Natural Earth's scale rank: 0 = capitals and world cities)
            _cities = [(ci[0], ci[1], ci[2]) for ci in sorted(w.get("cities", []), key=lambda ci: (ci[3] if len(ci) > 3 else 99, ci[0]))]
        except (OSError, ValueError, IndexError, TypeError):
            _cities = []
    return _cities


def places(c, q):
    """suggestions: names that start with what was typed (your places, then world cities), then other word matches"""
    q = (q or "").strip().lower()
    if len(q) < 2:
        return {"places": []}
    out, seen = [], set()

    def lib(where, args):
        for name, loc, reg, cty, la, lo, n in c.execute(
                """SELECT p.name, p.locality, p.region, p.country, AVG(f.lat), AVG(f.lon), COUNT(*) FROM places p
                   JOIN files f ON f.place_id = p.id WHERE p.geocoded=1 AND (%s) GROUP BY p.id ORDER BY COUNT(*) DESC LIMIT 8""" % where, args):
            label = ", ".join(x for x in dict.fromkeys([name, loc, reg, cty]) if x)
            if label not in seen and len(out) < 12:
                seen.add(label)
                out.append({"label": label, "lat": la, "lon": lo, "from": "%d photo%s here" % (n, "" if n == 1 else "s")})
    # whole towns first ("Louisville, KY, United States"), then named spots
    for loc, reg, cty, la, lo, n in c.execute(
            """SELECT p.locality, p.region, p.country, AVG(f.lat), AVG(f.lon), COUNT(*) FROM places p JOIN files f ON f.place_id = p.id
               WHERE p.geocoded=1 AND p.locality IS NOT NULL AND LOWER(p.locality) LIKE ?
               GROUP BY p.locality, p.region, p.country ORDER BY COUNT(*) DESC LIMIT 5""", (q + "%",)):
        label = ", ".join(x for x in (loc, reg, cty) if x)
        if label not in seen:
            seen.add(label)
            out.append({"label": label, "lat": la, "lon": lo, "from": "%d photo%s here" % (n, "" if n == 1 else "s")})
    lib("LOWER(p.name) LIKE ?", [q + "%"])
    for name, la, lo in _world_cities():
        if len(out) >= 12:
            break
        if name.lower().startswith(q) and name not in seen:
            seen.add(name)
            out.append({"label": name, "lat": la, "lon": lo, "from": "city"})
    lib("LOWER(p.name) LIKE ? OR LOWER(p.locality) LIKE ?", ["% " + q + "%"] * 2)
    return {"places": out}


def after_scan():
    c = CTX["db"]()
    try:
        if _apply(c):
            c.commit()
            _name_places()
    finally:
        c.close()


def handle_get(p, q, c):
    if p == "/api/fix/places":
        return places(c, (q.get("q") or [""])[0])
    return None


def handle_post(p, body, c):
    if p == "/api/fix":
        return fix(c, body or {})
    return None
