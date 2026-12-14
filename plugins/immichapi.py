"""Back up with the Immich phone app: VisView answers the part of Immich's server API that the official Immich app
(iPhone and Android, v3.x) uses to log in and back up, so the app's automatic background backup sends photos here.
Away from home, Tailscale (free) connects the phone to this computer privately; Settings › iPhone shows the address.

Written from Immich's published API description (open-api/immich-openapi-specs.json, v3.4.2) and by reading how the
app calls it; no Immich code is used. Served on the phone-backup listener (plugins/phoneimport.py), next to /u/<key>.

How the app decides what is backed up: it syncs the server's list of photos (POST /api/sync/stream, JSON lines) and
counts a photo as backed up when a server photo owned by the same user has the same SHA-1. So every upload is recorded
here with its SHA-1 (store: immich.sqlite) and sent back in that list. Each phone added in Settings is its own user;
its password is the phone's app password shown there (any email). Files land like every phone upload: in the import
folder, checked against everything already in VisView so nothing is stored twice (phoneimport.store_upload).

GET  /.well-known/immich · /api/server/{ping,version,features,config,storage,about,media-types,version-history,version-check}
POST /api/auth/login {email, password} -> token (also a cookie) · /api/auth/logout · /api/auth/validateToken
GET  /api/auth/status · /api/users/me · /api/users/me/preferences
POST /api/sync/stream {types, reset} · GET|POST|DELETE /api/sync/ack
POST /api/assets (multipart: assetData + filename, fileCreatedAt, fileModifiedAt, livePhotoVideoId…)
GET  /api/assets/<id>/thumbnail?size=thumbnail|preview · /api/assets/<id>/original · /api/assets/<id>/video/playback"""
import base64
import calendar
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid

from plugins import phoneimport as P

VERSION = (3, 4, 2)          # the Immich release whose API this follows; the app warns when the server is older
NS = uuid.UUID("6f1c2a52-8f0e-4b8a-9a55-0c1d9b7e4a11")
LOCK = threading.Lock()
_fails = {"n": 0, "until": 0.0}
_ts = {"at": 0.0, "v": None}
VIDEO = {"mov", "mp4", "m4v", "3gp"}
PREFS = {"albums": {"defaultAssetOrder": "desc"}, "cast": {"gCastEnabled": False},
         "download": {"archiveSize": 4294967296, "includeEmbeddedVideos": False},
         "emailNotifications": {"albumInvite": False, "albumUpdate": False, "enabled": False},
         "folders": {"enabled": False, "sidebarWeb": False}, "memories": {"duration": 5, "enabled": False, "sidebarWeb": False},
         "people": {"enabled": False, "sidebarWeb": False, "updateStrategy": "self"},
         "purchase": {"hideBuyButtonUntil": "2100-01-01T00:00:00.000Z", "showSupportBadge": False},
         "ratings": {"enabled": False}, "recentlyAdded": {"sidebarWeb": False},
         "sharedLinks": {"enabled": False, "sidebarWeb": False}, "tags": {"enabled": False, "sidebarWeb": False}}
SCHEMA = """CREATE TABLE IF NOT EXISTS assets (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, owner TEXT, rel TEXT,
  checksum TEXT, name TEXT, type TEXT, created TEXT, modified TEXT, live TEXT, visibility TEXT DEFAULT 'timeline',
  favorite INTEGER DEFAULT 0, added REAL);
CREATE INDEX IF NOT EXISTS assets_sum ON assets (owner, checksum);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, device TEXT, email TEXT, created REAL, last REAL, acks TEXT DEFAULT '{}');"""


def _db():
    c = sqlite3.connect(os.path.join(P.CTX["app"], "immich.sqlite"), timeout=30)
    c.executescript(SCHEMA)
    return c


def _now(t=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t if t is not None else time.time()))


def _ts_parse(s):
    """an ISO time from the app ("2024-07-01T10:20:30.000Z") as seconds, or None"""
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)", str(s or ""))
    return calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)) if m else None


def app_password(did):
    """the phone's password for the Immich app (made once; easy to type: xxxx-xxxx-xxxx)"""
    with P.LOCK:
        s = P._load()
        d = s["devices"].get(did)
        if d is None:
            return None
        if not d.get("app_pw"):
            abc = "abcdefghjkmnpqrstuvwxyz23456789"
            d["app_pw"] = "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(3))
            P._save(s)
        return d["app_pw"]


def user_id(did):
    return str(uuid.uuid5(NS, did))


# ------------------------------------------------------------------ Tailscale
def tailscale():
    """this computer's Tailscale address {ip, name} when Tailscale is running and signed in here; {"state": "NeedsLogin"…}
    when it is installed but not connected; None when it isn't found (cached half a minute)"""
    if time.time() - _ts["at"] < 30:
        return _ts["v"]
    v, cli = None, False
    for exe in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/usr/local/bin/tailscale",
                "/opt/homebrew/bin/tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
        if os.sep in exe and not os.path.exists(exe):
            continue
        if os.sep not in exe and not shutil.which(exe):
            continue
        try:
            out = subprocess.run([exe, "status", "--json"], capture_output=True, timeout=4, text=True)
            st = json.loads(out.stdout or "{}")
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        cli = True
        me = st.get("Self") or {}
        ips = [i for i in me.get("TailscaleIPs") or [] if "." in i]
        if st.get("BackendState") == "Running" and ips:
            v = {"ip": ips[0], "name": (me.get("DNSName") or "").rstrip(".") or None}
        else:
            v = {"state": st.get("BackendState") or "Stopped"}
        break
    if not cli:   # Tailscale without its command-line tool (e.g. a Linux build): look for a 100.64.0.0/10 address
        try:
            out = subprocess.run(["ifconfig"], capture_output=True, timeout=3, text=True).stdout
            for ip in re.findall(r"inet (100\.(\d+)\.\d+\.\d+)", out):
                if 64 <= int(ip[1]) <= 127:
                    v = {"ip": ip[0], "name": None}
                    break
        except (OSError, subprocess.SubprocessError):
            pass
    _ts.update(at=time.time(), v=v)
    return v


def addresses():
    """server addresses to type into the Immich app"""
    if not P.WIFI["srv"]:
        return {}
    port = P.WIFI["port"]
    out = {"home": "http://%s:%d" % (P._lan_ip(), port)}
    t = tailscale()
    if t and t.get("state"):
        out["tailscale_state"] = t["state"]
    elif t:
        out["tailscale"] = "http://%s:%d" % (t["name"] or t["ip"], port)
        out["tailscale_ip"] = "http://%s:%d" % (t["ip"], port)
    return out


# ------------------------------------------------------------------ helpers for the listener
def _json(h, code, body, cookies=()):
    b = b"" if body is None else json.dumps(body).encode()
    h.send_response(code)
    for ck in cookies:
        h.send_header("Set-Cookie", ck)
    if body is not None:
        h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(b)))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    if b:
        h.wfile.write(b)


def _err(h, code, msg):
    return _json(h, code, {"message": msg, "statusCode": code, "error": {401: "Unauthorized", 404: "Not Found"}.get(code, "Error")})


def _body(h, cap=4 << 20):
    try:
        n = int(h.headers.get("Content-Length") or 0)
        return json.loads(h.rfile.read(min(n, cap)) or b"{}") if n else {}
    except (ValueError, TypeError):
        return {}


def _token(h, q):
    t = h.headers.get("x-immich-user-token") or ""
    a = h.headers.get("Authorization") or ""
    if not t and a.lower().startswith("bearer "):
        t = a[7:].strip()
    if not t:
        m = re.search(r"(?:^|;\s*)immich_access_token=([^;]+)", h.headers.get("Cookie") or "")
        t = m.group(1) if m else ""
    return t or (q.get("key") or [""])[0]


def _session(h, q):
    """(session row dict) for a valid token whose phone still exists, else None"""
    t = _token(h, q)
    if not t:
        return None
    key = hashlib.sha256(t.encode()).hexdigest()
    with _db() as c:
        r = c.execute("SELECT device, email, acks, last FROM sessions WHERE token=?", (key,)).fetchone()
        if not r or r[0] not in P._load()["devices"]:
            return None
        if time.time() - (r[3] or 0) > 60:
            c.execute("UPDATE sessions SET last=? WHERE token=?", (time.time(), key))
    return {"key": key, "device": r[0], "email": r[1] or "", "acks": json.loads(r[2] or "{}")}


def _user(s, admin=True):
    d = P._load()["devices"].get(s["device"]) or {}
    t = _now(d.get("added") or 0)
    return {"id": user_id(s["device"]), "email": s["email"] or "phone@visview", "name": d.get("name") or "Phone",
            "avatarColor": "primary", "clusterGroupId": "", "createdAt": t, "deletedAt": None, "isAdmin": admin,
            "license": None, "oauthId": "", "profileChangedAt": t, "profileImagePath": "", "quotaSizeInBytes": None,
            "quotaUsageInBytes": 0, "shouldChangePassword": False, "status": "active", "storageLabel": None, "updatedAt": t}


# ------------------------------------------------------------------ server info (no login needed)
def _public(path):
    v = {"major": VERSION[0], "minor": VERSION[1], "patch": VERSION[2], "prerelease": None, "featureLevel": 0}
    feats = dict.fromkeys(("backups", "configFile", "duplicateDetection", "email", "facialRecognition", "importFaces", "map",
                           "oauth", "oauthAutoLaunch", "ocr", "realtimeTranscoding", "reverseGeocoding", "search", "sidecar",
                           "smartSearch", "trash"), False)
    feats["passwordLogin"] = True
    return {
        "/server/ping": {"res": "pong"},
        "/server/version": v,
        "/server/features": feats,
        "/server/config": {"externalDomain": "", "isInitialized": True, "isOnboarded": True,
                           "loginPageMessage": "VisView: sign in with any email and this phone's app password from VisView › Settings › iPhone.",
                           "maintenanceMode": False, "mapDarkStyleUrl": "", "mapLightStyleUrl": "", "minFaces": 3,
                           "oauthButtonText": "", "publicUsers": False, "trashDays": 30, "userDeleteDelay": 7},
        "/server/about": {"licensed": False, "version": "v%d.%d.%d" % VERSION, "versionUrl": "https://github.com/vishaljjohn/VisView",
                          "repository": "vishaljjohn/VisView", "repositoryUrl": "https://github.com/vishaljjohn/VisView"},
        "/server/media-types": {"image": [".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".webp", ".tif", ".tiff", ".dng", ".avif"],
                                "video": [".mov", ".mp4", ".m4v", ".3gp"], "sidecar": []},
        "/server/version-history": [],
        "/server/version-check": {"checkedAt": _now(), "releaseVersion": "v%d.%d.%d" % VERSION},
    }.get(path)


def _storage():
    try:
        u = shutil.disk_usage(P.dest_dir()[1] if os.path.isdir(P.dest_dir()[1]) else P.CTX["photos"])
    except (OSError, KeyError):
        u = shutil.disk_usage(P.CTX["app"])

    def gb(n):
        return "%.1f GiB" % (n / 2 ** 30)
    return {"diskAvailable": gb(u.free), "diskAvailableRaw": u.free, "diskSize": gb(u.total), "diskSizeRaw": u.total,
            "diskUsagePercentage": round(100.0 * u.used / u.total, 2) if u.total else 0, "diskUse": gb(u.used), "diskUseRaw": u.used}


# ------------------------------------------------------------------ login
def _login(h):
    if time.time() < _fails["until"]:
        return _err(h, 429, "Too many wrong passwords; wait a minute")
    b = _body(h, 65536)
    pw, email = str(b.get("password") or "").strip().lower(), str(b.get("email") or "").strip()[:200]
    did = None
    for k in P._load()["devices"]:
        want = app_password(k) or ""
        if pw and secrets.compare_digest(pw.encode(), want.encode()):
            did = k
    if not did:
        _fails["n"] += 1
        if _fails["n"] >= 8:
            _fails.update(n=0, until=time.time() + 60)
        return _err(h, 401, "Wrong password: use the app password shown in VisView › Settings › iPhone")
    _fails["n"] = 0
    tok = secrets.token_urlsafe(32)
    with _db() as c:
        c.execute("INSERT INTO sessions (token, device, email, created, last) VALUES (?,?,?,?,?)",
                  (hashlib.sha256(tok.encode()).hexdigest(), did, email, time.time(), time.time()))
    s = {"device": did, "email": email}
    u = _user(s)
    age = "; Path=/; Max-Age=34560000; SameSite=Lax"
    return _json(h, 201, {"accessToken": tok, "isAdmin": True, "isOnboarded": True, "name": u["name"], "profileImagePath": "",
                          "shouldChangePassword": False, "userEmail": u["email"], "userId": u["id"]},
                 cookies=("immich_access_token=%s; HttpOnly%s" % (tok, age), "immich_is_authenticated=true" + age,
                          "immich_auth_type=password; HttpOnly" + age))


# ------------------------------------------------------------------ sync
def _asset_json(r, owner):
    seq, aid, rel, checksum, name, typ, created, modified, live, vis, fav = r
    return {"checksum": checksum, "createdAt": created, "deletedAt": None, "duration": None, "fileCreatedAt": created,
            "fileModifiedAt": modified, "height": None, "id": aid, "isEdited": False, "isFavorite": bool(fav), "libraryId": None,
            "livePhotoVideoId": live, "localDateTime": created, "originalFileName": name, "ownerId": owner, "stackId": None,
            "thumbhash": None, "type": typ, "visibility": vis or "timeline", "width": None}


def _sync_stream(h, s):
    b = _body(h, 65536)
    types = set(b.get("types") or [])
    acks = {} if b.get("reset") else s["acks"]
    uid, lines = user_id(s["device"]), []
    me = _user(s)

    def emit(typ, data, ack):
        lines.append(json.dumps({"type": typ, "data": data, "ack": ack}))
    if acks.get("AuthUserV2") is None and "AuthUsersV2" in types:
        emit("AuthUserV2", {"id": uid, "name": me["name"], "email": me["email"], "isAdmin": True, "avatarColor": None,
                            "deletedAt": None, "hasProfileImage": False, "oauthId": None, "pinCode": None,
                            "profileChangedAt": me["profileChangedAt"], "quotaSizeInBytes": None, "quotaUsageInBytes": 0,
                            "storageLabel": None}, "AuthUserV2|1")
    if acks.get("AuthUserV1") is None and "AuthUsersV1" in types:
        emit("AuthUserV1", {"id": uid, "name": me["name"], "email": me["email"], "isAdmin": True, "avatarColor": None,
                            "deletedAt": None, "hasProfileImage": False, "oauthId": None, "pinCode": None,
                            "profileChangedAt": me["profileChangedAt"], "quotaSizeInBytes": None, "quotaUsageInBytes": 0,
                            "storageLabel": None}, "AuthUserV1|1")
    if acks.get("UserV1") is None and "UsersV1" in types:
        emit("UserV1", {"id": uid, "name": me["name"], "email": me["email"], "avatarColor": None, "deletedAt": None,
                        "hasProfileImage": False, "profileChangedAt": me["profileChangedAt"]}, "UserV1|1")
    typ = "AssetV2" if "AssetsV2" in types else "AssetV1" if "AssetsV1" in types else None
    if typ:
        after = int(acks.get(typ) or 0)
        with _db() as c:
            rows = c.execute("SELECT seq, id, rel, checksum, name, type, created, modified, live, visibility, favorite FROM assets "
                             "WHERE owner=? AND seq>? ORDER BY seq", (s["device"], after)).fetchall()
        for r in rows:
            d = _asset_json(r, uid)
            if typ == "AssetV1":
                d.pop("isEdited", None)
            emit(typ, d, "%s|%d" % (typ, r[0]))
    emit("SyncCompleteV1", {}, "SyncCompleteV1|%d" % int(time.time()))
    out = ("\n".join(lines) + "\n").encode()
    h.send_response(200)
    h.send_header("Content-Type", "application/jsonlines+json")
    h.send_header("Content-Length", str(len(out)))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(out)


def _ack(h, s, method):
    acks = dict(s["acks"])
    if method == "GET":
        return _json(h, 200, [{"type": k, "ack": "%s|%s" % (k, v)} for k, v in acks.items()])
    b = _body(h, 1 << 20)
    if method == "DELETE":
        kinds = b.get("types")
        acks = {} if not kinds else {k: v for k, v in acks.items() if k not in kinds}
    else:
        for a in b.get("acks") or []:
            parts = str(a).split("|")
            if len(parts) >= 2 and re.match(r"^[A-Za-z0-9]+$", parts[0]):
                acks[parts[0]] = parts[1]
    with _db() as c:
        c.execute("UPDATE sessions SET acks=? WHERE token=?", (json.dumps(acks), s["key"]))
    return _json(h, 204, None)


# ------------------------------------------------------------------ upload
def _multipart(h, n, boundary, tmp):
    """read a multipart/form-data body of n bytes: form fields -> dict, the file part (assetData) streamed into tmp;
    returns (fields, file name, size, sha1, sha256)"""
    marker = b"\r\n--" + boundary
    left, buf = n, b""

    def fill():
        nonlocal left, buf
        if left <= 0:
            return False
        b = h.rfile.read(min(1 << 20, left))
        if not b:
            raise IOError("upload interrupted")
        left -= len(b)
        buf += b
        return True
    while (b"--" + boundary) not in buf:
        if not fill():
            raise ValueError("not multipart")
    buf = b"\r\n" + buf[buf.index(b"--" + boundary):]     # so the first boundary looks like the others
    fields, fname, size, s1, s2 = {}, None, 0, hashlib.sha1(), hashlib.sha256()
    while True:
        while marker not in buf[:len(marker) + 4] and fill():
            pass
        buf = buf[buf.index(marker) + len(marker):]
        while len(buf) < 2 and fill():
            pass
        if buf[:2] == b"--":
            return fields, fname, size, s1.digest(), s2.hexdigest()
        while b"\r\n\r\n" not in buf:
            if not fill():
                raise ValueError("bad part")
        head, buf = buf.split(b"\r\n\r\n", 1)
        head = head.decode("utf-8", "replace")
        name = (re.search(r'name="([^"]*)"', head) or [None, ""])[1]
        is_file = 'filename="' in head
        if is_file:
            fname = (re.search(r'filename="([^"]*)"', head) or [None, ""])[1]
        val = bytearray()
        with (open(tmp, "wb") if is_file else open(os.devnull, "wb")) as out:
            while True:
                i = buf.find(marker)
                if i >= 0:
                    chunk, buf = buf[:i], buf[i:]
                else:
                    keep = len(marker) + 1
                    chunk, buf = buf[:-keep] if len(buf) > keep else b"", buf[-keep:] if len(buf) > keep else buf
                if chunk:
                    if is_file:
                        out.write(chunk)
                        s1.update(chunk)
                        s2.update(chunk)
                        size += len(chunk)
                    elif len(val) < (1 << 20):
                        val += chunk
                if i >= 0:
                    break
                if not fill():
                    raise IOError("upload interrupted")
        if not is_file:
            fields[name] = val.decode("utf-8", "replace")


def _upload(h, s):
    m = re.search(r"boundary=\"?([^\";]+)", h.headers.get("Content-Type") or "")
    try:
        n = int(h.headers.get("Content-Length") or -1)
    except ValueError:
        n = -1
    if not m or n <= 0 or n > P.MAX_BYTES:
        return _err(h, 400, "expected a multipart upload with a length")
    d = os.path.join(P.CTX["app"], "data")
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".immich-", dir=d)
    os.close(fd)
    try:
        fields, fname, size, sha1, sha256 = _multipart(h, n, m.group(1).encode(), tmp)
        name = P._safe_name(fields.get("filename") or fname or "photo.jpg")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if not size or ext not in P.EXTS:
            os.remove(tmp)
            return _err(h, 400, "not a photo or video")
        checksum = base64.b64encode(sha1).decode()
        with LOCK:
            with _db() as c:
                r = c.execute("SELECT id FROM assets WHERE owner=? AND checksum=?", (s["device"], checksum)).fetchone()
            if r:
                os.remove(tmp)
                return _json(h, 200, {"id": r[0], "status": "duplicate"})
            created = fields.get("fileCreatedAt") or _now()
            when = _ts_parse(created) or _ts_parse(fields.get("fileModifiedAt")) or time.time()
            status, rel = P.store_upload(tmp, name, when, sha256, device=s["device"], size=size)
            aid, live = str(uuid.uuid4()), (fields.get("livePhotoVideoId") or None)
            with _db() as c:
                c.execute("INSERT INTO assets (id, owner, rel, checksum, name, type, created, modified, live, visibility, favorite, added) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (aid, s["device"], rel, checksum, name, "VIDEO" if ext in VIDEO else "IMAGE", created,
                           fields.get("fileModifiedAt") or created, live, fields.get("visibility") or "timeline",
                           1 if fields.get("isFavorite") == "true" else 0, time.time()))
                if live:   # the video half of a Live Photo: hidden from the timeline, as Immich does (sent again so the app updates)
                    row = c.execute("SELECT id, owner, rel, checksum, name, type, created, modified, live, favorite, added FROM assets "
                                    "WHERE id=? AND owner=?", (live, s["device"])).fetchone()
                    if row:
                        c.execute("DELETE FROM assets WHERE id=?", (live,))
                        c.execute("INSERT INTO assets (id, owner, rel, checksum, name, type, created, modified, live, visibility, favorite, added) "
                                  "VALUES (?,?,?,?,?,?,?,?,?,'hidden',?,?)", row)
        return _json(h, 201, {"id": aid, "status": "created"})
    except (IOError, ValueError) as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        return _err(h, 400, str(e))


def _file(h, s, aid, what):
    with _db() as c:
        r = c.execute("SELECT rel, type FROM assets WHERE id=? AND owner=?", (aid, s["device"])).fetchone()
    if not r:
        return _err(h, 404, "not found")
    from plugins import sharing
    fid = None
    try:
        row = P.CTX["db"]().execute("SELECT id FROM files WHERE path=?", (r[0],)).fetchone()
        fid = row[0] if row else None
    except Exception:  # noqa: BLE001
        pass
    if fid:
        return sharing._relay(h, what, fid)
    if what != "original" and r[1] == "VIDEO":
        return _err(h, 404, "not ready yet")
    try:   # not indexed yet: the file itself (the phone can show it), streamed
        p = P.CTX["safe_path"](r[0]) if P.CTX.get("safe_path") else os.path.join(P.CTX["photos"], r[0])
        fh = open(p, "rb")
    except OSError:
        return _err(h, 404, "not found")
    with fh:
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Length", str(os.fstat(fh.fileno()).st_size))
        h.end_headers()
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.wfile.write(chunk)


# ------------------------------------------------------------------ entry point from the listener
def handle(h, method):
    """answer /.well-known/immich and /api/… on the phone listener"""
    u = urllib.parse.urlsplit(h.path)
    path, q = u.path, urllib.parse.parse_qs(u.query)
    try:
        if path == "/.well-known/immich":
            return _json(h, 200, {"api": {"endpoint": "/api"}})
        if not path.startswith("/api/"):
            return _err(h, 404, "not found")
        p = path[4:].rstrip("/")
        pub = _public(p) if method == "GET" else None
        if pub is not None:
            return _json(h, 200, pub)
        if p == "/auth/login" and method == "POST":
            return _login(h)
        s = _session(h, q)
        if p == "/auth/validateToken" and method == "POST":
            return _json(h, 200, {"authStatus": bool(s)})
        if not s:
            return _err(h, 401, "Authentication required")
        if p == "/auth/logout" and method == "POST":
            with _db() as c:
                c.execute("DELETE FROM sessions WHERE token=?", (s["key"],))
            return _json(h, 200, {"successful": True, "redirectUri": "/auth/login?autoLaunch=0"})
        if p == "/auth/status":
            return _json(h, 200, {"isElevated": False, "password": True, "pinCode": False})
        if p == "/users/me" and method == "GET":
            return _json(h, 200, _user(s))
        if p == "/users/me/preferences" and method in ("GET", "PUT"):
            return _json(h, 200, PREFS)
        if p == "/server/storage":
            return _json(h, 200, _storage())
        if p == "/sync/stream" and method == "POST":
            return _sync_stream(h, s)
        if p == "/sync/ack":
            return _ack(h, s, method)
        if p == "/assets" and method == "POST":
            return _upload(h, s)
        m = re.match(r"^/assets/([0-9a-f-]{36})/(thumbnail|original|video/playback)$", p)
        if m and method == "GET":
            size = (q.get("size") or ["thumbnail"])[0]
            what = {"thumbnail": "thumb" if size == "thumbnail" else "preview", "original": "original"}.get(m.group(2), "original")
            return _file(h, s, m.group(1), what)
        return _err(h, 404, "Not available in VisView")
    except (BrokenPipeError, ConnectionResetError):
        return None
