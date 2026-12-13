"""Locked folder: a PIN on Hidden (the photos in private_files), enforced by the server — in the spirit of Immich's locked
folder. Without a PIN, Hidden works as before (in the Mac app it asks for Touch ID). With one, nothing of a hidden photo
is served — not its thumbnail, preview, original, faces or details, nor the Hidden list — until the PIN is entered;
the unlock lasts 5 minutes after the last request and is kept in a cookie for this app only. Five wrong PINs in a row
make it wait 30 s. The PIN is stored as a salted PBKDF2-SHA256 hash in the library's store (locked.json); the files
themselves stay where they are on the drive (anyone with access to the drive can still open them).

GET  /api/locked                      {pin, unlocked}
POST /api/locked/pin {pin, old}       set or change the PIN (old: the current PIN, when there is one)
POST /api/locked/pin/remove {pin}     remove the PIN (Hidden goes back to Touch ID / open)
POST /api/locked/unlock {pin} · POST /api/locked/lock"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import plugins

CTX = {}
LOCK = threading.Lock()
SESS = {}                 # token -> expiry
IDLE = 5 * 60
FAILS = {"n": 0, "until": 0}
_cache = {"ids": set(), "faces": set(), "t": 0}
COOKIE = "vvlock"
FILE_ROUTES = re.compile(r"^/(?:thumb|preview|original|editsource|playable|editmask|api/file|api/edit/(?:masks|horizon))/(\d+)")


def init(ctx):
    CTX.update(ctx)


def _path():
    return os.path.join(CTX["app"], "locked.json")


_file = {"key": None, "v": {}}


def _load():
    """locked.json, re-read only when it changes (this is asked on every request)"""
    try:
        st = os.stat(_path())
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _file["key"] != key:
        try:
            with open(_path(), encoding="utf-8") as fh:
                _file.update(key=key, v=json.load(fh))
        except (OSError, ValueError):
            return {}
    return _file["v"]


def has_pin():
    return bool(_load().get("hash"))


def _hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()


def _check(pin):
    s = _load()
    if not s.get("hash"):
        return True
    return hmac.compare_digest(_hash(str(pin), s["salt"]), s["hash"])


def _token():
    h = getattr(plugins.REQ, "headers", None)
    for part in ((h.get("Cookie") if h else "") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v
    return None


def unlocked():
    """this request may see hidden photos: no PIN is set, or it carries a fresh unlock"""
    if not has_pin():
        return True
    t = _token()
    now = time.time()
    with LOCK:
        if t and SESS.get(t, 0) > now:
            SESS[t] = now + IDLE   # sliding: stays open while in use
            return True
    return False


def _locked_ids():
    """ids of hidden files (and their faces), refreshed every few seconds"""
    if time.time() - _cache["t"] > 3:
        c = CTX["db"]()
        _cache["ids"] = {r[0] for r in c.execute("SELECT f.id FROM private_files p JOIN files f ON f.path=p.path")}
        _cache["faces"] = {r[0] for r in c.execute(
            "SELECT fa.id FROM faces fa JOIN files f ON f.id=fa.file_id JOIN private_files p ON p.path=f.path")}
        _cache["t"] = time.time()
    return _cache


def blocks(path):
    """True when this GET would show a hidden photo to a request that hasn't unlocked (server.py asks before serving)"""
    if not has_pin() or unlocked():
        return False
    m = FILE_ROUTES.match(path)
    if m:
        return int(m.group(1)) in _locked_ids()["ids"]
    m = re.match(r"^/facethumb/(\d+)", path)
    if m:
        return int(m.group(1)) in _locked_ids()["faces"]
    return False


def handle_get(path, q, c):
    if path == "/api/locked":
        return {"pin": has_pin(), "unlocked": has_pin() and unlocked()}
    return None


def handle_post(path, body, c):
    if not path.startswith("/api/locked"):
        return None
    now = time.time()
    if path in ("/api/locked/unlock", "/api/locked/pin", "/api/locked/pin/remove") and FAILS["until"] > now:
        return {"error": "Too many wrong PINs. Try again in %d s." % (FAILS["until"] - now + 1)}

    def wrong():
        FAILS["n"] += 1
        if FAILS["n"] >= 5:
            FAILS.update(n=0, until=time.time() + 30)
        return {"error": "Wrong PIN"}

    if path == "/api/locked/unlock":
        if not _check(body.get("pin", "")):
            return wrong()
        FAILS["n"] = 0
        t = secrets.token_urlsafe(24)
        with LOCK:
            for k in [k for k, v in SESS.items() if v < now]:
                SESS.pop(k)
            SESS[t] = now + IDLE
        plugins.REQ.cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict" % (COOKIE, t)
        return {"ok": True}
    if path == "/api/locked/lock":
        t = _token()
        with LOCK:
            SESS.pop(t, None)
        plugins.REQ.cookie = "%s=; Path=/; Max-Age=0; SameSite=Strict" % COOKIE
        return {"ok": True}
    if path == "/api/locked/pin":
        pin = str(body.get("pin", ""))
        if not re.fullmatch(r"\d{4,12}", pin):
            return {"error": "The PIN must be 4 to 12 digits"}
        if has_pin() and not _check(body.get("old", "")):
            return wrong()
        salt = secrets.token_hex(16)
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"salt": salt, "hash": _hash(pin, salt), "set": now}, fh)
        os.replace(tmp, _path())
        with LOCK:
            SESS.clear()
        return {"ok": True}
    if path == "/api/locked/pin/remove":
        if not _check(body.get("pin", "")):
            return wrong()
        try:
            os.remove(_path())
        except OSError:
            pass
        return {"ok": True}
    return None
