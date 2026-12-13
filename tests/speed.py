#!/usr/bin/env python3
"""Speed check on your real library: starts the server on a throwaway copy of the real index (the photos are only read, nothing
is written to the drive) and times the main requests and pages against budgets, so a change that makes the app slow fails.
Skipped (exit 0) when the photos drive or the index isn't there. Run by mac/build_app.sh --install and `run_tests.py --speed`.
Usage: python3 tests/speed.py [--app] [photos folder]   Budgets and how they were set: docs/tests.md"""
import json
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLED = os.environ.get("FG_TEST_APP") or os.path.join(os.path.dirname(APP), "VisView.app", "Contents", "Resources")
CODE = INSTALLED if "--app" in sys.argv else APP
SUPPORT = os.path.expanduser("~/Library/Application Support/VisView")

# milliseconds, measured warm (median of 3) on this Mac with ~17,000 photos on a USB drive; budgets are ~4x what it took (7 Dec 2026)
API = [("/api/stats", 300), ("/api/photos?limit=300&stack=1", 200), ("/api/photos?limit=240&stack=1&offset=6000", 200),
       ("/api/people", 250), ("/api/explore", 600), ("/api/memories2", 500), ("/api/places", 250), ("/api/years", 150),
       ("/api/timeline", 200), ("/api/smart/status", 300), ("/api/cleanup/summary", 300), ("/api/quick/faces?limit=20", 150),
       ("/api/photos?q=beach&limit=240", 400), ("/api/photos?q=christmas%202019&limit=240", 400), ("/api/suggest?q=nan", 300)]
PAGES = [("photos", 1500), ("people", 1200), ("explore", 1200), ("places", 1200), ("memories", 1200), ("search?q=beach", 1500)]
STARTUP_S = 4.0


def find_library():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        return args[0]
    try:
        with open(os.path.join(APP, "library.txt")) as fh:
            return fh.read().strip()
    except OSError:
        return None


def find_store(lib):
    try:
        with open(os.path.join(SUPPORT, "stores.json")) as fh:
            return json.load(fh).get(lib)
    except (OSError, ValueError):
        return None


def main():
    lib = find_library()
    store = find_store(lib) if lib else None
    idx = os.path.join(store or "", "data", "index.sqlite")
    if not lib or not os.path.isdir(lib) or not os.path.exists(idx):
        print("speed check skipped: the photos folder or its index isn't available (%s)" % lib)
        return 0
    tmp = tempfile.mkdtemp(prefix="pv-speed-")
    os.makedirs(os.path.join(tmp, "data"))
    try:
        t = time.time()
        src = sqlite3.connect("file:%s?mode=ro" % idx, uri=True)
        dst = sqlite3.connect(os.path.join(tmp, "data", "index.sqlite"))
        src.backup(dst)
        src.close(); dst.close()
        th = os.path.join(store, "data", "thumbs.sqlite")
        if subprocess.run(["cp", "-c", th, os.path.join(tmp, "data", "thumbs.sqlite")]).returncode:   # APFS clone: instant
            shutil.copyfile(th, os.path.join(tmp, "data", "thumbs.sqlite"))
        print("Speed check on %s (index copied in %.1f s)" % (lib, time.time() - t))
        return run(lib, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run(lib, tmp):
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = dict(os.environ, FG_LIBRARY=lib, FG_STORE=tmp, FG_BACKUP_MIRROR="0", FACEGROUPS_PORT=str(port))
    log = open(os.path.join(tmp, "server.log"), "w")
    t0 = time.time()
    srv = subprocess.Popen([sys.executable, os.path.join(CODE, "server.py"), "--no-browser"], env=env, cwd=CODE, stdout=log, stderr=subprocess.STDOUT)
    bad = []
    try:
        base = None
        while time.time() - t0 < 60 and srv.poll() is None:
            m = re.search(r"running at (http://127\.0\.0\.1:\d+)/", open(os.path.join(tmp, "server.log")).read())
            if m:
                base = m.group(1)
                try:
                    urllib.request.urlopen(base + "/api/stats", timeout=30).read()
                    break
                except OSError:
                    pass
            time.sleep(0.05)
        if not base:
            print("  FAIL  server didn't start"); return 1
        up = time.time() - t0
        line("Start-up until the first answer", up * 1000, STARTUP_S * 1000, bad)
        for path, budget in API:
            ms = []
            for i in range(4):   # the first is a warm-up
                t = time.time()
                urllib.request.urlopen(base + path, timeout=60).read()
                ms.append((time.time() - t) * 1000)
            line(path, statistics.median(ms[1:]), budget, bad)
        pages(base, tmp, bad)
    finally:
        srv.terminate()
        srv.wait(10)
    print("%d over budget" % len(bad) if bad else "All within budget")
    return 1 if bad else 0


def line(name, ms, budget, bad):
    over = ms > budget
    if over:
        bad.append(name)
    print("  %s %6.0f ms  (budget %d)  %s" % ("FAIL" if over else "ok  ", ms, budget, name), flush=True)


def pages(base, tmp, bad):
    exe = os.path.join(tmp, "pagecheck")
    if subprocess.run(["swiftc", "-O", os.path.join(APP, "tests", "pagecheck.swift"), "-o", exe], capture_output=True).returncode:
        print("  skip  page timings (page checker didn't build)"); return
    steps = [{"name": p, "hash": ("!" if i == 0 else "") + p, "measure": True, "wait": 0.3} for i, (p, _) in enumerate(PAGES)]
    sf = os.path.join(tmp, "steps.json")
    json.dump(steps, open(sf, "w"))
    r = subprocess.run([exe, base, sf], capture_output=True, text=True, timeout=300)
    got = {}
    for ln in r.stdout.splitlines():
        try:
            o = json.loads(ln); got[o["name"]] = o
        except ValueError:
            pass
    for p, budget in PAGES:
        o = got.get(p, {})
        ms = o.get("ms", -1)
        if ms is None or ms < 0 or o.get("errors"):
            bad.append(p); print("  FAIL  page %s didn't finish loading %s" % (p, o.get("errors") or "")); continue
        line("page #/" + p + " (until its pictures show)", ms, budget, bad)


if __name__ == "__main__":
    sys.exit(main())
