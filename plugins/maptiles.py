"""Map styles for the Places page, kept on this Mac so the map works without internet.

Tiles go through the viewer: GET /tiles/<style>/<z>/<x>/<y> serves the saved copy, else fetches it once and saves it
(~/Library/Application Support/VisView/map-tiles/, shared by every library, trimmed to about 600 MB when it passes
800 MB, least recently used first). Offline, only saved tiles show; under them the page draws its built-in world map
(web/vendor/world.json, Natural Earth, public domain), so the map is never blank.
"Save this area for offline" (POST /api/maptiles/save {style, south, west, north, east}) fetches the tiles of the area
on screen, a few zoom levels deeper, at most MAX_SAVE tiles, two at a time. The services' usage rules forbid bulk
downloads, so there's no "whole world" download: what you looked at and what you saved is what works offline.
GET /api/maptiles: styles, cache size, save progress."""
import math
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CTX = {}
UA = "VisView/1.0 (personal photo viewer on a Mac; tiles are cached on the device)"
STYLES = {
    "map": ("https://tile.openstreetmap.org/{z}/{x}/{y}.png", 19, "© OpenStreetMap contributors"),
    "satellite": ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", 19,
                  "Imagery © Esri, Maxar, Earthstar Geographics"),
    "labels": ("https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}", 19,
               "Labels © Esri"),
    "terrain": ("https://tile.opentopomap.org/{z}/{x}/{y}.png", 17, "© OpenTopoMap (CC-BY-SA), © OpenStreetMap contributors"),
}
MAX_SAVE, DEEPER = 1500, 3
LIMIT_MB, TRIM_TO_MB = 800, 600
_offline_until = [0.0]
_writes = [0]
_save = {"running": False, "done": 0, "total": 0, "failed": 0, "style": None}


def init(ctx):
    CTX.update(ctx)


def cache_dir():
    return os.environ.get("FG_TILE_CACHE") or os.path.join(CTX["support"], "map-tiles")


def _file(style, z, x, y):
    return os.path.join(cache_dir(), style, str(z), str(x), "%d" % y)


def _ctype(path):
    with open(path, "rb") as fh:
        head = fh.read(4)
    return "image/png" if head.startswith(b"\x89PNG") else "image/jpeg"


def fetch(style, z, x, y):
    """the saved tile, or fetch and save it; None when it can't be had (offline, or the service has none)"""
    f = _file(style, z, x, y)
    if os.path.exists(f):
        try:
            os.utime(f)   # recently used: kept longest when the cache is trimmed
        except OSError:
            pass
        return f
    if time.time() < _offline_until[0]:
        return None
    url = STYLES[style][0].format(z=z, x=x, y=y)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=8) as r:
            data = r.read()
    except urllib.error.HTTPError:
        return None
    except (urllib.error.URLError, OSError):
        _offline_until[0] = time.time() + 30   # offline: don't make every tile wait for a timeout
        return None
    if not data or not (data.startswith(b"\x89PNG") or data.startswith(b"\xff\xd8")):
        return None
    os.makedirs(os.path.dirname(f), exist_ok=True)
    tmp = f + ".part%d" % threading.get_ident()
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, f)
    _writes[0] += 1
    if _writes[0] % 300 == 0:
        threading.Thread(target=trim, daemon=True).start()
    return f


def size_mb():
    tot = 0
    for dp, _, fs in os.walk(cache_dir()):
        for n in fs:
            try:
                tot += os.path.getsize(os.path.join(dp, n))
            except OSError:
                pass
    return tot / 1e6


def trim():
    if size_mb() < LIMIT_MB:
        return
    files = []
    for dp, _, fs in os.walk(cache_dir()):
        for n in fs:
            p = os.path.join(dp, n)
            try:
                st = os.stat(p)
                files.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    total = sum(s for _, s, _ in files)
    for _, s, p in sorted(files):
        if total <= TRIM_TO_MB * 1e6:
            break
        try:
            os.remove(p)
            total -= s
        except OSError:
            pass


def _tile_xy(lat, lon, z):
    lat = max(-85.05, min(85.05, lat))
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def area_tiles(s, w, n, e, z0, z1):
    out = []
    for z in range(z0, z1 + 1):
        x0, y0 = _tile_xy(n, w, z)
        x1, y1 = _tile_xy(s, e, z)
        if x1 < x0:   # across the date line
            x1 += 2 ** z
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                out.append((z, x % (2 ** z), y))
        if len(out) > MAX_SAVE:
            return out[:MAX_SAVE]
    return out


def start_save(style, s, w, n, e, z):
    if _save["running"]:
        return {"error": "Already saving an area"}
    styles = ["satellite", "labels"] if style == "hybrid" else [style]
    if any(st not in STYLES for st in styles):
        return {"error": "Unknown map style"}
    z = max(0, min(int(z), STYLES[styles[0]][1]))
    tiles = area_tiles(s, w, n, e, max(0, z - 1), min(STYLES[styles[0]][1], z + DEEPER))
    jobs = [(st,) + t for st in styles for t in tiles]
    _save.update(running=True, done=0, total=len(jobs), failed=0, style=style)
    _offline_until[0] = 0

    def run():
        def one(j):
            if fetch(*j) is None:
                _save["failed"] += 1
            _save["done"] += 1
        try:
            with ThreadPoolExecutor(2) as ex:
                list(ex.map(one, jobs))
        finally:
            _save["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "total": len(jobs)}


def handle_file(path):
    if not path.startswith("/tiles/"):
        return None
    parts = path.strip("/").split("/")
    if len(parts) != 5 or parts[1] not in STYLES:
        return None
    try:
        z, x, y = int(parts[2]), int(parts[3]), int(parts[4].split(".")[0])
    except ValueError:
        return None
    if not (0 <= z <= STYLES[parts[1]][1] and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        return None
    f = fetch(parts[1], z, x, y)
    return (f, _ctype(f)) if f else None


def handle_get(p, q, c):
    if p == "/api/maptiles":
        return {"styles": {k: {"max": v[1], "attribution": v[2]} for k, v in STYLES.items()},
                "offline": time.time() < _offline_until[0], "size_mb": round(size_mb(), 1), "save": dict(_save)}
    return None


def handle_post(p, body, c):
    if p == "/api/maptiles/save":
        try:
            return start_save(body.get("style", "map"), float(body["south"]), float(body["west"]),
                              float(body["north"]), float(body["east"]), body.get("zoom", 5))
        except (KeyError, TypeError, ValueError):
            return {"error": "south, west, north, east are needed"}
    return None
