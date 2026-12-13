#!/usr/bin/env python3
"""VisView for Windows and Linux (works on a Mac too): opens your photo library in the browser.

  python visview.py                 the folder you used last time (asks the first time)
  python visview.py "D:\\Photos"     that folder
  python visview.py --choose        pick another folder

First time: pip install -r requirements.txt   (numpy, OpenCV, Pillow, pillow-heif)
Your photos are only read. The index, thumbnails and settings live in the app's own folder
(Windows %APPDATA%\\VisView, Linux ~/.local/share/visview), never in the photos folder."""
import os
import subprocess
import sys

CODE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, CODE)
import osutil  # noqa: E402

LAST = os.path.join(osutil.support_dir(), "last-library.txt")


def check_packages():
    missing = []
    for mod, pkg in (("numpy", "numpy"), ("cv2", "opencv-python-headless"), ("PIL", "Pillow"), ("pillow_heif", "pillow-heif")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        print("VisView needs a few Python packages first:\n\n    %s -m pip install -r \"%s\"\n" %
              (os.path.basename(sys.executable), os.path.join(CODE, "requirements.txt")))
        print("(missing: %s)" % ", ".join(missing))
        sys.exit(1)


def choose_folder():
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        d = filedialog.askdirectory(title="Choose your photos folder")
        root.destroy()
        if d:
            return d
    except Exception:  # noqa: BLE001  (no display or no tkinter: ask in the terminal)
        pass
    try:
        return input("Photos folder: ").strip().strip('"')
    except EOFError:
        return ""


def main():
    if sys.version_info < (3, 9):
        sys.exit("VisView needs Python 3.9 or newer")
    check_packages()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    lib = args[0] if args else ""
    if not lib and "--choose" not in sys.argv:
        try:
            with open(LAST, encoding="utf-8") as fh:
                lib = fh.read().strip()
        except OSError:
            pass
    if not lib or not os.path.isdir(lib):
        if lib:
            print("The photos folder isn't available (is the drive connected?): %s" % lib)
        lib = choose_folder()
    if not lib or not os.path.isdir(lib):
        sys.exit("No photos folder chosen.")
    lib = os.path.abspath(lib)
    os.makedirs(osutil.support_dir(), exist_ok=True)
    with open(LAST, "w", encoding="utf-8") as fh:
        fh.write(lib)
    env = dict(os.environ, FG_LIBRARY=lib, PYTHONUTF8="1")   # UTF-8 files and names on Windows too
    print("VisView: %s\nKeep this window open while you use it; close it (or press Ctrl+C) to stop." % lib)
    try:
        sys.exit(subprocess.call([sys.executable, os.path.join(CODE, "server.py"), "--scan"], env=env))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
