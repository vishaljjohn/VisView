"""Models for the cross-platform scanner (Windows, Linux), downloaded only when you press Install, checked against their
SHA-256 and kept in the app's own folder. The Mac version uses Apple Vision and needs none of this.
  faces  (Settings › People, models/faces):  YuNet face detector — MIT · SFace face prints — Apache-2.0 (opencv_zoo)
  cutout (Settings › Smart features, models/cutout): ISNet general-use — Apache-2.0 (xuebinqin/DIS) for "select subject",
         U²-Net human segmentation — Apache-2.0 (xuebinqin/U-2-Net) for "select people"; the ONNX copies rembg publishes

GET  /api/facemodels · /api/editmodels           {native, installed, mb, download: {running, pct, error}}
POST /api/facemodels/install · /api/editmodels/install   start the download"""
import hashlib
import os
import threading
import urllib.request

CTX = {}
BASE = "https://github.com/opencv/opencv_zoo/raw/main/models/"
REMBG = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
CUT_FILES = {
    "isnet-general-use.onnx": (REMBG + "isnet-general-use.onnx",
                               "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a", 178648008),
    "u2net_human_seg.onnx": (REMBG + "u2net_human_seg.onnx",
                             "01eb6a29a5c4d8edb30b56adad9bb3a2a0535338e480724a213e0acfd2d1c73c", 175997641),
}
FILES = {
    "face_detection_yunet_2023mar.onnx": (BASE + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
                                          "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", 232589),
    "face_recognition_sface_2021dec.onnx": (BASE + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
                                            "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", 38696353),
}
STATE = {"running": False, "pct": 0, "error": None}
CUT_STATE = {"running": False, "pct": 0, "error": None}
PACKS = {"faces": ("FG_FACE_MODELS", FILES, STATE), "cutout": ("FG_EDIT_MODELS", CUT_FILES, CUT_STATE)}


def init(ctx):
    CTX.update(ctx)
    for pack, (env, _, _) in PACKS.items():
        if not os.environ.get(env):
            os.environ[env] = model_dir(pack)   # the scanner (a child process) looks here


def model_dir(pack="faces"):
    return os.environ.get(PACKS[pack][0]) or os.path.join(CTX.get("support") or "", "models", pack)


def installed(pack="faces"):
    d = model_dir(pack)
    return all(os.path.isfile(os.path.join(d, f)) for f in PACKS[pack][1])


def _download(pack="faces"):
    _, files, state = PACKS[pack]
    d = model_dir(pack)
    os.makedirs(d, exist_ok=True)
    total = sum(v[2] for v in files.values())
    done = 0
    try:
        for name, (url, sha, size) in files.items():
            dst = os.path.join(d, name)
            if os.path.isfile(dst):
                done += size
                continue
            tmp = dst + ".part"
            h = hashlib.sha256()
            req = urllib.request.Request(url, headers={"User-Agent": "VisView"})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as fh:
                while True:
                    b = r.read(1 << 16)
                    if not b:
                        break
                    fh.write(b)
                    h.update(b)
                    done += len(b)
                    state["pct"] = int(100 * done / total)
            if h.hexdigest() != sha:
                os.remove(tmp)
                raise ValueError("%s didn't download correctly (checksum mismatch) — try again" % name)
            os.replace(tmp, dst)
        state.update(pct=100, error=None)
        start = CTX.get("start_scan")
        if start and pack == "faces":
            start("all", queue=True)   # find the faces in photos already indexed without them
    except Exception as e:  # noqa: BLE001
        state["error"] = str(e)
    finally:
        state["running"] = False


ROUTES = {"/api/facemodels": "faces", "/api/editmodels": "cutout"}


def handle_get(path, q, c):
    pack = ROUTES.get(path)
    if pack:
        _, files, state = PACKS[pack]
        mb = round(sum(v[2] for v in files.values()) / 1e6)
        return {"native": CTX.get("native", False), "installed": installed(pack), "mb": mb, "download": dict(state)}
    return None


def handle_post(path, body, c):
    pack = ROUTES.get(path[:-len("/install")]) if path.endswith("/install") else None
    if pack:
        state = PACKS[pack][2]
        if CTX.get("native") or installed(pack):
            return {"ok": True}
        if not state["running"]:
            state.update(running=True, pct=0, error=None)
            threading.Thread(target=_download, args=(pack,), daemon=True).start()
        return {"ok": True}
    return None
