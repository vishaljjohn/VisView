"""Sensitive photos: the scanner scores every photo for nudity (`facegroups sensitive`, src/Sensitive.swift →
file_sensitive). After each scan, photos both models flag (THRESH, THRESH2) are moved to Hidden automatically and listed for review;
the app then shows a popup (and a Mac notification). The user decides per photo: keep hidden, or show it in the library
again (never auto-hidden again). Nothing is moved or deleted on the drive.
GET  /api/sensitive/pending              -> {n, new, auto}     (n = waiting for review, new = not yet announced)
GET  /api/sensitive/review               -> {items: [{id, score, kind}]}
POST /api/sensitive/seen     {}          -> announced
POST /api/sensitive/answer   {files, answer: "keep"|"show"}
POST /api/sensitive/settings {auto: bool} (turning it off doesn't unhide anything)"""
import time

# both models must agree (src/Sensitive.swift): either alone flags face masks, feet, tattoos and skin close-ups.
# Checked on contact sheets of a 20,900-photo library: 12 hidden, the top ones underwear selfies (docs/hidden-photos.md)
THRESH, THRESH2 = 0.6, 0.97

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensitive_review (path TEXT PRIMARY KEY, score REAL, state TEXT, at REAL, seen INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sensitive_settings (k TEXT PRIMARY KEY, v TEXT);
"""
CTX = {}


def init(ctx):
    CTX.update(ctx)


def _auto(c):
    r = c.execute("SELECT v FROM sensitive_settings WHERE k='auto'").fetchone()
    return not r or r[0] != "0"


def _companions(c, paths):
    """a Live Photo's clip and an original replaced by its edit go along (same rule as /api/private/add)"""
    if not paths:
        return set()
    q = ",".join("?" * len(paths))
    out = set(paths)
    out |= {r[0] for r in c.execute("""SELECT v.path FROM live_pairs lp JOIN files p ON p.id=lp.photo_id JOIN files v ON v.id=lp.video_id
                                       WHERE p.path IN (%s)""" % q, paths)}
    out |= {r[0] for r in c.execute("SELECT orig_path FROM edits WHERE mode='replace' AND edit_path IN (%s)" % q, paths)}
    return out


def sweep(c):
    """hide newly flagged photos; returns how many"""
    try:
        c.execute("SELECT 1 FROM file_sensitive LIMIT 1")
    except Exception:  # noqa: BLE001  (scanner hasn't made the table yet)
        return 0
    new = c.execute("""SELECT f.path, s.score, f.path IN (SELECT path FROM private_files) FROM file_sensitive s JOIN files f ON f.id=s.file_id
                       WHERE f.status='ok' AND s.score>=? AND s.score2>=? AND f.path NOT IN (SELECT path FROM sensitive_review)
                       AND f.id NOT IN (SELECT video_id FROM live_pairs)""", (THRESH, THRESH2)).fetchall()
    if not new:
        return 0
    now, n = time.time(), 0
    auto = _auto(c)
    for path, score, already in new:
        if already:   # the user had hidden it already: nothing to review
            c.execute("INSERT OR IGNORE INTO sensitive_review (path, score, state, at, seen) VALUES (?,?,'kept',?,1)", (path, score, now))
        elif auto:
            for p in _companions(c, [path]):
                c.execute("INSERT OR IGNORE INTO private_files (path, added) VALUES (?,?)", (p, now))
            c.execute("INSERT OR IGNORE INTO sensitive_review (path, score, state, at, seen) VALUES (?,?,'hidden',?,0)", (path, score, now))
            n += 1
    c.commit()
    return n


def after_scan():
    c = CTX["db"]()
    try:
        n = sweep(c)
        if n:
            print("sensitive: %d photos hidden for review" % n)
    finally:
        c.close()


def _locked():
    """the locked folder has a PIN that this request hasn't entered (plugins/locked.py): these photos are in Hidden"""
    import sys
    lk = sys.modules.get("plugins.locked")
    return bool(lk and not lk.unlocked())


def handle_get(path, q, c):
    if path == "/api/sensitive/review" and _locked():
        return {"items": [], "locked": True}
    if path == "/api/sensitive/pending":
        r = c.execute("""SELECT COUNT(*), SUM(seen=0) FROM sensitive_review s JOIN files f ON f.path=s.path
                         WHERE s.state='hidden' AND f.status='ok' AND s.path IN (SELECT path FROM private_files)""").fetchone()
        return {"n": r[0] or 0, "new": r[1] or 0, "auto": _auto(c)}
    if path == "/api/sensitive/review":
        items = [{"id": r[0], "score": round(r[1] or 0, 3), "kind": r[2]} for r in c.execute(
            """SELECT f.id, MIN(s.score, COALESCE(fs.score2, s.score)), f.kind FROM sensitive_review s JOIN files f ON f.path=s.path
               LEFT JOIN file_sensitive fs ON fs.file_id=f.id WHERE s.state='hidden' AND f.status='ok' AND s.path IN (SELECT path FROM private_files) ORDER BY s.score DESC""")]
        return {"items": items}
    return None


def handle_post(path, body, c):
    if path == "/api/sensitive/seen":
        c.execute("UPDATE sensitive_review SET seen=1 WHERE seen=0")
        c.commit()
        return {"ok": True}
    if path == "/api/sensitive/settings":
        on = bool(body.get("auto", True))
        c.execute("INSERT OR REPLACE INTO sensitive_settings (k, v) VALUES ('auto', ?)", ("1" if on else "0",))
        c.commit()
        if on:
            sweep(c)
        return {"ok": True, "auto": on}
    if path == "/api/sensitive/answer":
        if _locked():
            return {"error": "Unlock Hidden first"}
        ids = [int(i) for i in body.get("files") or []]
        if not ids:
            return {"ok": True, "n": 0}
        paths = [r[0] for r in c.execute("SELECT path FROM files WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)]
        show = body.get("answer") == "show"
        for p in paths:
            c.execute("UPDATE sensitive_review SET state=?, seen=1 WHERE path=?", ("ok" if show else "kept", p))
        if show:
            for p in _companions(c, paths):
                c.execute("DELETE FROM private_files WHERE path=?", (p,))
        c.commit()
        return {"ok": True, "n": len(paths)}
    return None
