"""Memories (Ente/Google-Photos style cards) + birthdays/ages.
GET /api/memories2, /api/memories2/<id>, /api/memories2/birthday?person=, POST /api/memories2/birthday, GET /api/memories2/age?file="""
import bisect
import osutil  # noqa: E402
import datetime
import hashlib
import random
import re
import threading
import time
from collections import Counter, defaultdict

SCHEMA = """CREATE TABLE IF NOT EXISTS person_birthdays(person_id INTEGER PRIMARY KEY, birthday TEXT);
CREATE TABLE IF NOT EXISTS memory_hidden(key TEXT PRIMARY KEY, title TEXT, subtitle TEXT, cover INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS memory_hidden_people(person_id INTEGER PRIMARY KEY, at REAL);
"""
# Memories you removed (✕ on a card, or Remove in the slideshow) never come back; "Don't show memories of <name>" hides
# every memory about that person. Settings › Memories lists them to show again. Both are in backups (backup.py).

_lock = threading.Lock()
_cache = {"key": None, "cards": None}
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
THEMES = [  # (title, labels, min conf)
    ("Sunsets", ["sunset_sunrise"]), ("Beach days", ["beach", "ocean"]), ("Snow days", ["snow"]),
    ("Good food", ["food"]), ("Mountain views", ["mountain"]), ("Fireworks", ["fireworks"]), ("Dogs", ["dog"]),
    ("Cats", ["cat"]), ("Under the night sky", ["night_sky"]), ("Celebrations", ["celebration", "birthday_cake", "cake"]),
    ("By the lake", ["lake"]), ("Palm trees", ["palm_tree"]), ("Flowers", ["flower"]),
]


def _seed(*parts):
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def _d(ts):
    return osutil.localdt(ts)


def _fmt_day(ts):
    d = _d(ts)
    return "%s %d, %d" % (_MONTHS[d.month - 1][:3], d.day, d.year)


def _load(c):
    """All usable photos in memory: id -> tuple, plus sorted time index."""
    rows = c.execute("""SELECT f.id, f.taken, f.place_id, f.nfaces, COALESCE(q.score, 0.3) AS sc,
                               COALESCE(s.best, 1) AS best, pl.locality, pl.region, pl.country, pl.name
                        FROM files f LEFT JOIN file_quality q ON q.file_id=f.id LEFT JOIN similar_groups s ON s.file_id=f.id
                        LEFT JOIN places pl ON pl.id=f.place_id
                        WHERE f.status='ok' AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND f.kind='photo' AND f.taken IS NOT NULL AND f.taken>0
                        ORDER BY f.taken""").fetchall()
    P = []
    for r in rows:
        P.append(dict(id=r[0], t=r[1], place=r[2], nf=r[3] or 0, sc=r[4], best=r[5], loc=r[6] or r[9], reg=r[7], ctry=r[8]))
    return P


def _select(pool, k, seed, gap=600):
    """Pick up to k from pool (dicts) by score, >= gap seconds apart, skipping non-best near-duplicates. Chronological."""
    rng = random.Random(seed)
    cand = [p for p in pool if p["best"]]
    cand.sort(key=lambda p: -(p["sc"] + (0.35 if p["nf"] else 0) + rng.random() * 0.25 + p.get("bonus", 0)))
    out, ts = [], []
    for p in cand:
        if len(out) >= k:
            break
        if any(abs(p["t"] - t) < gap for t in ts):
            continue
        out.append(p)
        ts.append(p["t"])
    return sorted(out, key=lambda p: p["t"])


def _top(sel, pool):
    return max(sel, key=lambda p: p["sc"] + (0.35 if p["nf"] else 0)) if sel else None


def _place_of(pool):
    """Place string if >=60% of the photos share a locality."""
    cn = Counter(p["loc"] for p in pool if p["loc"])
    if cn:
        loc, n = cn.most_common(1)[0]
        if n >= 0.6 * len(pool):
            return loc
    return None


def _card(id_, kind, title, subtitle, pool, link, seed, gq=None, bonus_sel=None):
    pool = [p for p in pool if p["best"]]
    if not pool:
        return None
    sel = bonus_sel if bonus_sel is not None else _select(pool, 12, seed)
    if not sel:
        return None
    full = _select(pool, 200, seed + 1) if len(pool) > 12 else sorted(pool, key=lambda p: p["t"])
    top = _top(sel, pool)
    return dict(id=id_, kind=kind, title=title, subtitle=subtitle, cover=top["id"], ids=[p["id"] for p in sel],
                n=len(pool), link=link, all=[p["id"] for p in full], gq=gq or {})


def _hash_range(a, b, title):
    return "#/photos-of?after=%d&before=%d&asc=1&title=%s" % (a, b, title.replace(" ", "%20").replace("&", "%26"))


def _qesc(s):
    import urllib.parse
    return urllib.parse.quote(s)


# ---------------------------------------------------------------- kinds
def _onthisday(P, T, today, today_seed):
    out = []
    ts = T
    for y in range(today.year - 1, 1999, -1):
        try:
            mid = datetime.date(y, today.month, today.day)
        except ValueError:
            mid = datetime.date(y, today.month, 28)
        a = int(datetime.datetime.combine(mid - datetime.timedelta(days=3), datetime.time.min).timestamp())
        b = int(datetime.datetime.combine(mid + datetime.timedelta(days=4), datetime.time.min).timestamp())
        i, j = bisect.bisect_left(ts, a), bisect.bisect_left(ts, b)
        pool = [p for p in P[i:j]]
        if len(pool) < 4:
            continue
        ago = today.year - y
        title = "1 year ago" if ago == 1 else "%d years ago" % ago
        place = _place_of(pool)
        span = _fmt_day(pool[0]["t"]) if _fmt_day(pool[0]["t"]) == _fmt_day(pool[-1]["t"]) else "%s – %s" % (
            _fmt_day(pool[0]["t"]), _fmt_day(pool[-1]["t"]))
        c = _card("otd-%d-%d-%d" % (y, a, b), "onthisday", title, span + (" · " + place if place else ""), pool,
                  _hash_range(a, b, title), _seed("otd", today_seed, ago))
        if c:
            out.append(c)
    return out


def _birthdays(c, P, today, today_seed):
    out = []
    people = c.execute("""SELECT b.person_id, b.birthday, p.name FROM person_birthdays b JOIN persons p ON p.id=b.person_id
                          WHERE p.hidden=0 AND p.name<>'' AND b.birthday IS NOT NULL""").fetchall()
    byid = {p["id"]: p for p in P}
    for pid, bd, name in people:
        m = re.match(r"^(\d{4})-(\d\d)-(\d\d)$", bd or "")
        if not m:
            continue
        mo, da = int(m.group(2)), int(m.group(3))
        try:
            this = datetime.date(today.year, mo, da)
        except ValueError:
            continue
        if abs((this - today).days) > 3:
            continue
        fids = [r[0] for r in c.execute("SELECT DISTINCT file_id FROM faces WHERE person_id=? AND ignored=0", (pid,))]
        pool = [byid[f] for f in fids if f in byid]
        if len(pool) < 3:
            continue
        sel, years = [], defaultdict(list)
        for p in pool:
            years[_d(p["t"]).year].append(p)
        for y in sorted(years):
            sel += _select(years[y], 2 if len(years) < 8 else 1, _seed("bd", pid, y, today_seed))
        sel = _select(sel, 12, today_seed + pid)
        out.append(_card("bday-%d-%d" % (pid, today.year), "birthday", "Happy birthday, %s" % name.split()[0] if name else "",
                         "%d photos across %d years" % (len(pool), len(years)), pool, "#/person/%d" % pid,
                         _seed("bdc", pid, today_seed), gq={"person": pid}, bonus_sel=sel))
    return [x for x in out if x]


def _trips(P, today, today_seed):
    home = Counter(p["loc"] for p in P if p["loc"]).most_common(1)
    home = home[0][0] if home else None
    away = [p for p in P if p["place"] and p["loc"] and p["loc"] != home]
    groups = defaultdict(list)
    for p in away:
        groups[p["reg"] or p["ctry"] or p["loc"]].append(p)
    trips = []
    for key, ps in groups.items():
        cur = [ps[0]]
        for p in ps[1:] + [None]:
            if p is not None and p["t"] - cur[-1]["t"] <= 3 * 86400:
                cur.append(p)
                continue
            span = (cur[-1]["t"] - cur[0]["t"]) / 86400.0
            if len(cur) >= 25 and 1.0 <= span <= 21.5:
                trips.append((key, cur))
            if p is not None:
                cur = [p]
    trips.sort(key=lambda t: t[1][0]["t"])
    wk = today.isocalendar()[1]

    def week(ts):
        return _d(ts).isocalendar()[1]

    same = [t for t in trips if min(abs(week(t[1][0]["t"]) - wk), 52 - abs(week(t[1][0]["t"]) - wk)) <= 1
            and _d(t[1][0]["t"]).year < today.year]
    rest = [t for t in trips if t not in same][-8:]
    rng = random.Random(today_seed)
    chosen = same[-2:]
    if len(chosen) < 2 and rest:
        chosen.append(rng.choice(rest))
    out = []
    for key, ps in chosen:
        locs = Counter(p["loc"] for p in ps)
        place = key if (len(locs) > 1 and key) else locs.most_common(1)[0][0]
        d0 = _d(ps[0]["t"])
        title = "%s, %s %d" % (place, _MONTHS[d0.month - 1], d0.year)
        days = (_d(ps[-1]["t"]).date() - d0.date()).days + 1
        a, b = int(ps[0]["t"] - 3600 * 6), int(ps[-1]["t"] + 3600 * 6)
        c = _card("trip-%s-%d%02d" % (re.sub(r"\W+", "", key)[:20], d0.year, d0.month), "trip", title,
                  "%d days · %d photos" % (days, len(ps)), ps, _hash_range(a, b, title), _seed("trip", key, d0.year, d0.month))
        if c:
            out.append(c)
    return out


def _person_pools(c, byid, pid):
    return [byid[r[0]] for r in c.execute("SELECT DISTINCT file_id FROM faces WHERE person_id=? AND ignored=0", (pid,)) if r[0] in byid]


def _spot(c, P, today, today_seed):
    byid = {p["id"]: p for p in P}
    people = c.execute("""SELECT id, name, nfiles FROM persons WHERE hidden=0 AND nfiles>=40
                          AND (COALESCE(name,'')<>'' OR nfiles>=100) ORDER BY id""").fetchall()
    if not people:
        return []
    top_self = max(people, key=lambda r: r[2])[0]
    rng = random.Random(today_seed)
    out = []
    # through the years
    cand = [r for r in people if r[1] and r[0] != top_self] or list(people)
    for _ in range(6):
        pid, name, _n = rng.choice(cand)
        pool = _person_pools(c, byid, pid)
        years = defaultdict(list)
        for p in pool:
            years[_d(p["t"]).year].append(p)
        if len(years) < 3:
            continue
        sel = []
        for y in sorted(years):
            q = [dict(p, bonus=0.3 if p["nf"] == 1 else 0) for p in years[y]]
            sel += _select(q, 1, _seed("sp", pid, y))
        out.append(_card("spot-%d" % pid, "spotlight", "%s through the years" % (name or "A familiar face"), "%d photos · %d–%d" % (len(pool), min(years), max(years)),
                         pool, "#/person/%d" % pid, _seed("spc", pid), gq={"person": pid}, bonus_sel=sel[:12] if len(sel) <= 12 else _select(sel, 12, 1)))
        break
    # last time you saw
    now = time.time()
    lst = []
    for pid, name, n in people:
        if not name or pid == top_self:
            continue
        pool = sorted(_person_pools(c, byid, pid), key=lambda p: p["t"])
        if pool and now - pool[-1]["t"] >= 183 * 86400 and sum(1 for p in pool if pool[-1]["t"] - p["t"] <= 5 * 86400) >= 3:
            lst.append((pid, name, pool))
    if lst:
        pid, name, pool = lst[rng.randrange(len(lst))]
        last = pool[-1]["t"]
        near = [p for p in pool if last - p["t"] <= 5 * 86400]
        d = _d(last)
        out.append(_card("last-%d" % pid, "spotlight", "Last time you saw %s" % name,
                         "%s %d · %s" % (_MONTHS[d.month - 1], d.year, "%d months ago" % int((now - last) / 2629800)), near,
                         _hash_range(int(last - 5 * 86400), int(last + 86400), "Last time you saw " + name), _seed("last", pid),
                         gq={"person": pid}))
    return [x for x in out if x]


def _themes(c, P, today, today_seed):
    byid = {p["id"]: p for p in P}
    ok = []
    for title, labels in THEMES:
        ph = ",".join("?" * len(labels))
        ids = {r[0] for r in c.execute("SELECT file_id FROM file_labels WHERE label IN (%s) AND conf>=0.5" % ph, labels)}
        pool = [byid[i] for i in ids if i in byid]
        if len(pool) >= 12:
            ok.append((title, labels, pool))
    if not ok:
        return []
    k = (today.toordinal() * 7) % len(ok)
    title, labels, pool = ok[k]
    if len(pool) > 60:   # prefer well-scored
        pool = sorted(pool, key=lambda p: -p["sc"])[:max(60, len(pool) // 2)]
    return [_card("theme-" + re.sub(r"\W+", "", title.lower()), "theme", title, "%d photos" % len(pool), pool,
                  "#/thing?label=" + _qesc(labels[0]), _seed("theme", title, today_seed), gq={"label": labels[0]})]


def _thennow(c, P, today, today_seed):
    byid = {p["id"]: p for p in P}
    people = c.execute("SELECT id, name FROM persons WHERE hidden=0 AND COALESCE(name,'')<>'' AND nfiles>=50 ORDER BY id").fetchall()
    rng = random.Random(today_seed + 5)
    rng.shuffle(people)
    for pid, name in people:
        pool = sorted(_person_pools(c, byid, pid), key=lambda p: p["t"])
        if len(pool) < 20:
            continue
        if _d(pool[-1]["t"]).year - _d(pool[0]["t"]).year < 2:
            continue
        early = [p for p in pool if p["t"] - pool[0]["t"] <= 120 * 86400]
        late = [p for p in pool if pool[-1]["t"] - p["t"] <= 120 * 86400]
        sel = _select(early, 1, _seed("tn", pid, 1)) + _select(late, 1, _seed("tn", pid, 2))
        if len(sel) < 2:
            continue
        y0, y1 = _d(sel[0]["t"]).year, _d(sel[1]["t"]).year
        return [_card("then-%d" % pid, "thennow", "%s, then and now" % name, "%d → %d" % (y0, y1), pool, "#/person/%d" % pid,
                      _seed("tnc", pid), gq={"person": pid}, bonus_sel=sel)]
    return []


def _build(c):
    today = datetime.date.today()
    tseed = _seed("mem", today.isoformat())
    P = _load(c)
    T = [p["t"] for p in P]
    cards = []
    otd = _onthisday(P, T, today, tseed)
    cards += otd[:3]
    for fn in (lambda: _birthdays(c, P, today, tseed)[:2], lambda: _trips(P, today, tseed)[:2],
               lambda: _spot(c, P, today, tseed)[:2], lambda: _themes(c, P, today, tseed)[:1],
               lambda: _thennow(c, P, today, tseed)[:1]):
        try:
            cards += fn()
        except Exception:
            import traceback
            traceback.print_exc()
    return cards[:10]


def _cards(c):
    key = (datetime.date.today().isoformat(), c.execute("SELECT COUNT(*) FROM files").fetchone()[0],
           c.execute("SELECT COUNT(*), COALESCE(MAX(rowid),0) FROM person_birthdays").fetchone()[0],
           c.execute("SELECT COALESCE(SUM(length(birthday)),0) FROM person_birthdays").fetchone()[0],
           # hiding a person (and their photos), hiding photos, or Google-edit pairs: memories are made again
           c.execute("SELECT group_concat(id) FROM (SELECT id FROM persons WHERE hidden=1 ORDER BY id)").fetchone()[0],
           c.execute("SELECT COUNT(*) FROM edit_hidden").fetchone()[0])
    with _lock:
        if _cache["key"] != key:
            _cache["cards"] = _build(c)
            _cache["key"] = key
        return _cache["cards"]


def _person_of(card):
    """the person a memory is about (birthday, "through the years", "last time you saw", "then and now"), else None"""
    m = re.match(r"^(?:bday|spot|last|then)-(\d+)", card["id"])
    return int(m.group(1)) if m else None


def _hidden(c, card, keys, people):
    if card["id"] in keys or _person_of(card) in people:
        return True
    m = re.match(r"^otd-(\d+)-(\d+)-(\d+)$", card["id"])   # "On this day" moves a day at a time: same year, mostly the same days
    if m:
        y, a, b = map(int, m.groups())
        for k in keys:
            h = re.match(r"^otd-(\d+)-(\d+)-(\d+)$", k)
            if h and int(h.group(1)) == y and min(b, int(h.group(3))) - max(a, int(h.group(2))) > (b - a) / 2:
                return True
    return False


def _visible(c):
    keys = {r[0] for r in c.execute("SELECT key FROM memory_hidden")}
    people = {r[0] for r in c.execute("SELECT person_id FROM memory_hidden_people")}
    return [x for x in _cards(c) if not _hidden(c, x, keys, people)]


def _short(card):
    return {k: v for k, v in card.items() if k not in ("all",)}


def _full(card):
    d = dict(card)
    d["ids"] = d.pop("all")
    d["slideshow"] = card["ids"]
    return d


def handle_get(path, q, c):
    if not path.startswith("/api/memories2"):
        return None
    if path == "/api/memories2":
        return [dict(_short(x), person=_person_of(x)) for x in _visible(c)]
    if path == "/api/memories2/hidden":
        return {"memories": [dict(zip(("key", "title", "subtitle", "cover", "at"), r)) for r in
                             c.execute("SELECT key, title, subtitle, cover, at FROM memory_hidden ORDER BY at DESC")],
                "people": [dict(zip(("id", "name", "at"), r)) for r in c.execute("""SELECT h.person_id, COALESCE(p.name, 'Person ' || h.person_id), h.at
                             FROM memory_hidden_people h LEFT JOIN persons p ON p.id=h.person_id ORDER BY h.at DESC""")]}
    if path == "/api/memories2/birthday":
        pid = q.get("person", [None])[0]
        if pid:
            r = c.execute("SELECT birthday FROM person_birthdays WHERE person_id=?", (int(pid),)).fetchone()
            return {"person_id": int(pid), "birthday": r[0] if r else None}
        return {"birthdays": {r[0]: r[1] for r in c.execute("SELECT person_id, birthday FROM person_birthdays")}}
    if path == "/api/memories2/age":
        fid = int(q.get("file", ["0"])[0])
        t = c.execute("SELECT taken FROM files WHERE id=?", (fid,)).fetchone()
        out = []
        if t and t[0]:
            ts = _d(t[0])
            rows = c.execute("""SELECT DISTINCT p.id, p.name, b.birthday FROM faces f JOIN persons p ON p.id=f.person_id
                                JOIN person_birthdays b ON b.person_id=p.id
                                WHERE f.file_id=? AND f.ignored=0 AND b.birthday IS NOT NULL""", (fid,)).fetchall()
            for pid, name, bd in rows:
                m = re.match(r"^(\d{4})-(\d\d)-(\d\d)$", bd or "")
                if not m or m.group(1) == "0000":
                    continue
                by, bm, bdd = int(m.group(1)), int(m.group(2)), int(m.group(3))
                age = ts.year - by - ((ts.month, ts.day) < (bm, bdd))
                out.append({"person_id": pid, "name": name or "Person %d" % pid, "age_years": age})
        return {"ages": out}
    m = re.match(r"^/api/memories2/([\w\-]+)$", path)
    if m:
        for x in _cards(c):
            if x["id"] == m.group(1):
                return _full(x)
        return {"error": "not found"}
    return None


def handle_post(path, body, c):
    if path == "/api/memories2/hide":   # {id} a memory, or {person} every memory about them; on: false shows again
        on = body.get("on", True)
        if body.get("person") is not None:
            pid = int(body["person"])
            if on:
                c.execute("INSERT OR REPLACE INTO memory_hidden_people(person_id, at) VALUES(?,?)", (pid, time.time()))
            else:
                c.execute("DELETE FROM memory_hidden_people WHERE person_id=?", (pid,))
        else:
            key = str(body["id"])
            if on:
                card = next((x for x in _cards(c) if x["id"] == key), {})
                c.execute("INSERT OR REPLACE INTO memory_hidden(key, title, subtitle, cover, at) VALUES(?,?,?,?,?)",
                          (key, card.get("title"), card.get("subtitle"), card.get("cover"), time.time()))
            else:
                c.execute("DELETE FROM memory_hidden WHERE key=?", (key,))
        c.commit()
        return {"ok": True}
    if path != "/api/memories2/birthday":
        return None
    pid = int(body["person_id"])
    bd = body.get("birthday")
    if bd:
        if not re.match(r"^\d{4}-\d\d-\d\d$", bd):
            raise ValueError("Birthday must be YYYY-MM-DD")
        c.execute("INSERT OR REPLACE INTO person_birthdays(person_id, birthday) VALUES(?,?)", (pid, bd))
    else:
        c.execute("DELETE FROM person_birthdays WHERE person_id=?", (pid,))
    c.commit()   # the server returns plugin results before its own commit
    _cache["key"] = None
    return {"ok": True}
