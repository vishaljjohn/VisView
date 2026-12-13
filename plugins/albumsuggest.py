"""Smart album suggestions: photos that look like an album's photos but aren't in it yet (uses the search-by-description
fingerprints; nothing when that isn't turned on). GET /api/albumsuggest/<album id> → {ids: [...]}"""
import random

import smart


def handle_get(path, q, c):
    if not path.startswith("/api/albumsuggest/"):
        return None
    try:
        aid = int(path.rsplit("/", 1)[1])
    except ValueError:
        return {"ids": []}
    ids = [r[0] for r in c.execute("""SELECT f.id FROM album_items ai JOIN files f ON f.path=ai.path
                                      WHERE ai.album_id=? AND f.status='ok' AND f.kind='photo'""", (aid,))]
    if len(ids) < 3 or not smart.clip_installed():
        return {"ids": [], "why": "few" if len(ids) < 3 else "nosearch"}
    random.Random(aid).shuffle(ids)
    res = smart.clip_ids([{"file": i, "w": 1} for i in ids[:40]], limit=300, strict="balanced") or []
    have = set(ids)
    if len(ids) > 40:
        have |= {r[0] for r in c.execute("SELECT f.id FROM album_items ai JOIN files f ON f.path=ai.path WHERE ai.album_id=?", (aid,))}
    out = [i for i, _ in res if i not in have]
    if out:   # only real photos still in the library (not deleted, not hidden by an edit)
        ok = {r[0] for r in c.execute("SELECT id FROM files WHERE status='ok' AND kind='photo' AND id NOT IN (SELECT file_id FROM edit_hidden) AND id IN (%s)" % ",".join("?" * len(out)), out)}
        out = [i for i in out if i in ok]
    return {"ids": out[:60]}
