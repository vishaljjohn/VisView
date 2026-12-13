"""Life timeline, face wall, who-is-with-whom (read-only queries over the index)."""
import threading
import time


_T = threading.local()   # per request (a shared dict could be cleared by a concurrent request)
# _T.sug = suggested names of unnamed people, loaded per request (same labels as the rest of the app: "Anna?")


def _label(name, pid):
    sug = getattr(_T, "sug", {})
    return name or (sug.get(pid) and sug[pid] + "?") or ("Person %d" % pid)


def _spread(ids, k):
    if len(ids) <= k:
        return list(ids)
    return [ids[int((i + 0.5) * len(ids) / k)] for i in range(k)]


def api_life(c):
    Y = "strftime('%Y', f.taken, 'unixepoch', 'localtime')"
    years = {}
    for r in c.execute("""SELECT %s AS y, CAST(strftime('%%m', f.taken, 'unixepoch', 'localtime') AS INT) AS m,
                          f.kind AS k, COUNT(*) AS n, MIN(f.taken) AS a, MAX(f.taken) AS b
                          FROM files f WHERE f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND f.taken IS NOT NULL GROUP BY y, m, k""" % Y):
        y = years.setdefault(int(r["y"]), {"year": int(r["y"]), "n": 0, "photos": 0, "videos": 0, "months": [0] * 12,
                                           "covers": [], "people": [], "places": [], "first_ts": r["a"], "last_ts": r["b"]})
        y["n"] += r["n"]
        y["videos" if r["k"] == "video" else "photos"] += r["n"]
        if 1 <= (r["m"] or 0) <= 12:
            y["months"][r["m"] - 1] += r["n"]
        y["first_ts"] = min(y["first_ts"], r["a"]); y["last_ts"] = max(y["last_ts"], r["b"])
    # covers: prefer photos with faces, spread by time
    face, plain = {}, {}
    for r in c.execute("""SELECT f.id, f.nfaces, %s AS y FROM files f
                          WHERE f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND f.taken IS NOT NULL AND f.kind='photo' ORDER BY f.taken""" % Y):
        (face if r["nfaces"] else plain).setdefault(int(r["y"]), []).append(r["id"])
    for yr, y in years.items():
        ids = face.get(yr, [])
        if len(ids) >= 5:
            y["covers"] = _spread(ids, 5)
        else:
            y["covers"] = _spread(ids + plain.get(yr, []), 5) if ids else _spread(plain.get(yr, []), 5)
            if ids:  # keep the face photos, fill with plain ones
                extra = _spread(plain.get(yr, []), 5 - len(ids)) if plain.get(yr) else []
                y["covers"] = sorted(set(ids + extra))[:5]
    # people per year
    cnt = {}
    for r in c.execute("""SELECT %s AS y, p.id, p.name, p.cover_face, COUNT(DISTINCT fa.file_id) AS n
                          FROM faces fa JOIN files f ON f.id=fa.file_id JOIN persons p ON p.id=fa.person_id
                          WHERE f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND f.taken IS NOT NULL AND fa.ignored=0 AND p.hidden=0 AND p.nfaces>0
                          GROUP BY y, p.id""" % Y):
        cnt.setdefault(int(r["y"]), []).append((r["n"], r["id"], r["name"], r["cover_face"]))
    for yr, lst in cnt.items():
        if yr in years:
            lst.sort(key=lambda t: (t[2] is None, -t[0], t[1]))   # named people first, then the most photos
            seen, top = set(), []
            for n, i, nm, cf in lst:   # several unnamed groups can share one suggested name: show the biggest only
                lb = _label(nm, i)
                if lb in seen:
                    continue
                seen.add(lb); top.append({"id": i, "name": nm, "label": lb, "cover_face": cf, "n": n})
                if len(top) == 6:
                    break
            years[yr]["people"] = top
    pl = {}
    for r in c.execute("""SELECT %s AS y, pl.id, pl.locality, pl.region, pl.country, pl.name, COUNT(*) AS n
                          FROM files f JOIN places pl ON pl.id=f.place_id
                          WHERE f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND f.taken IS NOT NULL GROUP BY y, pl.id""" % Y):
        nm = r["locality"] or r["country"] or r["name"] or r["region"]
        if nm:
            pl.setdefault(int(r["y"]), []).append((r["n"], r["id"], nm))
    for yr, lst in pl.items():
        if yr in years:
            lst.sort(key=lambda t: -t[0])
            seen, out = set(), []
            for n, i, nm in lst:
                out.append({"id": i, "name": nm, "n": n})
                if len(out) == 4:
                    break
            years[yr]["places"] = out
    return {"years": [years[k] for k in sorted(years, reverse=True)]}


def _counts(c):
    """photos+videos each person's page lists (no Live clips, replaced originals or deleted files)"""
    return {r[0]: r[1] for r in c.execute("SELECT fa.person_id, COUNT(DISTINCT fa.file_id) FROM faces fa JOIN files f ON f.id=fa.file_id "
                                          "WHERE fa.person_id IS NOT NULL AND f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden) GROUP BY fa.person_id")}


def api_wall(c):
    cnt = _counts(c)
    rows = c.execute("""SELECT p.id, p.name, p.cover_face, p.nfiles,
                        (SELECT MIN(f.taken) FROM faces fa JOIN files f ON f.id=fa.file_id WHERE fa.person_id=p.id AND fa.ignored=0 AND f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden)) AS first_ts,
                        (SELECT MAX(f.taken) FROM faces fa JOIN files f ON f.id=fa.file_id WHERE fa.person_id=p.id AND fa.ignored=0 AND f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden)) AS last_ts
                        FROM persons p WHERE p.hidden=0 AND p.nfaces>0 AND p.cover_face IS NOT NULL""").fetchall()
    rows = sorted([r for r in rows if cnt.get(r["id"], 0) >= 3], key=lambda r: (-cnt[r["id"]], r["id"]))
    return {"people": [{"id": r["id"], "name": r["name"], "label": _label(r["name"], r["id"]), "cover_face": r["cover_face"],
                        "nfiles": cnt[r["id"]], "first_ts": r["first_ts"], "last_ts": r["last_ts"]} for r in rows]}


def api_constellation(c, n):
    n = max(5, min(150, n))
    cnt = _counts(c)
    ps = [dict(p, nfiles=cnt.get(p["id"], 0)) for p in c.execute("""SELECT id, name, cover_face FROM persons
                      WHERE hidden=0 AND nfaces>0 AND cover_face IS NOT NULL""").fetchall()]
    named = sorted([p for p in ps if p["name"] and p["nfiles"] >= 5], key=lambda p: -p["nfiles"])
    rest = sorted([p for p in ps if not (p["name"] and p["nfiles"] >= 5)], key=lambda p: -p["nfiles"])
    sel = (named + rest)[:n]
    ids = [p["id"] for p in sel]
    if not ids:
        return {"nodes": [], "edges": []}
    marks = ",".join("?" * len(ids))
    edges = c.execute("""SELECT a.person_id AS a, b.person_id AS b, COUNT(*) AS n FROM
                         (SELECT DISTINCT fa.file_id, fa.person_id FROM faces fa JOIN files f ON f.id=fa.file_id
                          WHERE fa.ignored=0 AND f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND fa.person_id IN (%s)) a
                         JOIN (SELECT DISTINCT fa.file_id, fa.person_id FROM faces fa JOIN files f ON f.id=fa.file_id
                          WHERE fa.ignored=0 AND f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND fa.person_id IN (%s)) b
                         ON a.file_id=b.file_id AND a.person_id<b.person_id
                         GROUP BY a.person_id, b.person_id HAVING n>=3""" % (marks, marks), ids + ids).fetchall()
    return {"nodes": [{"id": p["id"], "label": _label(p["name"], p["id"]), "cover_face": p["cover_face"], "nfiles": p["nfiles"]} for p in sel],
            "edges": [{"a": e["a"], "b": e["b"], "n": e["n"]} for e in edges]}


def handle_get(path, q, c):
    if path in ("/api/life", "/api/wall") or path.startswith("/api/constellation"):
        _T.sug = {r[0]: r[1] for r in c.execute("SELECT id, suggested FROM persons WHERE name IS NULL AND suggested IS NOT NULL")}
    if path == "/api/life":
        return api_life(c)
    if path == "/api/wall":
        return api_wall(c)
    if path == "/api/constellation":
        try:
            n = int((q.get("n") or ["40"])[0])
        except ValueError:
            n = 40
        return api_constellation(c, n)
    return None
