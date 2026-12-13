"""On-device AI for VisView (imported by server.py).

- Search by description / by photo: Apple's MobileCLIP (Core ML) run by the Swift tool (`facegroups clip index|serve`);
  on Windows/Linux OpenAI CLIP ViT-B/32 (ONNX) run by scanner/clip.py with the same commands and protocol.
- AI photo editing: FLUX.2 Klein 4B through mflux, in its own Python (ai/install.py sets it up, ai/worker.py runs it).
Nothing is downloaded until the user presses a button in the app. Everything runs on this Mac; photos are only read.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

CFG = {}            # filled by init(): bin, code, support, data
_clip_lock = threading.Lock()
_clip = {"proc": None, "dl": None, "index": None, "err": None}
AI_JOB_TIMEOUT = 45 * 60   # seconds a single AI job may run
_ai = {"proc": None, "jobs": {}, "lock": threading.Lock(), "err": None}

HF = "https://huggingface.co/apple/coreml-mobileclip/resolve/main/"
CLIP_PARTS = ["mobileclip_blt_image.mlpackage", "mobileclip_blt_text.mlpackage"]
CLIP_PKG_FILES = ["Manifest.json", "Data/com.apple.CoreML/model.mlmodel", "Data/com.apple.CoreML/weights/weight.bin"]
RAW = "https://raw.githubusercontent.com/apple/ml-mobileclip/main/ios_app/MobileCLIPExplore/Resources/"
CLIP_EXTRA = [("clip-vocab.json", RAW + "clip-vocab.json"), ("clip-merges.txt", RAW + "clip-merges.txt")]
CLIP_SIZE = 305 << 20   # total download, for the progress bar
# Windows/Linux: OpenAI CLIP ViT-B/32 (MIT) as ONNX, the Transformers.js export of openai/clip-vit-base-patch32 (MIT);
# run by scanner/clip.py with OpenCV. (local path, path in the repo, SHA-256)
PY_HF = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/"
PY_CLIP = [("textual/model.onnx", "onnx/text_model.onnx", "3f6571f5bad13a97c469c1622e1cfc4d9aef78b79fdbfcff804ca357bfada8cc"),
           ("visual/model.onnx", "onnx/vision_model.onnx", "fd6e1402a588279d1723c7534d4bcba5bc0b14b47dfab0e46f8c47b8270d7d40"),
           ("textual/vocab.json", "vocab.json", None), ("textual/merges.txt", "merges.txt", None)]
PY_OLD_DIR = "clip-vit-b32"   # the earlier export (Dec 2026), removed once the new one is in
PY_CLIP_SIZE = 607 << 20


def init(bin_path, code, support, data):
    CFG.update(bin=bin_path, code=code, support=support, data=data)


def clip_dir():
    return os.environ.get("FG_CLIP_MODELS") or os.path.join(CFG["support"], "models", "mobileclip-b" if native() else "clip-vit-b32-hf")


def ai_dir():
    return os.environ.get("FG_AI_DIR") or os.path.join(CFG["support"], "ai")   # FG_AI_DIR: developer testing only


def _clip_files():
    if not native():
        return [(rel, PY_HF + src) for rel, src, _ in PY_CLIP]
    out = []
    for pkg in CLIP_PARTS:
        for f in CLIP_PKG_FILES:
            out.append((pkg + "/" + f, HF + pkg + "/" + f))
    return out + CLIP_EXTRA


def native():
    """the AI features run in the Mac scanner (bin/facegroups); the cross-platform Python scanner has none of them"""
    b = CFG.get("bin")
    return isinstance(b, list) and len(b) == 1


def clip_installed():
    d = clip_dir()
    return all(os.path.exists(os.path.join(d, rel)) for rel, _ in _clip_files())


# ------------------------------------------------------------------ search model download + indexing
def _download(url, dst, progress):
    """resumable download to dst (via dst.part); progress(bytes_now) is called as it goes"""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    req = urllib.request.Request(url, headers={"User-Agent": "PhotoViewer/1.0", **({"Range": "bytes=%d-" % have} if have else {})})
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416 and have:   # the .part is already complete (or stale): start again from scratch
            os.remove(part)
            return _download(url, dst, progress)
        raise
    with r:
        if have and r.status != 206:   # server ignored the range: start again
            have = 0
        total = None
        try:
            cl = int(r.headers.get("Content-Length") or 0)
            total = (cl + have) if cl else None
        except Exception:
            pass
        with open(part, "ab" if have else "wb") as fh:
            got = have
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                fh.write(b)
                got += len(b)
                progress(got)
    if total is not None and got != total:   # connection dropped: keep the .part so the next try resumes
        raise IOError("download incomplete (%d of %d bytes)" % (got, total))
    os.replace(part, dst)


def _sha256(p):
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def clip_install():
    """download the search model (once), then learn what's in every photo"""
    with _clip_lock:
        if _clip["dl"] and _clip["dl"].get("running"):
            return {"ok": True}
        st = {"running": True, "pct": 0, "phase": "Downloading the search model…", "error": None}
        _clip["dl"] = st

    def run():
        try:
            files = [(rel, url) for rel, url in _clip_files() if not os.path.exists(os.path.join(clip_dir(), rel))]
            done_bytes = [0]
            for rel, url in files:
                base = done_bytes[0]
                size = CLIP_SIZE if native() else PY_CLIP_SIZE
                _download(url, os.path.join(clip_dir(), rel),
                          lambda n: st.update(pct=min(99, int((base + n) * 100 / size))))
                want = {r: h for r, _, h in PY_CLIP}.get(rel) if not native() else None
                if want and _sha256(os.path.join(clip_dir(), rel)) != want:
                    os.remove(os.path.join(clip_dir(), rel))
                    raise IOError("%s didn't match its published checksum" % rel)
                done_bytes[0] += os.path.getsize(os.path.join(clip_dir(), rel))
            st.update(pct=100, phase="Learning what's in your photos…")
            old = os.path.join(CFG["support"], "models", PY_OLD_DIR)
            if not native() and not os.environ.get("FG_CLIP_MODELS") and os.path.isdir(old):
                shutil.rmtree(old, ignore_errors=True)
            clip_index()
        except Exception as e:
            st["error"] = "Couldn't download the search model: %s" % e
        finally:
            st["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


def clip_index():
    """index new/changed photos (runs in the background; quick when nothing changed)"""
    if not clip_installed():
        return False
    p = _clip.get("index")
    if p is not None and p.poll() is None:
        return True
    log = open(os.path.join(CFG["data"], "scan.log"), "a")
    _clip["index"] = subprocess.Popen([*CFG["bin"], "clip", "index", "--models", clip_dir()], stdout=log, stderr=subprocess.STDOUT,
                                      stdin=subprocess.DEVNULL, start_new_session=True)
    return True


def clip_busy():
    return bool(_clip.get("index") and _clip["index"].poll() is None)


def clip_status(c):
    st = {"installed": clip_installed(), "download": _clip.get("dl"), "indexing": bool(_clip.get("index") and _clip["index"].poll() is None)}
    try:
        st["indexed"] = c.execute("SELECT count(*) FROM file_clip WHERE v IS NOT NULL").fetchone()[0]
    except Exception:
        st["indexed"] = 0
    st["total"] = c.execute("SELECT count(*) FROM files WHERE status='ok'").fetchone()[0]
    return st


def _readline(p, timeout):
    """p.stdout.readline() that gives up after `timeout` seconds (kills the child, so the reader thread ends too)"""
    box = []
    t = threading.Thread(target=lambda: box.append(p.stdout.readline()), daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        try:
            p.kill()
        except Exception:
            pass
        raise TimeoutError("search timed out")
    return box[0] if box else ""


def _serve():
    p = _clip.get("proc")
    if p is not None and p.poll() is None:
        return p
    p = subprocess.Popen([*CFG["bin"], "clip", "serve", "--models", clip_dir()], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, bufsize=1)
    line = _readline(p, 120)   # {"ready":true,...}
    if not line.strip().startswith("{"):
        p.kill()
        raise RuntimeError("search engine didn't start")
    _clip["proc"] = p
    return p


def restart_search():
    """stop the search process so the next search starts a fresh one (e.g. after the multilingual model is installed)"""
    with _clip_lock:
        p = _clip.get("proc")
        if p is not None:
            try:
                p.kill(); p.wait(timeout=2)
            except Exception:
                pass
            _clip["proc"] = None


def clip_query(req):
    """one request to the search engine: {"terms":[{"text"|"image"|"file":…, "w":1}], "limit", "min", "ids"}"""
    if not clip_installed():
        return {"error": "not installed"}
    with _clip_lock:
        for attempt in (0, 1):
            try:
                p = _serve()
                p.stdin.write(json.dumps(req) + "\n")
                p.stdin.flush()
                line = _readline(p, 60)
                if line:
                    return json.loads(line)
            except TimeoutError as e:
                _clip["err"] = str(e)
                if _clip.get("proc"):
                    try:
                        _clip["proc"].kill(); _clip["proc"].wait(timeout=2)
                    except Exception:
                        pass
                    _clip["proc"] = None
                return {"error": "search timed out"}
            except Exception as e:
                _clip["err"] = str(e)
            if _clip.get("proc"):
                try:
                    _clip["proc"].kill(); _clip["proc"].wait(timeout=2)
                except Exception:
                    pass
                _clip["proc"] = None
        return {"error": "search engine stopped"}


# How close to the best match a result must be. MobileCLIP-B text→photo scores: best ≈0.19–0.27, unrelated ≈0;
# photo→photo scores are much higher (near-duplicates 0.82–0.89), so photo searches get wider margins and floors.
CUTS = {"strict": (0.045, 0.12, 0.10, 0.65), "balanced": (0.075, 0.10, 0.18, 0.55), "loose": (0.12, 0.07, 0.30, 0.45)}
# CLIP ViT-B/32 (Windows/Linux) packs its scores tighter: a photo that has the thing scores ≈0.26–0.31, one that
# doesn't tops out ≈0.245 (measured on 120 photos); photo→photo: near-duplicates ≈0.9, same scene ≈0.75–0.8
CUTS_PY = {"strict": (0.02, 0.265, 0.08, 0.8), "balanced": (0.03, 0.25, 0.15, 0.72), "loose": (0.045, 0.23, 0.25, 0.65)}


def clip_ids(terms, limit=600, strict="balanced", ids=None):
    """[(file_id, score)] best first, or None when search by description isn't available"""
    if not clip_installed() or not terms:
        return None
    cuts = CUTS if native() else CUTS_PY
    rel_t, floor_t, rel_i, floor_i = cuts.get(strict, cuts["balanced"])
    by_image = any("image" in t or "file" in t for t in terms if t.get("w", 1) > 0)
    rel, floor = (rel_i, floor_i) if by_image else (rel_t, floor_t)
    req = {"terms": terms, "limit": limit, "min": floor if len(terms) == 1 else -2}
    if ids is not None:
        req["ids"] = list(ids)
    r = clip_query(req)
    if "results" not in r:
        return None
    res = r["results"]
    if res:   # keep results close to the best match: the scale of scores differs from query to query
        top = res[1][1] if by_image and len(res) > 1 and res[0][1] > 0.995 else res[0][1]
        res = [x for x in res if x[1] >= top - rel]
    return res


def save_search_image(data):
    """a photo dropped/pasted into search (or a cropped part of one): kept in the app's data folder, named by its hash"""
    import hashlib
    if not data or len(data) > 60 << 20:
        return {"error": "That image is too big"}
    d = os.path.join(CFG["data"], "searchimg")
    os.makedirs(d, exist_ok=True)
    h = hashlib.sha1(data).hexdigest()[:16]
    fp = os.path.join(d, h + ".img")
    if not os.path.exists(fp):
        with open(fp, "wb") as fh:
            fh.write(data)
    files = sorted((os.path.join(d, f) for f in os.listdir(d)), key=os.path.getmtime)
    for old in files[:-40]:   # keep the 40 most recent
        try:
            os.remove(old)
        except OSError:
            pass
    return {"id": h}


def search_image(h):
    if not h or not h.isalnum():
        return None
    fp = os.path.join(CFG["data"], "searchimg", h + ".img")
    return fp if os.path.exists(fp) else None


def search_image_faces(h):
    """faces in a dropped photo and who they look like (facegroups facefind), cached next to the image"""
    fp = search_image(h)
    if not fp:
        return None
    cache = fp[:-4] + ".faces.json"
    if os.path.exists(cache):
        with open(cache) as fh:
            return json.load(fh)
    try:
        out = subprocess.run([*CFG["bin"], "facefind", fp], capture_output=True, text=True, timeout=120).stdout
        faces = json.loads(out.strip().splitlines()[-1]) if out.strip() else []
    except (subprocess.SubprocessError, ValueError, IndexError):
        return []
    with open(cache, "w") as fh:
        json.dump(faces, fh)
    return faces


# ------------------------------------------------------------------ AI editing: install, worker, jobs
FAKE_PY = os.environ.get("FG_AI_FAKE_PY")   # developer testing only: a Python with numpy/cv2, and a stand-in for the model


def ai_ready():
    if not native() and not FAKE_PY:
        return False
    if FAKE_PY:
        return True
    return os.path.exists(os.path.join(ai_dir(), "ready.json")) and os.path.exists(os.path.join(ai_dir(), "venv", "bin", "python"))


def ai_status():
    st = {"ready": ai_ready(), "installing": False, "install": None, "worker": bool(_ai["proc"] and _ai["proc"].poll() is None)}
    fp = os.path.join(ai_dir(), "install.json")
    if os.path.exists(fp):
        try:
            with open(fp) as fh:
                st["install"] = json.load(fh)
            pid = st["install"].get("pid")
            st["installing"] = bool(pid and not st["install"].get("done") and not st["install"].get("error") and _alive(pid))
        except Exception:
            pass
    try:
        st["free_gb"] = round(shutil.disk_usage(CFG["support"]).free / 1e9, 1)
    except Exception:
        pass
    if st["ready"] and not FAKE_PY:
        st["size_gb"] = _dir_gb(ai_dir())
    return st


_size_cache = {}


def _count_gb(d):
    n = 0
    for root, _, files in os.walk(d):
        for f in files:
            try:
                n += os.lstat(os.path.join(root, f)).st_blocks * 512
            except OSError:
                pass
    return round(n / 1e9, 1)


def _dir_gb(d):
    """disk space used by a folder. Counting a 10 GB model folder takes over a second, so the last count is kept on disk
    (.size.json in that folder) and shown at once; a new count runs in the background when it is over an hour old."""
    t, v = _size_cache.get(d, (0, None))
    if v is None:
        try:
            with open(os.path.join(d, ".size.json")) as fh:
                j = json.load(fh)
            t, v = j["t"], j["gb"]
        except (OSError, ValueError, KeyError):
            t, v = 0, None
        _size_cache[d] = (t, v)

    def recount():
        gb = _count_gb(d)
        _size_cache[d] = (time.time(), gb)
        try:
            with open(os.path.join(d, ".size.json"), "w") as fh:
                json.dump({"t": time.time(), "gb": gb}, fh)
        except OSError:
            pass
    if v is None:
        recount()   # first time ever: count now
        return _size_cache[d][1]
    if time.time() - t > 3600 and not _size_cache.get(d + "#busy"):
        _size_cache[d + "#busy"] = True
        _size_cache[d] = (time.time(), v)   # one recount at a time
        threading.Thread(target=lambda: (recount(), _size_cache.pop(d + "#busy", None)), daemon=True).start()
    return v


def _alive(pid):
    try:
        os.kill(int(pid), 0)
    except Exception:
        return False
    try:   # a reused pid (stale install.json) must not block installing forever
        cmd = subprocess.run(["/bin/ps", "-p", str(int(pid)), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
        if cmd.strip() and "install.py" not in cmd:
            return False
    except Exception:
        pass
    return True


def ai_install():
    st = ai_status()
    if st["ready"] or st["installing"]:
        return st
    os.makedirs(ai_dir(), exist_ok=True)
    log = open(os.path.join(ai_dir(), "install.log"), "a")
    subprocess.Popen(["/usr/bin/python3", os.path.join(CFG["code"], "ai", "install.py"), "--root", ai_dir()],
                     stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    time.sleep(0.3)
    return ai_status()


def ai_cancel_install():
    subprocess.run(["/usr/bin/python3", os.path.join(CFG["code"], "ai", "install.py"), "--root", ai_dir(), "--cancel"],
                   capture_output=True, timeout=30)
    return ai_status()


def ai_remove():
    """delete the AI editing model and its Python (frees the disk space; can be installed again)"""
    _stop_worker()
    try:
        if ai_status().get("installing"):
            ai_cancel_install()
    except Exception:
        pass
    d = ai_dir()
    if os.path.isdir(d) and os.path.realpath(d).startswith(os.path.realpath(CFG["support"]).rstrip("/") + "/"):
        shutil.rmtree(d, ignore_errors=True)
    return ai_status()


def _stop_worker():
    p = _ai.get("proc")
    if p is not None and p.poll() is None:
        try:
            p.terminate()
        except Exception:
            pass
    _ai["proc"] = None


_worker_lock = threading.RLock()


def _worker():
    with _worker_lock:   # only one process (one ~8 GB model) may ever be spawned
        p = _ai.get("proc")
        if p is not None and p.poll() is None:
            return p
        return _spawn_worker()


def _spawn_worker():
    model = None
    try:
        with open(os.path.join(ai_dir(), "ready.json")) as fh:
            model = os.path.join(ai_dir(), "models", json.load(fh).get("model", "flux2-klein-4b-q8"))
    except Exception:
        model = os.path.join(ai_dir(), "models", "flux2-klein-4b-q8")
    os.makedirs(ai_dir(), exist_ok=True)
    log = open(os.path.join(ai_dir(), "worker.log"), "a")
    py = FAKE_PY or os.path.join(ai_dir(), "venv", "bin", "python")
    p = subprocess.Popen([py, os.path.join(CFG["code"], "ai", "worker.py"), "--model", model, "--idle-exit", "600"] + (["--fake"] if FAKE_PY else []),
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, bufsize=1, cwd=ai_dir())
    _ai["proc"] = p

    def reader(proc=p):
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except Exception:
                continue
            jid = m.get("id")
            if not jid:
                continue
            with _ai["lock"]:
                j = _ai["jobs"].get(jid)
                if not j or j.get("done"):   # unknown, or already cancelled/failed: never flip it back
                    continue
                if "results" in m:
                    j.update(done=True, pct=100, phase="Done",
                             results=[dict({k: v for k, v in r.items() if k not in ("image", "mask")}, url="/airesult/%s/%s" % (jid, os.path.basename(r["image"])),
                                           mask_url="/airesult/%s/%s" % (jid, os.path.basename(r.get("mask") or "")))
                                      for r in m["results"]])
                elif "error" in m:
                    j.update(done=True, error=m["error"])
                else:
                    j.update(phase=m.get("phase", j.get("phase")), pct=m.get("pct", j.get("pct")))
        with _ai["lock"]:   # worker ended: fail only the jobs that were sent to THIS process
            for j in _ai["jobs"].values():
                if not j.get("done") and j.get("proc") is proc:
                    j.update(done=True, error="The AI stopped unexpectedly (see worker.log).")
    threading.Thread(target=reader, daemon=True).start()
    return p


def ai_results_dir(jid=None):
    d = os.path.join(CFG["data"], "airesults")
    return os.path.join(d, jid) if jid else d


def prune_ai_results(c, days=14):
    """forget AI results older than `days` that no saved edit uses (a kept AI step is re-applied from its result file)"""
    d = ai_results_dir()
    if not os.path.isdir(d):
        return
    used = set()
    for (rec,) in c.execute("SELECT recipe FROM edits WHERE recipe LIKE '%/airesult/%'"):
        used.update(re.findall(r"/airesult/([0-9a-f]+)/", rec or ""))
    cut = time.time() - days * 86400
    for jid in os.listdir(d):
        p = os.path.join(d, jid)
        if jid not in used and jid not in _ai["jobs"] and os.path.isdir(p) and os.path.getmtime(p) < cut:
            shutil.rmtree(p, ignore_errors=True)


def ai_person_boxes(c, fid, prompt):
    """Face boxes (normalized, top-left) of named people in this photo that the prompt mentions, e.g. "make Sam smile"."""
    words = set(re.findall(r"[a-z0-9']+", (prompt or "").lower()))
    if not words:
        return []
    out = []
    for r in c.execute("SELECT fa.x, fa.y, fa.w, fa.h, p.name FROM faces fa JOIN persons p ON p.id=fa.person_id "
                       "WHERE fa.file_id=? AND fa.t=0 AND COALESCE(fa.ignored,0)=0 AND p.name IS NOT NULL AND p.name<>''", (fid,)):
        toks = re.findall(r"[a-z0-9']+", r[4].lower())
        if toks and (toks[0] in words or all(t in words for t in toks)):
            out.append([float(r[0]), float(r[1]), float(r[2]), float(r[3])])
    return out


def ai_submit(src_path, op, prompt, mask_png=None, count=2, seed=None, boxes=None):
    """queue an AI edit of src_path (an upright sRGB JPEG made by the editor). Returns the job id."""
    if not ai_ready():
        return {"error": "AI editing isn't installed yet"}
    jid = uuid.uuid4().hex[:12]
    out = ai_results_dir(jid)
    os.makedirs(out, exist_ok=True)
    mask = None
    if mask_png:
        mask = os.path.join(out, "user_mask.png")
        with open(mask, "wb") as fh:
            fh.write(mask_png)
    job = {"id": jid, "op": op, "image": src_path, "mask": mask, "prompt": prompt or "", "count": max(1, min(4, int(count or 2))),
           "seed": int(seed if seed is not None else time.time()) % 100000, "out_dir": out, "max_side": 1024, "keep_unchanged": True,
           "boxes": boxes or []}
    with _ai["lock"]:
        _ai["jobs"][jid] = {"id": jid, "phase": "Starting the AI…", "pct": 2, "done": False, "op": op, "prompt": prompt, "t": time.time()}
    try:
        with _worker_lock:
            p = _worker()
            with _ai["lock"]:
                _ai["jobs"][jid]["proc"] = p
            p.stdin.write(json.dumps(job) + "\n")
            p.stdin.flush()
    except Exception as e:
        with _ai["lock"]:
            _ai["jobs"][jid].update(done=True, error="Couldn't start the AI: %s" % e)
    return {"id": jid}


def ai_job(jid):
    with _ai["lock"]:
        j = _ai["jobs"].get(jid)
        if not j:
            return {"id": jid, "done": True, "error": "This AI job is no longer running (the app was restarted). Please try again."}
        out = {k: v for k, v in j.items() if k != "proc"}
        # watchdog: a model that hangs must not leave the job on "Thinking…" forever
        if not out.get("done") and time.time() - out.get("t", time.time()) > AI_JOB_TIMEOUT:
            j.update(done=True, error="The AI took too long and was stopped.")
            out = {k: v for k, v in j.items() if k != "proc"}
            _stop_worker()
        return out


def ai_cancel(jid):
    p = _ai.get("proc")
    if p is not None and p.poll() is None:
        try:
            with _worker_lock:
                p.stdin.write(json.dumps({"cancel": jid}) + "\n")
                p.stdin.flush()
        except Exception:
            pass
    with _ai["lock"]:
        if jid in _ai["jobs"] and not _ai["jobs"][jid].get("done"):
            _ai["jobs"][jid].update(done=True, error="Cancelled")
    return {"ok": True}


def ai_result_file(jid, name):
    if not jid.isalnum() or "/" in name or name.startswith("."):
        return None
    fp = os.path.join(ai_results_dir(jid), name)
    return fp if os.path.isfile(fp) else None


# ------------------------------------------------------------------ routes (server.py calls these first)
def handle_get(path, q, c):
    if path == "/api/smart/status":
        if not native() and not FAKE_PY:   # search works everywhere; AI editing is Mac-only
            return {"search": dict(clip_status(c), engine="clip-vit-b32", mb=607), "edit": {}, "mac_only": True}
        return {"search": clip_status(c), "edit": ai_status()}
    if path.startswith("/api/ai/job/"):
        return ai_job(path.rsplit("/", 1)[1])
    return None


def handle_post(path, body, c, edit_source):
    if not native() and not FAKE_PY and (path.startswith("/api/smart/") or path.startswith("/api/ai/")) \
            and path not in ("/api/smart/upload", "/api/smart/search/install", "/api/smart/search/reindex"):
        return {"error": "This needs the Mac version of VisView"}
    if path == "/api/smart/search/install":
        return clip_install()
    if path == "/api/smart/search/reindex":
        return {"ok": clip_index()}
    if path == "/api/ai/install":
        return ai_install()
    if path == "/api/ai/install/cancel":
        return ai_cancel_install()
    if path == "/api/ai/remove":
        return ai_remove()
    if path == "/api/ai/cancel":
        return ai_cancel(str(body.get("id", "")))
    if path == "/api/ai/edit":
        fid = int(body["file_id"])
        src = edit_source(c, fid, int(body.get("max", 6000)))
        if not src:
            return {"error": "Couldn't read the photo"}
        mask = None
        if body.get("mask"):
            import base64
            b64 = body["mask"].split(",", 1)[-1]
            mask = base64.b64decode(b64)
        try:
            prune_ai_results(c)
        except Exception as e:
            print("prune ai results:", e)
        boxes = []
        if not mask and body.get("op", "edit") == "edit":
            try:
                boxes = ai_person_boxes(c, fid, body.get("prompt", ""))
            except Exception as e:
                print("ai person boxes:", e)
        return ai_submit(src, body.get("op", "edit"), body.get("prompt", ""), mask, body.get("count", 2), body.get("seed"), boxes)
    return None


if __name__ == "__main__":
    print("imported by server.py", file=sys.stderr)
