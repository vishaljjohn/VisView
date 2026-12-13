#!/usr/bin/env python3
"""Smoke test of the cross-platform version (Python scanner + server), for Windows, Linux and macOS (CI runs it on all three).
Makes a small library of generated pictures in a temporary folder (dates, GPS, a copy, a PNG, a sidecar), scans it with
scanner/facegroups.py, starts the server against it and drives the API. Never touches your photos.
  python tests/smoke_python.py [--keep]     (FG_FACE_MODELS=<dir with the two .onnx files> also checks faces)"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
FAILS = []


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + ("" if ok else "  — " + str(detail)[:300]), flush=True)
    if not ok:
        FAILS.append(name)


def make_library(lib):
    from PIL import Image, ImageDraw
    os.makedirs(os.path.join(lib, "Trips", "Paris"), exist_ok=True)
    os.makedirs(os.path.join(lib, "Home"), exist_ok=True)
    colours = [(200, 40, 40), (40, 160, 60), (30, 80, 200), (230, 200, 40), (120, 120, 120), (250, 250, 250)]

    def pic(path, rgb, date=None, gps=None, size=(1200, 800), fmt="JPEG"):
        im = Image.new("RGB", size, rgb)
        d = ImageDraw.Draw(im)
        d.ellipse((size[0] * 0.3, size[1] * 0.2, size[0] * 0.7, size[1] * 0.8), fill=tuple(255 - c for c in rgb))
        ex = Image.Exif()
        if date:
            ex.get_ifd(0x8769)[0x9003] = date
        if gps:
            ex.get_ifd(0x8825).update({1: "N", 2: (gps[0], 0.0, 0.0), 3: "E", 4: (gps[1], 0.0, 0.0)})
        im.save(path, fmt, **({"exif": ex.tobytes()} if fmt == "JPEG" else {}))
    for i, c in enumerate(colours[:4]):
        pic(os.path.join(lib, "Trips", "Paris", "IMG_%04d.jpg" % (100 + i)), c, "2019:06:0%d 12:00:00" % (i + 1), (48.86, 2.35))
    pic(os.path.join(lib, "Home", "IMG_20200105_101500.jpg"), colours[4])            # date from the file name
    pic(os.path.join(lib, "Home", "drawing.png"), colours[5], fmt="PNG")
    shutil.copy2(os.path.join(lib, "Trips", "Paris", "IMG_0100.jpg"), os.path.join(lib, "Home", "IMG_0100 copy.jpg"))   # exact copy
    pic(os.path.join(lib, "Home", "scan.jpg"), (90, 60, 30))
    with open(os.path.join(lib, "Home", "scan.jpg.json"), "w") as fh:   # a Google Takeout sidecar
        json.dump({"photoTakenTime": {"timestamp": "1262347200"}, "geoData": {"latitude": 40.71, "longitude": -74.0}}, fh)
    with open(os.path.join(lib, "Home", "notes.txt"), "w") as fh:
        fh.write("not a photo")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def get(base, p):
    with urllib.request.urlopen(base + p, timeout=60) as r:
        body = r.read()
        return json.loads(body) if r.headers.get("Content-Type", "").startswith("application/json") else body


def post(base, p, body):
    req = urllib.request.Request(base + p, data=json.dumps(body).encode(), method="POST",
                                 headers={"Origin": base, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def main():
    tmp = tempfile.mkdtemp(prefix="visview-smoke-")
    lib, store = os.path.join(tmp, "Photos"), os.path.join(tmp, "store")
    make_library(lib)
    env = dict(os.environ, FG_LIBRARY=lib, FG_STORE=store, FG_SCANNER="python", FG_BACKUP_MIRROR="0", PYTHONUTF8="1",
               FG_PEOPLE_MEMORY=os.path.join(tmp, "mem.json"), FG_TILE_CACHE=os.path.join(tmp, "tiles"))
    scanner = [sys.executable, os.path.join(CODE, "scanner", "facegroups.py")]
    print("Scanning a generated library in", tmp)
    t0 = time.time()
    r = subprocess.run(scanner + ["all"], env=env, capture_output=True, text=True, timeout=600)
    check("scanner 'all' finishes", r.returncode == 0, r.stdout[-800:] + r.stderr[-800:])
    if r.returncode != 0:
        sys.exit("The scanner failed; is everything in requirements.txt installed for %s?" % sys.executable)
    # auto-straighten: a level scene turned 5° anticlockwise reads -5 (Vision's convention)
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1600, 1000), (120, 170, 230))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 560, 1600, 1000), fill=(20, 60, 110))
    d.rectangle((300, 250, 520, 560), fill=(200, 190, 170))
    tilted = os.path.join(tmp, "tilted.jpg")
    im.rotate(5, resample=Image.BICUBIC, fillcolor=(120, 170, 230)).crop((150, 100, 1450, 900)).save(tilted, quality=92)
    hz = subprocess.run(scanner + ["horizon", tilted], env=env, capture_output=True, text=True, timeout=120).stdout.strip()
    check("auto-straighten finds a 5° tilt", hz and abs(float(hz.splitlines()[-1]) + 5) < 0.5, hz)
    # search by description: the tokenizer gives CLIP's own ids (a tiny vocabulary stands in for the 1.6 MB one)
    sys.path.insert(0, CODE)
    from scanner.clip import Tokenizer
    tdir = os.path.join(tmp, "tok")
    os.makedirs(tdir)
    with open(os.path.join(tdir, "vocab.json"), "w") as fh:
        json.dump({"a</w>": 320, "cat</w>": 2368, "c": 66, "a": 64, "t</w>": 83, "ca": 600}, fh)
    with open(os.path.join(tdir, "merges.txt"), "w") as fh:
        fh.write("#version: 0.2\nc a\nca t</w>\n")
    ids = Tokenizer(tdir).encode("A   CAT")[0][:5].tolist()
    check("the search tokenizer (lower case, byte-pair merges, start/end marks)", ids == [49406, 320, 2368, 49407, 0], ids)
    # search in other languages: the multilingual model's WordPiece tokenizer (cased, accents kept, CJK split)
    from scanner.mclip import WordPiece
    with open(os.path.join(tdir, "wp.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(["[PAD]", "[UNK]", "[CLS]", "[SEP]", "per", "##ro", "en", "la", "playa", "犬", "!"]))
    wp = WordPiece(os.path.join(tdir, "wp.txt")).encode("perro en la playa 犬!")[0].tolist()
    check("the multilingual search tokenizer (word pieces, CJK, punctuation)", wp == [2, 4, 5, 6, 7, 8, 9, 10, 3], wp)
    # star ratings and captions into an XMP sidecar, keeping another app's own fields
    from plugins.ratings import read_xmp, write_xmp
    pic = os.path.join(tmp, "xmp-test.jpg")
    open(pic, "wb").close()
    with open(os.path.join(tmp, "xmp-test.xmp"), "w", encoding="utf-8") as fh:
        fh.write('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                 '<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" '
                 'crs:Exposure2012="+0.35"><xmp:Rating>3</xmp:Rating></rdf:Description></rdf:RDF></x:xmpmeta>')
    before = read_xmp(pic)
    write_xmp(pic, rating=5, caption="Été à la plage", fields=("rating", "caption"))
    after, raw = read_xmp(pic), open(os.path.join(tmp, "xmp-test.xmp"), encoding="utf-8").read()
    check("XMP sidecars: read another app's rating, write ours, keep its other fields",
          before.get("rating") == 3 and after == {"rating": 5, "caption": "Été à la plage"} and "Exposure2012" in raw, (before, after))
    import sqlite3
    c = sqlite3.connect(os.path.join(store, "data", "index.sqlite"))
    n = dict(c.execute("SELECT status, COUNT(*) FROM files GROUP BY 1"))
    check("all 8 pictures indexed, none failed", n == {"ok": 8}, n)
    srcs = dict(c.execute("SELECT path, taken_src FROM files"))
    check("dates: EXIF, file name, Takeout sidecar", srcs.get("Trips/Paris/IMG_0100.jpg") == "exif" and srcs.get("Home/IMG_20200105_101500.jpg") == "filename"
          and srcs.get("Home/scan.jpg") == "takeout", srcs)
    pl = c.execute("SELECT locality, country FROM places WHERE country IS NOT NULL").fetchall()
    check("places named offline (Paris, France)", ("Paris", "France") in pl, pl)
    pr = c.execute("SELECT region FROM places WHERE locality='Paris'").fetchone()
    check("regions named offline from GeoNames (Île-de-France)", pr and pr[0] == "Île-de-France", pr)
    check("duplicate copy found", c.execute("SELECT COUNT(*) FROM dupe_groups").fetchone()[0] == 2)
    check("colours found", c.execute("SELECT COUNT(DISTINCT file_id) FROM file_colors").fetchone()[0] >= 6)
    tc = sqlite3.connect(os.path.join(store, "data", "thumbs.sqlite"))
    check("thumbnails made", tc.execute("SELECT COUNT(*) FROM thumbs").fetchone()[0] == 8)
    print("  (scan took %.1f s)" % (time.time() - t0))

    port = free_port()
    log = open(os.path.join(tmp, "server.log"), "w")
    srv = subprocess.Popen([sys.executable, os.path.join(CODE, "server.py"), "--no-browser"], cwd=CODE, stdout=log, stderr=subprocess.STDOUT,
                           env=dict(env, FACEGROUPS_PORT=str(port)))
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(60):
            try:
                get(base, "/api/status")
                break
            except OSError:
                time.sleep(0.5)
        st = get(base, "/api/status")
        check("server starts", isinstance(st, dict), st)
        ph = get(base, "/api/photos?limit=50")
        items = ph.get("items", [])
        check("photos list", len(items) == 8, len(items))
        fid = next((i["id"] for i in items if i["path"].endswith("IMG_0101.jpg")), items[0]["id"] if items else 1)
        for p in ["/", "/api/folders", "/api/places", "/api/people", "/api/stats", "/api/storage", "/api/smart/status", "/api/facemodels"]:
            try:
                get(base, p)
                check("GET " + p, True)
            except Exception as e:  # noqa: BLE001
                check("GET " + p, False, e)
        for p in ["/thumb/%d" % fid, "/preview/%d" % fid, "/editsource/%d" % fid, "/original/%d" % fid]:
            b = get(base, p)
            check("image " + p, isinstance(b, bytes) and len(b) > 500, type(b))
        like = get(base, "/api/photos?like=%d" % fid).get("items", [])
        check("More like this", len(like) >= 3, len(like))
        sm = get(base, "/api/smart/status")
        check("Mac-only features say so; search by description is offered", sm.get("mac_only") is True and sm.get("search", {}).get("engine") == "clip-vit-b32", sm)
        em = get(base, "/api/editmodels")
        check("the cut-out models can be installed", em.get("installed") is False and em.get("mb", 0) > 300, em)
        fx = post(base, "/api/fix", {"ids": [fid], "lat": 51.5, "lon": -0.12})
        check("set a location", fx.get("ok") or "error" not in fx, fx)
        r = post(base, "/api/scan", {"mode": "rescan"})
        check("rescan starts", r.get("started") is not None, r)
        for _ in range(240):
            time.sleep(0.5)
            if not get(base, "/api/status").get("running"):
                break
        row = c.execute("SELECT lat, geo_src FROM files WHERE id=?", (fid,)).fetchone()
        check("your location survives a rescan", row and abs(row[0] - 51.5) < 1e-6 and row[1] == "set", row)
        if sys.platform != "darwin":
            victim = os.path.join(lib, "Home", "drawing.png")
            r = subprocess.run(scanner + ["trash", victim], env=env, capture_output=True, text=True, timeout=60)
            check("trash moves a file to the Recycle Bin / Trash", r.returncode == 0 and not os.path.exists(victim), r.stdout + r.stderr)
    finally:
        srv.terminate()
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()
        log.close()
        if FAILS:
            with open(os.path.join(tmp, "server.log"), errors="replace") as fh:
                print("---- server log (end) ----\n" + fh.read()[-3000:])
    if "--keep" not in sys.argv and not FAILS:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d failed" % len(FAILS) if FAILS else "\nAll passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
