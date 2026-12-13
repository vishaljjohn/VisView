"""Reading photos and videos: pixels, size, date, place, camera; Google Takeout sidecars; dates in file names.
Same rules as src/Media.swift and src/Scan.swift."""
import datetime as dt
import io
import json
import os
import re
import shutil
import struct
import subprocess
import time

import numpy as np
from PIL import Image, ImageOps

try:   # HEIC/HEIF (iPhone photos) and AVIF
    import pillow_heif
    pillow_heif.register_heif_opener()
    try:
        pillow_heif.register_avif_opener()
    except AttributeError:
        pass
except ImportError:
    pillow_heif = None

Image.MAX_IMAGE_PIXELS = 400_000_000

PHOTO_EXTS = {"jpg", "jpeg", "jpe", "jfif", "pjpeg", "heic", "heif", "hif", "png", "gif", "bmp", "tif", "tiff", "webp",
              "dng", "cr2", "cr3", "nef", "arw", "orf", "rw2", "raf", "avif", "jxl"}
VIDEO_EXTS = {"mov", "mp4", "m4v", "3gp", "3gpp", "3g2", "avi", "wmv", "vob", "mpg", "mpeg", "mpe", "m2v", "m1v",
              "mts", "m2ts", "ts", "mkv", "webm", "flv", "f4v", "asf", "ogv", "ogm", "divx", "xvid", "dv",
              "rm", "rmvb", "mxf", "qt", "mod", "tod", "nut", "y4m", "amv", "mjpeg", "mjpg", "h264", "hevc", "264", "265"}
RAW_EXTS = {"dng", "cr2", "cr3", "nef", "arw", "orf", "rw2", "raf"}
ANALYSIS_MAX = 2048
GRID_THUMB = 360
FACE_THUMB = 200


def plausible(t):
    return t is not None and -2_208_988_800 < t < time.time() + 2 * 86400


# ------------------------------------------------------------------ photos
def _open(path):
    ext = path.rsplit(".", 1)[-1].lower()
    if ext in RAW_EXTS:
        try:   # optional: rawpy (LibRaw) for camera raw files; else the embedded preview Pillow can read (DNG/TIFF-based)
            import rawpy
            with rawpy.imread(path) as r:
                try:
                    th = r.extract_thumb()
                    if th.format == rawpy.ThumbFormat.JPEG:
                        return Image.open(io.BytesIO(th.data))
                except Exception:  # noqa: BLE001
                    pass
                return Image.fromarray(r.postprocess(half_size=True, use_camera_wb=True))
        except ImportError:
            pass
    return Image.open(path)


def load_image(path, max_side=ANALYSIS_MAX):
    """(upright RGB PIL image scaled to max_side, exif dict, original upright size) or None"""
    try:
        im = _open(path)
        exif = im.getexif() if hasattr(im, "getexif") else None
        try:
            im.draft("RGB", (max_side, max_side))   # JPEG: decode at a smaller size directly (much faster)
        except Exception:  # noqa: BLE001
            pass
        W, H = im.size
        o = exif.get(0x0112, 1) if exif else 1
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            im = im.convert("RGB")
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.LANCZOS)
        full = (H, W) if o in (5, 6, 7, 8) else (W, H)
        return im, exif, full
    except Exception:  # noqa: BLE001
        return None


def _exif_date(s):
    if not s or not isinstance(s, str) or len(s) < 19 or s.startswith("0000"):
        return None
    try:
        return time.mktime(time.strptime(s[:19], "%Y:%m:%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return None


def _rat(v):
    try:
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        try:
            return v[0] / v[1]
        except Exception:  # noqa: BLE001
            return None


def photo_meta(exif, full):
    m = {"taken": None, "taken_src": None, "lat": None, "lon": None, "geo_src": None, "camera": None,
         "width": full[0], "height": full[1], "duration": None}
    if not exif:
        return m
    sub = {}
    try:
        sub = exif.get_ifd(0x8769)
    except Exception:  # noqa: BLE001
        pass
    t = _exif_date(sub.get(0x9003)) or _exif_date(sub.get(0x9004)) or _exif_date(exif.get(0x0132))
    if t and t > 315532800:   # ignore bogus pre-1980 camera clocks
        m["taken"], m["taken_src"] = t, "exif"
    try:
        g = exif.get_ifd(0x8825)
        if g and 2 in g and 4 in g:
            def dms(v):
                d = [_rat(x) for x in v]
                return d[0] + d[1] / 60 + d[2] / 3600
            lat, lon = dms(g[2]), dms(g[4])
            if g.get(1) == "S":
                lat = -lat
            if g.get(3) == "W":
                lon = -lon
            if abs(lat) > 0.0001 or abs(lon) > 0.0001:
                m["lat"], m["lon"], m["geo_src"] = lat, lon, "exif"
    except Exception:  # noqa: BLE001
        pass
    make = str(exif.get(0x010F) or "").strip().strip("\x00")
    model = str(exif.get(0x0110) or "").strip().strip("\x00")
    if model:
        m["camera"] = model if (not make or model.lower().startswith(make.lower())) else "%s %s" % (make, model)
    return m


def jpeg(im, quality=72):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=quality, optimize=False)
    return b.getvalue()


def grid_thumb(im):
    t = im.copy()
    t.thumbnail((GRID_THUMB, GRID_THUMB), Image.LANCZOS)
    return jpeg(t, 72), t.size


# ------------------------------------------------------------------ dates in file names, ISO 6709
NAME_DATE = re.compile(r"(19[89]\d|20[0-4]\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
                       r"(?:[ _T-]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?")


def date_from_filename(name):
    m = NAME_DATE.search(name)
    if not m:
        return None
    g = [int(x) if x else None for x in m.groups()]
    try:
        return time.mktime((g[0], g[1], g[2], g[3] if g[3] is not None else 12, g[4] or 0, g[5] or 0, 0, 0, -1))
    except (ValueError, OverflowError):
        return None


def parse_iso6709(s):
    m = re.search(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", s or "")
    if not m:
        return None
    la, lo = float(m.group(1)), float(m.group(2))
    if abs(la) < 0.0001 and abs(lo) < 0.0001:
        return None
    return la, lo


# ------------------------------------------------------------------ Google Takeout sidecars
class SidecarIndex:
    """Takeout JSON files in one folder, keyed by the (possibly truncated) media name they describe."""
    def __init__(self, json_names):
        self.exact = {}
        for j in json_names:
            k = j[:-5] if j.lower().endswith(".json") else j
            if re.search(r"\((\d+)\)\.json$", j) and "(" in k:
                k = k[:k.rindex("(")]
            if "." in k:
                tail = k[k.rindex(".") + 1:].lower()
                if tail and "supplemental-metadata".startswith(tail):
                    k = k[:k.rindex(".")]
            self.exact.setdefault(k, []).append(j)
        self.keys = list(self.exact)

    def find(self, name):
        if not self.exact:
            return None
        bases = [name]
        stem, ext = os.path.splitext(name)
        ext = ext[1:]
        for suf in ("-edited", "-bearbeitet", "-modifié", "-edit"):
            if stem.lower().endswith(suf):
                bases.append(stem[:-len(suf)] + "." + ext)
        counter = None
        m = re.match(r"^(.*)\((\d+)\)$", stem)
        if m:
            counter = "(%s)" % m.group(2)
            bases.append(m.group(1) + "." + ext)

        def pick(c):
            if counter:
                for h in c:
                    if counter + ".json" in h:
                        return h
            for h in c:
                if not h.endswith(").json"):
                    return h
            return c[0] if c else None
        for b in bases:
            if b in self.exact:
                h = pick(self.exact[b])
                if h:
                    return h
        for b in bases:
            best = None
            for k in self.keys:
                if 16 <= len(k) < len(b) and b.startswith(k) and (best is None or len(k) > len(best)):
                    best = k
            if best:
                h = pick(self.exact[best])
                if h:
                    return h
        return None


def read_takeout(path):
    try:
        with open(path, encoding="utf-8") as fh:
            j = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(j, dict):
        return None
    t = {"taken": None, "lat": None, "lon": None, "people": [], "desc": None}
    try:
        v = float(j.get("photoTakenTime", {}).get("timestamp", 0))
        if v > 0:
            t["taken"] = v
    except (TypeError, ValueError, AttributeError):
        pass
    for key in ("geoDataExif", "geoData"):
        g = j.get(key)
        if isinstance(g, dict):
            la, lo = g.get("latitude"), g.get("longitude")
            if isinstance(la, (int, float)) and isinstance(lo, (int, float)) and (abs(la) > 0.0001 or abs(lo) > 0.0001):
                t["lat"], t["lon"] = float(la), float(lo)
                break
    ppl = j.get("people")
    if isinstance(ppl, list):
        t["people"] = [p.get("name") for p in ppl if isinstance(p, dict) and p.get("name")]
    if isinstance(j.get("description"), str) and j["description"]:
        t["desc"] = j["description"]
    return t


# ------------------------------------------------------------------ videos
def video_frame_times(duration):
    if duration <= 0:
        return [0]
    if duration < 2:
        return [duration / 2]
    step = max(3.0, duration / 40.0)
    ts, t = [], min(1.0, duration / 2)
    while t < duration - 0.25 and len(ts) < 40:
        ts.append(t)
        t += step
    return ts


def _mp4_meta(path):
    """creation time (UTC) and ISO 6709 location from an MP4/MOV's moov box (mvhd, ©xyz, mdta keys)"""
    out = {}
    try:
        with open(path, "rb") as fh:
            size = os.fstat(fh.fileno()).st_size

            def boxes(start, end):
                pos = start
                while pos + 8 <= end:
                    fh.seek(pos)
                    hdr = fh.read(8)
                    if len(hdr) < 8:
                        return
                    n, typ = struct.unpack(">I4s", hdr)
                    hl = 8
                    if n == 1:
                        n = struct.unpack(">Q", fh.read(8))[0]
                        hl = 16
                    elif n == 0:
                        n = end - pos
                    if n < hl:
                        return
                    yield typ, pos + hl, pos + n
                    pos += n
            for typ, s, e in boxes(0, size):
                if typ != b"moov":
                    continue
                keys = []
                for t2, s2, e2 in boxes(s, e):
                    if t2 == b"mvhd":
                        fh.seek(s2)
                        ver = fh.read(1)[0]
                        fh.read(3)
                        ct = struct.unpack(">Q", fh.read(8))[0] if ver == 1 else struct.unpack(">I", fh.read(4))[0]
                        if ct > 0:
                            out["taken"] = ct - 2082844800   # seconds since 1904
                    if t2 in (b"udta", b"meta"):
                        def walk(a, b, depth=0):
                            for t3, s3, e3 in boxes(a, b):
                                if t3 == b"\xa9xyz":
                                    fh.seek(s3)
                                    d = fh.read(min(64, e3 - s3))
                                    out["loc"] = d[4:].decode("utf-8", "ignore")
                                elif t3 == b"keys":
                                    fh.seek(s3 + 8)
                                    keys.clear()
                                    while fh.tell() < e3:
                                        kl = struct.unpack(">I", fh.read(4))[0]
                                        fh.read(4)
                                        keys.append(fh.read(kl - 8).decode("utf-8", "ignore"))
                                elif t3 == b"ilst":
                                    for t4, s4, e4 in boxes(s3, e3):
                                        idx = struct.unpack(">I", t4)[0] - 1
                                        if 0 <= idx < len(keys) and keys[idx].endswith("location.ISO6709"):
                                            for t5, s5, e5 in boxes(s4, e4):
                                                if t5 == b"data":
                                                    fh.seek(s5 + 8)
                                                    out["loc"] = fh.read(e5 - s5 - 8).decode("utf-8", "ignore")
                                elif depth < 3 and t3 in (b"meta", b"udta"):
                                    walk(s3 + (4 if t3 == b"meta" else 0), e3, depth + 1)
                        walk(s2 + (4 if t2 == b"meta" else 0), e2)
                break
    except (OSError, struct.error, IndexError, ValueError):
        pass
    return out


def ffmpeg_path():
    for p in (os.environ.get("FG_FFMPEG"), shutil.which("ffmpeg")):
        if p and os.path.exists(p):
            return p
    return None


def read_video(path, max_side=1280, poster_only=False):
    """{meta, frames: [(t, PIL image)]} via OpenCV (its wheels include FFmpeg); raises when it can't be read"""
    import cv2
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise IOError("can't open this video")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        dur = n / fps if fps > 0 and n > 0 else 0
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        frames = []
        for t in ([min(1.0, dur / 2)] if poster_only else video_frame_times(dur)):
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, fr = cap.read()
            if not ok or fr is None:
                continue
            im = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))
            if max(im.size) > max_side:
                im.thumbnail((max_side, max_side), Image.LANCZOS)
            frames.append((t, im))
        if not frames:
            raise IOError("no frames could be decoded")
        fw, fh_ = frames[0][1].size
        if (fw > fh_) != (w > h) and w and h:   # OpenCV applied the rotation tag: report the upright size
            w, h = h, w
    finally:
        cap.release()
    mm = _mp4_meta(path)
    meta = {"taken": None, "taken_src": None, "lat": None, "lon": None, "geo_src": None, "camera": None,
            "width": w, "height": h, "duration": dur}
    if plausible(mm.get("taken")) and mm["taken"] > 315532800:
        meta["taken"], meta["taken_src"] = float(mm["taken"]), "video"
    ll = parse_iso6709(mm.get("loc"))
    if ll:
        meta["lat"], meta["lon"], meta["geo_src"] = ll[0], ll[1], "video"
    return {"meta": meta, "frames": frames}


def video_poster(path, max_side):
    try:
        v = read_video(path, max_side, poster_only=True)
        return v["frames"][0][1]
    except Exception:  # noqa: BLE001
        return None


def local_iso(t):
    return dt.datetime.fromtimestamp(t).isoformat()


__all__ = ["PHOTO_EXTS", "VIDEO_EXTS", "load_image", "photo_meta", "grid_thumb", "jpeg", "date_from_filename", "SidecarIndex",
           "read_takeout", "read_video", "video_poster", "plausible", "np", "subprocess"]
