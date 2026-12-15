#!/usr/bin/env python3
"""Checks that the app still works after a change. Copies tests/sample/ to a temporary folder, scans it with bin/facegroups,
starts the server on a free port against that copy and drives the API like the page does. Never touches your library.
Usage: python3 tests/run_tests.py [--keep] [--quick] [--app] [--speed]   (--keep: leave the temporary folder; --quick: skip the static
checks; --app: test the installed Mac app's copy of the server and scanner instead of this folder's; --speed: also
tests/speed.py, timings on the real library)
What it covers and how to add a check: docs/tests.md"""
import base64
import glob
import gzip
import hashlib
import json
import os
import py_compile
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(APP, "tests", "sample")
INSTALLED = os.environ.get("FG_TEST_APP") or os.path.join(os.path.dirname(APP), "VisView.app", "Contents", "Resources")   # build_app.sh points this at a new build
CODE = INSTALLED if "--app" in sys.argv else APP   # where the server and scanner under test live
BIN = os.path.join(CODE, "bin", "facegroups")
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"   # part of macOS
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("  ok    " if ok else "  FAIL  ") + name + ("" if ok or not detail else "  — " + str(detail)[:300]), flush=True)
    return bool(ok)


class Api:
    def __init__(self, port):
        self.base = "http://127.0.0.1:%d" % port

    def get(self, p):
        with urllib.request.urlopen(self.base + p, timeout=60) as r:
            return json.loads(r.read())

    def raw(self, p):
        with urllib.request.urlopen(self.base + p, timeout=60) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()

    def post(self, p, body=None, data=None):
        req = urllib.request.Request(self.base + p, data=data if data is not None else json.dumps(body or {}).encode(),
                                     headers={"Origin": self.base, "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return {"error": "HTTP %d %s" % (e.code, e.read()[:200])}


# ---------- static checks: every file still parses, the app bundle gets every module, size budgets ----------
def static_checks():
    print("Static checks")
    bad = []
    for f in glob.glob(os.path.join(APP, "*.py")) + glob.glob(os.path.join(APP, "plugins", "*.py")) + glob.glob(os.path.join(APP, "ai", "*.py")) + glob.glob(os.path.join(APP, "tools", "*.py")):
        try:
            py_compile.compile(f, cfile=os.path.join(tempfile.gettempdir(), "fg-pyc"), doraise=True)
        except py_compile.PyCompileError as e:
            bad.append(str(e))
    check("Python files compile", not bad, "; ".join(bad))
    js = glob.glob(os.path.join(APP, "web", "*.js")) + glob.glob(os.path.join(APP, "web", "plugins", "*.js"))
    if os.path.exists(JSC):   # macOS's own JavaScript engine (the one the app's window uses): no install needed
        prog = "var bad=[];%s;print(bad.join('\\n'))" % ";".join(
            "try{checkSyntax(%s)}catch(e){bad.push(%s+': '+e)}" % (json.dumps(f), json.dumps(os.path.relpath(f, APP))) for f in js)
        r = subprocess.run([JSC, "-e", prog], capture_output=True, text=True)
        out = (r.stdout + r.stderr).strip()
        check("JavaScript files parse (%d files)" % len(js), r.returncode == 0 and not out, out)
    else:
        print("  skip  JavaScript check (JavaScriptCore not found)")
    # the Mac app copies the server modules one by one: a new module that isn't listed breaks the installed app
    src = "".join(open(p).read() for p in [os.path.join(APP, "server.py")] + glob.glob(os.path.join(APP, "*.py")) + glob.glob(os.path.join(APP, "plugins", "*.py")))
    mods = sorted({m for m in re.findall(r"^\s*(?:import|from) (\w+)", src, re.M) if os.path.exists(os.path.join(APP, m + ".py")) and m != "server"})
    build = open(os.path.join(APP, "mac", "build_app.sh")).read()
    missing = [m for m in mods if not re.search(r"\b%s\.py\b" % m, build)]
    check("Mac app build copies every server module", not missing, "missing from mac/build_app.sh: " + ", ".join(missing))
    r = subprocess.run([sys.executable, os.path.join(APP, "tools", "check_budgets.py")], capture_output=True, text=True)
    check("Size budgets", r.returncode == 0, r.stdout.strip()[-300:])


# ---------- the scan and the server, on a copy of the sample ----------
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def scan(env, lib, store, log):
    t = time.time()
    with open(log, "w") as fh:
        r = subprocess.run([BIN, "all"], env=env, stdout=fh, stderr=subprocess.STDOUT, timeout=900)
    check("Scan of the sample finishes (%.0f s)" % (time.time() - t), r.returncode == 0, open(log).read()[-400:])
    return r.returncode == 0


def start_server(env, log):
    fh = open(log, "w")
    p = subprocess.Popen([sys.executable, os.path.join(CODE, "server.py"), "--no-browser"], env=env, cwd=CODE, stdout=fh, stderr=subprocess.STDOUT)
    for _ in range(120):
        time.sleep(0.5)
        txt = open(log).read()
        m = re.search(r"running at http://127\.0\.0\.1:(\d+)/", txt)
        if m:
            return p, int(m.group(1))
        if p.poll() is not None:
            break
    check("Server starts", False, open(log).read()[-600:])
    p.kill()
    return None, None


def api_checks(a, lib, store):
    print("Library")
    st = a.get("/api/stats")
    # 16 files: b02-edited.jpg is a Google-style edit of b02.jpg, so the original is not listed (15 photos; both files' faces count)
    check("Stats: 15 photos, 14 faces", st.get("photos") == 15 and st.get("faces") == 14, {k: st.get(k) for k in ("photos", "faces", "people")})
    check("Stats: faces grouped into 2–4 people", 2 <= (st.get("people") or 0) <= 4, st.get("people"))
    ph = a.get("/api/photos?limit=100")
    items = ph.get("items") or []
    check("Photos list has every photo", len(items) == 15, len(items))
    byname = {os.path.basename(i.get("path", "")): i for i in items}
    check("Google '-edited' copy shows instead of its original", "b02-edited.jpg" in byname and "b02.jpg" not in byname, sorted(byname))
    first = items[0]["id"] if items else 0
    code, ctype, body = a.raw("/thumb/%d" % first)
    check("Thumbnails are served", code == 200 and body[:2] == b"\xff\xd8", ctype)
    a.get("/api/folders")

    print("People")
    people = a.get("/api/people").get("people") or []
    check("People list", len(people) >= 2, len(people))
    check("People list says when each person's newest photo was added", all("last_added" in p for p in people), people[:1])
    big = sorted(people, key=lambda p: -(p.get("nfaces") or 0))
    pa = big[0]["id"]
    r = a.post("/api/person/rename", {"id": pa, "name": "Test Person A"})
    check("Rename a person", "error" not in r, r)
    pp = a.get("/api/person/%d" % pa)
    check("Name is saved", pp.get("name") == "Test Person A", pp.get("name"))
    pf = a.get("/api/photos?person=%d&limit=100" % pa).get("items") or []
    check("Photos of a person", len(pf) >= 3, len(pf))

    print("Search")
    sg = a.get("/api/suggest?q=persn")   # a typo in a name
    check("Suggestions forgive a typo in a name", any(p.get("id") == pa for p in sg.get("people") or []) and sg.get("fuzzy_people"), sg.get("people"))
    folder = (pf[0].get("path") or "x/").split("/")[0].lower()
    tot = a.get("/api/photos?limit=1&q=" + urllib.parse.quote("Test Person A " + folder)).get("total")
    sg = a.get("/api/suggest?q=" + urllib.parse.quote("persn " + folder))
    combo = (sg.get("combos") or [{}])[0]
    check("Suggestions offer person + thing together, with the count", tot and combo.get("person") == pa and combo.get("n") == tot,
          {"total": tot, "combos": sg.get("combos")})
    a.get("/api/review/next")

    print("Favourites, albums, hidden")
    a.post("/api/favorite", {"files": [first], "on": True})
    fav = a.get("/api/photos?fav=1&limit=50").get("items") or []
    check("Favourite a photo", any(i["id"] == first for i in fav), len(fav))
    al = a.post("/api/album/new", {"name": "Test album", "files": [first]})
    alb = a.get("/api/albums")
    check("Make an album", al.get("id") and any(x.get("name") == "Test album" for x in (alb.get("albums") or alb.get("items") or [])), alb)
    second = items[1]["id"]
    a.post("/api/private/add", {"files": [second]})
    vis = [i["id"] for i in a.get("/api/photos?limit=100").get("items") or []]
    check("Hidden photos leave the main list", second not in vis, len(vis))
    a.post("/api/private/remove", {"files": [second]})
    vis = [i["id"] for i in a.get("/api/photos?limit=100").get("items") or []]
    check("…and come back when shown", second in vis, len(vis))

    print("Duplicates, nudity check, quick naming")
    d = a.get("/api/cleanup/dupes")
    paths = [sorted(x["path"] for x in g["items"]) for g in d.get("groups") or []]
    check("Exact copy is found", ["Copies/a01 copy.jpg", "Trips/a01.jpg"] in paths, paths)
    keep = [x["path"] for g in d.get("groups") or [] for x in g["items"] if x.get("keep")]
    check("One keeper per duplicate group", len(keep) == len(paths), keep)
    sp = a.get("/api/sensitive/pending")
    check("Nudity check: nothing hidden in the sample", sp.get("n") == 0, sp)
    check("...so the Hidden page's \"Needs review\" grid is empty", a.get("/api/photos?private=1&review=1&limit=1").get("total") == 0)
    qs = a.get("/api/quick/summary")
    check("Quick name summary", "faces" in qs and "groups" in qs, qs)
    a.get("/api/quick/faces?limit=5")
    a.get("/api/quick/groups?limit=5")
    v0 = qs.get("version", 0)
    a.post("/api/quick/refresh")
    for _ in range(40):   # runs a few seconds after the last answer
        time.sleep(0.5)
        q2 = a.get("/api/quick/summary")
        if q2.get("version", 0) > v0 and not q2.get("refreshing"):
            break
    check("Quick name suggestions refresh after answers", q2.get("version", 0) > v0, q2)

    print("Edits")
    tid = byname.get("b01.jpg", items[2])["id"]
    jpg = open(os.path.join(lib, "Family", "b01.jpg"), "rb").read()
    r = a.post("/api/edit/save", data=json.dumps({"file_id": tid, "mode": "copy", "recipe": {"exposure": 0.2}}).encode() + b"\n" + jpg)
    ok = check("Save an edited copy", r.get("ok") and r.get("path", "").startswith("Edited Photos from App/"), r)
    if ok:
        check("Edited file is written inside the sample copy", os.path.exists(os.path.join(lib, r["path"])), r["path"])
        rv = a.post("/api/edit/revert", {"edit_id": r["edit_id"]})
        check("Revert an edit", "error" not in rv, rv)
        dl = a.get("/api/deleted")
        names = json.dumps(dl)
        check("Reverted edit goes to Recently deleted", os.path.basename(r["path"]) in names, names[:200])

    print("File actions (on the temporary copy)")
    tgt = byname.get("scene2.jpg")
    if tgt:
        r = a.post("/api/files/rename", {"id": tgt["id"], "name": "renamed scene"})
        check("Rename a file", os.path.exists(os.path.join(lib, "Trips", "renamed scene.jpg")), r)
        r = a.post("/api/files/move", {"ids": [tgt["id"]], "folder": "Moved"})
        check("Move a file", os.path.exists(os.path.join(lib, "Moved", "renamed scene.jpg")), r)
        r = a.post("/api/files/delete", {"ids": [tgt["id"]]})
        gone = not os.path.exists(os.path.join(lib, "Moved", "renamed scene.jpg"))
        check("Delete moves the file to the Trash", gone and "error" not in r, r)
        grp = (r.get("groups") or [None])[0]
        r = a.post("/api/deleted/restore", {"groups": [grp]})
        check("Restore from Recently deleted", os.path.exists(os.path.join(lib, "Moved", "renamed scene.jpg")), r)
        r = a.post("/api/files/delete", {"ids": [tgt["id"]]})
        grp = (r.get("groups") or [None])[0]
        r = a.post("/api/deleted/purge", {"groups": [grp]})
        check("Delete permanently (the test's own copy)", "error" not in r, r)
    # leave nothing of the test's in the Mac Trash (only this temporary index's Recently deleted rows are touched)
    a.post("/api/deleted/purge", {"all": True})
    check("Recently deleted is empty after Delete permanently", not a.get("/api/deleted").get("items"))

    print("Backups")
    r = a.post("/api/backup/now")
    check("Back up now", r.get("ok") and r.get("file"), r)
    bl = a.get("/api/backup/list")
    check("Backup is listed (only in the temporary store)", bl.get("items") and all(d.startswith(store) for d in bl.get("dirs", [])), bl.get("dirs"))
    snap = json.loads(gzip.open(os.path.join(store, "backups", r["file"])).read()) if r.get("file") else {}
    check("Backup holds the person's name", "Test Person A" in json.dumps(snap), list(snap)[:8])
    a.post("/api/person/rename", {"id": pa, "name": "Wrong Name"})
    rr = a.post("/api/backup/restore", {"file": r.get("file", "")})
    check("Restore a backup", "error" not in rr, rr)
    names = [p.get("name") for p in a.get("/api/people").get("people") or []]
    check("Restore brings the name back", "Test Person A" in names, names)
    extra = os.path.join(os.path.dirname(store), "second-backup")
    os.makedirs(extra, exist_ok=True)
    r2 = a.post("/api/backup/extra", {"path": extra})
    copies = glob.glob(os.path.join(extra, "Photo Viewer backups", "*", "userdata-*.json.gz"))
    check("Second backup place gets a copy", r2.get("ok") and copies, r2)
    bl = a.get("/api/backup/list")
    check("Second backup place is listed", bl.get("extra_ok") and "second-backup" in (bl.get("items") or [{}])[0].get("copies", []), bl.get("items", [{}])[:1])
    a.post("/api/backup/extra", {"path": ""})
    check("Second backup place can be turned off", not a.get("/api/backup/list").get("extra"))

    print("Health")
    print("Collections")
    allp = a.get("/api/photos?noarchive=1&limit=500")
    first_id = allp["items"][0]["id"]
    r = a.post("/api/archive", {"files": [first_id], "on": True})
    after = a.get("/api/photos?noarchive=1&limit=500")
    arch = a.get("/api/photos?collection=archive")
    check("Archive: leaves the Photos timeline, shows under Archive", r.get("changed") == 1 and after["total"] == allp["total"] - 1
          and [i["id"] for i in arch["items"]] == [first_id] and a.get("/api/file/%d" % first_id).get("archived"), (r, after["total"], allp["total"]))
    check("Archive: still found elsewhere (all photos)", any(i["id"] == first_id for i in a.get("/api/photos?limit=500")["items"]))
    a.post("/api/archive", {"files": [first_id], "on": False})
    check("Unarchive brings it back", a.get("/api/photos?noarchive=1&limit=500")["total"] == allp["total"])
    ra = a.get("/api/photos?order=added&limit=500")["items"]
    check("Recently added: newest found first", [i["id"] for i in ra] == sorted((i["id"] for i in ra), reverse=True) and len(ra) == allp["total"])
    check("Screenshots & recordings list answers", "total" in a.get("/api/photos?collection=screenshots"))
    sm = a.get("/api/scrub").get("months") or []
    check("Timeline scrubber: months with counts", sm and all(m.get("y") and 1 <= m.get("m", 0) <= 12 and m.get("n", 0) > 0 for m in sm), sm[:3])
    hl = a.get("/api/health")
    check("Health: photos folder connected, last scan and backup known", (hl.get("drive") or {}).get("connected") and (hl.get("scan") or {}).get("finished")
          and (hl.get("backup") or {}).get("last"), {k: hl.get(k) for k in ("drive", "scan", "backup")})

    print("Duplicate imports")
    src = os.path.join(lib, next(x["path"] for x in pf if "-edited" not in x["path"]))   # ("-edited" copies never count as duplicates)
    os.makedirs(os.path.join(lib, "Imported"), exist_ok=True)
    shutil.copy(src, os.path.join(lib, "Imported", "copy of " + os.path.basename(src)))
    t0 = time.time()
    while not a.post("/api/scan", {"mode": "all"}).get("started") and time.time() - t0 < 90:
        time.sleep(1)   # another scan (e.g. of edited photos) is still finishing
    t0 = time.time()
    time.sleep(2)
    while a.get("/api/status").get("running") and time.time() - t0 < 120:
        time.sleep(1)
    dn = {}
    while time.time() - t0 < 130:   # the notice is worked out right after the scan
        dn = a.get("/api/status").get("dupe_notice") or {}
        if dn:
            break
        time.sleep(1)
    check("A new photo that copies an old one is announced", dn.get("n") == 1, dn)
    return r.get("file")


# ---------- file formats and estimated places: a small generated folder of its own ----------
def _mjpeg_avi(path, jpeg_frames, fps=10, rate=8000):
    """a tiny Motion-JPEG AVI with PCM sound, like old digital cameras made"""
    import struct

    def chunk(tag, data):
        return tag + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")

    def lst(kind, data):
        return chunk(b"LIST", kind + data)
    w = h = 0
    avih = struct.pack("<14I", int(1e6 / fps), 0, 0, 0x10, len(jpeg_frames), 0, 2, 0, w, h, 0, 0, 0, 0)
    vstrh = b"vids" + b"MJPG" + struct.pack("<IHHIIIIIIIIhhhh", 0, 0, 0, 0, 1, fps, 0, len(jpeg_frames), 0, 0xFFFFFFFF, 0, 0, 0, 0, 0)
    vstrf = struct.pack("<IiiHH4sIiiII", 40, w, h, 1, 24, b"MJPG", 0, 0, 0, 0, 0)
    secs = len(jpeg_frames) / fps
    pcm = bytes((128 + int(60 * ((i // 20) % 2 * 2 - 1))) & 255 for i in range(int(rate * secs)))   # a square-wave beep, 8-bit
    astrh = b"auds" + b"\0\0\0\0" + struct.pack("<IHHIIIIIIIIhhhh", 0, 0, 0, 0, 1, rate, 0, len(pcm), 0, 0xFFFFFFFF, 1, 0, 0, 0, 0)
    astrf = struct.pack("<HHIIHH", 1, 1, rate, rate, 1, 8)
    hdrl = lst(b"hdrl", chunk(b"avih", avih) + lst(b"strl", chunk(b"strh", vstrh) + chunk(b"strf", vstrf))
               + lst(b"strl", chunk(b"strh", astrh) + chunk(b"strf", astrf)))
    per = len(pcm) // len(jpeg_frames)
    movi = b"".join(chunk(b"00dc", f) + chunk(b"01wb", pcm[i * per:(i + 1) * per]) for i, f in enumerate(jpeg_frames))
    body = b"AVI " + hdrl + lst(b"movi", movi)
    with open(path, "wb") as fh:
        fh.write(b"RIFF" + struct.pack("<I", len(body)) + body)


def watch_checks(tmp):
    """New photos landing in the folder: the Mac app's folder watcher asks for a scan with queue=true. A request during a
    scan must run one more scan afterwards (not be dropped), and the status must say how many photos came in."""
    print("New photos while the app is open")
    lib, store = os.path.join(tmp, "watch", "Photos"), os.path.join(tmp, "watch", "store")
    os.makedirs(lib); os.makedirs(store)
    jpgs = sorted(os.path.join(dp, f) for dp, _, fs in os.walk(SAMPLE) for f in fs if f.lower().endswith(".jpg"))[:3]
    shutil.copy(jpgs[0], os.path.join(lib, "first.jpg"))
    env = dict(os.environ, FG_LIBRARY=lib, FG_STORE=store, FG_BACKUP_MIRROR="0", FG_CLOTHES="0", FACEGROUPS_PORT=str(free_port()))
    env["FG_CONTACTS"] = os.path.join(tmp, "watch", "contacts.json")   # what the Mac app writes from Contacts
    with open(env["FG_CONTACTS"], "w") as fh:
        json.dump({"synced": time.time(), "people": [{"name": "Ada Lovelace", "nickname": "Ada", "birthday": "1815-12-10"}, {"name": "Alan Turing"}]}, fh)
    if not scan(env, lib, store, os.path.join(tmp, "wscan.log")):
        return
    srv, port = start_server(env, os.path.join(tmp, "wserver.log"))
    if not srv:
        return
    try:
        a = Api(port)

        def settle(secs=180):   # until no scan runs and none is queued
            end = time.time() + secs
            while time.time() < end:
                time.sleep(1)
                if not a.get("/api/status").get("running"):
                    time.sleep(3)   # the queued scan starts a second after the first one's clean-up
                    if not a.get("/api/status").get("running"):
                        return True
            return False
        seen = a.get("/api/status")["last_id"]
        check("Status says which file is newest", seen > 0, seen)
        shutil.copy(jpgs[1], os.path.join(lib, "second.jpg"))
        r1 = a.post("/api/scan", {"mode": "all", "queue": True})
        shutil.copy(jpgs[2], os.path.join(lib, "third.jpg"))   # lands while that scan runs
        r2 = a.post("/api/scan", {"mode": "all", "queue": True})
        check("The watcher starts a scan, and a second change during it is queued", r1.get("started") is True and r2.get("started") == "queued", (r1, r2))
        check("Queued scans finish", settle())
        st = a.get("/api/status?since=%d" % seen)
        check("Both new photos are found (the queued scan ran) and counted for the page", st.get("added") == 2 and st["last_id"] > seen, st)
        check("Nothing new: the count is 0", a.get("/api/status?since=%d" % st["last_id"]).get("added") == 0)
        r3 = a.post("/api/scan", {"mode": "all"})
        r4 = a.post("/api/scan", {"mode": "all"})
        check("A button-started scan during a scan still says one is running (not queued)", r3.get("started") is True and r4.get("started") is False, (r3, r4))
        settle()
        ct = a.get("/api/contacts")
        check("Contact names are offered for naming people", ct.get("on") and {"Ada Lovelace", "Ada", "Alan Turing"} <= set(ct.get("names", [])), ct)
        a.post("/api/memories2/hide", {"id": "theme-test"})
        hid = a.get("/api/memories2/hidden")
        a.post("/api/memories2/hide", {"id": "theme-test", "on": False})
        check("A memory can be removed and shown again", any(m["key"] == "theme-test" for m in hid.get("memories", []))
              and not a.get("/api/memories2/hidden").get("memories"), hid)
        a.post("/api/ui-prefs", {"fg.theme": "dark", "not-a-pref": "x"})
        up = a.get("/api/ui-prefs")
        check("Page preferences are kept app-wide (only known keys)", up.get("fg.theme") == "dark" and "not-a-pref" not in up, up)
        stg = a.get("/api/storage")
        check("Storage lists the index and thumbnails", {"index", "thumbnails"} <= {i["key"] for i in stg.get("items", [])} and stg.get("total", 0) > 0, stg)
        check("Clearing an unknown cache is refused", "error" in a.post("/api/storage/clear", {"what": "../../photos"}))
        opt = a.post("/api/storage/optimize", {"force": True})
        for _ in range(30):
            time.sleep(0.5)
            if not a.get("/api/storage")["optimize"]["running"]:
                break
        check("Optimize storage compacts the databases and the library still works", "ok" in opt and a.get("/api/photos?limit=1").get("items"), opt)
        print("Edit date & location")
        fid = a.get("/api/photos?limit=1")["items"][0]["id"]
        f0 = a.get("/api/file/%d" % fid)
        a.post("/api/fix", {"ids": [fid], "taken": 946728000, "lat": 48.8584, "lon": 2.2945})
        f1 = a.get("/api/file/%d" % fid)
        check("A date and location you set are used", f1["taken"] == 946728000 and f1["taken_src"] == "set" and f1["geo_src"] == "set", f1)
        a.post("/api/scan", {"mode": "rescan"})
        time.sleep(2)
        settle()
        f2 = a.get("/api/file/%d" % fid)
        check("They stay after rescanning everything", f2["taken"] == 946728000 and abs((f2.get("lat") or 0) - 48.8584) < 1e-6, f2)
        bk = a.post("/api/backup/now", {})
        import gzip
        with gzip.open(os.path.join(store, "backups", bk.get("file") or "missing"), "rt") as fh:
            snap = json.load(fh)
        check("They are in backups", any(r[1] == 946728000 for r in snap.get("file_fixes", [])), bk)
        a.post("/api/fix", {"ids": [fid], "clear": "all"})
        f3 = a.get("/api/file/%d" % fid)
        check("Undo brings back what the photo says", f3["taken"] == f0["taken"] and f3["taken_src"] == f0["taken_src"] and f3.get("lat") == f0.get("lat"), (f0, f3))
        check("Place suggestions include world cities", any(x["label"] == "Paris" for x in a.get("/api/fix/places?q=paris")["places"]))
        print("Map")
        mt = a.get("/api/maptiles")
        check("Map styles are offered (map, satellite, labels, terrain)", {"map", "satellite", "labels", "terrain"} <= set(mt.get("styles", {})), mt)
        code, ctype, body = a.raw("/web/vendor/world.json")
        check("The built-in offline world map is served", code == 200 and b'"countries"' in body[:200], (code, len(body)))
        print("Hiding people")
        pl = [p for p in a.get("/api/people").get("people", []) if p.get("nfiles")]
        if pl:
            p0 = max(pl, key=lambda p: p["nfiles"])
            n0, s0 = a.get("/api/photos?limit=1")["total"], a.get("/api/stats")["photos"]
            mine = a.get("/api/photos?limit=1&person=%d" % p0["id"])["total"]
            a.post("/api/person/hide", {"id": p0["id"], "hidden": True})
            n1, s1 = a.get("/api/photos?limit=1")["total"], a.get("/api/stats")["photos"]
            check("Hiding a person hides every photo they're in (timeline and counts)", mine > 0 and n1 == n0 - mine and s1 < s0, (n0, n1, mine, s0, s1))
            hp = [p for p in a.get("/api/people?all=1").get("people", []) if p["id"] == p0["id"]]
            check("...but People still says how many photos a hidden person is in", hp and hp[0]["nfiles"] == p0["nfiles"], (hp[:1], p0["nfiles"]))
            mem = [m.get("title") for m in a.get("/api/memories2") if m.get("person") == p0["id"]]
            check("...and every memory about them", not mem, mem)
            a.post("/api/person/hide", {"id": p0["id"], "hidden": False})
            check("Showing them again brings the photos back", a.get("/api/photos?limit=1")["total"] == n0)
        print("Is this them?: one kind at a time, and Back")
        q1 = a.get("/api/review/next?type=face")
        check("Questions come one kind at a time, with counts", q1.get("type") in ("face", "done") and "counts" in q1, q1.get("type"))
        if q1.get("type") == "face":
            left = q1["counts"]["face"]
            a.post("/api/review/answer", {"type": "face", "face": q1["face"], "person": q1["person"]["id"], "answer": "no"})
            a.post("/api/review/undo", {})
            q2 = a.get("/api/review/next?type=face")
            check("Back takes an answer back (the same question again)", q2.get("key") == q1["key"] and q2["counts"]["face"] == left, (q1.get("key"), q2.get("key")))
        print("Duplicates and Recently deleted")
        dg = a.get("/api/cleanup/dupes")
        check("Clean up lists duplicate groups (with copies saved under the same name)", isinstance(dg.get("groups"), list), dg)
        check("Recently deleted says whether it empties itself", "auto_empty" in a.get("/api/deleted"))
        print("Phone backup (Wi-Fi)")
        st = a.post("/api/phone/devices/add", {"name": "Test phone"})
        dev = next((d for d in st.get("devices", []) if d["id"] == st.get("added")), {})
        check("Adding a phone turns backup on and gives it a private link", st.get("wifi", {}).get("on") and "/u/" in (dev.get("url") or ""), st)
        if dev.get("url"):
            pu = urllib.parse.urlsplit(dev["url"])
            base = "http://127.0.0.1:%d%s" % (pu.port, pu.path)
            data = open(jpgs[0], "rb").read() + b"\0" * 64   # a photo the library doesn't have yet (other bytes)
            def send(u, body=data):
                with urllib.request.urlopen(urllib.request.Request(u, data=body, method="POST"), timeout=60) as r:
                    return json.loads(r.read())
            def check_files(files):
                return send(base + "/check", json.dumps({"files": files}).encode())
            lib_name = "first.jpg"   # jpgs[0] as it was copied into this library
            pre = check_files([{"n": "IMG_7001.JPG", "s": len(data), "m": 1600000000}, {"n": lib_name, "s": os.path.getsize(jpgs[0]), "m": 0}])
            check("The phone's pre-check knows the library's photos and not new ones", pre.get("have") == [1], pre)
            up = base + "/file?name=IMG_7001.JPG&mtime=1600000000&album=From%20phone"
            r1 = send(up)
            check("A photo sent from the phone is saved into iPhone/<year>/", r1.get("status") == "saved" and os.path.exists(os.path.join(lib, *r1["path"].split("/"))), r1)
            r2 = send(up.replace("IMG_7001", "IMG_7001_renamed"))
            check("The same bytes under another name make no copy", r2.get("status") == "already", r2)
            r3 = send(base + "/file?name=" + urllib.parse.quote(lib_name) + "&mtime=0", open(jpgs[0], "rb").read())
            check("A photo already in the library (any folder) isn't stored again", r3.get("status") == "already" and not r3["path"].startswith("iPhone/"), r3)
            pre2 = check_files([{"n": "IMG_7001.JPG", "s": len(data), "m": 1600000000}])
            check("Next time, the pre-check skips what was sent", pre2.get("have") == [0], pre2)
            albums = a.get("/api/albums")
            albums = albums.get("albums", albums) if isinstance(albums, dict) else albums
            check("Photos sent with an album name land in that album", any(x.get("name") == "From phone" for x in albums or []), albums)
            try:
                send(base.replace("/u/", "/u/x") + "/file?name=a.jpg")
                bad = False
            except urllib.error.HTTPError as e:
                bad = e.code == 404
            check("A wrong key is refused", bad)
            a.post("/api/phone/devices/remove", {"id": dev["id"]})
            try:
                send(up)
                gone = False
            except (urllib.error.HTTPError, urllib.error.URLError, ConnectionError):
                gone = True
            check("A removed phone's link stops working", gone)
            led = a.post("/api/phone/ledger", {"keys": ["a|1|2"]})
            check("The cable import's ledger answers", led.get("folder") == "iPhone" and led.get("have") == [], led)

        print("Ratings, captions, XMP, locked folder, family sharing")
        ph = a.get("/api/photos?limit=5")["items"]
        f0, f1 = ph[0], ph[1]
        a.post("/api/meta", {"files": [f0["id"]], "rating": 4})
        a.post("/api/meta", {"files": [f0["id"]], "caption": "Zanzibar sunset picnic"})
        m = a.get("/api/meta/%d" % f0["id"])
        check("A rating and a caption are kept", m.get("rating") == 4 and m.get("caption") == "Zanzibar sunset picnic", m)
        rated = a.get("/api/photos?rating=4")
        check("Rated lists photos by stars (and its scrubber agrees)", [x["id"] for x in rated["items"]] == [f0["id"]]
              and sum(x["n"] for x in a.get("/api/scrub?rating=4")["months"]) <= 1, rated)
        check("Search finds words in captions", f0["id"] in [x["id"] for x in a.get("/api/photos?q=zanzibar")["items"]])
        xmp = os.path.join(lib, *f0["path"].split("/")) + ".xmp"
        check("No XMP file is written while that setting is off", not os.path.exists(xmp))
        a.post("/api/meta/settings", {"xmp": True})
        a.post("/api/meta", {"files": [f0["id"]], "rating": 5})
        xs = open(xmp, encoding="utf-8").read() if os.path.exists(xmp) else ""
        check("With it on, the rating and caption go into an XMP sidecar", 'xmp:Rating="5"' in xs and "Zanzibar" in xs, xs[:300])
        a.post("/api/meta/settings", {"xmp": False})
        os.remove(xmp) if os.path.exists(xmp) else None
        a.post("/api/private/add", {"files": [f1["id"]]})
        a.post("/api/locked/pin", {"pin": "13579"})
        def code(p, cookie=None):
            req = urllib.request.Request(a.base + p, headers={"Cookie": cookie} if cookie else {})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        check("With a PIN, a hidden photo's thumbnail, preview and details are refused",
              [code("/thumb/%d" % f1["id"]), code("/preview/%d" % f1["id"]), code("/api/file/%d" % f1["id"])] == [404] * 3)
        check("…and the Hidden list is empty until unlocked", a.get("/api/photos?private=1").get("locked") is True)
        check("A wrong PIN is refused", "error" in a.post("/api/locked/unlock", {"pin": "00000"}))
        req = urllib.request.Request(a.base + "/api/locked/unlock", data=b'{"pin":"13579"}', method="POST",
                                     headers={"Origin": a.base, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            ck = (r.headers.get("Set-Cookie") or "").split(";")[0]
        check("The right PIN unlocks it", code("/thumb/%d" % f1["id"], ck) == 200 and code("/thumb/%d" % f0["id"]) == 200, ck)
        check("Removing the PIN needs the PIN", "error" in a.post("/api/locked/pin/remove", {"pin": "1"})
              and a.post("/api/locked/pin/remove", {"pin": "13579"}).get("ok"))
        alb = a.post("/api/album/new", {"name": "Shared", "files": [f0["id"], f1["id"]]})
        sh = a.post("/api/shares/add", {"album": alb["id"], "password": "family"})
        url = next((x["url"] for x in sh.get("shares", []) if x["id"] == sh.get("added")), None) or ""
        su = urllib.parse.urlsplit(url)
        sb = "http://127.0.0.1:%d%s" % (su.port or 0, su.path)
        def lan(p, data=None, cookie=None):
            req = urllib.request.Request(sb + p, data=data, method="POST" if data else "GET", headers={"Cookie": cookie} if cookie else {})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status, r.headers.get("Set-Cookie"), r.read()
            except urllib.error.HTTPError as e:
                return e.code, None, b""
        check("A family link is made", "/s/" in url, sh)
        check("Its photos need the password", lan("/list")[0] == 401 and lan("/auth", b'{"password":"x"}')[0] == 403)
        st_, sck, _ = lan("/auth", b'{"password":"family"}')
        sck = (sck or "").split(";")[0]
        st_, _, body = lan("/list", cookie=sck)
        ids = [x["id"] for x in json.loads(body or b"{}").get("items", [])]
        check("With it, the album shows, but never a hidden photo", ids == [f0["id"]], ids)
        check("Its photos are served; other photos and hidden ones are not",
              lan("/t/%d" % f0["id"], cookie=sck)[0] == 200 and lan("/t/%d" % f1["id"], cookie=sck)[0] == 404
              and lan("/t/%d" % ph[2]["id"], cookie=sck)[0] == 404)
        def outside(p, data=None):   # as Tailscale Funnel passes on a request from the internet
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (su.port or 0, p), data=data, method="POST" if data else "GET",
                                         headers={"Tailscale-Funnel-Request": "?1"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        check("From the internet a home-only link answers nothing", outside(su.path) == 404)
        check("…and nothing but family links is reachable (no phone pages, no Immich API)",
              outside("/api/server/ping") == 404 and outside("/.well-known/immich") == 404)
        a.post("/api/shares/public/link", {"id": sh.get("added"), "on": True})
        check("A link marked away-from-home opens from the internet (still behind its password)",
              outside(su.path) == 200 and outside(su.path + "/list") == 401)
        a.post("/api/shares/remove", {"id": sh.get("added")})
        check("Stopping sharing ends the link", lan("/list", cookie=sck)[0] == 404)
        a.post("/api/private/remove", {"files": [f1["id"]]})
        print("Immich phone app (plugins/immichapi.py)")
        st = a.post("/api/phone/devices/add", {"name": "Immich phone"})
        dv = next((d for d in st.get("devices", []) if d["id"] == st.get("added")), {})
        ib = "http://127.0.0.1:%d" % st["wifi"]["port"]

        def im(p, body=None, tok=None, raw=None, ctype="application/json"):
            hd = {"Content-Type": ctype} if (body is not None or raw is not None) else {}
            if tok:
                hd["Cookie"] = "immich_access_token=" + tok
            data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
            req = urllib.request.Request(ib + p, data=data, method="POST" if data is not None else "GET", headers=hd)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
            except (urllib.error.URLError, ConnectionError) as e:
                return 0, str(e).encode()
        v = json.loads(im("/api/server/version")[1] or b"{}")
        check("The Immich app finds a server (well-known, ping, version)", json.loads(im("/.well-known/immich")[1])["api"]["endpoint"] == "/api"
              and json.loads(im("/api/server/ping")[1]) == {"res": "pong"} and v.get("major") == 3, v)
        check("The app logs in only with the phone's app password", im("/api/auth/login", {"email": "a@b", "password": "nope"})[0] == 401
              and bool(dv.get("app_password")))
        lg = json.loads(im("/api/auth/login", {"email": "a@b", "password": dv.get("app_password", "")})[1] or b"{}")
        tk = lg.get("accessToken")
        me = json.loads(im("/api/users/me", tok=tk)[1] or b"{}")
        check("After login it gets its user; without login nothing", me.get("id") == lg.get("userId") and im("/api/users/me")[0] == 401, lg)
        idata = open(jpgs[0], "rb").read() + b"\0immich"
        bd = "vvtestboundary"
        mp = ("--%s\r\nContent-Disposition: form-data; name=\"fileCreatedAt\"\r\n\r\n2024-05-06T07:08:09.000Z\r\n--%s\r\n"
              "Content-Disposition: form-data; name=\"assetData\"; filename=\"IMG_8001.JPG\"\r\n\r\n" % (bd, bd)).encode() + idata + ("\r\n--%s--\r\n" % bd).encode()
        u1 = im("/api/assets", tok=tk, raw=mp, ctype="multipart/form-data; boundary=" + bd)
        u2 = im("/api/assets", tok=tk, raw=mp, ctype="multipart/form-data; boundary=" + bd)
        r1, r2 = json.loads(u1[1] or b"{}"), json.loads(u2[1] or b"{}")
        check("An upload is saved; the same photo again is a duplicate", u1[0] == 201 and r1.get("status") == "created"
              and u2[0] == 200 and r2.get("id") == r1.get("id"), (u1, u2))
        ev = [json.loads(x) for x in im("/api/sync/stream", {"types": ["AuthUsersV2", "UsersV1", "AssetsV2", "AssetExifsV1"]}, tok=tk)[1].decode().split("\n") if x]
        sha = base64.b64encode(hashlib.sha1(idata).digest()).decode()
        av = [e["data"] for e in ev if e["type"] == "AssetV2"]
        mine = [x for x in av if x["checksum"] == sha]
        check("The sync list has it once, with the SHA-1 the app matches on", len(mine) == 1 and mine[0]["ownerId"] == me.get("id"), ev[:3])
        check("It also lists the whole library, with dates and places", len(av) > 3 and len({x["id"] for x in av}) == len(av)
              and sum(e["type"] == "AssetExifV1" for e in ev) == len(av), len(av))
        sr = json.loads(im("/api/search/metadata", {"originalFileName": "first", "page": 1}, tok=tk)[1] or b"{}")
        check("The app's search finds library photos", any(x["originalFileName"] == "first.jpg" for x in sr.get("assets", {}).get("items", [])), sr)
        im("/api/sync/ack", {"acks": [e["ack"] for e in ev]}, tok=tk)
        for _ in range(30):   # photos are sent again once, when their SHA-1 (worked out in the background) is known
            ev2 = [json.loads(x) for x in im("/api/sync/stream", {"types": ["AssetsV2"]}, tok=tk)[1].decode().split("\n") if x]
            im("/api/sync/ack", {"acks": [e["ack"] for e in ev2]}, tok=tk)
            if [e["type"] for e in ev2] == ["SyncCompleteV1"]:
                break
            time.sleep(0.5)
        check("After the app's acknowledgement nothing is sent again", [e["type"] for e in ev2] == ["SyncCompleteV1"], ev2[:3])
        check("Its photo can be downloaded back", im("/api/assets/%s/original" % r1.get("id"), tok=tk)[1] == idata)
        spare = a.post("/api/phone/devices/add", {"name": "Spare"}).get("added")   # keeps the listener on
        a.post("/api/phone/devices/remove", {"id": dv.get("id")})
        check("Removing the phone signs the app out", im("/api/users/me", tok=tk)[0] == 401)
        a.post("/api/phone/devices/remove", {"id": spare})
        a.post("/api/phone/wifi", {"on": False})
    finally:
        srv.terminate()
        srv.wait(10)


def format_checks(tmp):
    """every image type macOS decodes, playable copies of old video formats, the ffmpeg add-on path (with a stand-in
    ffmpeg, nothing is downloaded), and places estimated from photos taken close in time"""
    import sqlite3
    print("File formats and estimated places")
    lib, store = os.path.join(tmp, "Formats"), os.path.join(tmp, "fstore")
    os.makedirs(lib)
    os.makedirs(store)
    src = sorted(glob.glob(os.path.join(SAMPLE, "Trips", "*.jpg")))[0]
    made = []
    for ext, fmt in (("tiff", "tiff"), ("psd", "psd"), ("exr", "exr"), ("tga", "tga"), ("bmp", "bmp")):
        out = os.path.join(lib, "pic." + ext)
        if subprocess.run(["sips", "-s", "format", fmt, src, "--out", out], capture_output=True).returncode == 0:
            made.append("pic." + ext)
    with open(os.path.join(lib, "drawing.svg"), "w") as fh:
        fh.write('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#4a90d9"/>'
                 '<circle cx="200" cy="150" r="90" fill="#ffd34d"/></svg>')
    made.append("drawing.svg")
    frames = []
    for i in range(12):   # 12 frames, 320x240
        fp = os.path.join(tmp, "f%d.jpg" % i)
        subprocess.run(["sips", "-z", "240", "320", "-s", "format", "jpeg", src, "--out", fp], capture_output=True)
        frames.append(open(fp, "rb").read())
    _mjpeg_avi(os.path.join(lib, "camera.avi"), frames)
    mp4 = os.path.join(tmp, "made.mp4")
    r = subprocess.run([BIN, "playable", os.path.join(lib, "camera.avi"), mp4], capture_output=True, text=True)
    check("Motion-JPEG AVI converts to MP4 (Apple frameworks only)", r.returncode == 0 and os.path.getsize(mp4) > 1000, r.stdout[-200:])
    shutil.copy(mp4, os.path.join(lib, "renamed.wmv"))     # MP4 data with an old extension, like many Google Takeout files
    with open(os.path.join(lib, "unreadable.mkv"), "wb") as fh:
        fh.write(os.urandom(200000))
    for n, t in (("gps.jpg", 0), ("nogps.jpg", 600), ("far.jpg", 30 * 86400)):
        shutil.copy(src, os.path.join(lib, n))
    env = dict(os.environ, FG_LIBRARY=lib, FG_STORE=store, FG_BACKUP_MIRROR="0", FG_CLOTHES="0", FACEGROUPS_PORT=str(free_port()))
    env["FG_FFMPEG"] = "none"     # as if no ffmpeg were installed (even if this Mac has one)
    if not scan(env, lib, store, os.path.join(tmp, "fscan.log")):
        return
    db = sqlite3.connect(os.path.join(store, "data", "index.sqlite"))
    rows = {os.path.basename(p): (i, st) for i, p, st in db.execute("SELECT id, path, status FROM files")}
    bad = [n for n in made if rows.get(n, (0, ""))[1] != "ok"]
    check("Every image type is read (%s)" % ", ".join(sorted(e.rsplit(".", 1)[1] for e in made)), not bad, bad)
    check("Old video formats are read", rows.get("camera.avi", (0, ""))[1] == "ok" and rows.get("renamed.wmv", (0, ""))[1] == "ok",
          {k: rows.get(k) for k in ("camera.avi", "renamed.wmv")})
    check("A video macOS can't open is marked unsupported", rows.get("unreadable.mkv", (0, ""))[1] == "unsupported", rows.get("unreadable.mkv"))
    # estimated places: give gps.jpg a position (in a place already looked up, so nothing goes online) and times close together
    t0 = 1500000000.0
    db.execute("INSERT OR IGNORE INTO places (cell, lat, lon, name, locality, region, country, geocoded) VALUES "
               "('-13.16,-72.55', -13.16, -72.55, 'Machu Picchu', 'Aguas Calientes', 'Cusco', 'Peru', 1)")
    for n, dt in (("gps.jpg", 0), ("nogps.jpg", 600), ("far.jpg", 30 * 86400)):
        db.execute("UPDATE files SET taken=?, taken_src='exif', lat=NULL, lon=NULL, geo_src=NULL, place_id=NULL WHERE id=?", (t0 + dt, rows[n][0]))
    db.execute("UPDATE files SET lat=-13.1631, lon=-72.5450, geo_src='exif' WHERE id=?", (rows["gps.jpg"][0],))
    db.commit()
    db.close()
    r = subprocess.run([BIN, "places"], env=env, capture_output=True, text=True, timeout=120)
    check("Places run finishes", r.returncode == 0, (r.stdout + r.stderr)[-300:])
    ff = os.path.join(tmp, "ffmpeg")      # a stand-in that "converts" by copying a known-good MP4
    with open(ff, "w") as fh:
        fh.write('#!/bin/sh\nfor a; do out="$a"; done\n[ "$out" = "-version" ] && exit 0\ncp "%s" "$out"\n' % mp4)
    os.chmod(ff, 0o755)
    srv, port = start_server(dict(env, FG_FFMPEG="none"), os.path.join(tmp, "fserver.log"))
    if not srv:
        return
    try:
        a = Api(port)
        f1, f2 = a.get("/api/file/%d" % rows["nogps.jpg"][0]), a.get("/api/file/%d" % rows["far.jpg"][0])
        check("A photo without GPS borrows the place of one taken 10 min earlier (marked estimated)",
              f1.get("geo_src") == "estimated" and f1.get("country") == "Peru", {k: f1.get(k) for k in ("geo_src", "country", "lat")})
        check("…but not from a month away", f2.get("lat") is None, f2.get("lat"))
        found = [x["id"] for x in a.get("/api/photos?q=Peru").get("items", [])]
        check("Searching the country finds the estimated photo", rows["nogps.jpg"][0] in found, found)
        check("Places page counts estimated places", a.get("/api/places").get("estimated") == 1)
        for n in ("camera.avi", "renamed.wmv"):
            fid, d, t = rows[n][0], {}, time.time()
            while time.time() - t < 120:
                d = a.get("/api/playable/%d" % fid)
                if d.get("state") != "converting":
                    break
                time.sleep(1)
            code, ctype, body = a.raw("/playable/%d.mp4" % fid) if d.get("state") == "ready" else (0, "", b"")
            check("Playable copy of %s" % n, code == 200 and ctype == "video/mp4" and body[4:8] == b"ftyp", d)
        d, t = {}, time.time()
        while time.time() - t < 60:
            d = a.get("/api/playable/%d" % rows["unreadable.mkv"][0])
            if d.get("state") != "converting":
                break
            time.sleep(1)
        check("A format macOS can't decode asks for the video add-on", d.get("state") == "need_addon", d)
        h = a.get("/api/health").get("video") or {}
        check("Health counts the videos and offers the add-on", h.get("need") == 3 and h.get("need_addon") == 1 and not (h.get("addon") or {}).get("installed"), h)
    finally:
        srv.terminate()
        srv.wait(10)
    # with the add-on: the unreadable video is analysed through it and gets a copy
    env["FG_FFMPEG"] = ff
    if scan(env, lib, store, os.path.join(tmp, "fscan2.log")):
        db = sqlite3.connect(os.path.join(store, "data", "index.sqlite"))
        st = db.execute("SELECT status FROM files WHERE id=?", (rows["unreadable.mkv"][0],)).fetchone()
        db.close()
        check("With the add-on, a video macOS can't open is analysed", st and st[0] == "ok", st)
        srv, port = start_server(env, os.path.join(tmp, "fserver2.log"))
        if srv:
            try:
                a = Api(port)
                d, t = {}, time.time()
                while time.time() - t < 60:
                    d = a.get("/api/playable/%d" % rows["unreadable.mkv"][0])
                    if d.get("state") != "converting":
                        break
                    time.sleep(1)
                check("…and gets a playable copy", d.get("state") == "ready", d)
            finally:
                srv.terminate()
                srv.wait(10)


def page_checks(a, port, tmp):
    """every page opened in WebKit (the Mac app's engine): no script errors, no "Could not load this page", something shown"""
    print("Pages (WebKit, off screen)")
    exe = os.path.join(tmp, "pagecheck")
    r = subprocess.run(["swiftc", "-O", os.path.join(APP, "tests", "pagecheck.swift"), "-o", exe], capture_output=True, text=True)
    if not check("Page checker builds", r.returncode == 0, r.stderr[-300:]):
        return
    people = a.get("/api/people").get("people") or []
    pid = people[0]["id"] if people else 0
    albums = a.get("/api/albums")
    alb = ((albums.get("albums") or albums.get("items") or [{}])[0]).get("id", 0)
    fid = (a.get("/api/photos?limit=1").get("items") or [{"id": 0}])[0]["id"]
    pages = ["photos", "explore", "people", "person/%d" % pid, "person/%d/faces" % pid, "unassigned", "review", "quickname",
             "quickname?tab=groups", "places", "videos", "albums", "album/%d" % alb, "trips", "favorites", "folders", "trash", "screenshots", "recent", "archive",
             "life", "constellation", "wall", "cleanup", "search?q=test", "thing/documents", "like?id=%d" % fid,
             "photos-of?year=2020", "memories", "birthdays", "pets", "hidden", "about", "settings", "settings?s=store"]
    steps = [{"name": p, "hash": ("!" if i == 0 else "") + p} for i, p in enumerate(pages)]
    steps += [{"name": "viewer opens", "hash": "!photos", "js": "document.querySelector('#view .t img').click()", "wait": 3},
              {"name": "viewer info", "hash": "", "js": "dispatchEvent(new KeyboardEvent('keydown', {key: 'i'}))"},
              {"name": "editor opens", "hash": "", "js": "document.querySelector('#vEditPhoto').click()", "wait": 1}]
    sf = os.path.join(tmp, "steps.json")
    json.dump(steps, open(sf, "w"))
    try:
        r = subprocess.run([exe, "http://127.0.0.1:%d" % port, sf], capture_output=True, text=True, timeout=len(steps) * 25 + 60)
    except subprocess.TimeoutExpired:
        check("Page checker finished", False, "timed out")
        return
    res = {}
    for line in r.stdout.splitlines():
        try:
            o = json.loads(line)
            res[o["name"]] = o
        except ValueError:
            pass
    for st in steps:
        o = res.get(st["name"])
        if o is None:
            check("Page: " + st["name"], False, "no result " + r.stderr[-200:])
            continue
        errs = o.get("errors") or []
        if st["name"] == "viewer opens":
            check("Viewer opens from the grid", o.get("viewer") and not errs, errs or o)
        elif st["name"].startswith(("viewer", "editor")):
            check(st["name"].capitalize() + " without errors", not errs, errs)
        else:
            check("Page: " + st["name"], not errs and not o.get("failed") and o.get("len", 0) > 0, errs or o.get("failed") or "empty page")


def rebuild_checks(env, lib, store, bfile, log):
    """the index is lost and rebuilt from scratch: a backup still puts the names back"""
    print("Restore after the index is rebuilt")
    for f in glob.glob(os.path.join(store, "data", "index.sqlite*")):
        os.remove(f)
    if not scan(env, lib, store, log):
        return
    srv, port = start_server(env, log + ".server2")
    if not srv:
        return
    try:
        a = Api(port)
        names = [p.get("name") for p in a.get("/api/people").get("people") or []]
        check("Fresh index has no names", "Test Person A" not in names, names)
        # the people memory (kept outside the index) names the matching group by face alone, before any restore
        pm = a.post("/api/people-memory/apply", {})
        names = [p.get("name") for p in a.get("/api/people").get("people") or []]
        check("People memory names a person again in a rebuilt index (by face, no backup)",
              "Test Person A" in names and any(x["name"] == "Test Person A" for x in pm.get("named", [])), pm)
        rr = a.post("/api/backup/restore", {"file": bfile})
        check("Restore into a rebuilt index", "error" not in rr, rr)
        names = [p.get("name") for p in a.get("/api/people").get("people") or []]
        check("Names come back after a rebuild", "Test Person A" in names, names)
        fav = a.get("/api/photos?fav=1&limit=50").get("items") or []
        check("Favourites come back after a rebuild", len(fav) >= 1, len(fav))
    finally:
        srv.terminate()
        srv.wait(10)


def main():
    keep = "--keep" in sys.argv
    if "--quick" not in sys.argv:
        static_checks()
    if CODE == INSTALLED:
        print("Testing the installed app:", INSTALLED)
        stale = [f for f in os.listdir(APP) if f.endswith(".py") and os.path.exists(os.path.join(INSTALLED, f))
                 and open(os.path.join(APP, f), "rb").read() != open(os.path.join(INSTALLED, f), "rb").read()]
        check("Installed app is up to date with App Files", not stale, "rebuild (mac/build_app.sh --install); differs: " + ", ".join(stale))
    if not os.path.exists(BIN):
        check("Scanner binary exists", False, BIN)
        return finish(None, keep)
    if not any(f.lower().endswith(".jpg") for _, _, fs in os.walk(SAMPLE) for f in fs):
        # the public copy ships without sample photos (they would be someone's family): see docs/tests.md
        print("tests/sample has no photos: only the static checks ran. To run every check, put about a dozen photos of two\n"
              "people (one face each, 6 of each person) in tests/sample/<folders>/ — see docs/tests.md.")
        return finish(None, keep)
    tmp = tempfile.mkdtemp(prefix="pv-test-")
    lib, store = os.path.join(tmp, "Sample Photos"), os.path.join(tmp, "store")
    shutil.copytree(SAMPLE, lib, ignore=shutil.ignore_patterns(".DS_Store"))
    os.makedirs(store)
    env = dict(os.environ, FG_LIBRARY=lib, FG_STORE=store, FG_BACKUP_MIRROR="0", FG_CLOTHES="0", FACEGROUPS_PORT=str(free_port()))
    print("Sample copy:", tmp)
    srv = None
    try:
        print("Scan")
        if scan(env, lib, store, os.path.join(tmp, "scan.log")):
            srv, port = start_server(env, os.path.join(tmp, "server.log"))
            if srv:
                bfile = None
                try:
                    bfile = api_checks(Api(port), lib, store)
                    page_checks(Api(port), port, tmp)
                    pm = Api(port).post("/api/people-memory/save", {})
                    check("People memory is saved outside the index", pm.get("people", 0) >= 1 and
                          os.path.exists(os.path.join(store, "people-memory.json")), pm)
                except Exception as e:   # a crash in one check shouldn't hide the report
                    check("API checks ran to the end", False, repr(e))
                finally:
                    srv.terminate()
                    srv.wait(10)
                    srv = None
                if bfile:
                    rebuild_checks(env, lib, store, bfile, os.path.join(tmp, "scan2.log"))
        try:
            format_checks(tmp)
        except Exception as e:  # noqa: BLE001
            check("Format checks ran to the end", False, repr(e))
        try:
            watch_checks(tmp)
        except Exception as e:  # noqa: BLE001
            check("Watch checks ran to the end", False, repr(e))
    finally:
        if srv:
            srv.kill()
    if "--speed" in sys.argv:   # timings on the real library (tests/speed.py), when its drive is plugged in
        print("Speed")
        r = subprocess.run([sys.executable, os.path.join(APP, "tests", "speed.py")] + (["--app"] if CODE == INSTALLED else []),
                           capture_output=True, text=True, timeout=900)
        check("Speed budgets on the real library", r.returncode == 0, "\n".join(l for l in r.stdout.splitlines() if "FAIL" in l) or r.stdout[-300:])
    return finish(tmp, keep)


def finish(tmp, keep):
    bad = [r for r in RESULTS if not r[1]]
    print("\n%d checks, %d failed" % (len(RESULTS), len(bad)))
    for n, _, d in bad:
        print("  FAIL", n, "—", str(d)[:200])
    if tmp and (keep or bad):
        print("Logs and the sample copy are kept in", tmp)
    elif tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
