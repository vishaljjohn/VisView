"""Ask questions about the library in plain words, answered from the index (no internet, no chatbot):
"how many photos of Sam in 2024", "when did I last see Alex", "when was I in Hanoi", "where was I in July 2023",
"who do I take the most photos with", "what did I do on 4 July 2023". GET /api/ask?q=… → {answer, detail, link, ids} or {}."""
import datetime
import osutil  # noqa: E402
import re
import time

CTX = {}
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
QWORDS = re.compile(r"^\s*(how many|how much|when|where|who|what|which|did i|have i|show me when)\b", re.I)


def init(ctx):
    CTX.update(ctx)


def _ts(d):
    return time.mktime(d.timetuple())


def _fmt(ts, with_day=True):
    d = osutil.localdt(ts)
    return d.strftime("%-d %B %Y" if with_day else "%B %Y")


def _ago(ts):
    days = (time.time() - ts) / 86400
    if days < 1:
        return "today"
    if days < 2:
        return "yesterday"
    if days < 60:
        return "%d days ago" % days
    if days < 730:
        return "%d months ago" % round(days / 30.4)
    return "%d years ago" % round(days / 365.25)


# ------------------------------------------------------------------ understanding the question
def _when(q):
    """a time range named in the question → (start_ts, end_ts, words) or None"""
    now = datetime.datetime.now()
    s = q.lower()
    holidays = {"new year's eve": (12, 31), "new years eve": (12, 31), "christmas": (12, 25), "christmas eve": (12, 24),
                "halloween": (10, 31), "valentine's day": (2, 14), "valentines day": (2, 14), "fourth of july": (7, 4), "july 4th": (7, 4),
                "new year's day": (1, 1), "new years day": (1, 1)}
    for name, (m, d) in sorted(holidays.items(), key=lambda x: -len(x[0])):
        mm = re.search(re.escape(name) + r"\s*(\d{4})?", s)
        if mm:
            y = int(mm.group(1)) if mm.group(1) else (now.year if (m, d) <= (now.month, now.day) else now.year - 1)
            a = datetime.datetime(y, m, d)
            return _ts(a), _ts(a + datetime.timedelta(days=1)), "on %s %d" % (name.title().replace("'S", "'s"), y)
    if "yesterday" in s:
        a = datetime.datetime(now.year, now.month, now.day) - datetime.timedelta(days=1)
        return _ts(a), _ts(a + datetime.timedelta(days=1)), "yesterday"
    if "last year" in s:
        return _ts(datetime.datetime(now.year - 1, 1, 1)), _ts(datetime.datetime(now.year, 1, 1)), "last year"
    if "this year" in s:
        return _ts(datetime.datetime(now.year, 1, 1)), time.time() + 86400, "this year"
    if "last month" in s:
        first = datetime.datetime(now.year, now.month, 1)
        prev = (first - datetime.timedelta(days=1)).replace(day=1)
        return _ts(prev), _ts(first), "last month"
    if "this month" in s:
        return _ts(datetime.datetime(now.year, now.month, 1)), time.time() + 86400, "this month"
    mon = r"(%s)" % "|".join(sorted(MONTHS, key=len, reverse=True))
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?%s\.?,?\s+(\d{4})\b" % mon, s) or None
    if m:
        d, mo, y = int(m.group(1)), MONTHS[m.group(2)], int(m.group(3))
    else:
        m = re.search(r"\b%s\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b" % mon, s)
        if m:
            mo, d, y = MONTHS[m.group(1)], int(m.group(2)), int(m.group(3))
    if m:
        try:
            a = datetime.datetime(y, mo, d)
            return _ts(a), _ts(a + datetime.timedelta(days=1)), "on " + a.strftime("%-d %B %Y")
        except ValueError:
            pass
    m = re.search(r"\b%s\.?\s+(?:of\s+)?(\d{4})\b" % mon, s)
    if m:
        mo, y = MONTHS[m.group(1)], int(m.group(2))
        a = datetime.datetime(y, mo, 1)
        b = datetime.datetime(y + (mo == 12), mo % 12 + 1, 1)
        return _ts(a), _ts(b), "in " + a.strftime("%B %Y")
    m = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", s)
    if m:
        y = int(m.group(1))
        return _ts(datetime.datetime(y, 1, 1)), _ts(datetime.datetime(y + 1, 1, 1)), "in %d" % y
    return None


def _people(c, q):
    """named people (or suggested names) mentioned in the question, longest names first; 'me'/'I' is not a person here"""
    s = " " + re.sub(r"[^\w' -]", " ", q.lower()) + " "
    found = []
    for r in c.execute("SELECT id, name, suggested, nfiles FROM persons WHERE hidden=0 AND nfaces>0 AND (name IS NOT NULL OR suggested IS NOT NULL) ORDER BY nfiles DESC"):
        nm = (r["name"] or r["suggested"] or "").strip()
        if not nm:
            continue
        full, first = nm.lower(), nm.lower().split()[0]
        hit = (" %s " % full) in s or (" %s's " % full) in s or (len(first) >= 3 and ((" %s " % first) in s or (" %s's " % first) in s))
        if hit and not any(f["first"] == first for f in found):
            found.append({"id": r["id"], "name": nm, "first": first, "full": full, "n": r["nfiles"]})
    # "Sam" matches both "Sam Lee" and others called Sam: keep the full-name match, else the person with most photos
    return found


def _place(c, q):
    s = " " + re.sub(r"[^\w' -]", " ", q.lower()) + " "
    best = None
    for r in c.execute("""SELECT pl.locality AS loc, pl.region AS reg, pl.country AS ctry, COUNT(*) AS n FROM files f JOIN places pl ON pl.id=f.place_id
                          WHERE f.status='ok' GROUP BY pl.locality, pl.region, pl.country"""):
        for kind, val in (("locality", r["loc"]), ("region", r["reg"]), ("country", r["ctry"])):
            v = (val or "").lower()
            if len(v) >= 3 and (" %s " % v) in s and (best is None or len(v) > len(best[1]) or (len(v) == len(best[1]) and r["n"] > best[2])):
                best = (kind, v, r["n"], val)
    if not best:
        return None
    col = {"locality": "pl.locality", "region": "pl.region", "country": "pl.country"}[best[0]]
    return {"col": col, "value": best[3], "label": best[3]}


def _filters(c, q, people=None, place=None, when=None, kind=None):
    # same rule as the library listing: no Live Photo clips, no originals replaced by an edit, no deleted files
    where, args = ["f.status='ok' AND f.id NOT IN (SELECT video_id FROM live_pairs) AND f.id NOT IN (SELECT file_id FROM edit_hidden)"], []
    for p in people or []:
        where.append("f.id IN (SELECT file_id FROM faces WHERE person_id=? AND ignored=0)"); args.append(p["id"])
    if place:
        where.append("f.place_id IN (SELECT id FROM places pl WHERE lower(%s)=lower(?))" % place["col"]); args.append(place["value"])
    if when:
        where.append("f.taken >= ? AND f.taken < ?"); args += [when[0], when[1]]
    if kind:
        where.append("f.kind=?"); args.append(kind)
    return " AND ".join(where), args


def _link(people=None, place=None, when=None, kind=None, title=""):
    from urllib.parse import urlencode
    if people and len(people) > 1 and not (place or when):
        return "#/with?" + urlencode({"ids": ",".join(str(p["id"]) for p in people)})
    if people and len(people) == 1 and not (place or when or kind):
        return "#/person/%d" % people[0]["id"]
    if when and not (people or place or kind):
        return "#/photos-of?" + urlencode({"after": int(when[0]), "before": int(when[1]), "asc": 1, "title": title})
    # anything else: the search page with filter chips does the combination
    words = [place["label"]] if place else []
    qs = {"q": " ".join(words) or ""}
    if people:
        qs["person"] = people[0]["id"]
    if kind:
        qs["kind"] = kind
    if when:
        y0 = osutil.localdt(when[0]).year
        if osutil.localdt(when[1] - 1).year == y0 and when[1] - when[0] > 300 * 86400:
            qs["year"] = y0
        else:
            return "#/photos-of?" + urlencode({"after": int(when[0]), "before": int(when[1]), "asc": 1, "title": title})
    return "#/search?" + urlencode(qs)


def _sample(c, where, args, n=8, order="RANDOM()"):
    return [r[0] for r in c.execute("SELECT f.id FROM files f WHERE %s AND f.kind='photo' ORDER BY f.nfaces DESC, %s LIMIT ?" % (where, order), args + [n])]


def _visits(rows, gap_days=3):
    """[(taken)] sorted → [(start, end, count)] split where photos are more than gap_days apart"""
    out = []
    for t in rows:
        if out and t - out[-1][1] <= gap_days * 86400:
            out[-1] = (out[-1][0], t, out[-1][2] + 1)
        else:
            out.append((t, t, 1))
    return out


def _span(a, b):
    da, db = osutil.localdt(a), osutil.localdt(b)
    if da.date() == db.date():
        return da.strftime("%-d %B %Y")
    if (da.year, da.month) == (db.year, db.month):
        return "%d–%s" % (da.day, db.strftime("%-d %B %Y"))
    if da.year == db.year:
        return "%s – %s" % (da.strftime("%-d %b"), db.strftime("%-d %b %Y"))
    return "%s – %s" % (da.strftime("%-d %b %Y"), db.strftime("%-d %b %Y"))


# ------------------------------------------------------------------ answering
def answer(c, q):
    s = q.strip().lower().rstrip("?")
    if not QWORDS.search(s) and not s.startswith(("show me", "list")):
        return {}
    people, place, when = _people(c, s), _place(c, s), _when(s)
    kind = "video" if re.search(r"\bvideos?\b", s) else ("photo" if re.search(r"\b(photos?|pictures?|pics?)\b", s) and "photos and videos" not in s else None)
    who_txt = " and ".join(p["name"] for p in people)

    # how many …
    if s.startswith(("how many", "how much")):
        if re.search(r"how many (different )?(people|faces|persons)", s):
            where, args = _filters(c, s, None, place, when, None)
            n = c.execute("SELECT COUNT(DISTINCT fa.person_id) FROM faces fa JOIN files f ON f.id=fa.file_id JOIN persons p ON p.id=fa.person_id WHERE p.hidden=0 AND fa.ignored=0 AND %s" % where, args).fetchone()[0]
            return {"answer": "%d different people%s%s." % (n, (" in " + place["label"]) if place else "", (" " + when[2]) if when else ""), "link": "#/people"}
        if re.search(r"how many (places|countries|cities)", s):
            col = "pl.country" if "countr" in s else "pl.locality"
            where, args = _filters(c, s, people, None, when, None)
            rows = [r[0] for r in c.execute("SELECT %s, COUNT(*) FROM files f JOIN places pl ON pl.id=f.place_id WHERE %s AND %s IS NOT NULL GROUP BY %s ORDER BY 2 DESC" % (col, where, col, col), args)]
            noun = "countries" if "countr" in s else "places"
            return {"answer": "%d %s%s%s." % (len(rows), noun, (" with " + who_txt) if people else "", (" " + when[2]) if when else ""),
                    "detail": ", ".join(rows[:12]) + ("…" if len(rows) > 12 else ""), "link": "#/places"}
        where, args = _filters(c, s, people, place, when, kind)
        n = c.execute("SELECT COUNT(*) FROM files f WHERE %s" % where, args).fetchone()[0]
        noun = {"video": "video", "photo": "photo"}.get(kind, "photo and video")
        noun = noun + ("s" if n != 1 and noun != "photo and video" else "") if noun != "photo and video" else ("photos and videos" if n != 1 else "item")
        bits = [("of " + who_txt) if people else "", ("in " + place["label"]) if place else "", when[2] if when else ""]
        title = " ".join(b for b in bits if b)
        return {"answer": ("%s %s %s" % ("{:,}".format(n), noun, title)).strip() + ".", "link": _link(people, place, when, kind, title),
                "ids": _sample(c, where, args)}

    # when did I last / first see X
    m = re.search(r"\b(last|first|most recent)\b", s)
    if s.startswith(("when", "what was the last", "what was the first")) and people and m:
        first = m.group(1) == "first"
        where, args = _filters(c, s, people, place, None, None)
        r = c.execute("SELECT f.taken FROM files f WHERE %s AND f.taken IS NOT NULL ORDER BY f.taken %s LIMIT 1" % (where, "ASC" if first else "DESC"), args).fetchone()
        if not r:
            return {"answer": "No photos of %s%s." % (who_txt, (" in " + place["label"]) if place else "")}
        t = r[0]
        day0 = _ts(osutil.localdt(t).replace(hour=0, minute=0, second=0, microsecond=0))
        pl = c.execute("SELECT pl.locality FROM files f JOIN places pl ON pl.id=f.place_id WHERE %s AND f.taken BETWEEN ? AND ? AND pl.locality IS NOT NULL LIMIT 1" % where, args + [day0, day0 + 86400]).fetchone()
        together = " together" if len(people) > 1 else ""
        ans = "The %s photo of %s%s is from %s (%s)%s." % ("first" if first else "most recent", who_txt, together, _fmt(t), _ago(t), (" in " + pl[0]) if pl else "")
        w2, a2 = _filters(c, s, people, None, (day0, day0 + 86400), None)
        return {"answer": ans, "link": _link(None, None, (day0, day0 + 86400), None, _fmt(t)), "ids": _sample(c, w2, a2)}

    # when was I in <place> / when did I go to <place>
    if s.startswith(("when", "show me when")) and place:
        where, args = _filters(c, s, people, place, when, None)
        ts = [r[0] for r in c.execute("SELECT f.taken FROM files f WHERE %s AND f.taken IS NOT NULL ORDER BY f.taken" % where, args)]
        if not ts:
            return {"answer": "No photos from %s%s." % (place["label"], (" with " + who_txt) if people else "")}
        v = _visits(ts)
        big = [x for x in v if x[2] >= 3] or v
        lines = ["%s · %d photos" % (_span(a, b), n) for a, b, n in big[-8:]][::-1]
        ans = "%d visit%s to %s%s; the latest %s." % (len(big), "" if len(big) == 1 else "s", place["label"], (" with " + who_txt) if people else "", _span(big[-1][0], big[-1][1]))
        return {"answer": ans, "detail": "\n".join(lines), "link": _link(people, place, None, None, place["label"]), "ids": _sample(c, where, args)}

    # where was I … / where did I take the most photos
    if s.startswith("where"):
        where, args = _filters(c, s, people, None, when, None)
        rows = c.execute("""SELECT COALESCE(pl.locality, pl.region, pl.country) AS nm, pl.country, COUNT(*) AS n, MIN(f.taken) AS a, MAX(f.taken) AS b
                            FROM files f JOIN places pl ON pl.id=f.place_id WHERE %s GROUP BY nm ORDER BY n DESC LIMIT 6""" % where, args).fetchall()
        if not rows:
            return {"answer": "No location in the photos%s%s." % ((" with " + who_txt) if people else "", (" " + when[2]) if when else "")}
        top = rows[0]
        ans = "Mostly %s%s (%d photos)%s%s." % (top["nm"], (", " + top["country"]) if top["country"] and top["country"] != top["nm"] else "", top["n"],
                                                (" with " + who_txt) if people else "", (" " + when[2]) if when else "")
        detail = "\n".join("%s · %d photos · %s" % (r["nm"], r["n"], _span(r["a"], r["b"])) for r in rows)
        return {"answer": ans, "detail": detail, "link": _link(people, None, when, None, "Photos " + (when[2] if when else "")) if (when or people) else "#/places",
                "ids": _sample(c, where + " AND f.place_id IS NOT NULL", args)}

    # who … most / who was there
    if s.startswith(("who", "which people")):
        where, args = _filters(c, s, people, place, when, None)
        excl = [p["id"] for p in people]
        me = c.execute("SELECT id FROM persons WHERE hidden=0 ORDER BY nfiles DESC LIMIT 1").fetchone()   # the library owner is usually the most photographed
        if re.search(r"\b(with|me|i)\b", s) and me:
            excl.append(me[0])
        rows = c.execute("""SELECT p.id, p.name, p.suggested, p.cover_face, COUNT(DISTINCT f.id) AS n FROM faces fa JOIN files f ON f.id=fa.file_id JOIN persons p ON p.id=fa.person_id
                            WHERE p.hidden=0 AND fa.ignored=0 AND %s %s GROUP BY p.id ORDER BY (p.name IS NULL), n DESC LIMIT 8""" %
                         (where, ("AND p.id NOT IN (%s)" % ",".join("?" * len(excl))) if excl else ""), args + excl).fetchall()
        if not rows:
            return {"answer": "Nobody recognised%s%s." % ((" in " + place["label"]) if place else "", (" " + when[2]) if when else "")}
        names = [(CTX["person_label"](dict(r)), r["n"], r["id"], r["cover_face"]) for r in rows]
        names = [x for x in names if not x[0].startswith("Person ")] or names   # unnamed groups only when nobody named was there
        ctxt = " ".join(x for x in [("with " + who_txt) if people else "", ("in " + place["label"]) if place else "", when[2] if when else ""] if x)
        ans = "%s (%d photos)%s." % (names[0][0], names[0][1], (" " + ctxt) if ctxt else "")
        if names[1:]:
            ans += " Then " + ", ".join("%s (%d)" % (x[0], x[1]) for x in names[1:4]) + "."
        return {"answer": ans, "people": [{"id": x[2], "label": x[0], "n": x[1], "cover_face": x[3]} for x in names], "link": "#/people"}

    # what did I do on <date> / what happened in <month>
    if s.startswith(("what", "show me")) and when:
        where, args = _filters(c, s, people, place, when, None)
        n = c.execute("SELECT COUNT(*) FROM files f WHERE %s" % where, args).fetchone()[0]
        if not n:
            return {"answer": "No photos %s." % when[2]}
        pls = [r[0] for r in c.execute("SELECT COALESCE(pl.locality, pl.country), COUNT(*) FROM files f JOIN places pl ON pl.id=f.place_id WHERE %s GROUP BY 1 ORDER BY 2 DESC LIMIT 3" % where, args)]
        ppl = [CTX["person_label"](dict(r)) for r in c.execute("""SELECT p.id, p.name, p.suggested, COUNT(*) FROM faces fa JOIN files f ON f.id=fa.file_id JOIN persons p ON p.id=fa.person_id
                WHERE p.hidden=0 AND p.name IS NOT NULL AND %s GROUP BY p.id ORDER BY 4 DESC LIMIT 4""" % where, args)]
        ans = "%s %s%s%s." % ("{:,}".format(n), "photo" if n == 1 else "photos", (" in " + ", ".join(pls)) if pls else "", (" with " + ", ".join(ppl)) if ppl else "")
        return {"answer": when[2][0].upper() + when[2][1:] + ": " + ans, "link": _link(people, place, when, None, when[2]), "ids": _sample(c, where, args)}
    return {}


def handle_get(path, q, c):
    if path == "/api/ask":
        try:
            return answer(c, (q.get("q") or [""])[0])
        except Exception as e:   # a question we couldn't parse must never break the search page
            print("ask:", e)
            return {}
    return None
