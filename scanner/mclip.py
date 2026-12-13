"""Search in 50+ languages: sentence-transformers' clip-ViT-B-32-multilingual-v1 (Apache-2.0; Reimers & Gurevych 2020,
"Making Monolingual Sentence Embeddings Multilingual using Knowledge Distillation"). A multilingual DistilBERT trained to
put a sentence in any of its languages where OpenAI CLIP ViT-B/32 puts the English one — so it searches the photo vectors
the Windows/Linux index already has (scanner/clip.py), with nothing to redo. Immich offers the same kind of model
(M-CLIP's XLM-RoBERTa, 2.2 GB); this one is 540 MB and runs in OpenCV's DNN module.

DIR (FG_MCLIP_MODELS, plugins/searchmodels pack "mclip") holds model.onnx (the transformer), dense.safetensors (its
768→512 projection) and vocab.txt (bert-base-multilingual-cased's WordPiece vocabulary). The tokenizer is a small port of
BERT's BasicTokenizer + WordpieceTokenizer (Apache-2.0) with this model's settings: cased, accents kept, CJK split."""
import json
import os
import struct
import threading
import unicodedata

import numpy as np

FILES = ("model.onnx", "dense.safetensors", "vocab.txt")


def models_dir():
    d = os.environ.get("FG_MCLIP_MODELS")
    return d if d and all(os.path.exists(os.path.join(d, f)) for f in FILES) else None


def _is_punct(ch):
    cp = ord(ch)
    if 33 <= cp <= 47 or 58 <= cp <= 64 or 91 <= cp <= 96 or 123 <= cp <= 126:
        return True
    return unicodedata.category(ch).startswith("P")


def _is_cjk(cp):
    return (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x2A6DF or 0x2A700 <= cp <= 0x2B73F or
            0x2B740 <= cp <= 0x2B81F or 0x2B820 <= cp <= 0x2CEAF or 0xF900 <= cp <= 0xFAFF or 0x2F800 <= cp <= 0x2FA1F)


class WordPiece:
    def __init__(self, vocab_path, max_len=128):
        with open(vocab_path, encoding="utf-8") as fh:
            self.vocab = {w.rstrip("\n"): i for i, w in enumerate(fh)}
        self.unk, self.cls, self.sep = self.vocab["[UNK]"], self.vocab["[CLS]"], self.vocab["[SEP]"]
        self.max_len = max_len

    def _basic(self, text):
        out = []
        for ch in text:
            cp = ord(ch)
            if cp == 0 or cp == 0xFFFD or (unicodedata.category(ch).startswith("C") and ch not in "\t\n\r"):
                continue
            out.append(" %s " % ch if _is_cjk(cp) else " " if ch.isspace() else ch)
        words = []
        for w in "".join(out).split():
            cur = ""
            for ch in w:
                if _is_punct(ch):
                    if cur:
                        words.append(cur)
                    words.append(ch)
                    cur = ""
                else:
                    cur += ch
            if cur:
                words.append(cur)
        return words

    def _pieces(self, word):
        if len(word) > 100:
            return [self.unk]
        out, start = [], 0
        while start < len(word):
            end, cur = len(word), None
            while start < end:
                s = word[start:end] if start == 0 else "##" + word[start:end]
                if s in self.vocab:
                    cur = self.vocab[s]
                    break
                end -= 1
            if cur is None:
                return [self.unk]
            out.append(cur)
            start = end
        return out

    def encode(self, text):
        ids = [self.cls]
        for w in self._basic(unicodedata.normalize("NFC", text)):
            ids += self._pieces(w)
        ids = ids[:self.max_len - 1] + [self.sep]
        return np.array([ids], np.int64)


def _safetensor(path, name):
    """one float32 tensor from a .safetensors file (8-byte header length, JSON header, raw data)"""
    with open(path, "rb") as fh:
        n = struct.unpack("<Q", fh.read(8))[0]
        head = json.loads(fh.read(n))
        if name not in head:
            name = next(k for k in head if k != "__metadata__")
        t = head[name]
        a, b = t["data_offsets"]
        fh.seek(8 + n + a)
        assert t["dtype"] == "F32"
        return np.frombuffer(fh.read(b - a), np.float32).reshape(t["shape"])


class Encoder:
    def __init__(self, d):
        import cv2
        self.net = cv2.dnn.readNetFromONNX(os.path.join(d, "model.onnx"))
        self.tok = WordPiece(os.path.join(d, "vocab.txt"))
        self.dense = _safetensor(os.path.join(d, "dense.safetensors"), "linear.weight")   # (512, 768), no bias
        self.lock = threading.Lock()

    def embed(self, text):
        ids = self.tok.encode(text)
        mask = np.ones_like(ids)
        with self.lock:
            self.net.setInput(ids, "input_ids")
            self.net.setInput(mask, "attention_mask")
            h = np.asarray(self.net.forward(), np.float32).reshape(ids.shape[1], -1)   # (tokens, 768)
        with np.errstate(all="ignore"):   # macOS's Accelerate can flag harmless float states in matmul
            v = self.dense @ h.mean(axis=0)   # mean pooling, then the projection into CLIP's space
        n = float(np.linalg.norm(v))
        if n == 0 or not np.isfinite(n):
            raise ValueError("empty text")
        return v / n
