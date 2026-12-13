"""People memory: names you gave faces, remembered by what the faces look like (not by file path), so they come back
when you open another folder, move or reorganise your photos, rebuild the index or reinstall the app.

The file: ~/Library/Application Support/VisView/people-memory.json (FG_PEOPLE_MEMORY overrides; test servers, which set
FG_BACKUP_MIRROR=0, keep it in their own index folder). A copy goes next to every backup (index folder, the photos
folder's .photoviewer/, the optional second copy), so a new Mac or a fresh install finds it with the photos.
It holds, per name, one or more face prints: the average of that person's face features (128 numbers, from Apple's
face print model) and which library/person it came from. No photos, no file names.

After every scan: unnamed groups (2+ faces) whose average face matches a remembered name get that name, only when the
match is strong (similarity >= MATCH) and clearly better than any other name (by MARGIN). Checked on this library
(docs/face-matching.md): 1,483 groups of 2-10 faces, 0 named wrongly. "Not them?" on the person's page undoes it and
that group is never named from memory again. Then the memory is updated from this library's names (a rename replaces
the old name; prints from other libraries stay).
GET /api/people-memory · GET /api/people-memory/person/<id> · POST /api/people-memory/undo {id} · POST /api/people-memory/save"""
import array
import base64
import json
import math
import os
import threading
import time

CTX = {}
MATCH, MARGIN, MIN_FACES, KEEP_PRINTS = 0.93, 0.04, 2, 6
_lock = threading.Lock()
SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_named (person_id INTEGER PRIMARY KEY, name TEXT, sim REAL, at REAL, undone INTEGER DEFAULT 0);
"""


def init(ctx):
    CTX.update(ctx)

    def loop():
        time.sleep(20)
        while True:
            try:
                save()
            except Exception as e:  # noqa: BLE001
                print("people memory:", e)
            time.sleep(120)   # (writes only when a name changed)
    threading.Thread(target=loop, daemon=True).start()


def path():
    if os.environ.get("FG_PEOPLE_MEMORY"):
        return os.environ["FG_PEOPLE_MEMORY"]
    if os.environ.get("FG_BACKUP_MIRROR") == "0":   # test and dev servers never touch the real memory
        return os.path.join(CTX["app"], "people-memory.json")
    return os.path.join(CTX["support"], "people-memory.json")


def copies():
    """the other places a copy is kept: next to the backups (photos folder, second copy), not the index folder's own"""
    try:
        import backup
        return [os.path.join(d, "people-memory.json") for d in backup.dirs()[1:]]
    except Exception:  # noqa: BLE001
        return []


def _lib_tag():
    import hashlib
    return hashlib.sha1(os.path.realpath(CTX["photos"]).encode()).hexdigest()[:10]


def _enc(v):
    return base64.b64encode(array.array("f", v).tobytes()).decode()


def _dec(s):
    a = array.array("f")
    a.frombytes(base64.b64decode(s))
    return a


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _vec(blob):
    a = array.array("f")
    a.frombytes(blob)
    return _norm(a)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def load():
    """the memory, merged from the main file and any copy (a fresh install finds the copy in the photos folder)"""
    mem = {"version": 1, "model": None, "people": {}}
    for p in [path()] + copies():
        try:
            with open(p) as fh:
                m = json.load(fh)
        except (OSError, ValueError):
            continue
        mem["model"] = mem["model"] or m.get("model")
        for name, e in (m.get("people") or {}).items():
            cur = mem["people"].setdefault(name, {"prints": [], "updated": 0})
            have = {pr["src"] for pr in cur["prints"]}
            cur["prints"] += [pr for pr in e.get("prints", []) if pr.get("src") not in have]
            cur["updated"] = max(cur["updated"], e.get("updated", 0))
            for k in ("birthday",):
                if e.get(k) and not cur.get(k):
                    cur[k] = e[k]
    return mem


def _write(mem):
    data = json.dumps(mem, separators=(",", ":"))
    for p in [path()] + copies():
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w") as fh:
                fh.write(data)
            os.replace(tmp, p)
        except OSError as e:
            if p == path():
                print("people memory: can't write", p, e)


def _model(c):
    r = c.execute("SELECT model FROM faces WHERE emb IS NOT NULL LIMIT 1").fetchone()
    return r[0] if r else None


def _named(c):
    """this library's named, shown people with enough faces: [(person id, name, print)]"""
    out = []
    for pid, name, cen, n in c.execute("""SELECT id, name, centroid, nfaces FROM persons
            WHERE name IS NOT NULL AND name<>'' AND hidden=0 AND centroid IS NOT NULL AND nfaces>=?""", (MIN_FACES,)):
        out.append((pid, name.strip(), _vec(cen), n))
    return out


def save(c=None):
    """update the memory from this library's names"""
    own = c is None
    c = c or CTX["db"]()
    try:
        model = _model(c)
        if not model:
            return 0
        named = _named(c)
        birthdays = {}
        try:
            birthdays = dict(c.execute("SELECT p.name, b.birthday FROM person_birthdays b JOIN persons p ON p.id=b.person_id"))
        except Exception:  # noqa: BLE001  (no birthdays table yet)
            pass
        with _lock:
            mem = load()
            if mem["model"] and mem["model"] != model:
                return 0   # prints from another face model can't be compared
            mem["model"] = model
            tag = _lib_tag()
            for e in mem["people"].values():   # this library's prints are replaced by its current names
                e["prints"] = [pr for pr in e["prints"] if not pr["src"].startswith(tag + ":")]
            now = time.time()
            for pid, name, v, n in named:
                e = mem["people"].setdefault(name, {"prints": [], "updated": now})
                e["prints"].append({"src": "%s:%d" % (tag, pid), "n": n, "v": _enc(v)})
                e["prints"] = sorted(e["prints"], key=lambda pr: -pr["n"])[:KEEP_PRINTS]
                e["updated"] = now
                if birthdays.get(name):
                    e["birthday"] = birthdays[name]
            mem["people"] = {k: e for k, e in mem["people"].items() if e["prints"]}
            old = None
            try:
                with open(path()) as fh:
                    old = json.load(fh)
            except (OSError, ValueError):
                pass
            if old != json.loads(json.dumps(mem)):
                _write(mem)
            return len(mem["people"])
    finally:
        if own:
            c.close()


def _autoname_on():
    try:
        with open(os.path.join(CTX["app"], "settings.json")) as fh:
            return json.load(fh).get("memory_autoname", True)
    except (OSError, ValueError):
        return True


def apply(c, force=False):
    """name unnamed groups that clearly match a remembered person; returns [(person id, name, similarity)].
    Off in Settings (memory_autoname: false): only when asked (force)."""
    if not force and not _autoname_on():
        return []
    mem = load()
    model = _model(c)
    if not mem["people"] or not model or (mem["model"] and mem["model"] != model):
        return []
    prints = [(name, _dec(pr["v"])) for name, e in mem["people"].items() for pr in e["prints"]]
    used = {r[0].lower() for r in c.execute("SELECT name FROM persons WHERE name IS NOT NULL AND name<>''")}
    undone = {r[0] for r in c.execute("SELECT person_id FROM memory_named WHERE undone=1")}
    done = []
    for pid, cen in c.execute("""SELECT id, centroid FROM persons WHERE (name IS NULL OR name='') AND hidden=0
                                 AND centroid IS NOT NULL AND nfaces>=? ORDER BY nfaces DESC""", (MIN_FACES,)).fetchall():
        if pid in undone:
            continue
        v = _vec(cen)
        best = {}
        for name, pv in prints:
            s = _dot(v, pv)
            if s > best.get(name, -1):
                best[name] = s
        ranked = sorted(best.items(), key=lambda kv: -kv[1])
        name, s = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else 0.0
        if s < MATCH or s - second < MARGIN or name.lower() in used:
            continue
        c.execute("UPDATE persons SET name=? WHERE id=?", (name, pid))
        c.execute("INSERT OR REPLACE INTO memory_named (person_id, name, sim, at, undone) VALUES (?,?,?,?,0)", (pid, name, s, time.time()))
        used.add(name.lower())
        done.append((pid, name, round(s, 3)))
    c.commit()
    return done


def after_scan():
    c = CTX["db"]()
    try:
        done = apply(c)
        if done:
            print("People memory named %d group(s): %s" % (len(done), ", ".join(n for _, n, _ in done)))
        save(c)
    finally:
        c.close()


def handle_get(p, q, c):
    if p == "/api/people-memory":
        mem = load()
        return {"file": path(), "copies": [x for x in copies() if os.path.exists(x)], "people": len(mem["people"]),
                "names": sorted(mem["people"]),
                "named": [dict(zip(("id", "name", "sim", "at"), r)) for r in
                          c.execute("SELECT person_id, name, sim, at FROM memory_named WHERE undone=0 ORDER BY at DESC LIMIT 50")]}
    if p.startswith("/api/people-memory/person/"):
        r = c.execute("""SELECT m.name, m.sim FROM memory_named m JOIN persons p ON p.id=m.person_id AND p.name=m.name
                         WHERE m.person_id=? AND m.undone=0""", (int(p.rsplit("/", 1)[1]),)).fetchone()
        return {"named": bool(r), "name": r[0] if r else None}
    return None


def handle_post(p, body, c):
    if p == "/api/people-memory/undo":
        pid = int(body["id"])
        r = c.execute("SELECT name FROM memory_named WHERE person_id=? AND undone=0", (pid,)).fetchone()
        if not r:
            return {"ok": False}
        c.execute("UPDATE persons SET name=NULL WHERE id=? AND name=?", (pid, r[0]))
        c.execute("UPDATE memory_named SET undone=1 WHERE person_id=?", (pid,))
        c.commit()
        return {"ok": True}
    if p == "/api/people-memory/save":
        return {"ok": True, "people": save(c)}
    if p == "/api/people-memory/apply":   # "look again now" (also runs after every scan)
        done = apply(c, force=True)
        save(c)
        return {"ok": True, "named": [dict(zip(("id", "name", "sim"), d)) for d in done]}
    return None
