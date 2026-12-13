"""Faces on Windows and Linux: OpenCV's YuNet finds them, SFace makes the face print.
  YuNet (face_detection_yunet_2023mar.onnx): MIT licence, github.com/opencv/opencv_zoo (Shiqi Yu et al.)
  SFace (face_recognition_sface_2021dec.onnx): Apache-2.0, github.com/opencv/opencv_zoo (Yaoyao Zhong et al.)

SFace scores similarity on its own scale (same person ~0.47, strangers ~0.09). Every threshold in VisView was tuned on
Apple's face prints, so each print gets one extra fixed number: with a = MAP_A, the similarity of two stored prints is
a * sface + (1 - a), Apple's scale. a = 0.37 makes wrong matches as rare as with Apple's prints at the default grouping
setting (0.80), measured on 537 faces of 58 people (docs/cross-platform.md)."""
import math
import os
import threading

import numpy as np
from PIL import Image

MODEL = "sface-v1"
MAP_A = 0.37
MIN_FACE_PX = 30
_tls = threading.local()   # the networks keep per-image state: one pair per scan thread


def models_dir():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for d in (os.environ.get("FG_FACE_MODELS"), os.path.join(here, "models")):
        if d and os.path.exists(os.path.join(d, "face_recognition_sface_2021dec.onnx")):
            return d
    return None


def available():
    try:
        import cv2  # noqa: F401
    except ImportError:
        return False
    return models_dir() is not None


def _nets():
    if getattr(_tls, "det", None) is None:
        import cv2
        d = models_dir()
        _tls.det = cv2.FaceDetectorYN.create(os.path.join(d, "face_detection_yunet_2023mar.onnx"), "", (320, 320), 0.6, 0.3, 5000)
        _tls.rec = cv2.FaceRecognizerSF.create(os.path.join(d, "face_recognition_sface_2021dec.onnx"), "")
    return _tls.det, _tls.rec


def mapped(v):
    """SFace print (unit length) -> stored print whose dot products are on Apple's scale"""
    v = np.asarray(v, dtype=np.float32)
    v = v / (np.linalg.norm(v) + 1e-9)
    return np.concatenate([v * math.sqrt(MAP_A), [math.sqrt(1 - MAP_A)]]).astype(np.float32)


def _bgr(im):
    import cv2
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def _quality(crop, px, score):
    """0..1 like Apple's capture quality: sharp, big, clearly a face"""
    import cv2
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    sharp = cv2.Laplacian(g, cv2.CV_64F).var()
    s = min(1.0, sharp / 250.0)
    size = min(1.0, max(0.0, (px - 30) / 120.0))
    return float(max(0.0, min(1.0, (0.55 * s + 0.45 * size) * min(1.0, score / 0.9))))


def thumb(im, box, roll=0.0, out=200, scale=1.7):
    """face thumbnail: centred a little above the box middle, turned upright; outside the frame a soft darkened blur"""
    import cv2
    img = np.asarray(im)
    H, W = img.shape[:2]
    x, y, w, h = box[0] * W, box[1] * H, box[2] * W, box[3] * H
    cx, cy = x + w / 2, y + h / 2 - h * 0.08
    side = max(w, h) * scale
    s = out / side
    M = cv2.getRotationMatrix2D((cx, cy), math.degrees(roll), s)
    M[0, 2] += out / 2 - cx
    M[1, 2] += out / 2 - cy
    crop = cv2.warpAffine(img, M, (out, out), flags=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    mask = cv2.warpAffine(np.full((H, W), 255, np.uint8), M, (out, out), borderMode=cv2.BORDER_CONSTANT)
    if mask.min() < 250:   # near the edge
        bg = cv2.warpAffine(img, M, (out, out), borderMode=cv2.BORDER_REPLICATE)
        k = max(3, int(out * 0.12) | 1)
        bg = (cv2.GaussianBlur(bg, (k, k), 0) * 0.65).astype(np.uint8)
        m = (mask.astype(np.float32) / 255)[..., None]
        crop = (crop * m + bg * (1 - m)).astype(np.uint8)
    from .media import jpeg
    return jpeg(Image.fromarray(crop), 80)


def detect(im, t=0.0, want_thumbs=True):
    """faces in a PIL RGB image: [{t, box (x,y,w,h normalised, top-left), px, conf, quality, yaw, roll, emb, thumb}]"""
    if not available():
        return []
    det, rec = _nets()
    img = _bgr(im)
    H, W = img.shape[:2]
    det.setInputSize((W, H))
    _, dets = det.detect(img)
    out = []
    if dets is None:
        return out
    for d in dets:
        x, y, w, h = [float(v) for v in d[:4]]
        score = float(d[14])
        px = int(min(w, h))
        if px < MIN_FACE_PX or score < 0.6:
            continue
        x0, y0 = max(0.0, x), max(0.0, y)
        x1, y1 = min(float(W), x + w), min(float(H), y + h)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        re_, le = (d[4], d[5]), (d[6], d[7])   # right eye, left eye (as seen in the image: right eye is on the left)
        nose = (d[8], d[9])
        roll = math.atan2(le[1] - re_[1], le[0] - re_[0])
        eye_mid = ((re_[0] + le[0]) / 2, (re_[1] + le[1]) / 2)
        ed = max(1.0, math.hypot(le[0] - re_[0], le[1] - re_[1]))
        yaw = max(-1.2, min(1.2, (nose[0] - eye_mid[0]) / ed * 1.6))
        try:
            al = rec.alignCrop(img, d)
            f = rec.feature(al).flatten()
        except Exception:  # noqa: BLE001
            continue
        box = (x0 / W, y0 / H, (x1 - x0) / W, (y1 - y0) / H)
        out.append({"t": t, "box": box, "px": px, "conf": score, "quality": _quality(al, px, score), "yaw": yaw, "roll": roll,
                    "emb": mapped(f), "thumb": thumb(im, box, roll) if want_thumbs else None})
    return out


def embed_box(im, box):
    """a face the user drew (no detection): find the face inside the box, else print the box itself"""
    if not available():
        return None, 0.5
    det, rec = _nets()
    img = _bgr(im)
    H, W = img.shape[:2]
    x, y, w, h = box[0] * W, box[1] * H, box[2] * W, box[3] * H
    pad = 0.4
    X0, Y0 = int(max(0, x - w * pad)), int(max(0, y - h * pad))
    X1, Y1 = int(min(W, x + w * (1 + pad))), int(min(H, y + h * (1 + pad)))
    sub = img[Y0:Y1, X0:X1]
    if sub.size == 0:
        return None, 0.5
    det.setInputSize((sub.shape[1], sub.shape[0]))
    _, dets = det.detect(sub)
    if dets is not None and len(dets):
        d = max(dets, key=lambda r: r[14])
        al = rec.alignCrop(sub, d)
        return mapped(rec.feature(al).flatten()), _quality(al, int(min(d[2], d[3])), float(d[14]))
    import cv2
    crop = cv2.resize(img[int(y):int(y + h), int(x):int(x + w)], (112, 112)) if w > 4 and h > 4 else None
    if crop is None:
        return None, 0.5
    return mapped(rec.feature(crop).flatten()), 0.3
