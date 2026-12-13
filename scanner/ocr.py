"""Text in photos on Windows/Linux: PaddleOCR's PP-OCRv5 mobile models (Apache-2.0; the official ONNX exports, the same
models Immich uses by default), run with OpenCV's DNN module. The Mac reads text with Apple Vision (src/Content.swift);
both write index.sqlite table file_text, which search uses.

  detection   DB text detector: the photo, long side at most 960, normalised with ImageNet mean/std (BGR), gives a
              probability map; boxes come from it as in PaddleOCR's DBPostProcess (thresh 0.3, box_thresh 0.6,
              unclip 1.5) — the box scoring and unclipping follow RapidOCR's version (Apache-2.0), which grows the
              min-area rectangle instead of offsetting a polygon
  recognition each box cut out upright (perspective), 48 px high, (x/255-0.5)/0.5, BGR; greedy CTC decoding with the
              character list from the model's own inference.yml (blank first, space last)

Models: $FG_OCR_MODELS/det.onnx, rec.onnx, chars.txt (plugins/facemodels.py, pack "ocr")."""
import os

import numpy as np

DET_LONG = 960
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


class OCR:
    def __init__(self, d):
        import cv2
        self.cv2 = cv2
        self.det = cv2.dnn.readNetFromONNX(os.path.join(d, "det.onnx"))
        self.rec = cv2.dnn.readNetFromONNX(os.path.join(d, "rec.onnx"))
        with open(os.path.join(d, "chars.txt"), encoding="utf-8") as fh:
            self.chars = [""] + fh.read().split("\n") + [" "]
        if self.chars[-2] == "":   # a trailing newline in the file
            self.chars.pop(-2)

    # ---------- detection ----------
    def boxes(self, bgr):
        cv2 = self.cv2
        h, w = bgr.shape[:2]
        r = min(1.0, DET_LONG / max(h, w))
        nh, nw = max(32, int(round(h * r / 32)) * 32), max(32, int(round(w * r / 32)) * 32)
        im = cv2.resize(bgr, (nw, nh)).astype(np.float32) / 255.0
        im = (im - MEAN) / STD
        self.det.setInput(im.transpose(2, 0, 1)[None].astype(np.float32))
        prob = np.asarray(self.det.forward(), np.float32).reshape(nh, nw)
        mask = ((prob > 0.3) * 255).astype(np.uint8)
        mask = cv2.dilate(mask, np.ones((2, 2), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in contours[:1000]:
            rect = cv2.minAreaRect(c)
            if min(rect[1]) < 3:
                continue
            pts = cv2.boxPoints(rect)
            if self._score(prob, pts) < 0.6:
                continue
            (cx, cy), (bw, bh), ang = rect
            grow = bw * bh * 1.5 / (bw + bh)
            if min(bw, bh) + grow < 5:
                continue
            pts = cv2.boxPoints(((cx, cy), (bw + grow, bh + grow), ang))
            pts[:, 0] = np.clip(pts[:, 0] * w / nw, 0, w - 1)
            pts[:, 1] = np.clip(pts[:, 1] * h / nh, 0, h - 1)
            out.append(self._order(pts))
        out.sort(key=lambda b: (round(b[0][1] / 10), b[0][0]))   # reading order: top to bottom, then left to right
        return out

    def _score(self, prob, pts):
        cv2 = self.cv2
        h, w = prob.shape
        x0, x1 = int(max(0, np.floor(pts[:, 0].min()))), int(min(w - 1, np.ceil(pts[:, 0].max())))
        y0, y1 = int(max(0, np.floor(pts[:, 1].min()))), int(min(h - 1, np.ceil(pts[:, 1].max())))
        if x1 <= x0 or y1 <= y0:
            return 0.0
        m = np.zeros((y1 - y0 + 1, x1 - x0 + 1), np.uint8)
        cv2.fillPoly(m, [(pts - [x0, y0]).astype(np.int32)], 1)
        return cv2.mean(prob[y0:y1 + 1, x0:x1 + 1], m)[0]

    @staticmethod
    def _order(pts):
        s, d = pts.sum(1), np.diff(pts, axis=1).ravel()
        return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], np.float32)

    # ---------- recognition ----------
    def read_box(self, bgr, box):
        cv2 = self.cv2
        bw = int(max(np.linalg.norm(box[0] - box[1]), np.linalg.norm(box[2] - box[3])))
        bh = int(max(np.linalg.norm(box[0] - box[3]), np.linalg.norm(box[1] - box[2])))
        if bw < 3 or bh < 3:
            return "", 0.0
        dst = np.array([[0, 0], [bw, 0], [bw, bh], [0, bh]], np.float32)
        crop = cv2.warpPerspective(bgr, cv2.getPerspectiveTransform(box, dst), (bw, bh), flags=cv2.INTER_CUBIC,
                                   borderMode=cv2.BORDER_REPLICATE)
        if bh >= bw * 1.5:   # a vertical line of text: stand it up
            crop = np.rot90(crop)
            bh, bw = bw, bh
        tw = int(min(3200, max(16, np.ceil(48 * bw / bh))))
        im = cv2.resize(crop, (tw, 48)).astype(np.float32) / 127.5 - 1.0
        pad_w = max(320, int(np.ceil(tw / 32) * 32))
        x = np.zeros((1, 3, 48, pad_w), np.float32)
        x[0, :, :, :tw] = im.transpose(2, 0, 1)
        self.rec.setInput(x)
        p = np.asarray(self.rec.forward(), np.float32)[0]          # steps × classes (softmax)
        idx, conf = p.argmax(1), p.max(1)
        keep = (idx != 0) & np.concatenate([[True], idx[1:] != idx[:-1]])
        text = "".join(self.chars[i] if i < len(self.chars) else "" for i in idx[keep])
        return text, float(conf[keep].mean()) if keep.any() else 0.0

    def read(self, rgb_image, min_conf=0.85):
        """the text in a PIL image, one line per text box (as the Mac stores it), or ''"""
        bgr = np.ascontiguousarray(np.asarray(rgb_image.convert("RGB"))[:, :, ::-1])
        words = []
        for b in self.boxes(bgr):
            t, c = self.read_box(bgr, b)
            t = t.strip()
            if len(t) >= 2 and c >= min_conf:   # a lone letter is usually a pattern, not text
                words.append(t)
        return "\n".join(words)


def chars_from_yml(yml_path, out_path):
    """the recogniser's character list, from the character_dict in its inference.yml"""
    lines, on = [], False
    with open(yml_path, encoding="utf-8") as fh:
        for ln in fh:
            if ln.strip().startswith("character_dict:"):
                on = True
                continue
            if on:
                if ln.startswith("  - ") or ln.startswith("    - ") or ln.lstrip().startswith("- "):
                    v = ln.split("- ", 1)[1].rstrip("\n")
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                        v = v[1:-1].replace("''", "'") if v[0] == "'" else v[1:-1].encode().decode("unicode_escape")
                    lines.append(v)
                elif ln.strip():
                    break
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return len(lines)


CONTENT_SCHEMA = """CREATE TABLE IF NOT EXISTS file_text (file_id INTEGER PRIMARY KEY, text TEXT);
CREATE TABLE IF NOT EXISTS live_pairs (video_id INTEGER PRIMARY KEY, photo_id INTEGER);
CREATE TABLE IF NOT EXISTS content_scan (file_id INTEGER PRIMARY KEY, v INTEGER, mtime REAL, at REAL);"""
CONTENT_VERSION = 1


def models_dir():
    d = os.environ.get("FG_OCR_MODELS") or ""
    return d if d and all(os.path.isfile(os.path.join(d, f)) for f in ("det.onnx", "rec.onnx", "chars.txt")) else None


def run_text(p, everything=False, limit=None):
    """read the text in every photo not read yet (the Mac's `content` step does this with Vision, plus labels)"""
    import time
    from scanner import media as M
    from scanner.common import Progress, Tx, log, open_dbs
    d = models_dir()
    if not d:
        log("Text in photos: the models aren't installed (Settings › Smart features)")
        return
    db, _ = open_dbs(p)
    db.executescript(CONTENT_SCHEMA)
    todo = db.execute("""SELECT fi.id, fi.path, fi.mtime FROM files fi LEFT JOIN content_scan cs ON cs.file_id=fi.id
        WHERE fi.status='ok' AND fi.kind='photo' AND (? OR cs.file_id IS NULL OR cs.v < ? OR ABS(cs.mtime - fi.mtime) > 1)
        AND fi.id NOT IN (SELECT video_id FROM live_pairs)""", (1 if everything else 0, CONTENT_VERSION)).fetchall()
    if limit:
        todo = todo[:limit]
    log("%d photos to read text in" % len(todo))
    if not todo:
        return
    prog = Progress(p.progress)
    prog.phase, prog.total, prog.done = "Reading text in photos", len(todo), 0
    eng, t0, found = OCR(d), time.time(), 0
    for k in range(0, len(todo), 50):
        rows = []
        for fid, rel, mt in todo[k:k + 50]:
            text = ""
            try:
                r = M.load_image(os.path.join(p.photos, *rel.split("/")), 1600)
                if r:
                    text = eng.read(r[0])
            except Exception as e:  # noqa: BLE001
                log("text: %s: %s" % (rel, e))
            rows.append((fid, text, mt))
            prog.done += 1
        with Tx(db):
            for fid, text, mt in rows:
                if text:
                    db.execute("INSERT OR REPLACE INTO file_text (file_id, text) VALUES (?,?)", (fid, text))
                    found += 1
                else:
                    db.execute("DELETE FROM file_text WHERE file_id=?", (fid,))
                db.execute("INSERT OR REPLACE INTO content_scan (file_id, v, mtime, at) VALUES (?,?,?,?)",
                           (fid, CONTENT_VERSION, mt, time.time()))
        prog.write()
    log("Text in photos: %d of %d have text (%.1f s)" % (found, len(todo), time.time() - t0))
