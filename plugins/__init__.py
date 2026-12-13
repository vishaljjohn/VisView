"""Feature modules. Each module in this folder may define:
  SCHEMA (SQL run at startup), init(ctx), handle_get(path, q, c) -> dict|None, handle_post(path, body, c) -> dict|None,
  handle_file(path) -> (file path, content type)|None (GET of a non-API path, e.g. /playable/<id>.mp4),
  after_scan() (called in the scan thread after every library scan; must return quickly or start its own thread).
  blocks(path) -> True to refuse a GET (the locked folder: a hidden photo's files before the PIN is entered).
ctx: bin, data, photos, app, export, edit_dir, db(), tdb(), thumb_jpg(id), safe_path(rel), make_preview, person_label, support, code, clip_busy.
REQ (per request thread): .headers (the request's), .cookie (set it to send a Set-Cookie with the JSON reply)."""
import importlib
import os
import threading
import traceback

REQ = threading.local()

MODULES = []
for _f in sorted(os.listdir(os.path.dirname(__file__))):
    if _f.endswith(".py") and not _f.startswith("_"):
        try:
            MODULES.append(importlib.import_module(__name__ + "." + _f[:-3]))
        except Exception:
            traceback.print_exc()


def schema():
    return "".join(getattr(m, "SCHEMA", "") for m in MODULES)


def init(ctx):
    for m in MODULES:
        if hasattr(m, "init"):
            try:
                m.init(ctx)
            except Exception:
                traceback.print_exc()


def handle_get(path, q, c):
    for m in MODULES:
        if hasattr(m, "handle_get"):
            r = m.handle_get(path, q, c)
            if r is not None:
                return r
    return None


def handle_post(path, body, c):
    for m in MODULES:
        if hasattr(m, "handle_post"):
            r = m.handle_post(path, body, c)
            if r is not None:
                return r
    return None


def handle_file(path):
    for m in MODULES:
        if hasattr(m, "handle_file"):
            r = m.handle_file(path)
            if r is not None:
                return r
    return None


def blocked(path):
    for m in MODULES:
        if hasattr(m, "blocks"):
            try:
                if m.blocks(path):
                    return True
            except Exception:
                traceback.print_exc()
                return True   # when in doubt, don't show a locked photo
    return False


def after_scan():
    for m in MODULES:
        if hasattr(m, "after_scan"):
            try:
                m.after_scan()
            except Exception:
                traceback.print_exc()
