"""Star ratings (1–5), captions, and XMP sidecar files — after Immich's rating, description and sidecar writing.

Ratings and captions are kept in index.sqlite (file_meta, by path, like favourites), shown in the viewer's Info panel,
searchable (captions match search words; "Rated" lists photos by stars).

XMP sidecars (Settings › Library › "Write XMP sidecar files", off by default because it writes next to your photos): when
you rate, caption, or fix a date or place, VisView writes <photo>.xmp (or updates the <photo>.xmp / <name>.xmp that is
already there, e.g. from Lightroom or digiKam, changing only these fields: dc:description, xmp:Rating,
exif:DateTimeOriginal, exif:GPSLatitude/GPSLongitude) — the fields Immich writes, which Lightroom, digiKam, darktable and
Immich read. The photos themselves are never changed. Reading: after a scan, ratings and captions found in sidecars are
taken in for photos that don't have one in VisView yet.

GET  /api/meta/<id>                {rating, caption}
POST /api/meta {files, rating?, caption?}
GET/POST /api/meta/settings {xmp}"""
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET

SCHEMA = """CREATE TABLE IF NOT EXISTS file_meta (path TEXT PRIMARY KEY, rating INTEGER, caption TEXT, updated REAL);
CREATE INDEX IF NOT EXISTS file_meta_rating ON file_meta(rating);"""
CTX = {}
NS = {"x": "adobe:ns:meta/", "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "dc": "http://purl.org/dc/elements/1.1/",
      "xmp": "http://ns.adobe.com/xap/1.0/", "exif": "http://ns.adobe.com/exif/1.0/", "tiff": "http://ns.adobe.com/tiff/1.0/",
      "photoshop": "http://ns.adobe.com/photoshop/1.0/", "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
      "lr": "http://ns.adobe.com/lightroom/1.0/", "digiKam": "http://www.digikam.org/ns/1.0/",
      "xmpMM": "http://ns.adobe.com/xap/1.0/mm/", "stEvt": "http://ns.adobe.com/xap/1.0/sType/ResourceEvent#",
      "Iptc4xmpCore": "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/", "aux": "http://ns.adobe.com/exif/1.0/aux/",
      "xml": "http://www.w3.org/XML/1998/namespace"}
for _p, _u in NS.items():
    if _p != "xml":
        ET.register_namespace(_p, _u)
_lock = threading.Lock()


def init(ctx):
    CTX.update(ctx)


def _settings_path():
    return os.path.join(CTX["app"], "meta-settings.json")


def settings():
    try:
        with open(_settings_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"xmp": False}


def _q(tag):
    p, t = tag.split(":")
    return "{%s}%s" % (NS[p], t)


# ---------- XMP ----------
def sidecar_for(abs_path):
    """the sidecar that is already there (photo.jpg.xmp, then photo.xmp), else the name Immich uses (photo.jpg.xmp)"""
    for cand in (abs_path + ".xmp", os.path.splitext(abs_path)[0] + ".xmp", abs_path + ".XMP", os.path.splitext(abs_path)[0] + ".XMP"):
        if os.path.isfile(cand):
            return cand
    return abs_path + ".xmp"


def _gps(v, pos, neg):
    """XMP's GPS form: 42,19.8800N"""
    d = abs(v)
    deg = int(d)
    return "%d,%.6f%s" % (deg, (d - deg) * 60, pos if v >= 0 else neg)


def _parse_gps(s):
    m = re.match(r"^\s*(\d+),(\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?))?([NSEW])\s*$", s or "")
    if not m:
        return None
    v = int(m.group(1)) + float(m.group(2)) / 60 + (float(m.group(3)) / 3600 if m.group(3) else 0)
    return -v if m.group(4) in "SW" else v


def _desc(root):
    """the first rdf:Description (made when missing)"""
    rdf = root.find(".//" + _q("rdf:RDF"))
    if rdf is None:
        rdf = ET.SubElement(root, _q("rdf:RDF"))
    d = rdf.find(_q("rdf:Description"))
    if d is None:
        d = ET.SubElement(rdf, _q("rdf:Description"), {_q("rdf:about"): ""})
    return d


def _set_simple(d, tag, value):
    """a simple property: as an attribute (how most tools write it), replacing a child element of that name"""
    for ch in d.findall(_q(tag)):
        d.remove(ch)
    if value is None or value == "":
        d.attrib.pop(_q(tag), None)
    else:
        d.set(_q(tag), str(value))


def _set_alt(d, tag, text):
    """a language alternative (dc:description): rdf:Alt with an x-default rdf:li"""
    d.attrib.pop(_q(tag), None)
    for ch in d.findall(_q(tag)):
        d.remove(ch)
    if text:
        el = ET.SubElement(d, _q(tag))
        alt = ET.SubElement(el, _q("rdf:Alt"))
        li = ET.SubElement(alt, _q("rdf:li"))
        li.set("{%s}lang" % NS["xml"], "x-default")
        li.text = text


def write_xmp(abs_path, rating=None, caption=None, taken=None, lat=None, lon=None, fields=()):
    """update (or make) the photo's sidecar, changing only `fields` (any of rating, caption, taken, gps)"""
    sc = sidecar_for(abs_path)
    if not os.path.isfile(sc):   # a new sidecar gets everything VisView knows, not only what just changed
        fields = ("rating", "caption", "taken", "gps")
    try:
        root = ET.parse(sc).getroot() if os.path.isfile(sc) else ET.Element(_q("x:xmpmeta"))
    except ET.ParseError:
        return None   # someone else's broken file: leave it alone
    if root.tag != _q("x:xmpmeta"):   # a bare rdf:RDF document
        wrap = ET.Element(_q("x:xmpmeta"))
        wrap.append(root)
        root = wrap
    root.set(_q("x:xmptk"), root.get(_q("x:xmptk")) or "VisView")
    d = _desc(root)
    if "rating" in fields:
        _set_simple(d, "xmp:Rating", int(rating) if rating else None)
    if "caption" in fields:
        _set_alt(d, "dc:description", caption or None)
    if "taken" in fields and taken:
        _set_simple(d, "exif:DateTimeOriginal", time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(taken)))
    if "gps" in fields and lat is not None and lon is not None:
        _set_simple(d, "exif:GPSLatitude", _gps(lat, "N", "S"))
        _set_simple(d, "exif:GPSLongitude", _gps(lon, "E", "W"))
        _set_simple(d, "exif:GPSVersionID", "2.3.0.0")
    tmp = sc + ".vvtmp"
    with open(tmp, "wb") as fh:
        fh.write(b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>\n')
        ET.ElementTree(root).write(fh, encoding="utf-8", xml_declaration=False)
        fh.write(b'\n<?xpacket end="w"?>\n')
    os.replace(tmp, sc)
    return sc


def read_xmp(abs_path):
    """{rating, caption, lat, lon} from a sidecar that is already there, or {}"""
    out = {}
    for sc in (abs_path + ".xmp", os.path.splitext(abs_path)[0] + ".xmp"):
        if not os.path.isfile(sc):
            continue
        try:
            root = ET.parse(sc).getroot()
        except ET.ParseError:
            return {}
        for d in root.iter(_q("rdf:Description")):
            r = d.get(_q("xmp:Rating"))
            el = d.find(_q("xmp:Rating"))
            r = r if r is not None else (el.text if el is not None else None)
            if r is not None and "rating" not in out:
                try:
                    if 1 <= int(float(r)) <= 5:
                        out["rating"] = int(float(r))
                except ValueError:
                    pass
            li = d.find(_q("dc:description") + "/" + _q("rdf:Alt") + "/" + _q("rdf:li"))
            if li is not None and (li.text or "").strip() and "caption" not in out:
                out["caption"] = li.text.strip()
        return out
    return out


# ---------- the API ----------
def _abs(rel):
    return CTX["safe_path"](rel) if CTX.get("safe_path") else os.path.join(CTX["photos"], *rel.split("/"))


def sync_sidecar(c, fid, fields):
    """write the photo's sidecar if the setting is on; returns its path or None"""
    if not settings().get("xmp"):
        return None
    r = c.execute("SELECT path, taken, taken_src, lat, lon FROM files WHERE id=?", (fid,)).fetchone()
    if not r:
        return None
    m = c.execute("SELECT rating, caption FROM file_meta WHERE path=?", (r[0],)).fetchone() or (None, None)
    try:
        with _lock:
            return write_xmp(_abs(r[0]), rating=m[0], caption=m[1], taken=r[1], lat=r[3], lon=r[4], fields=fields)
    except OSError as e:
        print("xmp:", e)
        return None


def handle_get(path, q, c):
    m = re.match(r"^/api/meta/(\d+)$", path)
    if m:
        r = c.execute("SELECT m.rating, m.caption FROM files f LEFT JOIN file_meta m ON m.path=f.path WHERE f.id=?", (int(m.group(1)),)).fetchone()
        return {"rating": r[0] if r else None, "caption": r[1] if r else None, "xmp": settings().get("xmp", False)}
    if path == "/api/meta/settings":
        return settings()
    return None


def handle_post(path, body, c):
    if path == "/api/meta/settings":
        s = settings()
        if "xmp" in body:
            s["xmp"] = bool(body["xmp"])
        with open(_settings_path(), "w", encoding="utf-8") as fh:
            json.dump(s, fh)
        return s
    if path == "/api/meta":
        ids = [int(i) for i in body.get("files") or []][:5000]
        fields = [k for k in ("rating", "caption") if k in body]
        n = 0
        for fid in ids:
            r = c.execute("SELECT path FROM files WHERE id=?", (fid,)).fetchone()
            if not r:
                continue
            c.execute("INSERT OR IGNORE INTO file_meta (path, updated) VALUES (?,?)", (r[0], time.time()))
            if "rating" in body:
                rt = int(body["rating"] or 0)
                c.execute("UPDATE file_meta SET rating=?, updated=? WHERE path=?", (rt if 1 <= rt <= 5 else None, time.time(), r[0]))
            if "caption" in body:
                cap = str(body["caption"] or "").strip()[:2000]
                c.execute("UPDATE file_meta SET caption=?, updated=? WHERE path=?", (cap or None, time.time(), r[0]))
            n += 1
        c.commit()
        written = sum(1 for fid in ids if sync_sidecar(c, fid, fields))
        return {"ok": True, "n": n, "xmp": written}
    return None


def after_scan():
    """take in ratings and captions from sidecars (Lightroom, digiKam, Immich…) for photos VisView has none for"""
    def run():
        try:
            c = CTX["db"]()
            have = {r[0] for r in c.execute("SELECT path FROM file_meta")}
            n = 0
            by_dir = {}
            for (rel,) in c.execute("SELECT path FROM files WHERE status='ok'").fetchall():
                if rel not in have:
                    by_dir.setdefault(rel.rsplit("/", 1)[0] if "/" in rel else "", []).append(rel)
            for d, rels in by_dir.items():   # one listing per folder, not two look-ups per photo
                try:
                    names = {x.lower() for x in os.listdir(_abs(d) if d else CTX["photos"]) if x.lower().endswith(".xmp")}
                except OSError:
                    continue
                if not names:
                    continue
                for rel in rels:
                    base = rel.rsplit("/", 1)[-1].lower()
                    if base + ".xmp" not in names and os.path.splitext(base)[0] + ".xmp" not in names:
                        continue
                    x = read_xmp(_abs(rel))
                    if x.get("rating") or x.get("caption"):
                        c.execute("INSERT OR IGNORE INTO file_meta (path, rating, caption, updated) VALUES (?,?,?,?)",
                                  (rel, x.get("rating"), x.get("caption"), time.time()))
                        n += 1
            c.commit()
            if n:
                print("XMP sidecars: took in ratings/captions for %d photos" % n)
        except Exception as e:  # noqa: BLE001
            print("xmp read:", e)
    threading.Thread(target=run, daemon=True).start()
