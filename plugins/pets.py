"""Pets: cats and dogs found in photos (Vision + CLIP on thumbnails), grouped into individual pets the user can name.
The heavy work is `<bin> pets --models <dir>` (Swift). Tables: pet_scanned, pets_seen, pets. Crops: <data>/petcrops/<seen id>.jpg"""
import json
import os
import subprocess
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS pet_scanned (file_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS pets_seen (id INTEGER PRIMARY KEY, file_id INTEGER, species TEXT, x REAL, y REAL, w REAL, h REAL, conf REAL, emb BLOB, pet_id INTEGER, locked INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS pets_seen_file ON pets_seen(file_id);
CREATE INDEX IF NOT EXISTS pets_seen_pet ON pets_seen(pet_id);
CREATE TABLE IF NOT EXISTS pets (id INTEGER PRIMARY KEY, species TEXT, name TEXT, cover INTEGER, n INTEGER);
"""

CTX = {}
_st = {"running": False, "waiting": False, "last": None, "error": None, "started": 0}
_lock = threading.Lock()


def init(ctx):
    CTX.update(ctx)


def _models():
    sup = CTX.get("support") or ""
    d = os.path.join(sup, "models", "mobileclip-b")
    if os.path.isdir(d):
        return d
    e = os.environ.get("FG_CLIP_MODELS")
    return e if e and os.path.isdir(e) else None


def _run():
    try:
        while True:
            try:
                if CTX["clip_busy"]():
                    _st["waiting"] = True
                    time.sleep(5)
                    continue
            except Exception:
                pass
            break
        _st["waiting"] = False
        cmd = [*CTX["bincmd"], "pets"]
        m = _models()
        if m:
            cmd += ["--models", m]
        _st["started"] = time.time()
        log = open(os.path.join(CTX["data"], "pets.log"), "w")
        p = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
        _st["error"] = None if p.returncode == 0 else "exit %d" % p.returncode
        _st["last"] = time.time()
    except Exception as ex:
        _st["error"] = str(ex)
    finally:
        _st["running"] = False
        _st["waiting"] = False


def start():
    with _lock:
        if _st["running"]:
            return False
        _st["running"] = True
    threading.Thread(target=_run, daemon=True).start()
    return True


def after_scan():
    start()


def _progress():
    try:
        with open(os.path.join(CTX["data"], "pets-progress.json")) as fh:
            return json.load(fh)
    except Exception:
        return None


def _status(c):
    pr = _progress() if _st["running"] else None
    return {"running": _st["running"], "waiting": _st["waiting"], "error": _st["error"], "progress": pr}


def _pet_rows(c):
    out = []
    for r in c.execute("""SELECT p.id, p.species, p.name, p.cover, p.n, cs.file_id cfile, cs.x cx, cs.y cy, cs.w cw, cs.h ch,
                (SELECT count(DISTINCT s.file_id) FROM pets_seen s JOIN files f ON f.id=s.file_id WHERE s.pet_id=p.id AND f.status='ok' AND f.id NOT IN (SELECT file_id FROM edit_hidden)) nfiles
                FROM pets p LEFT JOIN pets_seen cs ON cs.id=p.cover ORDER BY (p.name IS NOT NULL AND p.name<>'') DESC, p.n DESC, p.id"""):
        out.append({"id": r["id"], "species": r["species"], "name": r["name"], "cover": r["cover"], "n": r["n"], "nfiles": r["nfiles"],
                    "box": {"file": r["cfile"], "x": r["cx"], "y": r["cy"], "w": r["cw"], "h": r["ch"]}})
    return out


def handle_get(path, q, c):
    if path == "/api/pets":
        pets = [p for p in _pet_rows(c) if p["nfiles"] > 0]
        return {"pets": pets, "status": _status(c)}
    if path == "/api/pets/status":
        return _status(c)
    if path.startswith("/api/pets/crop/"):
        return None   # (plugins can only return JSON: the web page crops /thumb/<id> itself using each pet's box)
    if path.startswith("/api/pets/") and path[len("/api/pets/"):].isdigit():
        pid = int(path[len("/api/pets/"):])
        p = c.execute("SELECT id, species, name, cover, n FROM pets WHERE id=?", (pid,)).fetchone()
        if not p:
            return {"error": "no such pet"}
        files = [dict(id=r["id"], seen=r["seen"], taken=r["taken"]) for r in c.execute(
            """SELECT f.id id, MIN(s.id) seen, f.taken taken FROM pets_seen s JOIN files f ON f.id=s.file_id
               WHERE s.pet_id=? AND f.status='ok' AND f.id NOT IN (SELECT file_id FROM edit_hidden) GROUP BY f.id ORDER BY f.taken DESC, f.id DESC""", (pid,))]
        allp = [x for x in _pet_rows(c) if x["nfiles"] > 0]
        me = next((x for x in allp if x["id"] == pid), None) or {"id": pid, "species": p["species"], "name": p["name"], "n": p["n"], "box": None}
        others = [x for x in allp if x["id"] != pid and x["species"] == p["species"]]
        return {"id": pid, "species": me["species"], "name": me["name"], "n": me["n"], "box": me.get("box"), "files": files, "others": others}
    return None


def handle_post(path, body, c):
    if not path.startswith("/api/pets/"):
        return None
    if path == "/api/pets/scan":
        return {"started": start()}
    if path == "/api/pets/rename":
        c.execute("UPDATE pets SET name=? WHERE id=?", ((body.get("name") or "").strip() or None, int(body["id"])))
        return {"ok": True}
    if path == "/api/pets/merge":
        into, frm = int(body["into"]), int(body["from"])
        if into == frm:
            return {"ok": True}
        a = c.execute("SELECT name FROM pets WHERE id=?", (into,)).fetchone()
        b = c.execute("SELECT name FROM pets WHERE id=?", (frm,)).fetchone()
        if not a or not b:
            return {"error": "no such pet"}
        c.execute("UPDATE pets_seen SET pet_id=?, locked=1 WHERE pet_id=?", (into, frm))
        if not a["name"] and b["name"]:
            c.execute("UPDATE pets SET name=? WHERE id=?", (b["name"], into))
        c.execute("DELETE FROM pets WHERE id=?", (frm,))
        c.execute("UPDATE pets SET n=(SELECT count(*) FROM pets_seen WHERE pet_id=?) WHERE id=?", (into, into))
        return {"ok": True}
    if path == "/api/pets/remove":
        sid = int(body["seen_id"])
        r = c.execute("SELECT pet_id FROM pets_seen WHERE id=?", (sid,)).fetchone()
        c.execute("UPDATE pets_seen SET pet_id=NULL, locked=1 WHERE id=?", (sid,))
        if r and r["pet_id"]:
            pid = r["pet_id"]
            n = c.execute("SELECT count(*) FROM pets_seen WHERE pet_id=?", (pid,)).fetchone()[0]
            if n == 0:
                c.execute("DELETE FROM pets WHERE id=?", (pid,))
            else:
                c.execute("UPDATE pets SET n=? WHERE id=?", (n, pid))
        return {"ok": True}
    return None
