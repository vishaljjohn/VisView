#!/usr/bin/env python
"""Long-running local AI edit worker (FLUX.2 Klein 4B, MLX via mflux).

Protocol: one JSON job per line on stdin, JSON lines on stdout.
  job:      {"id","op":"edit|remove|restore","image","mask","prompt","count","seed","out_dir","max_side","keep_unchanged"}
  cancel:   {"cancel":"<id>"}
  progress: {"id","phase","pct"}
  final:    {"id","results":[{"image","mask","seed","changed"}]}  or  {"id","error"}
Start-up prints {"ready":true}. The model is loaded lazily on the first job and kept loaded.
The process exits after --idle-exit seconds without a job (frees the model's RAM).
--fake replaces the model with a synthetic generator (protocol/pipeline testing, no weights).
"""
import argparse
import json
import os
import queue
import random
import shutil
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Keep the real stdout for the protocol; anything else printed (mflux, tqdm) goes to stderr.
_OUT = sys.stdout
sys.stdout = sys.stderr
_out_lock = threading.Lock()


def emit(obj):
    with _out_lock:
        _OUT.write(json.dumps(obj) + "\n")
        _OUT.flush()


import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import composite as C  # noqa: E402

PROMPTS = {
    "remove": "Remove {p}. Fill the area naturally so it matches the surroundings; keep everything else exactly the same.",
    "remove_marked": "Remove the object highlighted in red. Fill the area naturally so it matches the surroundings; "
                     "keep everything else exactly the same, and leave no red tint.",
    "restore": "Restore this old photo: remove scratches, dust, creases and noise, fix faded colours and sharpen gently. "
               "Keep every person's face, identity, age, expression and features exactly the same; do not add facial hair, "
               "makeup, glasses, jewellery or any new detail, and do not remove anything. Photorealistic.",
    "edit_keep": " Keep everything else exactly the same: the same people, faces, pose, framing and background.",
    "edit_keep_style": " Keep the same composition, people and faces.",
}

# whole-picture changes: asking to keep "everything else exactly the same" would fight the request
_STYLE = ("painting", "watercolor", "watercolour", "sketch", "cartoon", "anime", "style", "oil paint", "pixel", "illustration",
          "lighting", "golden hour", "sunset", "night", "snow", "winter", "autumn", "fall", "summer", "rain", "fog",
          "black and white", "colori", "vintage", "film", "cinematic", "season", "weather", "sky", "make it look")


def _is_style(p):
    p = p.lower()
    return any(k in p for k in _STYLE)


def build_prompt(op, prompt):
    prompt = (prompt or "").strip()
    if op == "edit":
        if not prompt:
            return prompt
        p = prompt.rstrip(" .!") + "."
        return p + (PROMPTS["edit_keep_style"] if _is_style(prompt) else PROMPTS["edit_keep"])
    if op == "remove":
        return PROMPTS["remove"].format(p=prompt.rstrip(".")) if prompt else PROMPTS["remove_marked"]
    if op == "restore":
        return PROMPTS["restore"] + (" " + prompt if prompt else "")
    raise ValueError("unknown op: %s" % op)


# ------------------------------------------------------------------------------ model backends

class FakeModel:
    """Synthetic 'AI': shifts ~6px, scales 1.01, tints colours, paints a circle."""

    def generate(self, ref_path, prompt, seed, width, height, progress):
        img = cv2.imread(ref_path, cv2.IMREAD_COLOR)
        h, w = img.shape[:2]
        rng = random.Random(seed)
        dx, dy = 6 + rng.uniform(-1, 1), -4 + rng.uniform(-1, 1)
        M = np.array([[1.01, 0, dx], [0, 1.01, dy]], np.float32)
        o = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        lab = cv2.cvtColor(o.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
        lab[..., 0] *= 1.05
        lab[..., 2] += 8
        o = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2BGR) * 255, 0, 255).astype(np.uint8)
        cx = int(w * rng.uniform(0.3, 0.7) + dx)
        cy = int(h * rng.uniform(0.3, 0.7) + dy)
        cv2.circle(o, (cx, cy), int(min(w, h) * 0.12), (40, 200, 60), -1)
        for i in range(4):
            time.sleep(0.05)
            progress(i + 1, 4)
        return cv2.GaussianBlur(o, (3, 3), 0)


class KleinModel:
    def __init__(self, model_path):
        self.model_path = model_path
        self.model = None
        self._cb_progress = None

    def load(self):
        if self.model is not None:
            return
        from mflux.models.common.config.model_config import ModelConfig
        from mflux.models.flux2.variants import Flux2KleinEdit

        # Saved quantized folder: the loader keeps the stored bit width (quantize=None).
        self.model = Flux2KleinEdit(
            quantize=None,
            model_path=self.model_path,
            model_config=ModelConfig.flux2_klein_4b(),
        )
        outer = self

        class _Steps:
            def call_in_loop(self, t, seed, prompt, latents, config, time_steps):
                cb = outer._cb_progress
                if cb:
                    cb(t + 1, config.num_inference_steps)

        try:
            self.model.callbacks.register(_Steps())
        except Exception:
            pass

    def generate(self, ref_path, prompt, seed, width, height, progress):
        self.load()
        self._cb_progress = progress
        try:
            gen = self.model.generate_image(
                seed=int(seed),
                prompt=prompt,
                num_inference_steps=4,
                height=int(height),
                width=int(width),
                guidance=1.0,
                image_paths=[ref_path],
            )
        finally:
            self._cb_progress = None
        pil = gen.image.convert("RGB")
        try:
            import mlx.core as mx
            mx.clear_cache()
        except Exception:
            pass
        return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


# ------------------------------------------------------------------------------ job processing

class Cancelled(Exception):
    pass


def run_job(job, backend, cancelled, loaded_already):
    jid = job["id"]
    op = job.get("op", "edit")
    if op not in ("edit", "remove", "restore"):
        raise ValueError("Unknown operation '%s'" % op)
    src_path = job["image"]
    out_dir = job["out_dir"]
    os.makedirs(out_dir, exist_ok=True)
    count = max(1, int(job.get("count") or 1))
    seed0 = job.get("seed")
    seed0 = random.randint(0, 2**31 - 1) if seed0 is None else int(seed0)
    max_side = int(job.get("max_side") or 1024)
    keep = job.get("keep_unchanged", True)
    if keep is None:
        keep = True
    text = build_prompt(op, job.get("prompt"))
    if op == "edit" and not text:
        raise ValueError("Please describe the edit you want")

    # source is read once, never written
    src_pil = Image.open(src_path)
    src_pil.load()
    full = cv2.cvtColor(np.array(src_pil.convert("RGB")), cv2.COLOR_RGB2BGR)
    FH, FW = full.shape[:2]

    full_mask = None
    if job.get("mask"):
        m = cv2.imread(job["mask"], cv2.IMREAD_UNCHANGED)
        if m is None:
            raise ValueError("Could not read the mask")
        full_mask = C.prepare_user_mask(m, (FW, FH))
    elif job.get("boxes"):   # "make Sam smile": only Sam's head may change
        full_mask = C.boxes_mask(job["boxes"], FW, FH)
    if full_mask is not None and not full_mask.any():
        full_mask = None

    # A small painted area is edited zoomed in (the model sees it at full detail), then pasted back.
    region = C.zoom_region(full_mask) if full_mask is not None else None
    X0, Y0, X1, Y1 = region or (0, 0, FW, FH)
    src = full[Y0:Y1, X0:X1]
    H, W = src.shape[:2]
    ww, hh = C.working_size(W, H, max_side, max_up=2.5 if region else 1.0)
    work = cv2.resize(src, (ww, hh), interpolation=cv2.INTER_AREA if ww < W else cv2.INTER_CUBIC)
    user_mask = None
    if full_mask is not None:
        user_mask = C.prepare_user_mask(full_mask[Y0:Y1, X0:X1] * 255, (ww, hh))
        if not user_mask.any():
            user_mask = None
    if op == "restore" and user_mask is None:   # fading/scratches are fixed over the whole frame
        keep = False
    if op == "remove" and not (job.get("prompt") or "").strip() and user_mask is None:
        raise ValueError("Mark the object to remove or describe it")

    ref = work
    if op == "restore":   # a very dark photo makes the model guess (it invented a beard); let it see what is there
        ref = C.lift_shadows(work)
    if op == "remove" and not (job.get("prompt") or "").strip():
        ref = C.red_overlay(work, user_mask, 0.5)

    tmp = os.path.join(out_dir, ".work_%s" % jid)
    os.makedirs(tmp, exist_ok=True)
    ref_path = os.path.join(tmp, "reference.png")
    cv2.imwrite(ref_path, ref)

    results = []
    try:
        base = 0 if loaded_already() else 10
        if base:
            emit({"id": jid, "phase": "Loading AI model…", "pct": 2})
        for n in range(1, count + 1):
            if jid in cancelled:
                break
            seed = seed0 + n - 1
            lo = base + (100 - base) * (n - 1) / count
            span = (100 - base) / count

            def prog(step, total, lo=lo, span=span):
                emit({"id": jid, "phase": "Thinking…", "pct": int(lo + span * 0.8 * step / max(1, total))})

            emit({"id": jid, "phase": "Thinking…", "pct": int(lo)})
            out = backend.generate(ref_path, text, seed, ww, hh, prog)
            if jid in cancelled:
                break
            base = 0 if base else base  # first image absorbed the load share
            emit({"id": jid, "phase": "Blending…", "pct": int(lo + span * 0.85)})
            corrected, f, info = C.process(work, out, op=op, user_mask_work=user_mask, keep_unchanged=bool(keep))
            res, m8 = C.composite_full(src, corrected, f)
            if region:
                sub, subm = res, m8
                res = full.copy()
                res[Y0:Y1, X0:X1] = sub
                m8 = np.zeros((FH, FW), np.uint8)
                m8[Y0:Y1, X0:X1] = subm
            img_path = os.path.join(out_dir, "out_%d.jpg" % n)
            mask_path = os.path.join(out_dir, "out_%d_mask.png" % n)
            Image.fromarray(cv2.cvtColor(res, cv2.COLOR_BGR2RGB)).save(img_path, "JPEG", quality=95, subsampling=0)
            cv2.imwrite(mask_path, m8)
            results.append({"image": img_path, "mask": mask_path, "seed": seed,
                            "changed": round(float(m8.mean()) / 255.0, 4)})
            emit({"id": jid, "phase": "Blending…", "pct": int(lo + span)})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if jid in cancelled or not results:
        raise Cancelled()
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None)
    ap.add_argument("--idle-exit", type=float, default=600)
    ap.add_argument("--fake", action="store_true")
    args = ap.parse_args()

    backend = FakeModel() if args.fake else KleinModel(args.model)
    state = {"loaded": args.fake}
    jobs = queue.Queue()
    cancelled = set()

    def reader():
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                emit({"error": "bad json"})
                continue
            if not isinstance(msg, dict):
                continue
            if "cancel" in msg:
                cancelled.add(msg["cancel"])
            else:
                jobs.put(msg)
        jobs.put(None)  # EOF

    threading.Thread(target=reader, daemon=True).start()
    emit({"ready": True})
    while True:
        try:
            job = jobs.get(timeout=max(1.0, args.idle_exit))
        except queue.Empty:
            break  # idle: exit to free RAM
        if job is None:
            break
        jid = job.get("id") if isinstance(job, dict) else None
        if jid in cancelled:   # cancelled while still queued
            cancelled.discard(jid)
            emit({"id": jid, "error": "Cancelled"})
            continue
        try:
            results = run_job(job, backend, cancelled, lambda: state["loaded"] or getattr(backend, "model", None) is not None)
            state["loaded"] = True
            emit({"id": jid, "results": results})
        except Cancelled:
            emit({"id": jid, "error": "Cancelled"})
        except MemoryError:
            emit({"id": jid, "error": "Not enough memory - close other apps or use a smaller size"})
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(traceback.format_exc())
            emit({"id": jid, "error": "%s: %s" % (type(e).__name__, e) if not isinstance(e, ValueError) else str(e)})
        cancelled.discard(jid)


if __name__ == "__main__":
    main()
