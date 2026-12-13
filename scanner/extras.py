"""The smaller scanner commands, as in src/Colors.swift, Dupes.swift, Edit.swift, PDF.swift and Trim.swift."""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import media as M
from .common import Progress, Tx, log, open_dbs


# ------------------------------------------------------------------ colours
def color_name(r, g, b):
    mx, mn = max(r, g, b), min(r, g, b)
    v, d = mx, mx - mn
    s = d / mx if mx > 0 else 0
    if v < 0.16:
        return "black"
    if s < 0.14 or d < 0.07:
        return "white" if v > 0.83 else ("black" if v < 0.3 else "gray")
    if s < 0.28:
        return None
    if mx == r:
        h = (g - b) / d
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    h *= 60
    if h < 0:
        h += 360
    if h < 14 or h >= 345:
        if s < 0.55:
            return "pink" if v > 0.75 else ("brown" if v < 0.6 else None)
        return "brown" if v < 0.4 else "red"
    if h < 42:
        return "brown" if (v < 0.62 or s < 0.55) else "orange"
    if h < 68:
        return "brown" if v < 0.5 else "yellow"
    if h < 160:
        return "green"
    if h < 195:
        return "teal"
    if h < 255:
        return "blue"
    if h < 290:
        return "purple"
    return "pink"


def color_fractions(im):
    W = H = 40
    px = np.asarray(im.convert("RGB").resize((W, H), Image.BILINEAR), dtype=np.float64) / 255
    acc, total, sat = {}, 0.0, 0.0
    for y in range(H):
        for x in range(W):
            r, g, b = px[y, x]
            mid = abs(x - (W - 1) / 2) < W / 4 and abs(y - (H - 1) / 2) < H / 4
            w = 2.0 if mid else 1.0
            total += w
            sat += (max(r, g, b) - min(r, g, b)) * w
            n = color_name(r, g, b)
            if n:
                acc[n] = acc.get(n, 0) + w
    out = {k: v / total for k, v in acc.items() if v / total >= 0.02}
    if sat / total < 0.035 and out.get("black", 0) < 0.55 and out.get("white", 0) < 0.45 and out.get("gray", 0) >= 0.25:
        out["bw"] = 1
    return out


def run_colors(p, everything=False):
    db, tdb = open_dbs(p)
    have = {} if everything else dict(db.execute("SELECT file_id, sig FROM color_scan"))
    todo = [(i, s) for i, s in db.execute("SELECT id, CAST(COALESCE(scanned_at,0) AS INTEGER) FROM files WHERE status='ok'") if have.get(i) != s]
    log("%d photos to look at for colours" % len(todo))
    if not todo:
        return
    prog = Progress(p.progress)
    prog.phase, prog.total, prog.done = "Finding colours", len(todo), 0
    for c0 in range(0, len(todo), 500):
        part = todo[c0:c0 + 500]
        res = []
        for i, s in part:
            row = tdb.execute("SELECT jpg FROM thumbs WHERE file_id=?", (i,)).fetchone()
            f = {}
            if row and row[0]:
                try:
                    f = color_fractions(Image.open(io.BytesIO(row[0])))
                except Exception:  # noqa: BLE001
                    pass
            res.append((i, s, f))
        with Tx(db):
            for i, s, f in res:
                db.execute("DELETE FROM file_colors WHERE file_id=?", (i,))
                db.executemany("INSERT INTO file_colors (file_id, color, frac) VALUES (?,?,?)", [(i, k, v) for k, v in f.items()])
                db.execute("INSERT OR REPLACE INTO color_scan (file_id, sig) VALUES (?,?)", (i, s))
        prog.done += len(part)
        prog.write()
    db.execute("DELETE FROM file_colors WHERE file_id NOT IN (SELECT id FROM files)")
    db.execute("DELETE FROM color_scan WHERE file_id NOT IN (SELECT id FROM files)")


# ------------------------------------------------------------------ "More like this": a small picture fingerprint
def fingerprint(im):
    """colour layout (4x4 cells, Lab-ish means) + 8x8 grey structure + colour histogram, unit length"""
    a = np.asarray(im.convert("RGB").resize((32, 32), Image.BILINEAR), dtype=np.float32) / 255
    cells = a.reshape(4, 8, 4, 8, 3).mean(axis=(1, 3)).flatten()
    grey = np.asarray(im.convert("L").resize((8, 8), Image.BILINEAR), dtype=np.float32).flatten() / 255
    grey = grey - grey.mean()
    q = (a * 3.999).astype(int)
    hist = np.bincount((q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]).flatten(), minlength=64).astype(np.float32)
    hist = np.sqrt(hist / hist.sum())
    v = np.concatenate([cells - cells.mean(), grey * 1.5, hist * 1.2])
    return (v / (np.linalg.norm(v) + 1e-9)).astype(np.float32)


def run_features(p, everything=False):
    db, tdb = open_dbs(p)
    have = {} if everything else dict(db.execute("SELECT file_id, sig FROM file_features"))
    todo = [(i, s) for i, s in db.execute("SELECT id, CAST(COALESCE(scanned_at,0) AS INTEGER) FROM files WHERE status='ok'") if have.get(i) != s]
    for c0 in range(0, len(todo), 500):
        rows = []
        for i, s in todo[c0:c0 + 500]:
            r = tdb.execute("SELECT jpg FROM thumbs WHERE file_id=?", (i,)).fetchone()
            if r and r[0]:
                try:
                    rows.append((i, s, fingerprint(Image.open(io.BytesIO(r[0]))).tobytes()))
                except Exception:  # noqa: BLE001
                    pass
        with Tx(db):
            db.executemany("INSERT OR REPLACE INTO file_features (file_id, sig, fp) VALUES (?,?,?)", rows)
    db.execute("DELETE FROM file_features WHERE file_id NOT IN (SELECT id FROM files)")
    if todo:
        log("Fingerprints for 'More like this': %d photos" % len(todo))


def run_similar(p, fid, count):
    db, _ = open_dbs(p)
    rows = db.execute("SELECT x.file_id, x.fp FROM file_features x JOIN files f ON f.id=x.file_id WHERE f.status='ok'").fetchall()
    ids = [r[0] for r in rows]
    if fid not in ids:
        print("[]")
        return
    E = np.stack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
    s = E @ E[ids.index(fid)]
    order = np.argsort(-s)[:count + 1]
    print(json.dumps([[ids[i], round(float(s[i]), 4)] for i in order if ids[i] != fid][:count]))


# ------------------------------------------------------------------ duplicates
def keeper_rank(path):
    if re.search(r"(^|/)Photos from \d{4}/", path):
        return 0
    if path.startswith("Google Photos/") or "Takeout/" in path:
        return 1
    return 2


def sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for b in iter(lambda: fh.read(4 << 20), b""):
                h.update(b)
    except OSError:
        return None
    return h.hexdigest()


def run_dupes(p):
    db, tdb = open_dbs(p)
    fs = {}
    for r in db.execute("""SELECT id, path, COALESCE(size,0), kind, taken, COALESCE(width,0), COALESCE(height,0), COALESCE(duration,0),
            CAST(COALESCE(scanned_at,0) AS INTEGER) FROM files WHERE status='ok' AND path NOT LIKE 'Edited Photos from App/%'"""):
        fs[r[0]] = dict(id=r[0], path=r[1], size=r[2], kind=r[3], taken=r[4], w=r[5], h=r[6], dur=r[7], sig=r[8])
    parent = {}

    def find(x):
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    def union(a, b):
        parent.setdefault(a, a)
        parent.setdefault(b, b)
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    bySize = {}
    for f in fs.values():
        if f["size"] > 0:
            bySize.setdefault(f["size"], []).append(f["id"])
    sha, haveSig = {}, {}
    for i, s, h in db.execute("SELECT file_id, sig, sha FROM file_hash"):
        haveSig[i] = s
        if h:
            sha[i] = h
    cand = [i for ids in bySize.values() if len(ids) > 1 for i in ids if haveSig.get(i) != fs[i]["sig"]]
    log("Duplicates: %d same-size files to compare" % len(cand))
    for c0 in range(0, len(cand), 50):
        res = [(i, sha256(os.path.join(p.photos, *fs[i]["path"].split("/")))) for i in cand[c0:c0 + 50]]
        with Tx(db):
            for i, h in res:
                sha[i] = h
                db.execute("INSERT OR REPLACE INTO file_hash (file_id, sig, sha) VALUES (?,?,?)", (i, fs[i]["sig"], h))
    bySha = {}
    for i, h in sha.items():
        if i in fs and h and len(bySize.get(fs[i]["size"], [])) > 1:
            bySha.setdefault(h, []).append(i)
    for ids in bySha.values():
        for i in ids[1:]:
            union(ids[0], i)
    tiny, tinySig = {}, {}
    for i, s, g in db.execute("SELECT file_id, sig, g FROM file_tiny"):
        tinySig[i] = s
        if g:
            tiny[i] = np.frombuffer(g, dtype=np.uint8).astype(np.int32)
    dated = sorted([f for f in fs.values() if f["taken"] and f["taken"] > 0], key=lambda f: f["taken"])
    near = set()
    for i in range(len(dated)):
        j = i + 1
        while j < len(dated) and dated[j]["taken"] - dated[i]["taken"] <= 1:
            if dated[j]["kind"] == dated[i]["kind"]:
                near.update((dated[i]["id"], dated[j]["id"]))
            j += 1
    todo = [i for i in near if tinySig.get(i) != fs[i]["sig"]]
    for c0 in range(0, len(todo), 400):
        out = []
        for i in todo[c0:c0 + 400]:
            r = tdb.execute("SELECT jpg FROM thumbs WHERE file_id=?", (i,)).fetchone()
            g = None
            if r and r[0]:
                try:
                    g = np.asarray(Image.open(io.BytesIO(r[0])).convert("L").resize((16, 16), Image.BILINEAR), dtype=np.uint8).tobytes()
                except Exception:  # noqa: BLE001
                    pass
            out.append((i, g))
        with Tx(db):
            for i, g in out:
                if g:
                    tiny[i] = np.frombuffer(g, dtype=np.uint8).astype(np.int32)
                db.execute("INSERT OR REPLACE INTO file_tiny (file_id, sig, g) VALUES (?,?,?)", (i, fs[i]["sig"], g))

    def stem(path):
        s = os.path.splitext(path.rsplit("/", 1)[-1])[0].lower()
        return re.sub(r"\s*\(\d+\)$", "", s)

    def folder(path):
        return path.rsplit("/", 1)[0] if "/" in path else ""
    resaved = 0
    for i in range(len(dated)):
        a = dated[i]
        ga = tiny.get(a["id"])
        if ga is None or a["w"] <= 0 or a["h"] <= 0:
            continue
        j = i + 1
        while j < len(dated) and dated[j]["taken"] - a["taken"] <= 1:
            b = dated[j]
            j += 1
            gb = tiny.get(b["id"])
            if b["kind"] != a["kind"] or gb is None or b["w"] <= 0 or b["h"] <= 0:
                continue
            if a["id"] in parent and b["id"] in parent and find(a["id"]) == find(b["id"]):
                continue
            ra = a["w"] / a["h"]
            if abs(ra - b["w"] / b["h"]) > 0.02 * ra:
                continue
            sa, sb = stem(a["path"]), stem(b["path"])
            if ("-edited" in sa) != ("-edited" in sb):
                continue
            if folder(a["path"]) == folder(b["path"]) and (sa != sb or not re.search(r"\d{3}", sa)):
                continue
            if a["kind"] == "video" and abs(a["dur"] - b["dur"]) > 0.3:
                continue
            if np.abs(ga - gb).sum() / 256 <= (4.0 if a["kind"] == "video" else 3.0):
                union(a["id"], b["id"])
                resaved += 1
    groups = {}
    for i in parent:
        groups.setdefault(find(i), []).append(i)
    with Tx(db):
        db.execute("DELETE FROM dupe_groups")
        for ids in groups.values():
            if len(ids) < 2:
                continue
            exact = len({sha.get(i) or "-%d" % i for i in ids}) == 1
            keep = max(ids, key=lambda i: (keeper_rank(fs[i]["path"]), fs[i]["w"] * fs[i]["h"], fs[i]["size"], -len(fs[i]["path"]), -i))
            g = min(ids)
            for i in ids:
                db.execute("INSERT INTO dupe_groups (file_id, grp, kind, keep) VALUES (?,?,?,?)", (i, g, "exact" if exact else "resaved", int(i == keep)))
    db.execute("DELETE FROM file_hash WHERE file_id NOT IN (SELECT id FROM files)")
    db.execute("DELETE FROM file_tiny WHERE file_id NOT IN (SELECT id FROM files)")
    ng = [g for g in groups.values() if len(g) > 1]
    log("Duplicates: %d groups (%d extra copies; %d re-saved matches)" % (len(ng), sum(len(g) - 1 for g in ng), resaved))


# ------------------------------------------------------------------ single-file helpers for the server
def _any_image(src, mx):
    got = M.load_image(src, mx)
    if got:
        return got[0]
    return M.video_poster(src, mx)


def preview(src, dst, mx, quality=85):
    im = _any_image(src, mx)
    if im is None:
        sys.exit(2)
    im.save(dst, "JPEG", quality=quality)


def save_meta(orig, edited, out):
    """the edited JPEG with the original's date, place and camera details (EXIF), upright, marked as made by VisView"""
    tmp = os.path.join(os.path.dirname(out), "." + os.path.basename(out) + ".part")
    im = Image.open(edited)
    exif = Image.Exif()
    try:
        src = Image.open(orig)
        exif = src.getexif()
    except Exception:  # noqa: BLE001
        pass
    exif[0x0112] = 1
    exif[0x0131] = "VisView"
    for tag in (0xA002, 0xA003):   # pixel sizes of the original
        try:
            sub = exif.get_ifd(0x8769)
            sub.pop(tag, None)
        except Exception:  # noqa: BLE001
            pass
    if (edited.lower().endswith((".jpg", ".jpeg"))) and im.format == "JPEG":
        im.save(tmp, "JPEG", quality="keep", exif=exif.tobytes())
    else:
        im.convert("RGB").save(tmp, "JPEG", quality=95, exif=exif.tobytes())
    os.replace(tmp, out)


def trash(path):
    """move to the Recycle Bin / Trash; prints where it went (or 'ok' when the system doesn't say)"""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        print("error: no such file")
        sys.exit(1)
    try:
        if sys.platform == "win32":
            _trash_windows(path)
            print("ok")
        elif sys.platform == "darwin":
            r = subprocess.run(["osascript", "-e", 'tell application "Finder" to delete POSIX file "%s"' % path.replace('"', '\\"')],
                               capture_output=True, text=True)
            if r.returncode:
                raise OSError(r.stderr.strip())
            print("ok")
        else:
            print(_trash_freedesktop(path))
    except Exception as e:  # noqa: BLE001
        print("error: %s" % e)
        sys.exit(1)


def _trash_windows(path):
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]
    op = SHFILEOPSTRUCTW(None, 3, path + "\0", None, 0x0040 | 0x0010 | 0x0400 | 0x0004, False, None, None)   # DELETE, ALLOWUNDO|NOCONFIRMATION|NOERRORUI|SILENT
    r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if r != 0 or op.fAnyOperationsAborted:
        raise OSError("the Recycle Bin refused (code %d)" % r)


def _trash_freedesktop(path):
    """the freedesktop.org Trash (GNOME, KDE, Xfce…): file goes to ~/.local/share/Trash/files with an .trashinfo record"""
    import urllib.parse
    base = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "Trash")
    files, info = os.path.join(base, "files"), os.path.join(base, "info")
    os.makedirs(files, exist_ok=True)
    os.makedirs(info, exist_ok=True)
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    n = 1
    while os.path.exists(os.path.join(files, name)) or os.path.exists(os.path.join(info, name + ".trashinfo")):
        n += 1
        name = "%s.%d%s" % (stem, n, ext)
    with open(os.path.join(info, name + ".trashinfo"), "w", encoding="utf-8") as fh:
        fh.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (urllib.parse.quote(path), time.strftime("%Y-%m-%dT%H:%M:%S")))
    shutil.move(path, os.path.join(files, name))
    return os.path.join(files, name)


def _ffmpeg_or_exit():
    ff = M.ffmpeg_path()
    if not ff:
        log("ffmpeg not found")
        sys.exit(3)
    return ff


def playable(src, dst):
    ff = _ffmpeg_or_exit()
    r = subprocess.run([ff, "-y", "-v", "error", "-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "22", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst],
                       capture_output=True, text=True)
    if r.returncode != 0:
        log("playable: " + r.stderr[-400:])
        sys.exit(1)


def trim(src, dst, start, end):
    ff = _ffmpeg_or_exit()
    r = subprocess.run([ff, "-y", "-v", "error", "-ss", "%.3f" % start, "-to", "%.3f" % end, "-i", src, "-map", "0", "-c", "copy",
                        "-avoid_negative_ts", "make_zero", dst], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr[-400:])
        sys.exit(1)


def pdf(out, title, lst):
    with open(lst, encoding="utf-8") as fh:
        lines = [l.rstrip("\n").split("\t", 1) for l in fh if l.strip()]
    W, H = 1240, 1754   # A4 at 150 dpi
    try:
        font_b = ImageFont.truetype("DejaVuSans-Bold.ttf", 60)
        font = ImageFont.truetype("DejaVuSans.ttf", 28)
    except OSError:
        try:
            font_b = ImageFont.load_default(60)
            font = ImageFont.load_default(28)
        except TypeError:
            font_b = font = ImageFont.load_default()
    pages = []
    cover = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(cover)
    d.text((W / 2, H * 0.42), title, fill=(25, 25, 25), font=font_b, anchor="mm")
    d.text((W / 2, H * 0.47), "%d photo%s" % (len(lines), "" if len(lines) == 1 else "s"), fill=(100, 100, 100), font=font, anchor="mm")
    pages.append(cover)
    for n, l in enumerate(lines, 1):
        im = _any_image(l[0], 2200)
        if im is None:
            continue
        pg = Image.new("RGB", (W, H), "white")
        aw, ah = W - 150, H - 300
        s = min(aw / im.width, ah / im.height)
        im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
        pg.paste(im, ((W - im.width) // 2, 75 + (ah - im.height) // 2))
        if len(l) > 1 and l[1]:
            ImageDraw.Draw(pg).text((W / 2, H - 120), l[1][:120], fill=(90, 90, 90), font=font, anchor="mm")
        pages.append(pg)
        print("progress %d" % n, flush=True)
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=150, quality=85, title=title)


# ---------- auto-straighten (the Mac uses Vision's horizon detector) ----------
def horizon(src):
    """The tilt of the photo in degrees, as Vision reports it (the angle of its long near-level lines in image
    coordinates, so a photo turned 5° anticlockwise gives -5), or 0 when there is no clear horizon or edge.
    Only long straight lines that agree count: tuned on 64 photos against Vision to make no wrong correction, so it
    straightens horizons, buildings and tables but leaves snapshots without such lines alone (Vision's learned
    detector also catches those)."""
    import cv2
    try:
        im = M.load_image(src)
        im = im[0] if isinstance(im, tuple) else im
    except Exception:
        return 0.0
    if im is None:
        return 0.0
    im.thumbnail((1200, 1200))
    g = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2GRAY)
    g = cv2.GaussianBlur(g, (5, 5), 0)
    h, w = g.shape
    edges = cv2.Canny(g, 80, 200)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720, threshold=50, minLineLength=int(w * 0.3), maxLineGap=int(w * 0.02))
    if lines is None:
        return 0.0
    angs, wts = [], []
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4).astype(float):
        a = np.degrees(np.arctan2(y2 - y1, x2 - x1))
        a = (a + 90) % 180 - 90            # -90..90
        ln = float(np.hypot(x2 - x1, y2 - y1))
        if abs(a) <= 12:                   # near level: a horizon, a table, a roof line
            angs.append(a)
            wts.append(ln)
        elif abs(abs(a) - 90) <= 6:        # near upright: walls and poles
            angs.append(a - 90 if a > 0 else a + 90)
            wts.append(ln)
    if not angs or sum(wts) < w * 0.5:
        return 0.0
    order = np.argsort(angs)
    a, wt = np.array(angs)[order], np.array(wts)[order]
    med = float(a[np.searchsorted(np.cumsum(wt), wt.sum() / 2)])
    near = np.abs(a - med) <= 1.0          # the lines must agree, or it's a slanted scene rather than a tilted photo
    if wt[near].sum() < 0.8 * wt.sum():
        return 0.0
    ang = float(np.average(a[near], weights=wt[near]))
    return round(ang, 3) if 0.3 <= abs(ang) <= 12 else 0.0


# ---------- subject and person masks for the editor (the Mac uses Vision) ----------
def _seg(net, im, size, mean, std):
    a = np.asarray(im.resize((size, size), Image.LANCZOS), np.float32)
    a = a / max(float(a.max()), 1e-6)
    a = (a - np.array(mean, np.float32)) / np.array(std, np.float32)
    net.setInput(a.transpose(2, 0, 1)[None])
    o = np.asarray(net.forward(), np.float32).reshape(-1, size, size)[0]
    o = (o - o.min()) / max(float(o.max() - o.min()), 1e-6)
    return Image.fromarray((o * 255).astype(np.uint8)).resize(im.size, Image.LANCZOS)


def masks(src, out_dir, max_pixel=1600):
    """subject.png (ISNet: whatever stands out) and person.png (U²-Net human segmentation) in out_dir, white = selected,
    plus info.json — the same files the Mac's Vision version writes. Models: $FG_EDIT_MODELS (plugins/facemodels.py)."""
    import cv2
    d = os.environ.get("FG_EDIT_MODELS") or ""
    sub_m, per_m = os.path.join(d, "isnet-general-use.onnx"), os.path.join(d, "u2net_human_seg.onnx")
    if not os.path.isfile(sub_m):
        print(json.dumps({"error": "the cut-out models aren't installed (Settings › Smart features)"}))
        sys.exit(2)
    r = M.load_image(src, max_pixel)
    if not r:
        sys.exit(2)
    im = r[0].convert("RGB")
    w, h = im.size
    os.makedirs(out_dir, exist_ok=True)
    info = {"width": w, "height": h}
    sub = _seg(cv2.dnn.readNetFromONNX(sub_m), im, 1024, (0.485, 0.456, 0.406), (1, 1, 1))
    if np.asarray(sub).mean() > 2:
        sub.save(os.path.join(out_dir, "subject.png"))
        info.update(subject=True, instances=1)
    if os.path.isfile(per_m):
        per = _seg(cv2.dnn.readNetFromONNX(per_m), im, 320, (0.485, 0.456, 0.406), (0.229, 0.224, 0.225))
        pa = np.asarray(per)
        if (pa > 128).mean() > 0.005:   # an empty person mask is no use
            per.save(os.path.join(out_dir, "person.png"))
            info["person"] = True
    with open(os.path.join(out_dir, "info.json"), "w") as fh:
        json.dump(info, fh)
    print(json.dumps(info))
