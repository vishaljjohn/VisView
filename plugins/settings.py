"""Settings tab support: preferences for the page that hold for every library, the storage the app uses, and keeping
its databases compact.

- UI preferences (theme, accent, photo size, bursts, autoplay, map style, sidebar order…): the page keeps them in the browser engine,
  which keeps a separate copy per address (port). They're also saved in ~/Library/Application Support/VisView/ui-prefs.json
  (the index folder for test servers), so they come back after a port change, a new library or a reinstall.
  GET/POST /api/ui-prefs
- Storage: GET /api/storage lists what takes space (index, thumbnails, video copies, map tiles, backups, AI models,
  leftovers); POST /api/storage/clear {what: tiles|videos|edit-cache|old-index} frees a cache (all are made again when
  needed, except old-index, a one-time copy of the index kept by an upgrade).
- Compacting: deleting and re-making rows leaves empty pages in SQLite files (half of thumbs.sqlite on this library).
  After a scan, a file with more than a quarter (and 64 MB) empty is compacted (VACUUM) in the background, never during
  a scan. POST /api/storage/optimize does it now."""
import glob
import json
import os
import shutil
import sqlite3
import threading
import time

CTX = {}
_busy = {"running": False, "freed": 0, "at": 0}
UI_KEYS = {"fg.theme", "fg.accent", "fg.gridZoom", "fgNoStack", "autoplay", "mapStyle", "navOrder"}


def init(ctx):
    CTX.update(ctx)


def _prefs_path():
    if os.environ.get("FG_BACKUP_MIRROR") == "0":   # test and dev servers keep their own
        return os.path.join(CTX["app"], "ui-prefs.json")
    return os.path.join(CTX["support"], "ui-prefs.json")


def load_prefs():
    try:
        with open(_prefs_path()) as fh:
            d = json.load(fh)
        return {k: v for k, v in d.items() if k in UI_KEYS} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_prefs(body):
    cur = load_prefs()
    for k, v in body.items():
        if k not in UI_KEYS:
            continue
        if v is None:
            cur.pop(k, None)
        else:
            cur[k] = str(v)[:4000 if k == "navOrder" else 40]   # (the sidebar order is a list of every item)
    os.makedirs(os.path.dirname(_prefs_path()), exist_ok=True)
    tmp = _prefs_path() + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(cur, fh, indent=1)
    os.replace(tmp, _prefs_path())
    return cur


def _size(paths):
    tot = 0
    for p in paths:
        if os.path.isfile(p):
            tot += os.path.getsize(p)
        elif os.path.isdir(p):
            for dp, _, fs in os.walk(p):
                for n in fs:
                    try:
                        tot += os.path.getsize(os.path.join(dp, n))
                    except OSError:
                        pass
    return tot


def _dbs():
    d = CTX["data"]
    return [("index", os.path.join(d, "index.sqlite")), ("thumbnails", os.path.join(d, "thumbs.sqlite"))]


def _free(path):
    try:
        c = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        try:
            ps, fc = c.execute("PRAGMA page_size").fetchone()[0], c.execute("PRAGMA freelist_count").fetchone()[0]
        finally:
            c.close()
        return ps * fc
    except sqlite3.Error:
        return 0


def storage():
    d, app, sup = CTX["data"], CTX["app"], CTX["support"]
    try:
        import plugins.maptiles as mt
        tiles = mt.cache_dir()
    except Exception:  # noqa: BLE001
        tiles = os.path.join(sup, "map-tiles")
    old = sorted(glob.glob(os.path.join(d, "index.backup-*.sqlite*")))
    items = [
        ("index", "Index (faces, names, search data)", glob.glob(os.path.join(d, "index.sqlite*")), None),
        ("thumbnails", "Thumbnails", glob.glob(os.path.join(d, "thumbs.sqlite*")), None),
        ("videos", "Playable copies of old videos", [os.path.join(d, "videoprev")], "videos"),
        ("edit-cache", "Editor and AI previews", [os.path.join(d, x) for x in ("editcache", "airesults", "previews")], "edit-cache"),
        ("tiles", "Map saved for offline", [tiles], "tiles"),
        ("backups", "Backups of your names, albums…", [os.path.join(app, "backups")], None),
        ("models", "AI models (shared by every library)", [os.path.join(sup, "models"), os.path.join(sup, "tools")], None),
        ("old-index", "Old copy of the index (kept by an upgrade)", old, "old-index"),
    ]
    out = []
    for key, label, paths, clear in items:
        n = _size(paths)
        if n or key in ("index", "thumbnails"):
            out.append({"key": key, "label": label, "bytes": n, "clear": clear})
    reclaim = sum(_free(p) for _, p in _dbs())
    return {"items": out, "total": sum(i["bytes"] for i in out), "reclaimable": reclaim, "optimize": dict(_busy)}


def clear(what):
    d, sup = CTX["data"], CTX["support"]
    if what == "videos":
        targets = [os.path.join(d, "videoprev")]
    elif what == "edit-cache":
        targets = [os.path.join(d, x) for x in ("editcache", "airesults", "previews")]
    elif what == "tiles":
        try:
            import plugins.maptiles as mt
            targets = [mt.cache_dir()]
        except Exception:  # noqa: BLE001
            targets = [os.path.join(sup, "map-tiles")]
    elif what == "old-index":
        targets = glob.glob(os.path.join(d, "index.backup-*.sqlite*"))
    else:
        return {"error": "Unknown"}
    # only ever inside the app's own folders (a map cache moved elsewhere with FG_TILE_CACHE is a test setting: also fine)
    roots = [d, sup] + ([os.environ["FG_TILE_CACHE"]] if what == "tiles" and os.environ.get("FG_TILE_CACHE") else [])
    targets = [t for t in targets if any(os.path.realpath(t) == os.path.realpath(b) or os.path.realpath(t).startswith(os.path.realpath(b) + os.sep) for b in roots)]
    freed = _size(targets)
    for t in targets:
        real = os.path.realpath(t)
        if real in (os.path.realpath(d), os.path.realpath(sup)):
            continue   # never a whole app folder
        if os.path.isdir(real):
            shutil.rmtree(real, ignore_errors=True)
        elif os.path.isfile(real):
            os.remove(real)
    return {"ok": True, "freed": freed}


def _scan_running():
    try:
        with open(os.path.join(CTX["data"], "progress.json")) as fh:
            return bool(json.load(fh).get("running"))
    except (OSError, ValueError):
        return False


def optimize(force=False):
    """compact the databases that are mostly empty space (or all of them with force)"""
    if _busy["running"] or _scan_running():
        return {"error": "Busy (a scan or another clean-up is running). Try again in a minute."}
    _busy.update(running=True, freed=0)

    def run():
        try:
            for _, p in _dbs():
                if not os.path.exists(p):
                    continue
                free, size = _free(p), os.path.getsize(p)
                if not force and (free < 64e6 or free < size / 4):
                    continue
                before = size
                c = sqlite3.connect(p, timeout=60)
                try:
                    c.execute("PRAGMA busy_timeout=60000")
                    c.execute("VACUUM")
                    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    c.close()
                _busy["freed"] += max(0, before - os.path.getsize(p))
                print("Compacted %s: %.0f MB freed" % (os.path.basename(p), (before - os.path.getsize(p)) / 1e6))
        except sqlite3.Error as e:
            print("compacting:", e)
        finally:
            _busy.update(running=False, at=time.time())
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


def after_scan():
    optimize()


def handle_get(p, q, c):
    if p == "/api/ui-prefs":
        return load_prefs()
    if p == "/api/storage":
        return storage()
    return None


def handle_post(p, body, c):
    if p == "/api/ui-prefs":
        return save_prefs(body or {})
    if p == "/api/storage/clear":
        return clear(body.get("what"))
    if p == "/api/storage/optimize":
        return optimize(force=bool(body.get("force")))
    return None
