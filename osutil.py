"""The few things that differ between macOS, Windows and Linux: where the app keeps its own data, and showing or
opening a file in the system's file manager."""
import os
import subprocess
import sys


def support_dir():
    """macOS ~/Library/Application Support/VisView · Windows %APPDATA%\\VisView · Linux $XDG_DATA_HOME/visview"""
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/VisView")
    if sys.platform == "win32":
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "VisView")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "visview")


def _spawn(cmd):
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def open_path(p):
    """open a file or folder with its usual app"""
    if sys.platform == "darwin":
        return _spawn(["open", p])
    if sys.platform == "win32":
        try:
            os.startfile(p)  # noqa: S606
            return True
        except OSError:
            return False
    return _spawn(["xdg-open", p])


def reveal(paths):
    """show files selected in the file manager (Finder, Explorer; on Linux their folder)"""
    paths = [p for p in (paths if isinstance(paths, (list, tuple)) else [paths]) if p]
    if not paths:
        return False
    if sys.platform == "darwin":
        return _spawn(["open", "-R"] + list(paths))
    if sys.platform == "win32":
        return _spawn(["explorer", "/select,", os.path.normpath(paths[0])])
    # freedesktop file managers that support selecting a file (Nautilus, Dolphin, Nemo…), else open the folder
    try:
        r = subprocess.run(["dbus-send", "--session", "--dest=org.freedesktop.FileManager1", "--type=method_call",
                            "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
                            "array:string:" + ",".join("file://" + os.path.abspath(p) for p in paths), "string:"],
                           capture_output=True, timeout=5)
        if r.returncode == 0:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    p = paths[0]
    return open_path(p if os.path.isdir(p) else os.path.dirname(p))


def localdt(ts):
    """local date-time of a timestamp; also before 1970 on Windows (where fromtimestamp refuses negative ones)"""
    import datetime as _dt
    try:
        return _dt.datetime.fromtimestamp(ts)
    except (OSError, OverflowError, ValueError):
        base = _dt.datetime(1971, 1, 1)
        off = _dt.datetime.fromtimestamp(base.timestamp()) - _dt.datetime.utcfromtimestamp(base.timestamp())
        return _dt.datetime(1970, 1, 1) + _dt.timedelta(seconds=ts) + off


def localtm(ts):
    """time.localtime() that also works before 1970 on Windows"""
    import time as _t
    try:
        return _t.localtime(ts)
    except (OSError, OverflowError, ValueError):
        return localdt(ts).timetuple()
