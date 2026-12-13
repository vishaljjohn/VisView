"""Archive (like Google Photos): archived photos leave the main Photos timeline but stay in albums, search, people,
places and folders. Only the app's index changes; files stay where they are. Kept in backups by path (backup.py).
The other sidebar collections (Recently added, Screenshots & recordings, Documents) are filters in server.py api_photos
(order=added, collection=screenshots, q=documents); pages are in web/plugins/collections.js.
POST /api/archive {files: [file ids], on: true|false}  ·  GET /api/archive/count"""
import time

CTX = {}
SCHEMA = """
CREATE TABLE IF NOT EXISTS archived (path TEXT PRIMARY KEY, added REAL);
"""


def init(ctx):
    CTX.update(ctx)


def set_archived(c, ids, on):
    n = 0
    for fid in ids:
        r = c.execute("SELECT path FROM files WHERE id=?", (int(fid),)).fetchone()
        if not r:
            continue
        if on:
            n += c.execute("INSERT OR IGNORE INTO archived (path, added) VALUES (?,?)", (r[0], time.time())).rowcount
        else:
            n += c.execute("DELETE FROM archived WHERE path=?", (r[0],)).rowcount
    c.commit()
    return n


def handle_get(path, q, c):
    if path == "/api/archive/count":
        return {"n": c.execute("SELECT COUNT(*) FROM archived a JOIN files f ON f.path=a.path WHERE f.status='ok'").fetchone()[0]}
    return None


def handle_post(path, body, c):
    if path == "/api/archive":
        ids = body.get("files") or []
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            return {"error": "files must be a list of file ids"}
        return {"ok": True, "changed": set_archived(c, ids, bool(body.get("on", True)))}
    return None
