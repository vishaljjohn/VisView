"""Enhance: open-source Core ML models that run on this Mac, downloaded only when the user presses Install (~400 MB).
  GFPGAN (Apache-2.0, TencentARC) restores blurry faces; Real-ESRGAN x4 (BSD-3, xinntao) enlarges small photos.
  DDColor Tiny (Apache-2.0, piddnad) colours black-and-white photos; LaMa (Apache-2.0, advimman) erases objects.
  Converted to Core ML by huggingface.co/mlboydaisuke (GFPGAN-, Real-ESRGAN-x4-, DDColor-Tiny-, LaMa-CoreML).
GET  /api/enhance/status
POST /api/enhance/install | /api/enhance/remove
POST /api/enhance/faces   {file_id}            -> {url, mask_url, faces}  (an editor layer, like an AI result)
POST /api/enhance/upscale {file_id, scale}     -> saves a bigger copy in "Edited Photos from App" -> {path, w, h}
POST /api/enhance/colorize {file_id}           -> {url, mask_url}           (an editor layer)
POST /api/enhance/erase   {image, mask}        -> {image}   (PNG data URLs: the area around an Erase brush stroke)
POST /api/enhance/warm    {}                   -> loads LaMa ahead of the first Erase stroke
Erase, Unblur and Add colour go to one resident `facegroups enhance serve` process that keeps the models loaded
(~0.6 s per Erase stroke instead of a few seconds); it is closed after 5 idle minutes. Enlarging runs on its own."""
import base64
import json
import os
import queue
import shutil
import subprocess
import threading
import time
import uuid

import smart

CTX = {}
HF = "https://huggingface.co/mlboydaisuke/"
def _pkg(repo, name, weights):
    parts = ["Manifest.json", "Data/com.apple.CoreML/model.mlmodel"] + (["Data/com.apple.CoreML/weights/weight.bin"] if weights else [])
    return [("%s.mlpackage/%s" % (name, f), HF + "%s/resolve/main/%s.mlpackage/%s" % (repo, name, f)) for f in parts]


# feature -> files, size in MB
MODELS = {"faces": (_pkg("GFPGAN-CoreML", "GFPGAN", False), 322),
          "upscale": (_pkg("Real-ESRGAN-x4-CoreML", "RealESRGAN_x4", False), 64),
          "colorize": (_pkg("DDColor-Tiny-CoreML", "DDColor_Tiny", True), 231),
          "erase": (_pkg("LaMa-CoreML", "LaMa", True), 207)}
FILES = [f for fs, _ in MODELS.values() for f in fs]
_st = {"dl": None}
_lock = threading.Lock()
_run_lock = threading.Lock()   # one model at a time (each needs ~0.6 GB)


def init(ctx):
    CTX.update(ctx)


def model_dir():
    return os.environ.get("FG_ENHANCE_MODELS") or os.path.join(CTX["support"], "models", "enhance")


def have(feature):
    return all(os.path.exists(os.path.join(model_dir(), rel)) for rel, _ in MODELS[feature][0])


def installed():
    if not CTX.get("native", True):
        return False
    return all(have(k) for k in MODELS)


def missing_mb():
    return sum(mb for k, (_, mb) in MODELS.items() if not have(k))


def _env():
    e = dict(os.environ)
    e["FG_ENHANCE_MODELS"] = model_dir()
    return e


def install():
    with _lock:
        if _st["dl"] and _st["dl"].get("running"):
            return {"ok": True}
        st = {"running": True, "pct": 0, "error": None}
        _st["dl"] = st

    def run():
        try:
            done = 0
            total = max(1, missing_mb()) << 20
            for rel, url in FILES:
                dst = os.path.join(model_dir(), rel)
                if not os.path.exists(dst):
                    base = done
                    smart._download(url, dst, lambda n: st.update(pct=min(99, int((base + n) * 100 / total))))
                    done += os.path.getsize(dst)
            st["pct"] = 100
        except Exception as e:  # noqa: BLE001
            st["error"] = "Couldn't download: %s" % e
        finally:
            st["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


_w = {"p": None, "key": None, "q": None, "used": 0.0, "reaper": False}
IDLE_S = 300


def _stop_worker():
    p, _w["p"] = _w["p"], None
    if p is not None:
        try:
            p.stdin.close()
            p.wait(timeout=3)
        except Exception:  # noqa: BLE001
            p.kill()


def _reaper():
    while True:
        time.sleep(min(30, IDLE_S))
        if _w["p"] is not None and time.time() - _w["used"] > IDLE_S and _run_lock.acquire(blocking=False):
            try:
                _stop_worker()   # frees the models' memory; the next request starts it again
            finally:
                _run_lock.release()


def _worker():
    """The resident `enhance serve` process (restarted if it died, the scanner was updated or models moved)."""
    key = (CTX["bincmd"][-1], os.path.getmtime(CTX["bincmd"][-1]), model_dir())
    if _w["p"] is not None and _w["p"].poll() is None and _w["key"] == key:
        return _w["p"], _w["q"]
    _stop_worker()
    log = open(os.path.join(CTX["data"], "enhance.log"), "a")
    p = subprocess.Popen([*CTX["bincmd"], "enhance", "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                         text=True, bufsize=1, env=_env())
    log.close()
    q = queue.Queue()

    def read():
        for line in p.stdout:
            q.put(line.rstrip("\n"))
        q.put(None)
    threading.Thread(target=read, daemon=True).start()
    _w.update(p=p, key=key, q=q)
    if not _w["reaper"]:
        _w["reaper"] = True
        threading.Thread(target=_reaper, daemon=True).start()
    return p, q


def _ask(args, timeout):
    p, q = _worker()
    p.stdin.write(json.dumps({"args": args}) + "\n")
    p.stdin.flush()
    last, end = None, time.time() + timeout
    while True:
        line = q.get(timeout=max(0.1, end - time.time()))
        if line is None:
            raise RuntimeError("the Enhance helper stopped")
        if line == "@@end":
            break
        if line.startswith("{"):
            last = line
    _w["used"] = time.time()
    if last is None:
        raise RuntimeError("no result")
    j = json.loads(last)
    if "error" in j and len(j) == 1:
        raise ValueError(j["error"])
    return j


def _run(args, timeout):
    with _run_lock:
        if args[0] != "upscale":   # enlarging needs lots of memory: a separate process that ends when done
            try:
                return _ask(args, timeout)
            except ValueError:
                raise
            except Exception:  # noqa: BLE001  (helper died or hung: drop it, try once the old way)
                _stop_worker()
        r = subprocess.run([*CTX["bincmd"], "enhance"] + args, capture_output=True, text=True, timeout=timeout, env=_env())
    line = (r.stdout or "").strip().splitlines()
    if r.returncode != 0 or not line:
        raise RuntimeError((r.stderr or "").strip().splitlines()[-1:] or "failed")
    return json.loads(line[-1])


def warm():
    if have("erase") and not _run_lock.locked():
        threading.Thread(target=lambda: _run(["warm", "LaMa"], 120), daemon=True).start()
    return {"ok": True}


def faces(c, fid):
    src = CTX["edit_source"](c, fid, 6000)
    if not src:
        return {"error": "Couldn't read the photo"}
    jid = uuid.uuid4().hex[:12]
    d = smart.ai_results_dir(jid)
    os.makedirs(d, exist_ok=True)
    try:
        j = _run(["faces", src, os.path.join(d, "out_1.jpg"), os.path.join(d, "out_1_mask.png")], 600)
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(d, ignore_errors=True)
        return {"error": "Couldn't unblur: %s" % e}
    if not j.get("faces"):
        shutil.rmtree(d, ignore_errors=True)
        return {"faces": 0}
    return {"faces": j["faces"], "url": "/airesult/%s/out_1.jpg" % jid, "mask_url": "/airesult/%s/out_1_mask.png" % jid}


def colorize(c, fid):
    src = CTX["edit_source"](c, fid, 6000)
    if not src:
        return {"error": "Couldn't read the photo"}
    jid = uuid.uuid4().hex[:12]
    d = smart.ai_results_dir(jid)
    os.makedirs(d, exist_ok=True)
    try:
        _run(["colorize", src, os.path.join(d, "out_1.jpg")], 600)
        with open(os.path.join(d, "out_1_mask.png"), "wb") as fh:   # whole photo
            fh.write(_WHITE_PNG)
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(d, ignore_errors=True)
        return {"error": "Couldn't add colour: %s" % e}
    return {"url": "/airesult/%s/out_1.jpg" % jid, "mask_url": "/airesult/%s/out_1_mask.png" % jid}


# 1x1 white PNG: "everything" mask (the editor scales a layer's mask to the photo)
_WHITE_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAG7buVgAAAABJRU5ErkJggg==")


def _png_from_data_url(u):
    if not isinstance(u, str) or not u.startswith("data:image/png;base64,") or len(u) > 40 << 20:
        raise ValueError("bad image")
    return base64.b64decode(u.split(",", 1)[1])


def erase(body):
    d = os.path.join(smart.ai_results_dir(), "erase-%s" % uuid.uuid4().hex[:8])
    os.makedirs(d, exist_ok=True)
    try:
        for k in ("image", "mask"):
            with open(os.path.join(d, k + ".png"), "wb") as fh:
                fh.write(_png_from_data_url(body.get(k)))
        _run(["erase", os.path.join(d, "image.png"), os.path.join(d, "mask.png"), os.path.join(d, "out.png")], 120)
        with open(os.path.join(d, "out.png"), "rb") as fh:
            return {"image": "data:image/png;base64," + base64.b64encode(fh.read()).decode()}
    except Exception as e:  # noqa: BLE001
        return {"error": "Couldn't erase: %s" % e}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def upscale(c, fid, scale):
    r = c.execute("SELECT path, kind, width, height FROM files WHERE id=?", (fid,)).fetchone()
    if not r or r["kind"] != "photo":
        return {"error": "Only photos can be enlarged"}
    scale = 4 if int(scale or 2) >= 4 else 2
    if max(r["width"] or 0, r["height"] or 0) * scale > 8192:
        return {"error": "This photo is already big enough"}
    src = CTX["edit_source"](c, fid, 8192)
    if not src:
        return {"error": "Couldn't read the photo"}
    tmp = os.path.join(smart.ai_results_dir(), "up-%s.jpg" % uuid.uuid4().hex[:8])
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    try:
        j = _run(["upscale", src, tmp, str(scale)], 1800)
        with open(tmp, "rb") as fh:
            jpg = fh.read()
    except Exception as e:  # noqa: BLE001
        return {"error": "Couldn't enlarge: %s" % e}
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    res = CTX["edit_save"]({"file_id": fid, "mode": "copy", "new": True, "recipe": {"enlarged": scale}}, jpg)
    return {"ok": True, "path": res["path"], "w": j.get("w"), "h": j.get("h")}


def handle_get(path, q, c):
    if path == "/api/enhance/status":
        return {"installed": installed(), "have": {k: have(k) for k in MODELS}, "download": _st["dl"],
                "size_mb": missing_mb(), "total_mb": sum(mb for _, mb in MODELS.values())}
    return None


def handle_post(path, body, c):
    if not path.startswith("/api/enhance/"):
        return None
    if path == "/api/enhance/install":
        return install()
    if path == "/api/enhance/warm":
        return warm()
    if path == "/api/enhance/remove":
        with _run_lock:
            _stop_worker()
        shutil.rmtree(model_dir(), ignore_errors=True)
        return {"ok": True}
    feat = path.rsplit("/", 1)[-1]
    if feat in MODELS and not have(feat):
        return {"error": "Install Enhance first"}
    if path == "/api/enhance/erase":
        return erase(body)
    if not str(body.get("file_id", "")).isdigit():
        return {"error": "No photo chosen"}
    if path == "/api/enhance/faces":
        return faces(c, int(body["file_id"]))
    if path == "/api/enhance/colorize":
        return colorize(c, int(body["file_id"]))
    if path == "/api/enhance/upscale":
        return upscale(c, int(body["file_id"]), body.get("scale", 2))
    return None
