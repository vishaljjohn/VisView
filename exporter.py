"""Export: an album (or any photos) as a small website or a printable PDF, and a backup of all edits.
Everything is written inside the app's export folder; photos themselves are only read."""
import html
import osutil  # noqa: E402
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import zipfile

CFG = {}
JOBS = {}


def init(bin_path, export_dir, photos, edit_dir, db_factory, thumb_jpg, make_preview, preview_dir):
    CFG.update(bin=bin_path, export=export_dir, photos=photos, edit_dir=edit_dir, db=db_factory,
               thumb=thumb_jpg, preview=make_preview, pdir=preview_dir)


def _safe_name(s):
    s = re.sub(r'[/:\\\x00-\x1f]', "-", (s or "").strip())[:80].strip(". ") or "Photos"
    return s


_name_lock = threading.Lock()
_taken = set()


def _unique(path, ext=""):
    """path (+ext) that doesn't exist yet: "Trip", "Trip 2", "Trip 3"…"""
    base, k = path, 2
    with _name_lock:   # two jobs with the same title (a double click) must not pick the same name
        while os.path.exists(path + ext) or (path + ext) in _taken:
            path = "%s %d" % (base, k)
            k += 1
        _taken.add(path + ext)
    return path + ext


def _items(c, ids):
    """file rows in the given order; a photo saved over by an edit is exported as the edited version"""
    out = []
    for fid in ids:
        r = c.execute("SELECT id, path, kind, taken, width, height FROM files WHERE id=? AND status='ok'", (fid,)).fetchone()
        if not r:
            continue
        r = dict(r)
        e = c.execute("SELECT edit_path FROM edits WHERE orig_path=? AND mode='replace'", (r["path"],)).fetchone()
        if e and os.path.exists(os.path.join(CFG["photos"], e[0])):
            r["path"] = e[0]
        out.append(r)
    return out


def _caption(r):
    return time.strftime("%a %d %b %Y", osutil.localtm(r["taken"])) if r.get("taken") else ""


def _job(kind, title):
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"id": jid, "kind": kind, "title": title, "done": 0, "total": 0, "finished": False, "error": None, "out": None}
    return JOBS[jid]


# ------------------------------------------------------------------ website
SITE_CSS = """*{box-sizing:border-box}body{margin:0;background:#111;color:#eee;font:15px -apple-system,Helvetica,sans-serif}
header{padding:28px 20px 10px}h1{margin:0;font-weight:600}p{color:#999;margin:6px 0 0}
.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:4px;padding:16px}
.g a{display:block;aspect-ratio:1;overflow:hidden;background:#222}.g img{width:100%;height:100%;object-fit:cover;transition:transform .2s}
.g a:hover img{transform:scale(1.04)}.v{position:relative}.v:after{content:'\\25B6';position:absolute;right:8px;bottom:6px;color:#fff;text-shadow:0 0 4px #000}
#lb{position:fixed;inset:0;background:rgba(0,0,0,.94);display:none;align-items:center;justify-content:center;flex-direction:column}
#lb.on{display:flex}#lb img,#lb video{max-width:94vw;max-height:86vh}#lb div{color:#aaa;margin-top:10px;font-size:13px}
#lb button{position:absolute;top:50%;background:none;border:0;color:#fff;font-size:44px;cursor:pointer;padding:20px}
#lb .p{left:0}#lb .n{right:0}#lb .x{top:10px;right:10px;font-size:28px}"""
SITE_JS = """const L=document.getElementById('lb'),A=[...document.querySelectorAll('.g a')];let i=0;
function show(k){i=(k+A.length)%A.length;const a=A[i];L.querySelector('.m').innerHTML=a.dataset.v?'<video controls autoplay src="'+a.href+'"></video>':'<img src="'+a.href+'">';L.querySelector('div').textContent=a.title;L.classList.add('on')}
A.forEach((a,k)=>a.onclick=e=>{e.preventDefault();show(k)});
L.querySelector('.p').onclick=()=>show(i-1);L.querySelector('.n').onclick=()=>show(i+1);L.querySelector('.x').onclick=()=>{L.classList.remove('on');L.querySelector('.m').innerHTML=''};
addEventListener('keydown',e=>{if(!L.classList.contains('on'))return;if(e.key=='ArrowLeft')show(i-1);if(e.key=='ArrowRight')show(i+1);if(e.key=='Escape')L.querySelector('.x').click()})"""


def _site(job, ids, title, with_videos):
    c = CFG["db"]()
    try:
        items = _items(c, ids)
    finally:
        c.close()
    job["total"] = len(items)
    out = _unique(os.path.join(CFG["export"], "Websites", _safe_name(title)))
    os.makedirs(os.path.join(out, "photos"))
    os.makedirs(os.path.join(out, "thumbs"))
    tiles = []
    for n, r in enumerate(items, 1):
        name = "%04d" % n
        src = os.path.join(CFG["photos"], r["path"])
        tj = CFG["thumb"](r["id"])
        if tj:
            with open(os.path.join(out, "thumbs", name + ".jpg"), "wb") as fh:
                fh.write(tj)
        cap = html.escape(_caption(r))
        if r["kind"] == "video":
            if not with_videos or os.path.getsize(src) > 300 << 20:
                job["done"] = n
                continue
            ext = os.path.splitext(src)[1].lower() or ".mp4"
            shutil.copyfile(src, os.path.join(out, "photos", name + ext))
            tiles.append('<a class="v" data-v="1" href="photos/%s%s" title="%s"><img loading="lazy" src="thumbs/%s.jpg" alt=""></a>' % (name, ext, cap, name))
        else:
            dst = os.path.join(out, "photos", name + ".jpg")
            subprocess.run([*CFG["bin"], "preview", src, dst, "2048"], timeout=180)
            if os.path.exists(dst):
                tiles.append('<a href="photos/%s.jpg" title="%s"><img loading="lazy" src="thumbs/%s.jpg" alt=""></a>' % (name, cap, name))
        job["done"] = n
    t = html.escape(title)
    dates = [r["taken"] for r in items if r.get("taken")]
    span = ""
    if dates:
        a, b = time.strftime("%b %Y", osutil.localtm(min(dates))), time.strftime("%b %Y", osutil.localtm(max(dates)))
        span = a if a == b else "%s – %s" % (a, b)
    page = ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s</title><style>%s</style></head><body><header><h1>%s</h1><p>%d items%s</p></header><div class="g">%s</div>'
            '<div id="lb"><button class="x">&times;</button><button class="p">&#8249;</button><span class="m"></span><div></div><button class="n">&#8250;</button></div>'
            '<script>%s</script></body></html>') % (t, SITE_CSS, t, len(tiles), (" · " + span) if span else "", "\n".join(tiles), SITE_JS)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(page)
    return os.path.join(out, "index.html")


# ------------------------------------------------------------------ PDF
def _pdf(job, ids, title):
    c = CFG["db"]()
    try:
        items = [r for r in _items(c, ids) if r["kind"] == "photo"]
    finally:
        c.close()
    job["total"] = len(items)
    os.makedirs(os.path.join(CFG["export"], "PDFs"), exist_ok=True)
    out = _unique(os.path.join(CFG["export"], "PDFs", _safe_name(title)), ".pdf")
    lst = out + ".list.txt"
    with open(lst, "w", encoding="utf-8") as fh:
        for r in items:
            fh.write("%s\t%s\n" % (os.path.join(CFG["photos"], r["path"]), _caption(r)))
    p = subprocess.Popen([*CFG["bin"], "pdf", out, title, lst], stdout=subprocess.PIPE, text=True)
    for line in p.stdout:
        m = re.match(r"progress (\d+)", line)
        if m:
            job["done"] = int(m.group(1))
    p.wait()
    os.remove(lst)
    if p.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("The PDF could not be made")
    return out


# ------------------------------------------------------------------ download (a .zip of the original files, for use in a browser)
def _zip(job, ids, title):
    c = CFG["db"]()
    try:
        items = _items(c, ids)
    finally:
        c.close()
    job["total"] = len(items)
    os.makedirs(os.path.join(CFG["export"], "Downloads"), exist_ok=True)
    out = _unique(os.path.join(CFG["export"], "Downloads", _safe_name(title)), ".zip")
    names = set()
    with zipfile.ZipFile(out + ".part", "w", zipfile.ZIP_STORED) as z:   # photos are already compressed
        for n, r in enumerate(items, 1):
            fp = os.path.join(CFG["photos"], r["path"])
            if not os.path.isfile(fp):   # a file that vanished doesn't abort the whole download
                job["done"] = n
                continue
            nm, k = os.path.basename(fp), 2
            while nm.lower() in names:
                stem, ext = os.path.splitext(os.path.basename(fp))
                nm, k = "%s %d%s" % (stem, k, ext), k + 1
            names.add(nm.lower())
            z.write(fp, nm)
            job["done"] = n
    os.replace(out + ".part", out)
    return out


def download_file(jid):
    j = JOBS.get(jid)
    return j["out"] if j and j.get("kind") == "zip" and j.get("out") and os.path.exists(j["out"]) else None


# ------------------------------------------------------------------ edits backup
def _backup(job):
    c = CFG["db"]()
    try:
        edits = [dict(r) for r in c.execute("SELECT orig_path, edit_path, mode, recipe, created, updated FROM edits")]
    finally:
        c.close()
    job["total"] = len(edits)
    os.makedirs(os.path.join(CFG["export"], "Backups"), exist_ok=True)
    out = _unique(os.path.join(CFG["export"], "Backups", "Edits %s" % time.strftime("%Y-%m-%d %H.%M")), ".zip")
    with zipfile.ZipFile(out + ".part", "w", zipfile.ZIP_STORED) as z:
        z.writestr("edits.json", json.dumps({"made": time.time(), "edits": edits}, indent=1))
        z.writestr("README.txt", "Backup of photo edits from VisView.\n\nedits.json lists every edit: which original it came from "
                   "and the full recipe (so it can be re-opened and changed).\nThe 'Edited Photos from App' folder holds the edited files.\n")
        for n, e in enumerate(edits, 1):
            fp = os.path.join(CFG["photos"], e["edit_path"])
            if os.path.isfile(fp):
                z.write(fp, e["edit_path"])
            job["done"] = n
    os.replace(out + ".part", out)
    return out


def _run(job, fn, *a):
    try:
        job["out"] = fn(job, *a)
    except Exception as e:   # shown to the user in the export dialog
        job["error"] = str(e) or "Export failed"
    job["finished"] = True


def start(kind, body, c):
    ids = [int(x) for x in body.get("ids") or []]
    title = (body.get("title") or "").strip()
    if body.get("album"):
        a = c.execute("SELECT name FROM albums WHERE id=?", (int(body["album"]),)).fetchone()
        if not a:
            return {"error": "Album not found"}
        title = title or a[0]
        ids = [r[0] for r in c.execute("""SELECT f.id FROM album_items ai JOIN files f ON f.path=ai.path
                                          WHERE ai.album_id=? AND f.status='ok' ORDER BY f.taken""", (int(body["album"]),))]
    if kind != "backup" and not ids:
        return {"error": "Nothing to export"}
    title = title or "Photos"
    job = _job(kind, title)
    args = {"site": (_site, ids, title, bool(body.get("videos", True))), "pdf": (_pdf, ids, title), "backup": (_backup,),
            "zip": (_zip, ids, title)}[kind]
    threading.Thread(target=_run, args=(job,) + args, daemon=True).start()
    return {"job": job["id"]}


def handle_get(path, q, c):
    m = re.match(r"^/api/export/job/(\w+)$", path)
    if m:
        return JOBS.get(m.group(1)) or {"error": "unknown job"}
    return None


def handle_post(path, body, c):
    m = re.match(r"^/api/export/(site|pdf|backup|zip)$", path)
    if m:
        return start(m.group(1), body, c)
    if path == "/api/export/reveal":
        j = JOBS.get(body.get("job") or "")
        if j and j.get("out") and os.path.exists(j["out"]):
            import osutil
            osutil.reveal(j["out"])
            return {"ok": True}
        return {"error": "Not found"}
    if path == "/api/export/open":
        j = JOBS.get(body.get("job") or "")
        if j and j.get("out") and os.path.exists(j["out"]):
            import osutil
            osutil.open_path(j["out"])
            return {"ok": True}
        return {"error": "Not found"}
    return None
