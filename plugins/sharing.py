"""Family sharing and your library on your phone — over your home Wi-Fi, view-only, in the spirit of Immich's shared links
and its mobile timeline, with no account, cloud or app to install.

1. Share an album (album ⋯ › "Share with family…"): a private link anyone on your home network can open in a browser —
   a phone, a tablet, the TV. Optional password and expiry ("1 day", "1 week"…); downloads on or off. Stop sharing at
   any time and the link stops working. Only that album's photos are reachable through it.
2. Your library on your phone: each phone added in Settings › iPhone (for Wi-Fi backup) also gets "Browse" on its page
   — the whole timeline, newest first, with search by year — through the same private key.

Never shown through either: photos in Hidden (the locked folder), archived ones (library view), and anything you deleted.
Photos are served by the app itself (the same thumbnails and previews; HEIC is converted), relayed by the Wi-Fi listener
in plugins/phoneimport.py, which is the only part your network can reach. Plain HTTP on your own network; a link can
also be opened away from home, over https through Tailscale Funnel, when you choose so for it (plugins/publiclinks.py).
Shares live in store/shares.json.

GET  /api/shares                     {wifi, shares: [{id, album, name, url, password, expires, download, views, created}]}
POST /api/shares/add {album, password?, days?, download?}  ·  POST /api/shares/remove {id}"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

CTX = {}
LOCK = threading.Lock()
FAILS = {}
VIS = """f.status='ok' AND f.path NOT IN (SELECT path FROM private_files)
         AND f.id NOT IN (SELECT file_id FROM edit_hidden) AND f.id NOT IN (SELECT video_id FROM live_pairs)"""


def init(ctx):
    CTX.update(ctx)


def _path():
    return os.path.join(CTX["app"], "shares.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as fh:
            s = json.load(fh)
    except (OSError, ValueError):
        s = {}
    s.setdefault("shares", {})
    if not s.get("secret"):
        s["secret"] = secrets.token_hex(32)
        _save(s)
    return s


def _save(s):
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(s, fh)
    os.replace(tmp, _path())


def _hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 100_000).hex()


def _url(kind, token):
    from plugins import phoneimport as pi
    if not pi.WIFI["srv"]:
        return None
    pi.WIFI["ip"] = pi._lan_ip()
    return "http://%s:%d/%s/%s" % (pi.WIFI["ip"], pi.WIFI["port"], kind, token)


def _has(c, table):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone())


# ---------- the app's API ----------
def handle_get(path, q, c):
    if path != "/api/shares":
        return None
    from plugins import publiclinks as pl
    s = _load()
    names = {r[0]: r[1] for r in c.execute("SELECT id, name FROM albums")}
    out = []
    for sid, sh in sorted(s["shares"].items(), key=lambda kv: -kv[1].get("created", 0)):
        out.append({"id": sid, "album": sh["album"], "name": names.get(sh["album"], "(album deleted)"), "url": _url("s", sh["token"]),
                    "password": bool(sh.get("pw")), "expires": sh.get("expires"), "expired": bool(sh.get("expires") and sh["expires"] < time.time()),
                    "download": sh.get("download", True), "views": sh.get("views", 0), "created": sh.get("created"),
                    "public": bool(sh.get("public")), "public_url": pl.url(sh["token"]) if sh.get("public") else None})
    from plugins import phoneimport as pi
    return {"wifi": bool(pi.WIFI["srv"]), "shares": out, "away": pl.status()}


def handle_post(path, body, c):
    if path == "/api/shares/add":
        try:
            album = int(body.get("album"))
        except (TypeError, ValueError):
            return {"error": "No album chosen"}
        if not c.execute("SELECT 1 FROM albums WHERE id=?", (album,)).fetchone():
            return {"error": "That album doesn't exist"}
        pw = str(body.get("password") or "")
        days = float(body.get("days") or 0)
        sh = {"album": album, "token": secrets.token_urlsafe(18), "created": time.time(), "download": bool(body.get("download", True)),
              "public": bool(body.get("public")),
              "expires": time.time() + days * 86400 if days > 0 else None, "views": 0}
        if pw:
            salt = secrets.token_hex(16)
            sh["pw"] = {"salt": salt, "hash": _hash(pw, salt)}
        with LOCK:
            s = _load()
            sid = secrets.token_hex(4)
            s["shares"][sid] = sh
            _save(s)
        from plugins import phoneimport as pi
        with pi.LOCK:   # the Wi-Fi listener serves the link: keep it on, also after a restart
            ps = pi._load()
            ps["wifi_on"] = True
            pi._save(ps)
        pi.wifi_on()
        out = handle_get("/api/shares", {}, c)
        out["added"] = sid
        return out
    if path == "/api/shares/remove":
        with LOCK:
            s = _load()
            s["shares"].pop(str(body.get("id")), None)
            _save(s)
        return handle_get("/api/shares", {}, c)
    return None


# ---------- on the home network (called by plugins/phoneimport.py's listener) ----------
def _share(token):
    for sid, sh in _load()["shares"].items():
        if secrets.compare_digest(str(token).encode(), str(sh.get("token", "")).encode()):
            return sid, sh
    return None, None


def _cookie_ok(h, sid, sh):
    if not sh.get("pw"):
        return True
    want = hmac.new(_load()["secret"].encode(), (sid + sh["pw"]["hash"]).encode(), "sha256").hexdigest()
    for part in (h.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == "vvs_" + sid and hmac.compare_digest(v, want):
            return True
    return False


def _ids_where(scope):
    """SQL (and args) for the files one link may show"""
    if scope[0] == "album":
        return ("""(f.path IN (SELECT path FROM album_items WHERE album_id=?) OR f.path IN (SELECT e.edit_path FROM edits e
                   WHERE e.mode='replace' AND e.orig_path IN (SELECT path FROM album_items WHERE album_id=?)))""", [scope[1]] * 2)
    return ("1=1", [])


def _list(scope, q):
    c = CTX["db"]()
    w, a = _ids_where(scope)
    extra = ""
    if scope[0] == "library" and _has(c, "archived"):
        extra = " AND f.path NOT IN (SELECT path FROM archived)"
    year = (q.get("year") or [""])[0]
    if re.fullmatch(r"\d{4}", year):
        extra += " AND strftime('%Y', f.taken, 'unixepoch', 'localtime')=?"
        a = a + [year]
    off = max(0, int((q.get("offset") or ["0"])[0] or 0))
    rows = c.execute("""SELECT f.id, f.kind, f.taken, f.width, f.height, f.duration FROM files f WHERE %s AND %s%s
                        ORDER BY %s LIMIT 300 OFFSET ?""" % (VIS, w, extra, "f.taken DESC, f.id DESC" if scope[0] == "library" else "f.taken ASC, f.id"),
                     a + [off]).fetchall()
    total = c.execute("SELECT COUNT(*) FROM files f WHERE %s AND %s%s" % (VIS, w, extra), a).fetchone()[0]
    years = []
    if scope[0] == "library" and not off:
        w2, a2 = _ids_where(scope)
        years = [r[0] for r in c.execute("""SELECT DISTINCT strftime('%%Y', f.taken, 'unixepoch', 'localtime') y FROM files f
                                             WHERE %s AND %s AND f.taken IS NOT NULL ORDER BY y DESC""" % (VIS, w2), a2) if r[0]]
    return {"items": [{"id": r[0], "video": r[1] == "video", "t": r[2], "w": r[3], "h": r[4], "d": r[5]} for r in rows],
            "total": total, "years": years}


def _allowed(scope, fid):
    c = CTX["db"]()
    w, a = _ids_where(scope)
    return bool(c.execute("SELECT 1 FROM files f WHERE f.id=? AND %s AND %s" % (VIS, w), [fid] + a).fetchone())


def _relay(h, what, fid):
    """the app's own /thumb, /preview or /original for this file, streamed through (with Range, for video seeking)"""
    port = int(os.environ.get("FACEGROUPS_PORT", "8766"))
    req = urllib.request.Request("http://127.0.0.1:%d/%s/%d" % (port, what, fid))
    if h.headers.get("Range"):
        req.add_header("Range", h.headers["Range"])
    try:
        r = urllib.request.urlopen(req, timeout=300)
    except urllib.error.HTTPError as e:
        if e.code == 416:
            r = e
        else:
            return h._send(e.code, b"Not available", "text/plain")
    except OSError:
        return h._send(502, b"Not available", "text/plain")
    with r:
        h.send_response(r.status if hasattr(r, "status") else r.code)
        for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified"):
            if r.headers.get(k):
                h.send_header(k, r.headers[k])
        h.send_header("Cache-Control", "private, max-age=3600")
        h.send_header("X-Content-Type-Options", "nosniff")
        if what == "original":
            h.send_header("Content-Disposition", "inline")
        h.end_headers()
        try:
            while True:
                b = r.read(1 << 16)
                if not b:
                    break
                h.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            pass


def _serve_scope(h, scope, rest, q, title, download):
    """rest: path parts after the link's key — [] page · ["list"] · ["t"|"p"|"o", id]"""
    if rest == []:
        page = PAGE.replace("__TITLE__", json.dumps(title)).replace("__DL__", "true" if download else "false") \
                   .replace("__LIB__", "true" if scope[0] == "library" else "false")
        return h._send(200, page.encode(), "text/html; charset=utf-8")
    if rest == ["list"]:
        return h._send(200, _list(scope, q))
    if len(rest) == 2 and rest[0] in ("t", "p", "o") and rest[1].isdigit():
        fid = int(rest[1])
        if rest[0] == "o" and not download:
            return h._send(403, b"Downloads are off for this link", "text/plain")
        if not _allowed(scope, fid):
            return h._send(404, b"Not found", "text/plain")
        return _relay(h, {"t": "thumb", "p": "preview", "o": "original"}[rest[0]], fid)
    return h._send(404, b"Not found", "text/plain")


def lan_share(h, parts, q, post_body=None):
    """/s/<token>/…  (parts = ["s", token, …])"""
    from plugins import publiclinks as pl
    sid, sh = _share(parts[1]) if len(parts) > 1 else (None, None)
    if not sid:
        return h._send(404, b"This link isn't shared any more.", "text/plain; charset=utf-8")
    outside = pl.from_internet(h)
    if outside and not sh.get("public"):
        return h._send(404, b"This link only works on the home network.", "text/plain; charset=utf-8")
    if sh.get("expires") and sh["expires"] < time.time():
        return h._send(410, b"This link has expired.", "text/plain; charset=utf-8")
    c = CTX["db"]()
    r = c.execute("SELECT name FROM albums WHERE id=?", (sh["album"],)).fetchone()
    if not r:
        return h._send(404, b"This album no longer exists.", "text/plain; charset=utf-8")
    rest = parts[2:]
    if post_body is not None:
        if rest != ["auth"] or not sh.get("pw"):
            return h._send(404, {"error": "not found"})
        f = FAILS.get(sid, [0, 0])
        if f[1] > time.time() or (outside and not pl.auth_allowed()):
            return h._send(429, {"error": "Too many tries. Wait a minute."})
        try:
            pw = str(json.loads(post_body or b"{}").get("password") or "")
        except ValueError:
            pw = ""
        if not hmac.compare_digest(_hash(pw, sh["pw"]["salt"]), sh["pw"]["hash"]):
            f[0] += 1
            if f[0] >= 5:
                f[:] = [0, time.time() + 60]
            FAILS[sid] = f
            if outside:
                pl.auth_failed()
            return h._send(403, {"error": "Wrong password"})
        FAILS.pop(sid, None)
        tok = hmac.new(_load()["secret"].encode(), (sid + sh["pw"]["hash"]).encode(), "sha256").hexdigest()
        h._cookie = "vvs_%s=%s; Path=/s/%s; HttpOnly; SameSite=Lax; Max-Age=2592000%s" % (sid, tok, parts[1], "; Secure" if outside else "")
        return h._send(200, {"ok": True})
    if not _cookie_ok(h, sid, sh):
        if rest == []:
            return h._send(200, PW_PAGE.replace("__TITLE__", json.dumps(r[0])).encode(), "text/html; charset=utf-8")
        return h._send(401, {"error": "password needed"})
    if rest == []:
        with LOCK:
            s = _load()
            if sid in s["shares"]:
                s["shares"][sid]["views"] = s["shares"][sid].get("views", 0) + 1
                _save(s)
    return _serve_scope(h, ("album", sh["album"]), rest, q, r[0], sh.get("download", True))


def lan_library(h, did, rest, q):
    """/u/<key>/lib/… for a phone added in Settings › iPhone"""
    return _serve_scope(h, ("library",), rest, q, "Your photos", True)


_STYLE = """<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="robots" content="noindex">
<style>:root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;background:#111;color:#e8eaed;font:15px -apple-system,system-ui,sans-serif}
header{position:sticky;top:0;z-index:2;background:#111e;backdrop-filter:blur(8px);padding:12px 14px calc(10px) ;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
h1{font-size:18px;margin:0;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.m{color:#9aa0a6;font-size:13px}
#g{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:2px;padding:0 2px 40px}
#g a{position:relative;aspect-ratio:1;background:#222;display:block;overflow:hidden}#g img{width:100%;height:100%;object-fit:cover;display:block}
#g .v{position:absolute;right:4px;bottom:3px;font-size:12px;text-shadow:0 0 3px #000}
.yr{grid-column:1/-1;padding:14px 8px 6px;font-weight:600}
select,button,input{font:inherit;background:#2a2b2e;color:#e8eaed;border:1px solid #444;border-radius:8px;padding:7px 10px;min-height:38px}
#lb{position:fixed;inset:0;background:#000;z-index:5;display:none;flex-direction:column}#lb.on{display:flex}
#lb .st{flex:1;display:flex;align-items:center;justify-content:center;min-height:0;touch-action:pan-y}
#lb img,#lb video{max-width:100%;max-height:100%;object-fit:contain}
#lb .bar{display:flex;gap:8px;padding:10px;padding-bottom:max(10px,env(safe-area-inset-bottom));justify-content:space-between;align-items:center}
#lb .nav{position:absolute;top:50%;transform:translateY(-50%);background:#0008;border:0;font-size:22px;width:44px;height:64px}
#lb .pv{left:0}#lb .nx{right:0}</style>"""

PAGE = """<!doctype html><html><head><meta charset="utf-8">""" + _STYLE + """<title>Photos</title></head><body>
<header><h1 id="t"></h1><span class="m" id="n"></span><select id="yr" hidden><option value="">All years</option></select></header>
<div id="g"></div>
<div id="lb"><div class="st" id="st"></div><button class="nav pv" id="pv" aria-label="Previous">‹</button><button class="nav nx" id="nx" aria-label="Next">›</button>
<div class="bar"><button id="cl">✕ Close</button><span class="m" id="when"></span><a id="dl" download><button>Download</button></a></div></div>
<script>
const TITLE=__TITLE__, DL=__DL__, LIB=__LIB__, base=location.pathname.replace(/\\/$/,'');
document.getElementById('t').textContent=TITLE; document.title=TITLE;
let items=[], total=0, loading=false, year='', cur=-1;
const g=document.getElementById('g'), fmt=t=>t?new Date(t*1000).toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}):'';
async function more(){ if(loading||(items.length&&items.length>=total))return; loading=true;
  const r=await fetch(base+'/list?offset='+items.length+(year?'&year='+year:'')); const j=await r.json(); loading=false;
  if(!items.length&&j.years&&j.years.length&&LIB){const s=document.getElementById('yr'); s.hidden=false; if(s.options.length<2) j.years.forEach(y=>s.add(new Option(y,y)));}
  total=j.total; document.getElementById('n').textContent=total+(total==1?' item':' items');
  let lastM=items.length?mon(items[items.length-1].t):null;
  for(const it of j.items){ const i=items.length; items.push(it);
    if(LIB&&mon(it.t)!==lastM){lastM=mon(it.t); const h=document.createElement('div'); h.className='yr'; h.textContent=lastM||'No date'; g.appendChild(h);}
    const a=document.createElement('a'); a.href='#'; a.onclick=e=>{e.preventDefault();show(i)};
    a.innerHTML='<img loading="lazy" alt="" src="'+base+'/t/'+it.id+'">'+(it.video?'<span class="v">▶</span>':''); g.appendChild(a);}
  if(items.length<total&&document.body.scrollHeight<innerHeight*2) more(); }
const mon=t=>t?new Date(t*1000).toLocaleDateString(undefined,{year:'numeric',month:'long'}):'';
addEventListener('scroll',()=>{ if(innerHeight+scrollY>document.body.scrollHeight-1500) more(); });
document.getElementById('yr').onchange=e=>{year=e.target.value; items=[]; total=0; g.innerHTML=''; scrollTo(0,0); more();};
const lb=document.getElementById('lb'), st=document.getElementById('st');
function show(i){ if(i<0||i>=items.length)return; cur=i; const it=items[i]; lb.classList.add('on');
  st.innerHTML=it.video?'<video controls autoplay playsinline src="'+base+'/o/'+it.id+'" poster="'+base+'/t/'+it.id+'"></video>':'<img alt="" src="'+base+'/p/'+it.id+'">';
  document.getElementById('when').textContent=fmt(it.t); const dl=document.getElementById('dl'); dl.hidden=!DL; dl.href=base+'/o/'+it.id;
  if(i>items.length-5) more(); }
function close_(){ lb.classList.remove('on'); st.innerHTML=''; }
document.getElementById('cl').onclick=close_; document.getElementById('pv').onclick=()=>show(cur-1); document.getElementById('nx').onclick=()=>show(cur+1);
addEventListener('keydown',e=>{ if(!lb.classList.contains('on'))return; if(e.key==='Escape')close_(); if(e.key==='ArrowLeft')show(cur-1); if(e.key==='ArrowRight')show(cur+1); });
let x0=null; st.addEventListener('touchstart',e=>{x0=e.touches[0].clientX},{passive:true});
st.addEventListener('touchend',e=>{ if(x0==null)return; const dx=e.changedTouches[0].clientX-x0; x0=null; if(Math.abs(dx)>50) show(cur+(dx<0?1:-1)); });
more();
</script></body></html>"""

PW_PAGE = """<!doctype html><html><head><meta charset="utf-8">""" + _STYLE + """<title>Photos</title></head><body>
<div style="max-width:340px;margin:18vh auto;padding:0 20px;text-align:center"><h1 id="t" style="white-space:normal"></h1>
<p class="m">This album has a password.</p><form id="f"><input id="p" type="password" placeholder="Password" autocomplete="current-password" style="width:100%">
<p><button style="width:100%">Open</button></p><p class="m" id="e"></p></form></div>
<script>document.getElementById('t').textContent=__TITLE__;
document.getElementById('f').onsubmit=async e=>{e.preventDefault();
 const r=await fetch(location.pathname.replace(/\\/$/,'')+'/auth',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:document.getElementById('p').value})});
 if(r.ok) location.reload(); else document.getElementById('e').textContent=(await r.json()).error||'Wrong password';};</script></body></html>"""
