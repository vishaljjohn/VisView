#!/usr/bin/python3
"""Installs the local AI editing backend into --root (stdlib only, Python 3.9 compatible).

  install.py --root DIR            install / resume (safe to re-run)
  install.py --root DIR --cancel   kill a running install, record "Cancelled"

Progress is written atomically to DIR/install.json:
  {"phase": "...", "pct": 0-100, "done": false, "error": null, "pid": N}
Layout: DIR/bin/uv (if needed), DIR/venv, DIR/models/flux2-klein-4b-q8, DIR/ready.json, DIR/install.log
Test hook: env AI_INSTALL_STOP_BEFORE_MODEL=1 (or --stop-before-model) stops before the model download.
"""
import argparse
import json
import math
import os
import platform
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request

MFLUX_VERSION = "0.24.0"
MODEL_NAME = "flux2-klein-4b-q8"
MODEL_KEY = "flux2-klein-4b"
DOWNLOAD_BYTES = 16.0e9   # transformer 7.75 + text encoder 8.05 + vae 0.17 GB (bf16 from HF)
SAVED_BYTES = 8.6e9       # approx size of the q8 copy

ROOT = None
LOG = None
_state = {"phase": "Starting…", "pct": 0, "done": False, "error": None, "pid": os.getpid()}
_children = []


class Fail(Exception):
    pass


# ------------------------------------------------------------------ state / logging

def log(msg):
    line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(os.path.join(ROOT, "install.log"), "a") as f:
            f.write(line)
    except OSError:
        pass


def write_state(**kw):
    _state.update(kw)
    path = os.path.join(ROOT, "install.json")
    fd, tmp = tempfile.mkstemp(dir=ROOT, prefix=".install-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(_state, f)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def read_state():
    try:
        with open(os.path.join(ROOT, "install.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except (OSError, ValueError):
        return False
    # the pid may have been reused by an unrelated process after a crash/reboot: it must still be our installer
    try:
        cmd = subprocess.run(["/bin/ps", "-p", str(int(pid)), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
        if cmd.strip() and "install.py" not in cmd:
            return False
    except Exception:  # noqa: BLE001
        pass
    return True


NEED_FREE_BYTES = 25e9    # ~16 GB download + ~8.6 GB saved copy (the download is deleted afterwards) + the Python packages


def check_disk():
    """refuse to start a ~25 GB install on a disk that cannot hold it (the failure would otherwise be a cryptic exit code)"""
    have = 0
    for d in ("models", "hf", "venv", "python", "uv-cache"):   # space already used by a resumed install counts
        pth = os.path.join(ROOT, d)
        if os.path.isdir(pth):
            have += dir_size(pth)
    free = shutil.disk_usage(ROOT).free
    need = max(3e9, NEED_FREE_BYTES - have)
    if free < need:
        raise Fail("Not enough disk space: AI editing needs about %d GB free and this Mac has %.1f GB free. "
                   "Free some space and try again." % (round(NEED_FREE_BYTES / 1e9), free / 1e9))


def check_network():
    """quick reachability probe so a missing connection gives a clear message"""
    import socket
    last = None
    for host in ("pypi.org", "huggingface.co"):
        try:
            socket.create_connection((host, 443), timeout=8).close()
        except OSError as e:
            last = (host, e)
    if last:
        raise Fail("Can't reach the internet (%s). Check your connection and try again." % last[0])


def log_tail(n=3):
    try:
        with open(os.path.join(ROOT, "install.log")) as f:
            lines = [l.strip() for l in f.readlines()[-30:] if l.strip() and not l.startswith("20")]
        return " / ".join(lines[-n:])[:200]
    except OSError:
        return ""


def dir_size(path):
    total = 0
    for dp, _dn, fn in os.walk(path):
        for n in fn:
            try:
                total += os.lstat(os.path.join(dp, n)).st_size
            except OSError:
                pass
    return total


def kill_children():
    for p in list(_children):
        try:
            if p.poll() is None:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass
    time.sleep(0.5)
    for p in list(_children):
        try:
            if p.poll() is None:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass


# ------------------------------------------------------------------ subprocess helper

def run(cmd, env=None, pct_from=None, pct_to=None, tau=60.0, phase=None, poll=None):
    """Run cmd, log its output, optionally creep the progress from pct_from to pct_to.

    poll(): optional callable returning (pct, phase) from the file system; overrides the creep.
    """
    log("RUN " + " ".join(cmd))
    e = dict(os.environ)
    e.update(env or {})
    e["PYTHONUNBUFFERED"] = "1"
    logf = open(os.path.join(ROOT, "install.log"), "a")
    p = subprocess.Popen(cmd, env=e, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         preexec_fn=os.setsid)
    _children.append(p)
    t0 = time.time()
    try:
        while p.poll() is None:
            time.sleep(1.5)
            if poll is not None:
                try:
                    pct, ph = poll()
                    write_state(pct=int(pct), phase=ph)
                except Exception as ex:  # noqa: BLE001
                    log("poll error: %s" % ex)
            elif pct_from is not None:
                frac = 1 - math.exp(-(time.time() - t0) / tau)
                write_state(pct=int(pct_from + (pct_to - pct_from) * frac), phase=phase or _state["phase"])
    finally:
        logf.close()
        if p in _children:
            _children.remove(p)
    if p.returncode != 0:
        tail = log_tail()
        low = tail.lower()
        if "no space left" in low or "disk full" in low or "os error 28" in low:
            raise Fail("Not enough disk space. Free some space and try again.")
        if any(k in low for k in ("dns error", "connection", "network", "timed out", "resolve")):
            raise Fail("The download failed (network problem). Check your connection and try again.")
        raise Fail("exit code %s from %s%s" % (p.returncode, os.path.basename(cmd[0]), (": " + tail) if tail else ""))


# ------------------------------------------------------------------ steps

def find_uv():
    cands = ["/opt/homebrew/bin/uv", os.path.expanduser("~/.local/bin/uv"), os.path.expanduser("~/.cargo/bin/uv"),
             "/usr/local/bin/uv", os.path.join(ROOT, "bin", "uv")]
    for c in cands:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    w = shutil.which("uv")
    return w


def download_uv():
    arch = platform.machine().lower()
    triple = "aarch64-apple-darwin" if arch in ("arm64", "aarch64") else "x86_64-apple-darwin"
    url = "https://github.com/astral-sh/uv/releases/latest/download/uv-%s.tar.gz" % triple
    log("downloading uv from " + url)
    write_state(phase="Downloading installer tool…", pct=2)
    bindir = os.path.join(ROOT, "bin")
    os.makedirs(bindir, exist_ok=True)
    tmp = os.path.join(bindir, "uv.tar.gz.part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "photo-viewer-installer"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            t0 = time.time()
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                if time.time() - t0 > 600:
                    raise Fail("The installer tool download took too long (check your internet connection)")
        with tarfile.open(tmp) as tf:
            member = None
            for m in tf.getmembers():
                if m.isfile() and os.path.basename(m.name) == "uv":
                    member = m
                    break
            if member is None:
                raise Fail("uv archive had no uv binary")
            src = tf.extractfile(member)
            dest = os.path.join(bindir, "uv")
            with open(dest + ".part", "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(dest + ".part", 0o755)
            os.replace(dest + ".part", dest)
    except Fail:
        raise
    except Exception as e:  # noqa: BLE001
        log("uv download failed: %r" % e)
        raise Fail("Could not download the installer tool (check your internet connection)")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return os.path.join(bindir, "uv")


def venv_python():
    return os.path.join(ROOT, "venv", "bin", "python")


def venv_ok():
    """True when the venv exists and already has the packages (so we can skip step 2)."""
    py = venv_python()
    if not os.path.isfile(py):
        return False
    try:
        r = subprocess.run([py, "-c",
                            "import importlib.metadata as m,cv2,numpy,PIL;"
                            "assert m.version('mflux')=='%s'" % MFLUX_VERSION],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def model_complete(path):
    # mflux writes mflux_model.json last, so its presence means the save finished.
    return os.path.isfile(os.path.join(path, "mflux_model.json"))


def step_env():
    return {"UV_CACHE_DIR": os.path.join(ROOT, "uv-cache"),
            "UV_PYTHON_INSTALL_DIR": os.path.join(ROOT, "python")}


def install(stop_before_model):
    os.makedirs(ROOT, exist_ok=True)
    final_model = os.path.join(ROOT, "models", MODEL_NAME)
    ready = os.path.join(ROOT, "ready.json")

    # Already complete?
    if os.path.isfile(ready) and model_complete(final_model) and venv_ok():
        write_state(phase="Ready", pct=100, done=True, error=None)
        log("already installed")
        return

    write_state(phase="Checking disk space and network…", pct=1, done=False, error=None)
    check_disk()
    check_network()

    # 1. uv
    write_state(phase="Looking for installer tool…", pct=1, done=False, error=None)
    uv = find_uv()
    if not uv:
        uv = download_uv()
    log("uv: " + uv)

    # 2. venv + packages
    if not venv_ok():
        write_state(phase="Setting up Python…", pct=4)
        shutil.rmtree(os.path.join(ROOT, "venv"), ignore_errors=True)
        run([uv, "venv", "--python", "3.11", os.path.join(ROOT, "venv")], env=step_env(),
            pct_from=4, pct_to=9, tau=20, phase="Setting up Python…")
        write_state(phase="Installing AI components…", pct=10)
        run([uv, "pip", "install", "--python", venv_python(), "mflux==" + MFLUX_VERSION,
             "opencv-python-headless", "numpy", "pillow"], env=step_env(),
            pct_from=10, pct_to=28, tau=60, phase="Installing AI components…")
        if not venv_ok():
            raise Fail("AI components did not install correctly")
    else:
        log("venv already OK, skipping step 2")
    write_state(phase="AI components ready", pct=30)
    shutil.rmtree(os.path.join(ROOT, "uv-cache"), ignore_errors=True)

    if stop_before_model:
        log("stopping before model download (test hook)")
        write_state(phase="Stopped before model download (test)", pct=30)
        return

    # 3. model download + 8-bit quantized save
    if not model_complete(final_model):
        hf = os.path.join(ROOT, "hf")
        partial = os.path.join(ROOT, "models", ".saving-" + MODEL_NAME)
        os.makedirs(os.path.join(ROOT, "models"), exist_ok=True)
        shutil.rmtree(partial, ignore_errors=True)   # an interrupted save is unusable; HF downloads resume from hf/
        shutil.rmtree(final_model, ignore_errors=True)
        os.makedirs(hf, exist_ok=True)
        write_state(phase="Downloading AI model…", pct=30)

        def poll():
            got = dir_size(hf)
            saved = dir_size(partial) if os.path.isdir(partial) else 0
            if saved > 50e6:
                f = min(1.0, saved / SAVED_BYTES)
                return 78 + 20 * f, "Optimising AI model for your Mac…"
            if got >= 0.99 * DOWNLOAD_BYTES:
                return 77, "Optimising AI model for your Mac…"
            f = min(1.0, got / DOWNLOAD_BYTES)
            return 30 + 47 * f, "Downloading AI model… %.1f of ~%.0f GB" % (got / 1e9, DOWNLOAD_BYTES / 1e9)

        run([os.path.join(ROOT, "venv", "bin", "mflux-save"), "--model", MODEL_KEY, "--quantize", "8",
             "--path", partial],
            env={"HF_HOME": hf, "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_ENABLE_HF_TRANSFER": "0"},
            poll=poll)
        if not model_complete(partial):
            raise Fail("The AI model did not save correctly")
        os.replace(partial, final_model)
    else:
        log("model already saved, skipping step 3")

    # 4. cleanup + ready marker
    write_state(phase="Cleaning up…", pct=99)
    shutil.rmtree(os.path.join(ROOT, "hf"), ignore_errors=True)
    shutil.rmtree(os.path.join(ROOT, "uv-cache"), ignore_errors=True)
    tmp = ready + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"model": MODEL_NAME, "mflux": MFLUX_VERSION}, f)
    os.replace(tmp, ready)
    write_state(phase="Ready", pct=100, done=True, error=None)
    log("install complete")


# ------------------------------------------------------------------ cancel / main

def cancel():
    st = read_state()
    pid = st.get("pid")
    if pid and pid != os.getpid() and pid_alive(pid):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(int(pid), sig)   # installer is a session/group leader
            except (OSError, ProcessLookupError):
                try:
                    os.kill(int(pid), sig)
                except OSError:
                    pass
            time.sleep(1.0)
            if not pid_alive(pid):
                break
    if not st.get("done"):
        _state.update({k: st.get(k, _state[k]) for k in ("phase", "pct")})
        write_state(error="Cancelled", done=False, pid=0)
    log("cancelled")


def human_error(e):
    msg = str(e)
    if isinstance(e, Fail):
        return msg
    if isinstance(e, OSError) and getattr(e, "errno", None) == 28:
        return "Not enough disk space"
    return "Install failed: %s" % msg[:120]


def main():
    global ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--cancel", action="store_true")
    ap.add_argument("--stop-before-model", action="store_true")
    args = ap.parse_args()
    ROOT = os.path.abspath(os.path.expanduser(args.root))
    os.makedirs(ROOT, exist_ok=True)

    if args.cancel:
        cancel()
        return 0

    st = read_state()
    if st.get("pid") and st["pid"] != os.getpid() and pid_alive(st["pid"]) and not st.get("done") and not st.get("error"):
        print("install already running (pid %s)" % st["pid"])
        return 0

    try:
        os.setsid()          # own process group so --cancel can kill us and all children
    except OSError:
        pass

    def on_term(_sig, _frm):
        kill_children()
        write_state(error="Cancelled", done=False)
        log("terminated by signal")
        os._exit(1)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)

    stop = args.stop_before_model or os.environ.get("AI_INSTALL_STOP_BEFORE_MODEL") == "1"
    write_state(phase="Starting…", pct=0, done=False, error=None)
    try:
        install(stop)
    except Exception as e:  # noqa: BLE001
        import traceback
        log("FAILED: " + traceback.format_exc())
        kill_children()
        write_state(error=human_error(e), done=False)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
