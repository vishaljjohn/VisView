"""Places without Apple's geocoder: positions are grouped into ~1 km cells (as src/Places.swift) and named offline from
Natural Earth (public domain; web/vendor/world.json): the country the point is in, and the nearest large town within
60 km. Estimated places and your own fixes work exactly as on the Mac."""
import bisect
import json
import math
import os

from .common import Progress, Tx, log, open_dbs

WINDOW, SANDWICH, AGREE_KM, CONFLICT_KM = 3600.0, 6 * 3600.0, 10.0, 25.0


def clock_kind(src):
    return {"exif": "local", "filename": "local", "set": "local", "takeout": "utc", "video": "utc"}.get(src)


def km(a, b, c, d):
    r = math.pi / 180
    h = math.sin((c - a) * r / 2) ** 2 + math.cos(a * r) * math.cos(c * r) * math.sin((d - b) * r / 2) ** 2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


def estimate(t, pts, times):
    lo = bisect.bisect_left(times, t)
    b = pts[lo - 1] if lo > 0 else None
    a = pts[lo] if lo < len(pts) else None
    nb = b is not None and t - b[0] <= WINDOW
    na = a is not None and a[0] - t <= WINDOW
    if nb or na:
        if b and a and nb and na and km(b[1], b[2], a[1], a[2]) > CONFLICT_KM:
            near = b if (t - b[0]) <= (a[0] - t) else a
            return (near[1], near[2]) if abs(near[0] - t) <= 600 else None
        near = b if nb and (not na or (t - b[0]) <= (a[0] - t)) else a
        return near[1], near[2]
    if b and a and t - b[0] <= SANDWICH and a[0] - t <= SANDWICH and km(b[1], b[2], a[1], a[2]) <= AGREE_KM:
        return (b[1], b[2]) if (t - b[0]) <= (a[0] - t) else (a[1], a[2])
    return None


def estimate_places(db):
    known = {}
    for t, src, la, lo in db.execute("""SELECT taken, taken_src, lat, lon FROM files WHERE status='ok' AND lat IS NOT NULL AND taken IS NOT NULL
                                        AND COALESCE(geo_src,'') <> 'estimated' ORDER BY taken"""):
        k = clock_kind(src)
        if k:
            known.setdefault(k, []).append((t, la, lo))
    times = {k: [x[0] for x in v] for k, v in known.items()}
    changes = []
    for fid, t, src, la, lo, gs in db.execute("SELECT id, taken, taken_src, lat, lon, geo_src FROM files WHERE status='ok' AND (lat IS NULL OR geo_src='estimated')"):
        had = (la, lo) if gs == "estimated" else None
        est = None
        k = clock_kind(src)
        if t is not None and k in known:
            est = estimate(t, known[k], times[k])
        if est:
            if had is None or abs(had[0] - est[0]) > 1e-7 or abs(had[1] - est[1]) > 1e-7:
                changes.append((fid, est))
        elif had is not None:
            changes.append((fid, None))
    added = removed = 0
    with Tx(db):
        for fid, e in changes:
            if e:
                db.execute("UPDATE files SET lat=?, lon=?, geo_src='estimated', place_id=NULL WHERE id=?", (e[0], e[1], fid))
                added += 1
            else:
                db.execute("UPDATE files SET lat=NULL, lon=NULL, geo_src=NULL, place_id=NULL WHERE id=? AND geo_src='estimated'", (fid,))
                removed += 1
    return added, removed


def apply_file_fixes(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_fixes'").fetchone():
        return
    db.execute("""UPDATE files SET taken=(SELECT x.taken FROM file_fixes x WHERE x.file_id=files.id), taken_src='set'
        WHERE id IN (SELECT file_id FROM file_fixes WHERE taken IS NOT NULL)
          AND (taken IS NOT (SELECT x.taken FROM file_fixes x WHERE x.file_id=files.id) OR taken_src IS NOT 'set')""")
    db.execute("""UPDATE files SET lat=(SELECT x.lat FROM file_fixes x WHERE x.file_id=files.id),
        lon=(SELECT x.lon FROM file_fixes x WHERE x.file_id=files.id), geo_src='set', place_id=NULL
        WHERE id IN (SELECT file_id FROM file_fixes WHERE lat IS NOT NULL) AND COALESCE(geo_src,'') <> 'set'""")


class World:
    def __init__(self, code):
        with open(os.path.join(code, "web", "vendor", "world.json"), encoding="utf-8") as fh:
            w = json.load(fh)
        self.countries = []
        for f in w["countries"]["features"]:
            g = f["geometry"]
            polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            rings = [p[0] for p in polys if p]
            bb = [(min(x for x, _ in r), min(y for _, y in r), max(x for x, _ in r), max(y for _, y in r)) for r in rings]
            self.countries.append((f["properties"]["n"], rings, bb))
        self.cities = w["cities"]
        self.grid, self.regions, self.cnames = {}, {}, {}
        tp = os.path.join(code, "web", "vendor", "towns.tsv.gz")   # GeoNames, every place with 500+ people (tools/make_towns.py)
        if os.path.exists(tp):
            import gzip
            with gzip.open(tp, "rt", encoding="utf-8") as fh:
                for ln in fh:
                    f = ln.rstrip("\n").split("\t")
                    if f[0] == "A":
                        self.regions[f[1]] = f[2]
                    elif f[0] == "C":
                        self.cnames[f[1]] = f[2]
                    else:
                        la, lo = float(f[1]), float(f[2])
                        self.grid.setdefault((int(la // 1), int(lo // 1)), []).append((f[0], la, lo, f[3], f[4], int(f[5])))

    @staticmethod
    def _inside(x, y, ring):
        c = False
        j = len(ring) - 1
        for i in range(len(ring)):
            xi, yi = ring[i]
            xj, yj = ring[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
                c = not c
            j = i
        return c

    def country(self, lat, lon):
        for name, rings, bbs in self.countries:
            for r, b in zip(rings, bbs):
                if b[0] <= lon <= b[2] and b[1] <= lat <= b[3] and self._inside(lon, lat, r):
                    return name
        best, bd = None, 30.0   # coast and islands: the nearest country within ~30 km (polygons are simplified)
        for name, rings, _ in self.countries:
            for r in rings:
                for x, y in r[::2]:
                    d = km(lat, lon, y, x)
                    if d < bd:
                        bd, best = d, name
        return best

    def place(self, lat, lon):
        """(town, region, country) from the GeoNames list: the nearest place within 15 km, but a town ten times bigger
        wins if it is within 6 km or three times as far (a photo in a district or on a city's edge is named after the city, not a hamlet)."""
        cands = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for t in self.grid.get((int(lat // 1) + dy, int(lon // 1) + dx), ()):
                    if abs(t[1] - lat) < 0.2:
                        d = km(lat, lon, t[1], t[2])
                        if d < 15:
                            cands.append((d, t))
        if not cands:
            return None
        cands.sort(key=lambda c: c[0])
        d0, best = cands[0]
        for d, t in cands[1:]:
            if d > max(3 * d0, 6.0):
                break
            if t[5] >= 10 * max(best[5], 1):
                best = t
        return best[0], self.regions.get("%s.%s" % (best[3], best[4])), self.cnames.get(best[3])

    def town(self, lat, lon):
        best, bd = None, 60.0
        for n, la, lo, _ in self.cities:
            if abs(la - lat) > 0.6:
                continue
            d = km(lat, lon, la, lo)
            if d < bd:
                bd, best = d, n
        return best


def run(p):
    db, _ = open_dbs(p)
    prog = Progress(p.progress)
    prog.phase = "Looking up places"
    apply_file_fixes(db)
    a, r = estimate_places(db)
    if a + r:
        log("Estimated places: %d set from photos taken nearby in time, %d cleared" % (a, r))
    pending = db.execute("SELECT id, lat, lon FROM files WHERE lat IS NOT NULL AND place_id IS NULL").fetchall()
    with Tx(db):
        for fid, la, lo in pending:
            key = "%.2f,%.2f" % (round(la * 100) / 100, round(lo * 100) / 100)
            row = db.execute("SELECT id FROM places WHERE cell=?", (key,)).fetchone()
            pid = row[0] if row else db.execute("INSERT INTO places (cell, lat, lon) VALUES (?,?,?)",
                                                (key, round(la * 100) / 100, round(lo * 100) / 100)).lastrowid
            db.execute("UPDATE files SET place_id=? WHERE id=?", (pid, fid))
    todo = db.execute("SELECT id, lat, lon FROM places WHERE geocoded=0").fetchall()
    log("%d places to look up (offline)" % len(todo))
    if not todo:
        return
    w = World(p.code)
    prog.total, prog.done = len(todo), 0
    with Tx(db):
        for pid, la, lo in todo:
            c, near = w.country(la, lo), w.place(la, lo)
            t, reg = (near[0], near[1]) if near else (w.town(la, lo), None)
            c = (near[2] if near and near[2] else None) or c   # GeoNames names countries the way Apple does ("United States")
            db.execute("UPDATE places SET name=?, locality=?, region=?, country=?, geocoded=1 WHERE id=?", (t, t, reg, c, pid))
            prog.done += 1
    prog.write(force=True)
    log("Places done (%d named offline)" % len(todo))
