"""VisView's cross-platform scanner (Windows, Linux; on a Mac too with FG_SCANNER=python). Same commands and the same
index as the native Mac scanner (bin/facegroups, src/*.swift); server.py picks whichever this computer can run.
Needs: numpy, opencv-python-headless, Pillow, pillow-heif (requirements.txt). Optional: ffmpeg, rawpy.

  all [--all] [--only Folder]     scan, places, grouping, colours, fingerprints, duplicates
  scan | places | cluster | colors | features | dupes | quicknames | init
  preview SRC DST MAXPX | editsource SRC DST MAXPX | savemeta ORIG EDITED OUT | trash PATH
  addface FILEID X Y W H | similar FILEID N | playable SRC DST | trim SRC DST START END | pdf OUT TITLE LIST
Not available here (they need Apple's frameworks): words, masks, horizon (answers 0), content, sensitive, clip, pets, enhance."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(line_buffering=True)
except AttributeError:
    pass

import numpy as np  # noqa: E402
np.seterr(all="ignore")   # macOS Accelerate BLAS raises spurious floating-point warnings in matmul (numpy 2.x)
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
from scanner import cluster, extras, places, scan  # noqa: E402
from scanner.common import Paths, arg, finish, log, open_dbs  # noqa: E402


def main():
    a = sys.argv
    cmd = a[1] if len(a) > 1 else "help"
    p = Paths()
    everything = "--all" in a
    if cmd == "scan":
        scan.run(p, only=arg("--only"), everything=everything, limit=int(arg("--limit") or 0) or None,
                 workers=int(arg("--workers") or 0) or None)
        finish(p)
    elif cmd == "all":
        scan.run(p, only=arg("--only"), everything=everything, limit=int(arg("--limit") or 0) or None,
                 workers=int(arg("--workers") or 0) or None)
        places.run(p)
        th = arg("--threshold")
        cluster.run(p, float(th) if th else None)
        extras.run_colors(p)
        extras.run_features(p)
        extras.run_dupes(p)
        from scanner import ocr
        ocr.run_text(p)
        finish(p)
    elif cmd == "content":
        from scanner import ocr
        ocr.run_text(p, everything, int(arg("--limit") or 0) or None)
    elif cmd == "init":
        open_dbs(p)
    elif cmd == "places":
        places.run(p)
        finish(p)
    elif cmd == "cluster":
        th = arg("--threshold")
        cluster.run(p, float(th) if th else None)
        finish(p)
    elif cmd == "quicknames":
        db, _ = open_dbs(p)
        cluster.quick_names(db, cluster.P())
    elif cmd == "colors":
        extras.run_colors(p, everything)
        finish(p)
    elif cmd == "features":
        extras.run_features(p, everything)
        finish(p)
    elif cmd == "dupes":
        extras.run_dupes(p)
    elif cmd == "similar":
        extras.run_similar(p, int(a[2]), int(a[3]) if len(a) > 3 else 300)
    elif cmd == "preview":
        extras.preview(a[2], a[3], int(a[4]) if len(a) > 4 else 2048)
    elif cmd == "editsource":
        extras.preview(a[2], a[3], int(a[4]) if len(a) > 4 else 4096, quality=95)
    elif cmd == "savemeta":
        extras.save_meta(a[2], a[3], a[4])
    elif cmd == "trash":
        extras.trash(a[2])
    elif cmd == "addface":
        print(scan.add_face(p, int(a[2]), tuple(float(x) for x in a[3:7])))
    elif cmd == "playable":
        extras.playable(a[2], a[3])
    elif cmd == "trim":
        extras.trim(a[2], a[3], float(a[4]), float(a[5]))
    elif cmd == "pdf":
        extras.pdf(a[2], a[3], a[4])
    elif cmd == "horizon":
        print("%.3f" % extras.horizon(a[2]) if len(a) > 2 else "0")
    elif cmd == "words":
        print(json.dumps({}))
    elif cmd in ("sensitive", "quality", "moments", "splits", "bodyprints", "faceprints2", "refacethumbs"):
        log("'%s' is only available in the Mac version" % cmd)
    elif cmd == "clip":
        from scanner import clip
        clip.main(p, a[2:])
    elif cmd == "masks":
        if len(a) < 4:
            sys.exit(2)
        extras.masks(a[2], a[3], int(a[4]) if len(a) > 4 else 1600)
    elif cmd in ("pets", "enhance", "facefind", "things", "testface", "eval"):
        log("'%s' needs the Mac version" % cmd)
        sys.exit(2)
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
