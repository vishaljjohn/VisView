"""Family links that work away from home: Tailscale Funnel (free) gives this computer a public https address
(https://<computer>.<tailnet>.ts.net) and passes requests for /s/… to the phone listener (plugins/phoneimport.py),
which serves family links (plugins/sharing.py). Nothing else is reachable that way: no other path, not your library
browsing, phone backup or the Immich app (those stay on your home network and Tailscale).

Each link chooses: home network only (the default) or also away from home. A link that isn't marked for away from
home answers "only on the home network" to internet visitors, even with the right address. Tailscale marks requests
that came through Funnel (Tailscale-Funnel-Request header; requests passed on from 127.0.0.1 by Tailscale with a
forwarded address outside home and Tailscale networks count too), so the listener knows which ones are from outside.

Turning it on runs `tailscale funnel --bg --yes --set-path /s/ http://127.0.0.1:<port>/s/` (only that path; other
Tailscale Serve settings are left alone). The first time, Tailscale may ask the tailnet's owner to allow Funnel and
HTTPS certificates: the link it prints is shown in Settings. Off: `tailscale funnel --set-path /s/ off`.

GET  /api/shares/public  {tailscale, host, on, port, need, enable_url, error}
POST /api/shares/public/setup {on}  ·  POST /api/shares/public/link {id, on}"""
import ipaddress
import json
import os
import re
import shutil
import subprocess
import threading
import time

CTX = {}
_st = {"at": 0.0, "v": None, "enable_url": None, "error": None}
_fails = {"n": 0, "since": 0.0, "until": 0.0}
LOCK = threading.Lock()


def init(ctx):
    CTX.update(ctx)
    threading.Thread(target=_keep, daemon=True, name="funnel-keep").start()


def _exe():
    if os.environ.get("VV_TAILSCALE"):   # tests: a stand-in for the tailscale command
        return os.environ["VV_TAILSCALE"]
    for exe in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/usr/local/bin/tailscale",
                "/opt/homebrew/bin/tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
        if (os.sep in exe and os.path.exists(exe)) or (os.sep not in exe and shutil.which(exe)):
            return exe
    return None


def _run(args, timeout=20):
    exe = _exe()
    if not exe:
        return 127, ""
    try:
        r = subprocess.run([exe] + args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def _wanted():
    from plugins import sharing
    return bool(sharing._load().get("public_on"))


def _port():
    from plugins import phoneimport as P
    return P.WIFI["port"]


def status(fresh=False):
    """what Settings shows; Tailscale is asked at most every 20 s"""
    if not fresh and time.time() - _st["at"] < 20 and _st["v"]:
        return dict(_st["v"], enable_url=_st["enable_url"], error=_st["error"])
    from plugins import immichapi
    immichapi._ts["at"] = 0
    t = immichapi.tailscale()
    v = {"tailscale": bool(t and t.get("ip")), "installed": bool(_exe()), "host": (t or {}).get("name"), "on": False,
         "port": None, "wanted": _wanted()}
    if v["tailscale"]:
        code, out = _run(["funnel", "status", "--json"], 8)
        try:
            cfg = json.loads(out[out.index("{"):]) if "{" in out else {}
        except ValueError:
            cfg = {}
        for hostport, web in (cfg.get("Web") or {}).items():
            for p, hd in (web.get("Handlers") or {}).items():
                m = re.match(r"http://(?:127\.0\.0\.1|localhost):(\d+)/s/?$", str(hd.get("Proxy") or ""))
                if p.rstrip("/") == "/s" and m and (cfg.get("AllowFunnel") or {}).get(hostport):
                    v.update(on=True, port=int(m.group(1)))
    _st.update(at=time.time(), v=v)
    return dict(v, enable_url=_st["enable_url"], error=_st["error"])


def turn_on():
    """start Funnel for /s/; returns status (with enable_url when Tailscale needs the owner's OK first)"""
    port = _port()
    if not port:
        _st["error"] = "Turn on phone backup in Settings › iPhone first (it runs the listener)."
        return status(True)
    exe = _exe()
    if not exe:
        _st["error"] = "Tailscale isn't installed on this computer."
        return status(True)
    _st.update(error=None, enable_url=None)
    try:
        p = subprocess.Popen([exe, "funnel", "--bg", "--yes", "--set-path", "/s/", "http://127.0.0.1:%d/s/" % port],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except OSError as e:
        _st["error"] = str(e)
        return status(True)
    out, end = [], time.time() + 40

    def reader():
        for line in p.stdout:
            out.append(line)
    th = threading.Thread(target=reader, daemon=True)
    th.start()
    while time.time() < end and p.poll() is None:   # it waits here when the tailnet hasn't allowed Funnel yet
        if re.search(r"https://login\.tailscale\.com/\S+", "".join(out)):
            time.sleep(0.5)
            break
        time.sleep(0.25)
    if p.poll() is None:
        p.kill()
    th.join(2)
    text = "".join(out)
    m = re.search(r"https://login\.tailscale\.com/\S+", text)
    if p.returncode not in (0, None) or m:
        _st["enable_url"] = m.group(0).rstrip(".") if m else None
        if not m:
            _st["error"] = (text.strip().splitlines() or ["Tailscale couldn't turn on Funnel."])[-1][:300]
    return status(True)


def turn_off():
    for args in (["funnel", "--yes", "--set-path", "/s/", "off"], ["funnel", "--https=443", "--set-path", "/s/", "off"]):
        code, out = _run(args)
        if code == 0:
            break
    _st.update(error=None, enable_url=None)
    return status(True)


def _keep():
    """after a restart (or if the listener moved to another port), point Funnel at it again"""
    time.sleep(15)
    while True:
        try:
            if _wanted() and _port():
                s = status(True)
                if s["tailscale"] and (not s["on"] or s["port"] != _port()) and not _st["enable_url"]:
                    turn_on()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(300)


# ------------------------------------------------------------------ on the listener
def from_internet(h):
    """True when this request came through Tailscale Funnel (from the internet)"""
    if h.headers.get("Tailscale-Funnel-Request"):
        return True
    host = h.client_address[0] if h.client_address else ""
    fwd = (h.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    if host in ("127.0.0.1", "::1") and fwd:
        try:
            ip = ipaddress.ip_address(fwd)
        except ValueError:
            return True
        tailnet = ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")
        return not (ip.is_private or ip.is_loopback or tailnet or (ip.version == 6 and ip in ipaddress.ip_network("fd7a:115c:a1e0::/48")))
    return False


def auth_allowed():
    """over the internet, wrong passwords for all links together are limited too (30 in 10 minutes)"""
    return time.time() >= _fails["until"]


def auth_failed():
    with LOCK:
        if time.time() - _fails["since"] > 600:
            _fails.update(n=0, since=time.time())
        _fails["n"] += 1
        if _fails["n"] >= 30:
            _fails.update(n=0, until=time.time() + 600)


def url(token):
    s = status()
    return "https://%s/s/%s" % (s["host"], token) if s.get("on") and s.get("host") else None


# ------------------------------------------------------------------ the app's API
def handle_get(path, q, c):
    if path == "/api/shares/public":
        return status(q.get("fresh", ["0"])[0] == "1")
    return None


def handle_post(path, body, c):
    from plugins import sharing
    if path == "/api/shares/public/setup":
        on = bool(body.get("on"))
        with sharing.LOCK:
            s = sharing._load()
            s["public_on"] = on
            sharing._save(s)
        return turn_on() if on else turn_off()
    if path == "/api/shares/public/link":
        with sharing.LOCK:
            s = sharing._load()
            sh = s["shares"].get(str(body.get("id")))
            if not sh:
                return {"error": "That link no longer exists"}
            sh["public"] = bool(body.get("on"))
            sharing._save(s)
        return sharing.handle_get("/api/shares", {}, c)
    return None
