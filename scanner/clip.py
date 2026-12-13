"""Search photos by description on Windows/Linux: OpenAI CLIP ViT-B/32 (MIT), the Transformers.js ONNX export of
openai/clip-vit-base-patch32 (huggingface.co/Xenova/clip-vit-base-patch32, MIT), run with OpenCV's DNN module — no extra packages. Same commands and the same
JSON-lines protocol as the Mac's src/Clip.swift, so smart.py drives both:

  clip index --models DIR [--all]   one 512-number vector per photo (from the grid thumbnail) -> index.sqlite file_clip
  clip serve --models DIR           long-running search process: JSON lines on stdin/stdout
  clip text  --models DIR "query"   print the text vector (testing)

DIR holds textual/model.onnx, textual/vocab.json, textual/merges.txt and visual/model.onnx (plugins/searchmodels.py
downloads them). Vectors from different models can't be compared, so the model's name is kept in clip_model and the
vectors are redone when it changes. The tokenizer is a port of OpenAI's simple_tokenizer.py (MIT)."""
import html
import io
import json
import os
import re
import sys
import threading
import time

import numpy as np
from PIL import Image

from scanner.common import Progress, Tx, arg, connect, log, open_dbs

MODEL = "clip-vit-b32-openai-hf"
SCHEMA = """CREATE TABLE IF NOT EXISTS file_clip (file_id INTEGER PRIMARY KEY, sig INTEGER, v BLOB);
CREATE TABLE IF NOT EXISTS clip_model (name TEXT);"""
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
SOT, EOT, CTX = 49406, 49407, 77


# ---------- tokenizer (OpenAI CLIP's byte-pair encoding) ----------
def _bytes_to_unicode():
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, map(chr, cs)))


class Tokenizer:
    PAT = re.compile(r"<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|(?:[^\s\w]|_)+", re.I)

    def __init__(self, d):
        with open(os.path.join(d, "vocab.json"), encoding="utf-8") as fh:
            self.enc = json.load(fh)
        with open(os.path.join(d, "merges.txt"), encoding="utf-8") as fh:
            merges = [tuple(ln.split()) for ln in fh.read().split("\n")[1:] if len(ln.split()) == 2]
        self.ranks = {m: i for i, m in enumerate(merges)}
        self.b2u = _bytes_to_unicode()
        self.cache = {}

    def _bpe(self, tok):
        if tok in self.cache:
            return self.cache[tok]
        word = tuple(tok[:-1]) + (tok[-1] + "</w>",)
        while len(word) > 1:
            pairs = {(word[i], word[i + 1]) for i in range(len(word) - 1)}
            best = min(pairs, key=lambda p: self.ranks.get(p, 1 << 30))
            if best not in self.ranks:
                break
            a, b = best
            out, i = [], 0
            while i < len(word):
                if i < len(word) - 1 and word[i] == a and word[i + 1] == b:
                    out.append(a + b)
                    i += 2
                else:
                    out.append(word[i])
                    i += 1
            word = tuple(out)
        self.cache[tok] = word
        return word

    def encode(self, text):
        text = html.unescape(html.unescape(text)).strip()
        text = re.sub(r"\s+", " ", text).strip().lower()
        ids = [SOT]
        for tok in self.PAT.findall(text):
            tok = "".join(self.b2u[b] for b in tok.encode("utf-8"))
            ids += [self.enc[t] for t in self._bpe(tok) if t in self.enc]
        ids = ids[:CTX - 1] + [EOT]
        arr = np.zeros((1, CTX), np.int32)
        arr[0, :len(ids)] = ids
        return arr


# ---------- the models ----------
class Engine:
    def __init__(self, d):
        import cv2
        self.cv2 = cv2
        self.d = d
        self.tok = Tokenizer(os.path.join(d, "textual"))
        self.text_net = cv2.dnn.readNetFromONNX(os.path.join(d, "textual", "model.onnx"))
        self.multi = None   # search in other languages, when that model is installed (scanner/mclip.py)
        try:
            from scanner import mclip
            if mclip.models_dir():
                self.multi = mclip.Encoder(mclip.models_dir())
        except Exception as e:  # noqa: BLE001
            log("multilingual search model not loaded: %s" % e)
        self._img = threading.local()
        self.lock = threading.Lock()

    def _image_net(self):
        n = getattr(self._img, "net", None)
        if n is None:
            n = self._img.net = self.cv2.dnn.readNetFromONNX(os.path.join(self.d, "visual", "model.onnx"))
        return n

    @staticmethod
    def _norm(v):
        v = np.asarray(v, np.float32).reshape(-1)
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else None

    @staticmethod
    def prep(im):
        """CLIP's own preprocessing: shortest side to 224 (bicubic), centre crop, normalise"""
        im = im.convert("RGB")
        w, h = im.size
        s = 224 / min(w, h)
        im = im.resize((max(224, round(w * s)), max(224, round(h * s))), Image.BICUBIC)
        w, h = im.size
        l, t = (w - 224) // 2, (h - 224) // 2
        a = (np.asarray(im.crop((l, t, l + 224, t + 224)), np.float32) / 255.0 - MEAN) / STD
        return a.transpose(2, 0, 1)

    def embed_images(self, arrs):
        net = self._image_net()   # the export takes one image at a time
        out = []
        for a in arrs:
            net.setInput(a[None].astype(np.float32))
            out.append(self._norm(net.forward()))
        return out

    def embed_image(self, im):
        return self.embed_images([self.prep(im)])[0]

    def embed_text(self, s):
        with self.lock:
            self.text_net.setInput(self.tok.encode(s))
            v = self._norm(self.text_net.forward())
        if v is None:
            raise ValueError("empty text")
        if self.multi is not None:
            # both models put English in the same place (they agree ≥ 0.96); in other languages CLIP's English-only
            # text model drifts (≤ 0.92 in tests), so the multilingual one is used there
            m = self.multi.embed(s)
            if float(m @ v) < 0.95:
                return m
        return v


def _check_model(db):
    db.executescript(SCHEMA)
    row = db.execute("SELECT name FROM clip_model").fetchone()
    if not row or row[0] != MODEL:
        with Tx(db):
            db.execute("DELETE FROM file_clip")
            db.execute("DELETE FROM clip_model")
            db.execute("INSERT INTO clip_model (name) VALUES (?)", (MODEL,))


# ---------- clip index ----------
def run_index(p, models, everything=False):
    db, tdb = open_dbs(p)
    _check_model(db)
    have = {} if everything else dict(db.execute("SELECT file_id, sig FROM file_clip").fetchall())
    todo = [(i, s) for i, s in db.execute("SELECT id, CAST(COALESCE(scanned_at, 0) AS INTEGER) FROM files WHERE status='ok'")
            if have.get(i) != s]
    lim = arg("--limit")
    if lim:
        todo = todo[:int(lim)]
    log("%d photos to describe for search" % len(todo))
    if not todo:
        db.execute("DELETE FROM file_clip WHERE file_id NOT IN (SELECT id FROM files)")
        return
    prog = Progress(p.progress)
    prog.phase, prog.total, prog.done = "Learning what's in your photos", len(todo), 0
    prog.write(force=True)
    t0 = time.time()
    eng = Engine(models)
    ok = 0
    for c in range(0, len(todo), 64):
        part = todo[c:c + 64]
        arrs, rows = [], []
        for fid, sig in part:
            r = tdb.execute("SELECT jpg FROM thumbs WHERE file_id=?", (fid,)).fetchone()
            try:
                arrs.append(Engine.prep(Image.open(io.BytesIO(r[0]))))
                rows.append((fid, sig))
            except Exception:
                db.execute("INSERT OR REPLACE INTO file_clip (file_id, sig, v) VALUES (?,?,NULL)", (fid, sig))
        vecs = eng.embed_images(arrs)
        with Tx(db):
            for (fid, sig), v in zip(rows, vecs):
                if v is not None:
                    db.execute("INSERT OR REPLACE INTO file_clip (file_id, sig, v) VALUES (?,?,?)", (fid, sig, v.tobytes()))
                    ok += 1
        prog.done += len(part)
        prog.write()
    prog.write(force=True)
    db.execute("DELETE FROM file_clip WHERE file_id NOT IN (SELECT id FROM files)")
    el = time.time() - t0
    log("Search index finished: %d/%d photos in %.1f s (%.1f photos/s)" % (ok, len(todo), el, len(todo) / max(el, 0.001)))


# ---------- clip serve ----------
class Store:
    def __init__(self, db):
        self.db, self.ids, self.mat, self.row, self.stamp, self.checked = db, [], np.zeros((0, 512), np.float32), {}, None, 0

    def _stamp(self):
        return self.db.execute("SELECT count(*), COALESCE(max(sig),0) FROM file_clip").fetchone()

    def reload(self):
        st = self._stamp()
        rows = [(i, v) for i, v in self.db.execute("SELECT file_id, v FROM file_clip WHERE v IS NOT NULL") if len(v) == 2048]
        self.ids = [i for i, _ in rows]
        self.mat = np.frombuffer(b"".join(v for _, v in rows), np.float32).reshape(-1, 512) if rows else np.zeros((0, 512), np.float32)
        self.row = {i: k for k, i in enumerate(self.ids)}
        self.stamp, self.checked = st, time.time()

    def maybe_reload(self):
        if time.time() - self.checked >= 5:
            self.checked = time.time()
            if self._stamp() != self.stamp:
                self.reload()


def _out(o):
    sys.stdout.write(json.dumps(o) + "\n")
    sys.stdout.flush()


def run_serve(p, models):
    db = connect(p.db)
    db.executescript(SCHEMA)
    store = Store(db)
    store.reload()
    eng = Engine(models)
    _out({"ready": True, "count": len(store.ids)})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            o = json.loads(line)
            if o.get("reload"):
                store.reload()
                _out({"ok": True, "count": len(store.ids)})
                continue
            store.maybe_reload()
            if "embed_text" in o:
                _out({"vec": [float(x) for x in eng.embed_text(o["embed_text"])]})
                continue
            terms = o.get("terms") or []
            if not terms:
                raise ValueError("no terms")
            if not store.ids:
                _out({"results": []})
                continue
            q = np.zeros(512, np.float32)
            for t in terms:
                w = float(t.get("w", 1))
                if "text" in t:
                    v = eng.embed_text(t["text"])
                elif "image" in t:
                    v = eng.embed_image(Image.open(t["image"]))
                elif "file" in t:
                    if int(t["file"]) not in store.row:
                        raise ValueError("no vector for file %s" % t["file"])
                    v = store.mat[store.row[int(t["file"])]]
                else:
                    raise ValueError("bad term")
                q += w * v
            n = float(np.linalg.norm(q))
            if n == 0:
                raise ValueError("query cancels out")
            sims = store.mat @ (q / n)
            mn = float(o.get("min", -2))
            if o.get("ids") is not None:
                cand = np.array([store.row[i] for i in o["ids"] if i in store.row], np.int64)
            else:
                cand = np.arange(len(store.ids))
            cand = cand[sims[cand] >= mn] if len(cand) else cand
            cand = cand[np.argsort(-sims[cand], kind="stable")][:int(o.get("limit", 500))]
            sys.stdout.write('{"results":[%s]}\n' % ",".join("[%d,%.4f]" % (store.ids[k], sims[k]) for k in cand))
            sys.stdout.flush()
        except Exception as e:
            _out({"error": str(e)})


def main(p, rest):
    models = arg("--models")
    if not models or not os.path.exists(os.path.join(models, "visual", "model.onnx")):
        log("search models not found (--models DIR)")
        sys.exit(2)
    sub = rest[0] if rest else ""
    if sub == "index":
        run_index(p, models, "--all" in rest)
    elif sub == "serve":
        run_serve(p, models)
    elif sub == "text":
        print(json.dumps([round(float(x), 6) for x in Engine(models).embed_text(rest[-1])]))
    else:
        log("clip index|serve|text --models DIR")
        sys.exit(2)
