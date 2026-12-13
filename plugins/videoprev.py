"""Playable copies of videos the browser can't play (AVI, WMV, 3GP, VOB, WebM, MKV, FLV …). Originals are only read.

How a copy is made (in order):
  1. `facegroups playable` (src/Playable.swift): Apple's frameworks. Repackages H.264/HEVC without re-encoding, encodes
     anything else macOS can decode to H.264/AAC, and converts Motion-JPEG AVIs from old cameras itself.
  2. If macOS can't decode the format (exit 3) and the optional ffmpeg add-on is installed: ffmpeg → H.264/AAC MP4.
     The add-on is only downloaded when the user presses Install (Library & help › Health › Video add-on).
     Source: Martin Riedl's macOS builds (linked from ffmpeg.org), checked against the published SHA-256 and
     macOS code signature. ffmpeg is GPL/LGPL; it runs as a separate program and is not part of the app's code.
     A Homebrew ffmpeg (/opt/homebrew/bin, /usr/local/bin) is used if one is already there.
Copies live in <index>/data/videoprev/<key>.mp4 (key = path, size, mtime, so an edited file gets a new copy) and are
removed when their video leaves the library. After every scan the missing copies are made in the background.

GET  /api/playable/<id>        {state: native|ready|converting|need_addon|failed, url}  (starts a conversion;
                               ?force=1 also for an MP4/MOV the browser couldn't play, ?start=0 only asks)
GET  /playable/<id>.mp4        the copy (or the original for MP4/MOV); 404 while it isn't ready
GET  /api/playable/addon       {installed, source, installing, done, total, error, pending}
POST /api/playable/addon       download and install the ffmpeg add-on
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import urllib.request
import zipfile

CTX = {}
NATIVE = {".mp4", ".m4v", ".mov"}
_lock = threading.Lock()
_jobs = {}            # out path -> "converting" | "failed" | "need_addon"
_queue_busy = threading.Event()
ADDON = {"installing": False, "done": 0, "total": 0, "error": None}
ADDON_URL = "https://ffmpeg.martin-riedl.de/redirect/latest/macos/%s/release/ffmpeg.zip"


def init(ctx):
    CTX.update(ctx)


def _dir():
    d = os.path.join(CTX["data"], "videoprev")
    os.makedirs(d, exist_ok=True)
    return d


def _out(path, size, mtime):
    key = hashlib.sha1(("%s|%s|%s" % (path, size, mtime)).encode()).hexdigest()[:20]
    return os.path.join(_dir(), key + ".mp4")


def needs_copy(path):
    return os.path.splitext(path)[1].lower() not in NATIVE


def _addon_path():
    return os.path.join(CTX["support"], "tools", "ffmpeg")


def ffmpeg():
    if os.environ.get("FG_FFMPEG") == "none":    # tests: behave as if no ffmpeg is installed
        return None
    for p in (os.environ.get("FG_FFMPEG"), _addon_path(), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def _convert(src, out):
    """make one copy; returns the final state"""
    tmp = out + ".part.mp4"
    try:
        try:
            os.remove(tmp)
        except OSError:
            pass
        rc = subprocess.run([*CTX["bincmd"], "playable", src, tmp], timeout=3600,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        if rc != 0:
            ff = ffmpeg()
            if not ff:
                return "need_addon" if rc == 3 else "failed"
            rc = subprocess.run([ff, "-nostdin", "-y", "-loglevel", "error", "-i", src, "-map", "0:v:0?", "-map", "0:a:0?",
                                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                                 "-vf", "scale='min(1920,iw)':-2", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
                                 "-f", "mp4", tmp], timeout=3600, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        if rc == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, out)
            return "ready"
        return "failed"
    except (subprocess.TimeoutExpired, OSError):
        return "failed"
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _start(src, out):
    with _lock:
        if _jobs.get(out) == "converting":
            return
        _jobs[out] = "converting"

    def run():
        st = _convert(src, out)
        with _lock:
            if st == "ready":
                _jobs.pop(out, None)
            else:
                _jobs[out] = st
    threading.Thread(target=run, daemon=True).start()


def _row(c, fid):
    return c.execute("SELECT path, size, mtime, kind FROM files WHERE id=?", (fid,)).fetchone()


def status(c, fid, start=True, force=False):
    r = _row(c, fid)
    if not r or r[3] != "video":
        return {"state": "failed"}
    if not needs_copy(r[0]) and not force:     # MP4 / MOV: a copy only if the browser failed to play it
        return {"state": "native", "url": "/original/%d" % fid}
    out = _out(r[0], r[1], r[2])
    if os.path.exists(out):
        return {"state": "ready", "url": "/playable/%d.mp4?k=%s" % (fid, os.path.basename(out)[:8])}
    st = _jobs.get(out)
    if st in ("failed", "need_addon") and not (st == "need_addon" and ffmpeg()):
        return {"state": st}
    if start:
        try:
            src = CTX["safe_path"](r[0])
        except ValueError:
            return {"state": "failed"}
        if not os.path.isfile(src):
            return {"state": "failed"}
        _start(src, out)
    return {"state": "converting"}


def file_for(fid):
    """(path, content type) for GET /playable/<id>.mp4, or None"""
    c = CTX["db"]()
    try:
        r = _row(c, fid)
    finally:
        c.close()
    if not r or r[3] != "video":
        return None
    out = _out(r[0], r[1], r[2])
    if os.path.exists(out):
        return out, "video/mp4"
    if not needs_copy(r[0]):
        try:
            return CTX["safe_path"](r[0]), ("video/quicktime" if r[0].lower().endswith(".mov") else "video/mp4")
        except ValueError:
            return None
    return None


# ---------- background: copies for every video that needs one ----------

def _pending(c):
    todo, keep = [], set()
    for path, size, mtime in c.execute("SELECT path, size, mtime FROM files WHERE kind='video' AND status='ok'"):
        if needs_copy(path):
            out = _out(path, size, mtime)
            keep.add(os.path.basename(out))
            if not os.path.exists(out) and _jobs.get(out) not in ("failed", "need_addon"):
                todo.append((path, out))
    return todo, keep


def _fill():
    if _queue_busy.is_set():
        return
    _queue_busy.set()
    try:
        c = CTX["db"]()
        try:
            todo, keep = _pending(c)
        finally:
            c.close()
        for name in os.listdir(_dir()):     # copies of videos that left the library (or changed)
            if name.endswith(".mp4") and name not in keep and not name.endswith(".part.mp4"):
                try:
                    os.remove(os.path.join(_dir(), name))
                except OSError:
                    pass
        for path, out in todo:
            if os.path.exists(out) or _jobs.get(out) == "converting":
                continue
            try:
                src = CTX["safe_path"](path)
            except ValueError:
                continue
            if not os.path.isfile(src):
                continue
            with _lock:
                _jobs[out] = "converting"
            st = _convert(src, out)
            with _lock:
                if st == "ready":
                    _jobs.pop(out, None)
                else:
                    _jobs[out] = st
    finally:
        _queue_busy.clear()


def after_scan():
    threading.Thread(target=_fill, daemon=True).start()


# ---------- the optional ffmpeg add-on ----------

def _install_addon():
    arch = "arm64" if platform.machine() == "arm64" else "amd64"
    tmpd = tempfile.mkdtemp(prefix="fg-ffmpeg-")
    try:
        req = urllib.request.Request(ADDON_URL % arch, headers={"User-Agent": "VisView"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            final = resp.geturl()
            ADDON["total"] = int(resp.headers.get("Content-Length") or 0)
            zp = os.path.join(tmpd, "ffmpeg.zip")
            h = hashlib.sha256()
            with open(zp, "wb") as fh:
                while True:
                    b = resp.read(1 << 16)
                    if not b:
                        break
                    fh.write(b)
                    h.update(b)
                    ADDON["done"] += len(b)
        with urllib.request.urlopen(urllib.request.Request(final + ".sha256", headers={"User-Agent": "VisView"}), timeout=30) as r:
            want = r.read(400).decode("ascii", "replace").split()[0].lower()
        if h.hexdigest() != want:
            raise RuntimeError("the download didn't match its checksum")
        with zipfile.ZipFile(zp) as z:
            names = [n for n in z.namelist() if os.path.basename(n) == "ffmpeg"]
            if not names:
                raise RuntimeError("no ffmpeg in the download")
            exe = os.path.join(tmpd, "ffmpeg")
            with z.open(names[0]) as src, open(exe, "wb") as dst:
                shutil.copyfileobj(src, dst)
        os.chmod(exe, 0o755)
        subprocess.run(["xattr", "-c", exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if subprocess.run(["codesign", "--verify", exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
            raise RuntimeError("ffmpeg isn't signed")
        if subprocess.run([exe, "-version"], timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
            raise RuntimeError("ffmpeg doesn't run on this Mac")
        os.makedirs(os.path.dirname(_addon_path()), exist_ok=True)
        try:
            os.remove(_addon_path())
        except OSError:
            pass
        shutil.copy2(exe, _addon_path())
        with _lock:     # videos that were waiting for the add-on are tried again
            for k in [k for k, v in _jobs.items() if v == "need_addon"]:
                _jobs.pop(k)
        threading.Thread(target=_fill, daemon=True).start()
    except Exception as e:  # noqa: BLE001
        ADDON["error"] = str(e)
    finally:
        ADDON["installing"] = False
        shutil.rmtree(tmpd, ignore_errors=True)


def addon_status():
    ff = ffmpeg()
    pending = sum(1 for v in _jobs.values() if v == "need_addon")
    return {"installed": bool(ff), "source": ("add-on" if ff == _addon_path() else "Homebrew" if ff.startswith(("/opt/homebrew/", "/usr/local/")) else "other") if ff else None,
            "pending": pending, **ADDON}


def summary(c):
    """for the Health panel: how many videos need a copy and where they stand. Videos the scanner couldn't open
    ("unsupported": hidden from the grid until the add-on can read them) count as needing the add-on."""
    need = ready = 0
    waiting = {k for k, v in _jobs.items() if v == "need_addon"}
    for path, size, mtime, st in c.execute("SELECT path, size, mtime, status FROM files WHERE kind='video' AND status IN ('ok', 'unsupported')"):
        out = _out(path, size, mtime)
        if st == "unsupported":
            need += 1
            if os.path.exists(out):
                ready += 1
            elif not ffmpeg():
                waiting.add(out)
        elif needs_copy(path):
            need += 1
            ready += os.path.exists(out)
    jobs = list(_jobs.values())
    return {"need": need, "ready": ready, "converting": jobs.count("converting"), "need_addon": len(waiting),
            "failed": jobs.count("failed"), "addon": addon_status()}


def handle_get(path, q, c):
    if path == "/api/playable/addon":
        return addon_status()
    if path.startswith("/api/playable/"):
        try:
            fid = int(path.rsplit("/", 1)[1])
        except ValueError:
            return None
        return status(c, fid, start=q.get("start", ["1"])[0] != "0", force=q.get("force", ["0"])[0] == "1")
    return None


def handle_post(path, body, c):
    if path == "/api/playable/addon":
        if ffmpeg():
            return addon_status()
        if not ADDON["installing"]:
            ADDON.update(installing=True, done=0, total=0, error=None)
            threading.Thread(target=_install_addon, daemon=True).start()
        return addon_status()
    return None


def handle_file(path):
    """GET /playable/<id>.mp4"""
    if path.startswith("/playable/") and path.endswith(".mp4"):
        try:
            return file_for(int(path[len("/playable/"):-4]))
        except ValueError:
            return None
    return None
