"""Health panel on the Library & help page (web/plugins/health.js): is the photos drive connected and how full is it, when
the last scan ran (and whether it stopped early or left online-only files), when the last backup was made and where,
and the result of the last test run before the app was installed (written by mac/build_app.sh --install).
Every check is quick and can't hang on a dead network drive (each disk check gives up after 2 s).
GET /api/health"""
import json
import os
import threading
import time

CTX = {}


def init(ctx):
    CTX.update(ctx)


def _timed(fn, timeout=2.0):
    """run fn in a thread; None if it takes longer (an unresponsive network drive)"""
    box = {}

    def run():
        try:
            box["v"] = fn()
        except Exception as e:  # noqa: BLE001
            box["e"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return None, "not responding"
    return box.get("v"), (str(box["e"]) if "e" in box else None)


def _disk(path):
    def f():
        if not os.path.isdir(path):
            return None
        st = os.statvfs(path)
        return {"free_gb": round(st.f_bavail * st.f_frsize / 1e9, 1), "total_gb": round(st.f_blocks * st.f_frsize / 1e9, 1)}
    return _timed(f)


def _where(path):
    rp = os.path.realpath(path)
    if rp.startswith("/Volumes/"):
        return {"kind": "drive", "name": rp.split("/")[2]}
    if "/Library/Mobile Documents/" in rp or "/Library/CloudStorage/" in rp:
        return {"kind": "cloud", "name": "iCloud Drive" if "Mobile Documents" in rp else rp.split("/Library/CloudStorage/")[1].split("/")[0]}
    return {"kind": "mac", "name": "this Mac"}


def _json(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def health():
    photos, data = CTX["photos"], CTX["data"]
    disk, err = _disk(photos)
    drive = dict(_where(photos), path=photos, connected=disk is not None, error=err)
    if disk:
        drive.update(disk)
    idx, _ = _disk(data)
    index = {"path": CTX["app"], "free_gb": (idx or {}).get("free_gb")}
    try:
        index["size_mb"] = round(sum(os.path.getsize(os.path.join(data, n)) for n in ("index.sqlite", "thumbs.sqlite")
                                     if os.path.exists(os.path.join(data, n))) / 1e6)
    except OSError:
        pass
    scan = _json(os.path.join(data, "scan_report.json"))
    if scan is None:   # an index made before scan reports: when a file was last analysed
        try:
            c = CTX["db"]()
            try:
                t, n = c.execute("SELECT MAX(scanned_at), COUNT(*) FROM files").fetchone()
            finally:
                c.close()
            if t:
                scan = {"finished": t, "files": n, "partial": True}
        except Exception:  # noqa: BLE001
            pass
    backup = {}
    try:
        import backup as bk   # the app's backup module (backup.py next to server.py)
        items = bk.listing()
        base = bk.extra_base()
        backup = {"last": items[0]["at"] if items else None, "count": len(items), "places": items[0].get("copies") if items else [],
                  "extra": bk._place_name(base) if base else None, "extra_ok": bool(base and os.path.isdir(base))}
    except Exception as e:  # noqa: BLE001
        backup = {"error": str(e)}
    tests = _json(os.path.join(CTX["support"], "last-test.json"))
    video = None
    try:
        from . import videoprev   # playable copies of AVI / WMV / 3GP … and the optional ffmpeg add-on
        c = CTX["db"]()
        try:
            video = videoprev.summary(c)
        finally:
            c.close()
    except Exception as e:  # noqa: BLE001
        video = {"error": str(e)}
    return {"drive": drive, "index": index, "scan": scan, "backup": backup, "tests": tests, "video": video, "now": time.time()}


def handle_get(path, q, c):
    if path == "/api/health":
        return health()
    return None
