"""Photos from your phone into the library, set up in Settings → iPhone.

1. Cable (Mac app): when an iPhone is connected and unlocked, the Mac app copies new photos and videos (originals: HEIC,
   Live Photo videos, ProRAW…) into the import folder. It asks this plugin which files it already has (the ledger).
2. Phone backup over Wi-Fi (Mac, Windows, Linux), in the spirit of Immich's mobile backup but with no account, server
   or phone app: add a phone once (it gets its own private link, shown as a QR code; add the page to the home screen),
   then open it and pick photos — select them all each time if you like: the phone first asks which ones VisView
   already has (its own list, plus any photo of the same name and size anywhere in the library) and sends only the
   rest, one by one, retrying failures. Every file is also checked by its SHA-256 against what came before AND against
   the library's photos of the same size, so nothing is ever stored twice. Optional: put them in an album. The listener
   runs while VisView runs and backup is on; only your home network can reach it, and only with a phone's key.
   Remove a phone and its link stops working. Plain HTTP on your own network.

Files go to <library>/<folder>/<year>/<name> (folder "iPhone" unless you change it). Nothing on the phone is changed or
deleted. After an import the library is scanned for new files as usual. Ledger: store/phone-import.json.

GET  /api/phone                         {folder, imported, last, wifi: {on}, devices: [{id, name, url, count, bytes, last}]}
POST /api/phone/settings {folder}
POST /api/phone/wifi {on}                       Wi-Fi backup on/off (remembered; starts with the app)
POST /api/phone/devices/add {name}              a new phone and its private link
POST /api/phone/devices/remove {id}
POST /api/phone/ledger {keys: [...]}            which device keys are already imported (the Mac app's cable import)
POST /api/phone/imported {keys: [...], files: [...]}  record a cable import; starts a scan
On the phone's link (/u/<key>): GET page · GET info · POST check {files: [{n, s, m}]} · POST file?name&mtime&album
  · GET lib/… browse the library (plugins/sharing.py). The same listener serves family-sharing links (/s/<token>/…)
  and the Immich phone app's server API (/api/…, plugins/immichapi.py: automatic background backup, also away from home
  through Tailscale)."""
import hashlib
import http.server
import json
import os
import re
import secrets
import socket
import socketserver
import tempfile
import threading
import time
import urllib.parse

CTX = {}
LOCK = threading.Lock()
WIFI = {"srv": None, "port": None, "ip": None}
EXTS = {"jpg", "jpeg", "heic", "heif", "png", "gif", "webp", "tif", "tiff", "dng", "avif", "mov", "mp4", "m4v", "3gp"}
MAX_BYTES = 8 << 30
_scan_timer = [None]


def init(ctx):
    CTX.update(ctx)
    s = _load()
    if s.get("wifi_on") and s["devices"]:
        try:
            wifi_on()
        except OSError as e:
            print("phone backup:", e)


def _state_path():
    return os.path.join(CTX["app"], "phone-import.json")


def _load():
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            s = json.load(fh)
    except (OSError, ValueError):
        s = {}
    s.setdefault("folder", "iPhone")
    s.setdefault("sha", {})        # sha256 -> library path
    s.setdefault("keys", {})       # cable import: device file key -> library path
    s.setdefault("last", None)
    s.setdefault("devices", {})    # id -> {name, token, added, last, count, bytes}
    s.setdefault("wkeys", {})      # phone upload: "name|size|mtime" -> library path
    s.setdefault("wifi_on", False)
    return s


def _save(s):
    tmp = _state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(s, fh)
    os.replace(tmp, _state_path())


def _clean_folder(f):
    f = (f or "").strip().strip("/\\")
    parts = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", p).strip(" .") for p in re.split(r"[/\\]+", f)]
    parts = [p for p in parts if p and p not in (".", "..")]
    return "/".join(parts)[:120] or "iPhone"


def dest_dir(year=None):
    s = _load()
    rel = s["folder"] + ("/%d" % year if year else "")
    return rel, os.path.join(CTX["photos"], *rel.split("/"))


def _queue_scan(delay=20):
    """scan once the uploads have stopped for a moment (a phone sends files one by one)"""
    if _scan_timer[0]:
        _scan_timer[0].cancel()
    start = CTX.get("start_scan")
    if not start:
        return
    t = threading.Timer(delay, lambda: start("all", queue=True))
    t.daemon = True
    t.start()
    _scan_timer[0] = t


def _safe_name(name):
    name = os.path.basename((name or "").replace("\\", "/"))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:150] or "photo.jpg"


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _in_library(size, sha=None, name=None):
    """a library photo with these bytes (same size, then same SHA-256), or with this name and size; its path or None"""
    try:
        c = CTX["db"]()
        rows = [r[0] for r in c.execute("SELECT path FROM files WHERE size=? LIMIT 50", (size,))]
    except Exception:  # noqa: BLE001
        return None
    if name:
        low = name.lower()
        for p in rows:
            if p.rsplit("/", 1)[-1].lower() == low:
                return p
    if sha:
        for p in rows:
            try:
                if _sha(CTX["safe_path"](p) if CTX.get("safe_path") else os.path.join(CTX["photos"], p)) == sha:
                    return p
            except Exception:  # noqa: BLE001
                continue
    return None


_VIDEO = {".mov", ".mp4", ".m4v", ".3gp", ".avi", ".mkv", ".webm", ".mts"}


def _shot_stem(name):
    """IMG_1234.HEIC, IMG_1234_Original.jpeg, IMG_1234 (2).JPG and IMG_1234(1).jpg are all img_1234 (cleanup._shot_stem)"""
    import cleanup
    return cleanup._shot_stem(name)


def _tiny_of(path):
    """16x16 grey thumbnail of a photo file, like the scan's file_tiny (Pillow, or the Mac's sips), or None"""
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as im:
            return list(ImageOps.exif_transpose(im).convert("L").resize((16, 16)).tobytes())
    except Exception:  # noqa: BLE001
        pass
    import subprocess
    import struct
    out = path + ".tiny.bmp"
    try:
        subprocess.run(["sips", "-z", "16", "16", "-s", "format", "bmp", path, "--out", out], capture_output=True, timeout=30, check=True)
        with open(out, "rb") as fh:
            b = fh.read()
        off, w, h, bpp = struct.unpack_from("<I", b, 10)[0], *struct.unpack_from("<ii", b, 18), struct.unpack_from("<H", b, 28)[0]
        if w != 16 or abs(h) != 16 or bpp not in (24, 32):
            return None
        step, row = bpp // 8, ((16 * bpp // 8) + 3) & ~3
        px = []
        for y in (range(15, -1, -1) if h > 0 else range(16)):   # BMP rows run bottom-up unless the height is negative
            for x in range(16):
                p = off + y * row + x * step
                bl, gr, rd = b[p], b[p + 1], b[p + 2]
                px.append(int(0.299 * rd + 0.587 * gr + 0.114 * bl))
        return px
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


def _same_shot(name, when, path=None):
    """a library photo that is the same shot in another file (a Google Photos or AirDrop copy, a JPG of a HEIC...):
    the same name, the same kind (photo or video) and taken at the same moment (to the second, or a whole number of
    quarter hours apart: the same moment in another time zone), and the same picture (photos: their 16x16 grey thumbnails
    match, see cleanup.picture_gap; Google's export gives different photos one name and time). Videos, or when the
    picture can't be read: never (an identical copy is still caught by its bytes, and Clean up finds the rest).
    Phones reuse IMG_ numbers and a Live Photo's video has its photo's name. Its path or None."""
    stem = _shot_stem(name or "")
    if len(stem) < 4 or not when or when <= 0:
        return None
    vid = os.path.splitext(name)[1].lower() in _VIDEO
    if vid or not path:
        return None
    try:
        import cleanup
    except ImportError:
        return None
    mine = None
    try:
        c = CTX["db"]()
        rows = c.execute("SELECT path, taken, kind FROM files WHERE status='ok' AND taken BETWEEN ? AND ?",
                         (when - 14 * 3600 - 5, when + 14 * 3600 + 5)).fetchall()
    except Exception:  # noqa: BLE001
        return None
    for lib_path, taken, kind in rows:
        if (kind == "video") != vid or _shot_stem(lib_path) != stem:
            continue
        off = abs(float(taken) - when) % 900
        if min(off, 900 - off) > 2:
            continue
        try:
            r = c.execute("SELECT t.g FROM file_tiny t JOIN files f ON f.id=t.file_id WHERE f.path=?", (lib_path,)).fetchone()
        except Exception:  # noqa: BLE001
            r = None
        if r:
            mine = mine or _tiny_of(path)
            if mine and cleanup.picture_gap(mine, r[0], turns=True) <= cleanup.SAME_PICTURE:
                return lib_path
    return None


def _wkey(name, size, mtime):
    return "%s|%d|%d" % (name.lower(), int(size), int(float(mtime or 0)))


def _album_add(name, rel):
    name = (name or "").strip()[:100]
    if not name or not CTX.get("db"):
        return
    try:
        c = CTX["db"]()
        r = c.execute("SELECT id FROM albums WHERE name=? ORDER BY id LIMIT 1", (name,)).fetchone()
        aid = r[0] if r else c.execute("INSERT INTO albums (name, created) VALUES (?,?)", (name, time.time())).lastrowid
        c.execute("INSERT OR IGNORE INTO album_items (album_id, path, added) VALUES (?,?,?)", (aid, rel, time.time()))
        c.commit()   # outside a web request: nothing else commits this
    except Exception as e:  # noqa: BLE001
        print("phone backup: album:", e)


def store_upload(tmp_path, name, mtime, sha, device=None, album=None, size=0):
    """move an uploaded file into the import folder; returns (status, library path)"""
    with LOCK:
        s = _load()
        known = s["sha"].get(sha) or _in_library(size or os.path.getsize(tmp_path), sha=sha) or _same_shot(name, mtime, tmp_path)
        if known:
            os.remove(tmp_path)
            if device in s["devices"]:
                s["wkeys"][_wkey(name, size, mtime)] = known
                _save(s)
            _album_add(album, known)
            return "already", known
        year = time.localtime(mtime).tm_year if mtime and mtime > 0 else time.localtime().tm_year
        rel_dir, d = dest_dir(year)
        os.makedirs(d, exist_ok=True)
        name = _safe_name(name)
        stem, ext = os.path.splitext(name)
        dst, n = os.path.join(d, name), 1
        while os.path.exists(dst):
            n += 1
            dst = os.path.join(d, "%s (%d)%s" % (stem, n, ext))
        os.replace(tmp_path, dst)
        if mtime and mtime > 0:
            try:
                os.utime(dst, (mtime, mtime))
            except OSError:
                pass
        rel = rel_dir + "/" + os.path.basename(dst)
        s["sha"][sha] = rel
        s["last"] = time.time()
        if device in s["devices"]:
            d = s["devices"][device]
            s["wkeys"][_wkey(name, size, mtime)] = rel
            d.update(last=time.time(), count=d.get("count", 0) + 1, bytes=d.get("bytes", 0) + (size or 0))
        _save(s)
    _album_add(album, rel)
    _queue_scan()
    return "saved", rel


# ------------------------------------------------------------------ Wi-Fi listener
PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="VisView backup">
<meta name="theme-color" content="#111"><title>VisView backup</title><style>
body{font:17px -apple-system,system-ui,sans-serif;margin:0;padding:22px;background:#111;color:#eee;text-align:center}
h1{font-size:22px;font-weight:600;margin:6px 0}.sub{color:#9a9a9a;font-size:15px}
label.go{display:block;margin:20px auto 10px;max-width:420px;padding:17px;border-radius:14px;background:#4a8cff;color:#fff;font-weight:600}
input[type=file]{display:none}.opt{margin:8px auto;max-width:420px;text-align:left;font-size:15px;color:#bbb}
.opt input{width:100%;box-sizing:border-box;margin-top:4px;padding:10px;border-radius:10px;border:1px solid #333;background:#1c1c1c;color:#eee;font-size:16px}
#st{margin-top:16px;line-height:1.6;font-size:15px;color:#ccc}.bar{height:8px;background:#333;border-radius:4px;overflow:hidden;margin:12px auto;max-width:420px}
.bar i{display:block;height:100%;width:0;background:#4a8cff;transition:width .2s}button{font:inherit;padding:10px 18px;border-radius:10px;border:0;background:#333;color:#eee;margin-top:8px}
.ok{color:#5fd38d;font-weight:600}.bad{color:#ff7b7b}small{color:#888;display:block;margin-top:22px;line-height:1.5}</style></head><body>
<h1>Back up to VisView</h1><div class="sub" id="who">…</div>
<label class="go">Choose photos &amp; videos<input id="f" type="file" multiple accept="image/*,video/*"></label>
<div class="opt">Add to an album (optional)<input id="alb" list="albs" placeholder="e.g. Summer trip" autocomplete="off"><datalist id="albs"></datalist></div>
<div class="bar"><i id="b"></i></div><div id="st"></div><div id="again"></div>
<p><a href="" id="lib" style="color:#8ab4ff">Browse your photos ›</a></p>
<small>Select everything you like, even all of your photos: ones already in VisView are recognised and skipped before anything is sent.
Keep this page open (and the screen on) until it says Done. Tip: Share › Add to Home Screen keeps this page one tap away.
Nothing on your phone is changed.</small>
<script>
const B=location.pathname.replace(/\\/$/,''),$=id=>document.getElementById(id),st=$('st'),bar=$('b'),alb=$('alb');$('lib').href=B+'/lib';
alb.value=localStorage.getItem('vvAlbum')||'';alb.onchange=()=>localStorage.setItem('vvAlbum',alb.value);
const mb=b=>b>=1e9?(b/1e9).toFixed(1)+' GB':(b/1e6).toFixed(b<1e7?1:0)+' MB',sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function info(){try{const j=await (await fetch(B+'/info')).json();$('who').textContent=`${j.name} · ${j.count} backed up`+(j.last?` · last ${new Date(j.last*1000).toLocaleDateString()}`:'');
 $('albs').innerHTML=(j.albums||[]).map(a=>`<option value="${a.replace(/[&<>"]/g,'')}">`).join('');}catch(e){$('who').textContent='VisView is not reachable: is it running on your computer, with phone backup on?';}}
info();let busy=false;window.onbeforeunload=e=>{if(busy){e.preventDefault();return '';}};
async function run(files){busy=true;$('again').innerHTML='';const t0=Date.now();let saved=0,skip=0,failed=[];
 st.textContent=`Checking ${files.length} with VisView…`;let have=new Set();
 for(let i=0;i<files.length;i+=500){const part=files.slice(i,i+500);try{const j=await (await fetch(B+'/check',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({files:part.map(x=>({n:x.name,s:x.size,m:x.lastModified/1000}))})})).json();(j.have||[]).forEach(k=>have.add(i+k));}catch(e){}}
 const todo=files.filter((x,i)=>!have.has(i));skip=files.length-todo.length;const total=todo.reduce((a,x)=>a+x.size,0)||1;let sent=0;
 for(let k=0;k<todo.length;k++){const x=todo[k];let ok=false;
  for(let a=0;a<4&&!ok;a++){if(a)await sleep([0,2e3,6e3,15e3][a]);
   const el=(Date.now()-t0)/1e3,sp=sent/Math.max(el,.5),eta=sp>0?(total-sent)/sp:0;
   st.innerHTML=`Sending ${k+1} of ${todo.length}${skip?` (${skip} already in VisView)`:''}<br>${mb(sent)} of ${mb(total)}`+(sent?` · ${mb(sp)}/s · about ${eta<90?Math.ceil(eta)+' s':Math.ceil(eta/60)+' min'} left`:'')+(a?`<br>retrying (${a})…`:'');
   try{const r=await fetch(B+'/file?name='+encodeURIComponent(x.name)+'&mtime='+(x.lastModified/1000)+'&album='+encodeURIComponent(alb.value.trim()),{method:'POST',body:x});
    const j=await r.json();if(j.status==='saved'){saved++;ok=true;}else if(j.status==='already'){skip++;ok=true;}else if(r.status===400){break;}}catch(e){}}
  if(!ok)failed.push(x);sent+=x.size;bar.style.width=(100*sent/total)+'%';}
 bar.style.width='100%';busy=false;
 st.innerHTML=(failed.length?`<span class="bad">Done, but ${failed.length} couldn't be sent.</span>`:`<span class="ok">Done ✓</span>`)+`<br>${saved} new`+(skip?`, ${skip} already in VisView`:'')+'.'+
  (failed.length?'':`<br>All ${files.length} are safely in VisView: you can delete them from your phone if you need the space.`);
 if(failed.length){$('again').innerHTML='<button id="rt">Try the failed ones again</button>';$('rt').onclick=()=>run(failed);}
 info();}
$('f').onchange=()=>{const files=[...$('f').files];$('f').value='';if(files.length)run(files);};
</script></body></html>"""


def _lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))   # picks the network interface; nothing is sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "VisView"

    def log_message(self, *a):
        pass

    def _device(self):
        """(device id or None, path parts): the key in /u/<key>/… must be one of the phones added in Settings"""
        parts = urllib.parse.urlsplit(self.path).path.strip("/").split("/")
        if len(parts) < 2 or parts[0] != "u":
            return None, parts
        for did, d in _load()["devices"].items():
            if secrets.compare_digest(parts[1].encode(), str(d.get("token", "")).encode()):
                return did, parts
        return None, parts

    _cookie = None

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        if self._cookie:   # a family link's password was right (plugins/sharing.py)
            self.send_header("Set-Cookie", self._cookie)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")   # links carry their key: never pass it on to other sites
        self.send_header("X-Robots-Tag", "noindex")
        self.end_headers()
        self.wfile.write(b)

    def _immich(self):
        p = urllib.parse.urlsplit(self.path).path
        return p.startswith("/api/") or p == "/.well-known/immich"

    def _outside_blocked(self):
        """from the internet (Tailscale Funnel) only family links (/s/…) answer (plugins/publiclinks.py)"""
        from plugins import publiclinks
        if publiclinks.from_internet(self) and not urllib.parse.urlsplit(self.path).path.startswith("/s/"):
            self._send(404, b"Not found", "text/plain")
            return True
        return False

    def do_PUT(self):
        if self._outside_blocked():
            return None
        from plugins import immichapi
        return immichapi.handle(self, "PUT") if self._immich() else self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if self._outside_blocked():
            return None
        from plugins import immichapi
        return immichapi.handle(self, "DELETE") if self._immich() else self._send(404, {"error": "not found"})

    def do_GET(self):
        if self._outside_blocked():
            return None
        if self._immich():   # the Immich phone app (plugins/immichapi.py)
            from plugins import immichapi
            return immichapi.handle(self, "GET")
        did, parts = self._device()
        u = urllib.parse.urlsplit(self.path)
        from plugins import sharing
        try:
            if parts and parts[0] == "s":
                return sharing.lan_share(self, parts, urllib.parse.parse_qs(u.query))
            if did and parts[2:3] == ["lib"]:
                return sharing.lan_library(self, did, parts[3:], urllib.parse.parse_qs(u.query))
        except (BrokenPipeError, ConnectionResetError):
            return
        if not did or parts[2:] not in ([], ["info"]):
            return self._send(404, b"Not found", "text/plain")
        if parts[2:] == ["info"]:
            d = _load()["devices"][did]
            albums = []
            try:
                albums = [r[0] for r in CTX["db"]().execute("SELECT name FROM albums WHERE name IS NOT NULL ORDER BY created DESC LIMIT 200")]
            except Exception:  # noqa: BLE001
                pass
            return self._send(200, {"name": d.get("name"), "count": d.get("count", 0), "last": d.get("last"), "albums": albums})
        self._send(200, PAGE.encode(), "text/html; charset=utf-8")

    def _check(self, did):
        """which of the phone's files VisView already has: [index, …] (by name, size and date; or name and size in the library)"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            files = json.loads(self.rfile.read(min(n, 8 << 20)) or b"{}").get("files") or []
        except (ValueError, AttributeError):
            return self._send(400, {"error": "bad request"})
        s = _load()
        have = []
        for i, x in enumerate(files[:5000]):
            try:
                name, size, mt = _safe_name(str(x.get("n"))), int(x.get("s")), float(x.get("m") or 0)
            except (TypeError, ValueError, AttributeError):
                continue
            if _wkey(name, size, mt) in s["wkeys"] or _in_library(size, name=name):
                have.append(i)
        return self._send(200, {"have": have})

    def do_POST(self):
        if self._outside_blocked():
            return None
        if self._immich():
            from plugins import immichapi
            return immichapi.handle(self, "POST")
        did, parts = self._device()
        if parts and parts[0] == "s":   # a family link's password
            from plugins import sharing
            n = int(self.headers.get("Content-Length") or 0)
            return sharing.lan_share(self, parts, {}, post_body=self.rfile.read(min(n, 4096)))
        if not did or parts[2:] not in (["file"], ["check"]):
            return self._send(404, {"error": "not found"})
        if parts[2:] == ["check"]:
            return self._check(did)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        name = _safe_name((q.get("name") or [""])[0])
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        try:
            n = int(self.headers.get("Content-Length") or -1)
            mtime = float((q.get("mtime") or ["0"])[0])
        except ValueError:
            return self._send(400, {"error": "bad request"})
        if ext not in EXTS or n <= 0 or n > MAX_BYTES:
            return self._send(400, {"status": "refused", "error": "not a photo or video"})
        d = os.path.join(CTX["app"], "data")
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".upload-", dir=d)
        h, left = hashlib.sha256(), n
        try:
            with os.fdopen(fd, "wb") as fh:
                while left > 0:
                    b = self.rfile.read(min(1 << 20, left))
                    if not b:
                        raise IOError("upload interrupted")
                    fh.write(b)
                    h.update(b)
                    left -= len(b)
            status, rel = store_upload(tmp, name, mtime, h.hexdigest(), device=did, album=(q.get("album") or [""])[0], size=n)
            self._send(200, {"status": status, "path": rel})
        except Exception as e:  # noqa: BLE001
            if os.path.exists(tmp):
                os.remove(tmp)
            self._send(500, {"status": "failed", "error": str(e)})


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def wifi_on():
    if WIFI["srv"]:
        return
    srv = None
    s = _load()
    for port in [p for p in (s.get("port"), 8770, 8771, 8772, 0) if p is not None]:   # the same port as last time when free, so saved links keep working
        try:
            srv = _Server(("0.0.0.0", port), _Handler)
            break
        except OSError:
            continue
    if not srv:
        raise OSError("no free port for Wi-Fi upload")
    WIFI.update(srv=srv, port=srv.server_address[1], ip=_lan_ip())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if s.get("port") != WIFI["port"] and srv.server_address[1]:
        with LOCK:
            s = _load()
            s["port"] = WIFI["port"]
            _save(s)


def wifi_off():
    srv = WIFI["srv"]
    WIFI.update(srv=None, port=None)
    if srv:
        threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()


def _url(token):
    if not WIFI["srv"]:
        return None
    WIFI["ip"] = _lan_ip()   # the computer may have moved to another network
    return "http://%s:%d/u/%s" % (WIFI["ip"], WIFI["port"], token)


def status():
    s = _load()
    from plugins import immichapi
    devs = [{"id": k, "name": d.get("name"), "url": _url(d.get("token")), "count": d.get("count", 0), "bytes": d.get("bytes", 0),
             "last": d.get("last"), "added": d.get("added"), "app_password": immichapi.app_password(k)}
            for k, d in sorted(s["devices"].items(), key=lambda kv: kv[1].get("added", 0))]
    return {"folder": s["folder"], "imported": len(s["sha"]) + len(s["keys"]), "last": s["last"],
            "wifi": {"on": bool(WIFI["srv"]), "port": WIFI["port"]}, "devices": devs, "immich": immichapi.addresses()}


def handle_get(path, q, c):
    if path == "/api/phone":
        return status()
    return None


def handle_post(path, body, c):
    if path == "/api/phone/settings":
        with LOCK:
            s = _load()
            if "folder" in body:
                s["folder"] = _clean_folder(str(body["folder"]))
            _save(s)
        return status()
    if path == "/api/phone/wifi":
        with LOCK:
            s = _load()
            s["wifi_on"] = bool(body.get("on"))
            _save(s)
        if body.get("on"):
            wifi_on()
        else:
            wifi_off()
        return status()
    if path == "/api/phone/devices/add":
        name = re.sub(r"[\x00-\x1f<>]", "", str(body.get("name") or "")).strip()[:60] or "Phone"
        with LOCK:
            s = _load()
            did = secrets.token_hex(4)
            s["devices"][did] = {"name": name, "token": secrets.token_urlsafe(16), "added": time.time(), "count": 0, "bytes": 0, "last": None}
            s["wifi_on"] = True
            _save(s)
        wifi_on()
        out = status()
        out["added"] = did
        return out
    if path == "/api/phone/devices/remove":
        with LOCK:
            s = _load()
            s["devices"].pop(str(body.get("id")), None)
            _save(s)
        if not _load()["devices"]:
            wifi_off()
        return status()
    if path == "/api/phone/ledger":
        s = _load()
        keys = [str(k) for k in (body.get("keys") or [])][:100000]
        rel, d = dest_dir()
        return {"have": [k for k in keys if k in s["keys"]], "folder": s["folder"], "dir": d}
    if path == "/api/phone/imported":
        with LOCK:
            s = _load()
            for k, f in zip(body.get("keys") or [], body.get("files") or []):
                s["keys"][str(k)] = str(f)
            s["last"] = time.time()
            _save(s)
        _queue_scan(2)
        return {"ok": True}
    return None
