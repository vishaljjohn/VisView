"""Alignment, change-mask, colour-drift fix and full-resolution compositing for AI edits.

Only numpy + cv2. All images are uint8 BGR numpy arrays unless noted.
Ideas: ComfyUI-PixelDriftFix (alignment) and comfyui-klein-edit-composite (change mask).
"""
import math

import cv2
import numpy as np


# ----------------------------------------------------------------------------- alignment

def _decompose(H):
    """Return (scale, rotation_deg, perspective_magnitude) of a homography (about the origin)."""
    H = H / H[2, 2]
    A = H[:2, :2]
    scale = math.sqrt(abs(np.linalg.det(A)))
    rot = math.degrees(math.atan2(A[1, 0], A[0, 0]))
    persp = abs(H[2, 0]) + abs(H[2, 1])
    return scale, rot, persp


def _estimate_homography(src_g, out_g):
    """Homography mapping OUT -> SRC coordinates, or None. Returns (H, inliers, method)."""
    h, w = src_g.shape[:2]
    for method in ("sift", "orb"):
        try:
            if method == "sift":
                det = cv2.SIFT_create(nfeatures=4000)
                norm = cv2.NORM_L2
                ratio = 0.75
            else:
                det = cv2.ORB_create(nfeatures=4000)
                norm = cv2.NORM_HAMMING
                ratio = 0.8
            k1, d1 = det.detectAndCompute(src_g, None)
            k2, d2 = det.detectAndCompute(out_g, None)
            if d1 is None or d2 is None or len(k1) < 12 or len(k2) < 12:
                continue
            matches = cv2.BFMatcher(norm).knnMatch(d2, d1, k=2)
            good = [m[0] for m in matches if len(m) == 2 and m[0].distance < ratio * m[1].distance]
            if len(good) < 12:
                continue
            p_out = np.float32([k2[m.queryIdx].pt for m in good])
            p_src = np.float32([k1[m.trainIdx].pt for m in good])
            H, inl = cv2.findHomography(p_out, p_src, cv2.RANSAC, 3.0)
            if H is None:
                continue
            n_in = int(inl.sum())
            if n_in < max(12, 0.25 * len(good)):
                continue
            scale, rot, persp = _decompose(H)
            if not (0.9 <= scale <= 1.1) or abs(rot) > 5 or persp > 1e-3:
                continue
            return H, n_in, method
        except cv2.error:
            continue
    return None


def _small_grey(img, max_side=512):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    s = min(1.0, max_side / max(g.shape))
    if s < 1:
        g = cv2.resize(g, (round(g.shape[1] * s), round(g.shape[0] * s)), interpolation=cv2.INTER_AREA)
    return g, s


def _robust_resid(a, b):
    return float(np.median(np.abs(a.astype(np.float32) - b.astype(np.float32))))


def align_output(src, out):
    """Warp `out` into the frame of `src` (same size). Returns (aligned, valid_mask(bool), info)."""
    h, w = src.shape[:2]
    if out.shape[:2] != (h, w):
        out = cv2.resize(out, (w, h), interpolation=cv2.INTER_AREA if out.shape[1] > w else cv2.INTER_CUBIC)
    src_g = cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
    out_g = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
    info = {"method": "none", "inliers": 0, "ecc": False}
    M = np.eye(3)  # maps out -> src

    est = _estimate_homography(src_g, out_g)
    if est is not None:
        M, info["inliers"], info["method"] = est
        M = M / M[2, 2]
        # near-identity => affine is enough (drop tiny perspective terms)
        M[2, :] = [0, 0, 1]

    # ECC refinement on downscaled grey images
    try:
        sg, s = _small_grey(src)
        og, _ = _small_grey(out)
        S = np.diag([s, s, 1.0])
        Ms = S @ M @ np.linalg.inv(S)  # out_small -> src_small
        pre = cv2.warpAffine(og, Ms[:2], (sg.shape[1], sg.shape[0]), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_REPLICATE)
        before = _robust_resid(sg, pre)
        W = np.eye(2, 3, dtype=np.float32)  # template(src) coords -> input(pre) coords
        crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-6)
        _, W = cv2.findTransformECC(sg.astype(np.float32), pre.astype(np.float32), W,
                                    cv2.MOTION_AFFINE, crit, None, 5)
        W3 = np.vstack([W, [0, 0, 1]])
        # accept only small corrections
        sc, rot, _ = _decompose(W3)
        if 0.97 < sc < 1.03 and abs(rot) < 2 and abs(W3[0, 2]) < 0.03 * sg.shape[1] and abs(W3[1, 2]) < 0.03 * sg.shape[0]:
            Ms2 = np.linalg.inv(W3) @ Ms
            aft = cv2.warpAffine(og, Ms2[:2], (sg.shape[1], sg.shape[0]), flags=cv2.INTER_LINEAR,
                                 borderMode=cv2.BORDER_REPLICATE)
            if _robust_resid(sg, aft) <= before * 1.02:
                M = np.linalg.inv(S) @ Ms2 @ S
                info["ecc"] = True
    except cv2.error:
        pass

    aligned = cv2.warpAffine(out, M[:2], (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    ones = np.full((out.shape[0], out.shape[1]), 255, np.uint8)
    valid = cv2.warpAffine(ones, M[:2], (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0) > 0
    valid = cv2.erode(valid.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2).astype(bool)
    info["matrix"] = M[:2].tolist()
    info["shift_px"] = (float(M[0, 2]), float(M[1, 2]))
    return aligned, valid, info


# ----------------------------------------------------------------------------- colour

def _lab(img):
    return cv2.cvtColor(img.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)


def _from_lab(lab):
    out = cv2.cvtColor(lab.astype(np.float32), cv2.COLOR_LAB2BGR)
    return np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)


def colour_correct(out, src, keep):
    """Reinhard-style per-channel LAB mean/std transfer of `out` towards `src`, estimated on `keep` pixels."""
    if keep.sum() < 0.03 * keep.size:
        return out
    lo, ls = _lab(out), _lab(src)
    res = lo.copy()
    for c in range(3):
        a, b = lo[..., c][keep], ls[..., c][keep]
        mo, so = float(a.mean()), float(a.std()) + 1e-3
        ms, ss = float(b.mean()), float(b.std()) + 1e-3
        r = float(np.clip(ss / so, 0.8, 1.25))
        res[..., c] = (lo[..., c] - mo) * r + ms
    res[..., 0] = np.clip(res[..., 0], 0, 100)
    return _from_lab(res)


def _robust_global_correct(out, src, valid):
    """Median/MAD-based colour match - robust to a large edited region (first pass only)."""
    lo, ls = _lab(out), _lab(src)
    res = lo.copy()
    for c in range(3):
        a, b = lo[..., c][valid], ls[..., c][valid]
        mo, ms = float(np.median(a)), float(np.median(b))
        so = float(np.median(np.abs(a - mo))) + 1e-3
        ss = float(np.median(np.abs(b - ms))) + 1e-3
        r = float(np.clip(ss / so, 0.8, 1.25))
        res[..., c] = (lo[..., c] - mo) * r + ms
    res[..., 0] = np.clip(res[..., 0], 0, 100)
    return _from_lab(res)


# ----------------------------------------------------------------------------- change mask

def _odd(n):
    n = int(max(1, round(n)))
    return n if n % 2 else n + 1


def _ellipse(r):
    r = int(max(1, round(r)))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _fill_holes(b):
    h, w = b.shape
    pad = np.pad(b, 1)
    ff = pad.copy()
    cv2.floodFill(ff, np.zeros((h + 4, w + 4), np.uint8), (0, 0), 1)
    holes = (ff == 0)[1:-1, 1:-1]
    return (b | holes.astype(np.uint8)).astype(np.uint8)


def change_score(src, out):
    """Per-pixel change score: LAB dE + weighted gradient-magnitude difference (both lightly smoothed)."""
    ls, lo = _lab(src), _lab(out)
    k = _odd(max(src.shape) / 400)
    ls_b = cv2.GaussianBlur(ls, (k, k), 0)
    lo_b = cv2.GaussianBlur(lo, (k, k), 0)
    dE = np.sqrt(((ls_b - lo_b) ** 2).sum(axis=2))

    def gmag(L):
        gx = cv2.Sobel(L, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(L, cv2.CV_32F, 0, 1, ksize=3)
        return np.sqrt(gx * gx + gy * gy)

    gd = np.abs(gmag(ls_b[..., 0]) - gmag(lo_b[..., 0]))
    gd = cv2.GaussianBlur(gd, (k, k), 0)
    return dE + 0.5 * gd


def detect_change(src, out, valid, k_mad=6.0, min_thr=6.0, min_frac=0.0008):
    """Binary (uint8 0/1) mask of regions where `out` really differs from `src`."""
    h, w = src.shape[:2]
    sc = change_score(src, out)
    v = sc[valid] if valid.any() else sc.ravel()
    med = float(np.median(v))
    mad = float(np.median(np.abs(v - med))) * 1.4826
    thr = max(med + k_mad * mad, med + min_thr)
    b = ((sc > thr) & valid).astype(np.uint8)
    d = min(h, w)
    b = cv2.morphologyEx(b, cv2.MORPH_OPEN, _ellipse(max(2, d * 0.008)))
    b = cv2.morphologyEx(b, cv2.MORPH_CLOSE, _ellipse(max(2, d * 0.012)))
    b = _fill_holes(b)
    # drop tiny components
    n, lab, stats, _ = cv2.connectedComponentsWithStats(b, connectivity=8)
    min_area = max(30, min_frac * h * w)
    keep = np.zeros(n, np.uint8)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_area:
            keep[i] = 1
    b = keep[lab]
    return b.astype(np.uint8)


def feather(b, ramp_frac=0.025, dilate_frac=0.006):
    """Dilate a binary mask a little and feather outwards with a smooth distance ramp. Returns float32 0..1."""
    h, w = b.shape
    d = min(h, w)
    if b.any():
        b = cv2.dilate(b.astype(np.uint8), _ellipse(d * dilate_frac))
    ramp = max(2.0, d * ramp_frac)
    dist = cv2.distanceTransform((1 - b).astype(np.uint8), cv2.DIST_L2, 5)
    t = np.clip(1.0 - dist / ramp, 0.0, 1.0)
    t = t * t * (3 - 2 * t)  # smoothstep
    t[b > 0] = 1.0
    return t.astype(np.float32)


def prepare_user_mask(mask, size_wh):
    """Load/resize a user mask (any gray/BGR/BGRA array) to (w,h) -> uint8 0/1."""
    if mask.dtype == np.uint16:
        mask = (mask >> 8).astype(np.uint8)
    if mask.ndim == 3:
        if mask.shape[2] == 4:
            alpha = mask[..., 3]
            m = alpha if (alpha.min() < 255 and alpha.max() > 0) else mask[..., :3].max(axis=2)
        else:
            m = mask.max(axis=2)
    else:
        m = mask
    m = cv2.resize(m, size_wh, interpolation=cv2.INTER_LINEAR)
    return (m > 127).astype(np.uint8)


def compute_mask(src, aligned, valid, op="edit", user_mask=None, keep_unchanged=True, k_mad=6.0, sensitive=False):
    """Returns (binary core mask uint8 0/1, feathered float mask)."""
    h, w = src.shape[:2]
    d = min(h, w)
    if not keep_unchanged:
        return np.ones((h, w), np.uint8), np.ones((h, w), np.float32)
    det = (detect_change(src, aligned, valid, k_mad=3.5, min_thr=3.0, min_frac=0.0002) if sensitive
           else detect_change(src, aligned, valid, k_mad=k_mad))
    if user_mask is not None and user_mask.any():
        near = cv2.dilate(user_mask, _ellipse(d * 0.03))
        if op == "remove":
            core = cv2.dilate(user_mask, _ellipse(d * 0.012)) | (det & near)
        else:
            core = det & near
    else:
        core = det
    f = feather(core)
    f[~valid] = 0
    return core.astype(np.uint8), f


# ----------------------------------------------------------------------------- full pipeline

def process(src_work, out_work, op="edit", user_mask_work=None, keep_unchanged=True):
    """Align + mask + colour-correct at working size.

    Returns (corrected_out_work, feathered_mask_work float32, info).
    """
    aligned, valid, info = align_output(src_work, out_work)
    # A whole-frame edit (golden hour, colourise, snow, restore...) is MEANT to change the colours, so matching them
    # back to the source (or picking only scattered "changed" fragments) would undo it. Use the aligned output as is.
    global_edit = not keep_unchanged
    if keep_unchanged and op != "remove" and (user_mask_work is None or not user_mask_work.any()):
        try:
            sc = change_score(src_work, aligned)
            sv = sc[valid] if valid.any() else sc.ravel()
            global_edit = float((sv > 12.0).mean()) > 0.40
        except Exception:
            global_edit = False
    if global_edit:
        # whole picture changes: use the output everywhere (alignment pads the few edge pixels it shifted by), otherwise
        # a thin strip of the old photo shows along the edges
        f = np.ones(valid.shape, np.float32)
        info["global"] = True
        info["changed_work"] = float(f.mean())
        info["core_work"] = valid.astype(np.uint8)
        return aligned, f, info
    # pass 1: robust global colour match so the mask isn't dominated by a global tint
    pre = _robust_global_correct(aligned, src_work, valid)
    core, f = compute_mask(src_work, pre, valid, op, user_mask_work, keep_unchanged)
    # pass 2: colour correction from pixels outside the mask, then re-detect on the corrected output
    for _ in range(2):
        outside = (cv2.dilate(core, _ellipse(min(src_work.shape[:2]) * 0.03)) == 0) & valid
        corrected = colour_correct(aligned, src_work, outside)
        core, f = compute_mask(src_work, corrected, valid, op, user_mask_work, keep_unchanged)
    # Subtle edits (a smile, opened eyes, a small word) can fall under the normal threshold and be thrown away.
    # Look again more sensitively; accept only a small, local change (a big one would be the model's noise).
    if float(f.mean()) < 0.002:
        core2, f2 = compute_mask(src_work, corrected, valid, op, user_mask_work, keep_unchanged, sensitive=True)
        limit = 0.6 * (float(user_mask_work.mean()) + 0.02) if user_mask_work is not None and user_mask_work.any() else 0.15
        if 0 < float(f2.mean()) < limit:
            core, f = core2, f2
            info["sensitive"] = True
    info["changed_work"] = float(f.mean())
    info["core_work"] = core
    return corrected, f, info


def composite_full(src, corrected_work, mask_work):
    """Blend at full source resolution. src: uint8 BGR full-size. Returns (result uint8, mask uint8 full-size)."""
    H, W = src.shape[:2]
    if corrected_work.shape[:2] != (H, W):
        out = cv2.resize(corrected_work, (W, H), interpolation=cv2.INTER_LANCZOS4)
        m = cv2.resize(mask_work.astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
    else:
        out, m = corrected_work, mask_work.astype(np.float32)
    m = np.clip(m, 0, 1)
    m[m < 1.0 / 512] = 0  # exact zero outside => pixel-identical to the source
    res = src.copy()
    ys, xs = np.nonzero(m > 0)
    if len(ys):
        y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        mm = m[y0:y1, x0:x1, None]
        blend = src[y0:y1, x0:x1].astype(np.float32) * (1 - mm) + out[y0:y1, x0:x1].astype(np.float32) * mm
        blend = np.clip(blend + 0.5, 0, 255).astype(np.uint8)
        sel = (m[y0:y1, x0:x1] > 0)[..., None]
        res[y0:y1, x0:x1] = np.where(sel, blend, src[y0:y1, x0:x1])
    return res, np.clip(m * 255 + 0.5, 0, 255).astype(np.uint8)


# ----------------------------------------------------------------------------- sizes / prompts

def working_size(w, h, max_side, max_up=1.0):
    s = min(max_up, max_side / max(w, h))
    ww = max(16, int(round(w * s / 16.0)) * 16)
    hh = max(16, int(round(h * s / 16.0)) * 16)
    # rounding may push past max_side by <16px; clamp down
    while max(ww, hh) > max(max_side, 16) and max(ww, hh) > 16:
        if ww >= hh:
            ww -= 16
        else:
            hh -= 16
    return ww, hh


def boxes_mask(boxes, w, h):
    """Head-sized ellipses (uint8 0/1, size w x h) around normalized top-left face boxes."""
    m = np.zeros((h, w), np.uint8)
    for x, y, bw, bh in boxes:
        cx, cy = (x + bw / 2) * w, (y + bh / 2 - bh * 0.1) * h
        cv2.ellipse(m, (int(cx), int(cy)), (max(2, int(bw * w * 0.85)), max(2, int(bh * h * 1.0))), 0, 0, 360, 1, -1)
    return m


def zoom_region(mask01, min_side=384, max_frac=0.5):
    """Box (x0,y0,x1,y1) around a small painted area plus context, or None if the area is large."""
    h, w = mask01.shape
    ys, xs = np.nonzero(mask01)
    if not len(ys):
        return None
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    bw, bh = x1 - x0, y1 - y0
    side = max(bw, bh)
    m = max(0.4 * side, 0.04 * max(w, h))
    cw = min(w, max(bw + 2 * m, min_side, side * 0.75))
    ch = min(h, max(bh + 2 * m, min_side, side * 0.75))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    X0 = int(round(min(max(0, cx - cw / 2), w - cw)))
    Y0 = int(round(min(max(0, cy - ch / 2), h - ch)))
    X1, Y1 = int(min(w, X0 + round(cw))), int(min(h, Y0 + round(ch)))
    if (X1 - X0) * (Y1 - Y0) > max_frac * w * h:
        return None
    return X0, Y0, X1, Y1


def lift_shadows(img):
    """Brighten an under-exposed photo (local contrast on lightness) so details are visible; normal photos are unchanged."""
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    L = lab[..., 0]
    mean = float(L.mean()) / 255.0
    if mean >= 0.38:
        return img
    gamma = max(0.45, min(1.0, np.log(0.45) / np.log(max(mean, 0.02))))
    L2 = np.clip(255.0 * (L.astype(np.float32) / 255.0) ** gamma, 0, 255).astype(np.uint8)
    L2 = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(L2)
    lab[..., 0] = L2
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def red_overlay(img, mask01, alpha=0.5):
    out = img.astype(np.float32)
    red = np.array([0, 0, 255], np.float32)  # BGR
    m = (mask01.astype(np.float32) * alpha)[..., None]
    return np.clip(out * (1 - m) + red * m, 0, 255).astype(np.uint8)
