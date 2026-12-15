#!/usr/bin/env python3
"""FaceGroups local web app. Python standard library only (macOS system Python 3.9 is fine).

  python3 server.py            start the viewer on http://127.0.0.1:8766 and open the browser
  python3 server.py --export   only write the JSON exports (to <store>/export/)
  --no-browser                 don't open a browser (the Mac app shows its own window)
  --scan                       look for new photos as soon as it starts
  FG_LIBRARY=/path/to/photos   show that folder (default: the folder _FaceGroups is in)

Never modifies photos: originals are only read. Everything it writes lives in its store folder
(<photos>/_FaceGroups, or ~/Library/Application Support/VisView/Libraries/… for folders opened in the app).
"""
import difflib
import json, os, sqlite3, subprocess, sys, threading, time, urllib.parse, urllib.request, mimetypes, socket, webbrowser, re, hashlib, uuid, queue, struct, math
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

CODE = os.path.dirname(os.path.abspath(__file__))   # server.py, web/ and bin/ (in _FaceGroups, or inside the Mac app)


import osutil
SUPPORT = osutil.support_dir()
STORES = os.path.join(SUPPORT, "stores.json")   # {photos folder: index folder} for indexes kept somewhere else


def _registered_store(lib):
    try:
        with open(STORES) as fh:
            st = json.load(fh).get(lib)
        return st if st and os.path.isfile(os.path.join(st, "data", "index.sqlite")) else None
    except (OSError, ValueError, AttributeError):
        return None


def _moved_store(lib):
    """The registered index folder is gone (the app's folder was moved or renamed): look for it next to the app before
    starting a new, empty index (which would mean scanning every photo again). An index folder counts only if its
    library.txt names this photos folder. When found, the new place is saved in stores.json."""
    cands = [CODE, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(CODE))), "App Files")]   # this folder; App Files next to the .app
    for d in cands:
        try:
            with open(os.path.join(d, "library.txt")) as fh:
                same = os.path.realpath(fh.read().strip()) == lib
        except OSError:
            continue
        if same and os.path.isfile(os.path.join(d, "data", "index.sqlite")):
            try:
                with open(STORES) as fh:
                    st = json.load(fh)
            except (OSError, ValueError):
                st = {}
            st[lib] = os.path.realpath(d)
            try:
                os.makedirs(SUPPORT, exist_ok=True)
                with open(STORES + ".tmp", "w") as fh:
                    json.dump(st, fh, indent=1)
                os.replace(STORES + ".tmp", STORES)
            except OSError:
                pass
            print("index found in its new place:", d, flush=True)
            return os.path.realpath(d)
    return None


def _locate():
    """Which photos folder to show, and where its index lives.
    FG_LIBRARY (set by the Mac app) names the photos folder. Without it: the folder named in this folder's library.txt
    (written by every run, so the app's files can live anywhere, e.g. on the Desktop), else the folder this one is in.
    The index is found, in order: FG_STORE; the folder registered for that photos folder in stores.json; <photos>/_FaceGroups
    if one is already there (the portable layout); else ~/Library/Application Support/VisView/Libraries/<folder>-<id>,
    so the photos folder is not touched at all."""
    lib = os.environ.get("FG_LIBRARY")
    if not lib:
        try:
            with open(os.path.join(CODE, "library.txt")) as fh:
                saved = fh.read().strip()
        except OSError:
            saved = ""
        # (a folder still named _FaceGroups sits inside its photos folder: the classic portable layout, so use where it is now)
        if saved and os.path.basename(CODE) != "_FaceGroups" and os.path.isfile(os.path.join(CODE, "data", "index.sqlite")):
            return saved, os.environ.get("FG_STORE") or CODE
        return os.path.dirname(CODE), os.environ.get("FG_STORE") or CODE
    lib = os.path.realpath(os.path.expanduser(lib))
    store = os.environ.get("FG_STORE") or _registered_store(lib) or _moved_store(lib)
    if not store:
        legacy = os.path.join(lib, "_FaceGroups")
        if os.path.isfile(os.path.join(legacy, "data", "index.sqlite")):
            store = legacy
        else:
            tag = hashlib.sha1(lib.encode()).hexdigest()[:8]
            name = re.sub(r"[^\w .-]", "_", os.path.basename(lib) or "Library")[:40]
            store = os.path.join(SUPPORT, "Libraries", "%s-%s" % (name, tag))
    return lib, store


PHOTOS, APP = _locate()          # APP: where data/, export/ and settings.json live
os.environ["FG_LIBRARY"], os.environ["FG_STORE"] = PHOTOS, APP   # the scanner (a child process) uses the same folders
DATA = os.path.join(APP, "data")
DB = os.path.join(DATA, "index.sqlite")
THUMBS = os.path.join(DATA, "thumbs.sqlite")
CACHE = os.path.join(DATA, "previews")
BIN = os.path.join(CODE, "bin", "facegroups")
# the scanner: the native Mac build (Apple Vision) when present, else the cross-platform Python scanner (scanner/)
NATIVE_SCANNER = sys.platform == "darwin" and os.path.exists(BIN) and os.environ.get("FG_SCANNER") != "python"
BINCMD = [BIN] if NATIVE_SCANNER else [sys.executable, os.path.join(CODE, "scanner", "facegroups.py")]
HAVE_SCANNER = NATIVE_SCANNER or os.path.exists(BINCMD[-1])
EXPORT = os.path.join(APP, "export")
WEB = os.path.join(CODE, "web")
PORT = int(os.environ.get("FACEGROUPS_PORT", "8766"))
sys.path.insert(0, CODE)
import smart  # noqa: E402  (on-device AI: search by description, AI editing)
import filemgr  # noqa: E402  (delete / Recently deleted / move / rename)
import insights  # noqa: E402  (life timeline, face wall, who's with whom)
import exporter  # noqa: E402  (album → website / PDF, backup of edits)
import cleanup  # noqa: E402  (Clean up: similar shots, best shot, screenshots, blurry)
import backup  # noqa: E402  (backups of names, answers, albums… and restore)
import plugins  # noqa: E402  (feature modules in plugins/: each has init(ctx), SCHEMA, handle_get/post, after_scan)
smart.init(BINCMD, CODE, SUPPORT, DATA)

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_faces (face_id INTEGER PRIMARY KEY, person_id INTEGER, sim REAL, kind TEXT);
CREATE TABLE IF NOT EXISTS person_pairs (a INTEGER, b INTEGER, sim REAL, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS not_same (a INTEGER, b INTEGER, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS answers (id INTEGER PRIMARY KEY, at REAL, kind TEXT, a INTEGER, b INTEGER, answer TEXT);
CREATE TABLE IF NOT EXISTS person_splits (person_id INTEGER PRIMARY KEY, score REAL, a TEXT, b TEXT, nfaces INTEGER);
CREATE TABLE IF NOT EXISTS favorites (path TEXT PRIMARY KEY, at REAL);
CREATE TABLE IF NOT EXISTS live_pairs (video_id INTEGER PRIMARY KEY, photo_id INTEGER);
CREATE INDEX IF NOT EXISTS live_pairs_photo ON live_pairs(photo_id);
CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY, name TEXT, created REAL, cover_path TEXT);
CREATE TABLE IF NOT EXISTS album_items (album_id INTEGER, path TEXT, added REAL, PRIMARY KEY(album_id, path));
CREATE TABLE IF NOT EXISTS edits (id INTEGER PRIMARY KEY, orig_path TEXT NOT NULL, edit_path TEXT UNIQUE NOT NULL, mode TEXT,
                                  recipe TEXT, created REAL, updated REAL);
CREATE INDEX IF NOT EXISTS edits_orig ON edits(orig_path);
-- photos the library doesn't show: originals replaced by their edit ("Save"), and photos moved to Hidden (private_files)
CREATE TABLE IF NOT EXISTS private_files (path TEXT PRIMARY KEY, added REAL);
-- bursts: similar shots taken within 5 s; the Photos timeline shows only the best one of each, with a count
CREATE TABLE IF NOT EXISTS similar_groups (file_id INTEGER PRIMARY KEY, grp INTEGER, best INTEGER);
DROP VIEW IF EXISTS burst_extra;
CREATE VIEW burst_extra AS SELECT s.file_id, s.grp FROM similar_groups s
  JOIN (SELECT s2.grp, MAX(f.taken) - MIN(f.taken) AS span FROM similar_groups s2 JOIN files f ON f.id=s2.file_id GROUP BY s2.grp) g ON g.grp=s.grp
  WHERE s.best=0 AND g.span<=5;
-- Google Photos' own edits (IMG_1-edited.jpg next to IMG_1.jpg): like Google, only the edited one shows (refresh_gp_edits)
-- and photos with someone you hid (People › Hide people): hidden from the timeline, search, map, memories, sharing and
-- the Immich app too, until you show them again
CREATE TABLE IF NOT EXISTS gp_edit_originals (file_id INTEGER PRIMARY KEY);
DROP VIEW IF EXISTS edit_hidden;
DROP VIEW IF EXISTS edit_hidden_base;
CREATE VIEW edit_hidden_base AS SELECT f.id AS file_id FROM edits e JOIN files f ON f.path=e.orig_path
  WHERE e.mode='replace' AND EXISTS (SELECT 1 FROM files f2 WHERE f2.path=e.edit_path AND f2.status='ok')
  UNION SELECT f.id FROM private_files p JOIN files f ON f.path=p.path
  UNION SELECT file_id FROM gp_edit_originals;
CREATE VIEW edit_hidden AS SELECT file_id FROM edit_hidden_base
  UNION SELECT fc.file_id FROM faces fc JOIN persons hp ON hp.id=fc.person_id WHERE hp.hidden=1 AND COALESCE(fc.ignored, 0)=0;
"""

REQUIRED_TABLES = {"files", "faces", "persons", "places", "file_labels", "file_text", "file_colors", "face_thumbs", "thumbs", "meta",
                   "file_quality", "similar_groups", "file_clip", "file_features", "pets"}

scan_proc = None
scan_lock = threading.RLock()  # re-entrant: start_scan() calls api_status() while holding it


class _PooledConn(sqlite3.Connection):
    """close() hands the connection back to its pool instead of closing it (opening SQLite on a USB disk is slow)."""
    pool = None

    def close(self):
        if getattr(self, "_pooled", False):
            return          # already handed back (a second close would let two threads share one connection)
        try:
            if self.in_transaction:
                self.rollback()
        except sqlite3.Error:
            pass
        self._pooled = True
        self.pool.put(self)


_db_pool, _tdb_pool = queue.LifoQueue(), queue.LifoQueue()


_wre_cache = {}


def _wstart(hay, term):
    """1 if `term` appears in `hay` at the start of a word ('red' matches 'Red car' or 'red2019' but not 'shared')."""
    if not hay or not term:
        return 0
    r = _wre_cache.get(term)
    if r is None:
        if len(_wre_cache) > 500:
            _wre_cache.clear()
        r = _wre_cache[term] = re.compile(r"(?<![^\W\d_])" + re.escape(term), re.I)
    return 1 if r.search(hay) else 0


def _open(path, pool, rowf):
    try:
        c = pool.get_nowait()
        c._pooled = False
        return c
    except queue.Empty:
        c = sqlite3.connect(path, timeout=90, factory=_PooledConn, check_same_thread=False)
        c.pool = pool
        if rowf:
            c.row_factory = sqlite3.Row
        c.create_function("wstart", 2, _wstart, deterministic=True)
        for pr in ("PRAGMA foreign_keys=ON", "PRAGMA mmap_size=1500000000", "PRAGMA cache_size=-65536", "PRAGMA temp_store=MEMORY"):
            c.execute(pr)
        return c


def db():
    return _open(DB, _db_pool, True)


def tdb():
    return _open(THUMBS, _tdb_pool, False)


def refresh_gp_edits(c):
    """originals that Google Photos also exported as "-edited": both files stay on the drive; lists show the edited one"""
    c.execute("DELETE FROM gp_edit_originals")
    n = c.execute("""INSERT OR IGNORE INTO gp_edit_originals (file_id) SELECT o.id FROM files e JOIN files o ON o.path=replace(e.path, '-edited.', '.')
                     WHERE e.path LIKE '%-edited.%' AND e.status='ok' AND o.status='ok' AND o.id<>e.id""").rowcount
    c.commit()
    return n


def refresh_live_pairs():
    """iPhone Live Photos are a photo plus a ~3 s clip with the same name (IMG_1234.HEIC + IMG_1234.MOV).
    Like Google Photos, show them as one item: the clip is hidden from lists and plays from the photo's LIVE button."""
    c = db()
    try:
        # candidates by name: IMG_1234 (and, for Google Takeout exports, IMG_1234 for a clip named IMG_1234(1))
        by_stem, renamed = {}, {}
        for i, p, t, src in c.execute("SELECT id, path, taken, taken_src FROM files WHERE kind='photo' AND status IN ('ok','deleted')"):
            stem = os.path.splitext(p)[0].lower()
            v = (i, t if src not in (None, "mtime") else None)
            by_stem.setdefault(stem, []).append(v)
            base = re.sub(r"\(\d+\)$", "", stem)
            if base != stem:
                renamed.setdefault(base, []).append(v)     # the photo got the (1): IMG_1234(1).jpeg + IMG_1234.MP4
        clips = []
        for i, p, d, t, src in c.execute("SELECT id, path, duration, taken, taken_src FROM files WHERE kind='video' AND status IN ('ok','deleted')"):
            if (d or 0) <= 4.5:
                clips.append((i, os.path.splitext(p)[0].lower(), t if src not in (None, "mtime") else None))
        # score every (clip, photo) candidate; real capture times on both sides must agree (up to a time-zone offset)
        cand = []
        for i, stem, t in clips:
            base = re.sub(r"\(\d+\)$", "", stem)
            options = [(ph, True) for ph in by_stem.get(stem, [])] + [(ph, False) for ph in renamed.get(stem, [])]
            if base != stem:
                options += [(ph, False) for ph in by_stem.get(base, [])]
            for (ph, pt), exact in options:
                if t is not None and pt is not None:
                    # clip times are often UTC while photo EXIF is local: allow a whole time-zone offset
                    dt = abs(t - pt)
                    off = abs(dt - round(dt / 900.0) * 900)
                    if dt > 26 * 3600 or off > 120:   # (Takeout times can be a minute off)
                        continue        # same name, different moment (camera numbering wraps around)
                    score = off + (0 if dt <= 3 else 1)
                elif exact:
                    score = 10          # same name, no times to compare: trust the name (as before)
                else:
                    continue            # renamed copy without times: too weak
                cand.append((score + (0 if exact else 0.5), i, ph))
        cand.sort()
        pairs, used_v, used_p = [], set(), set()
        for score, i, ph in cand:
            if i in used_v or ph in used_p:
                continue
            pairs.append((i, ph)); used_v.add(i); used_p.add(ph)
        c.execute("DELETE FROM live_pairs")
        c.executemany("INSERT OR REPLACE INTO live_pairs (video_id, photo_id) VALUES (?,?)", pairs)
        c.commit()
        try:   # runs at start-up and after every scan, like the Live Photo pairs
            refresh_gp_edits(c)
        except sqlite3.Error as e:
            print("google edits:", e)
        return len(pairs)
    finally:
        c.close()


def fix_covers_loop():
    """A rescan recreates faces with new ids, leaving persons.cover_face pointing at nothing: repoint those to the
    person's best current face (only broken ones; a cover the user chose and that still exists is left alone)."""
    while True:
        try:
            c = db()
            try:
                c.execute("""UPDATE persons SET cover_face=(SELECT f.id FROM faces f WHERE f.person_id=persons.id
                                 ORDER BY f.locked DESC, f.quality DESC LIMIT 1)
                             WHERE nfaces>0 AND (cover_face IS NULL OR NOT EXISTS
                                 (SELECT 1 FROM faces f WHERE f.id=persons.cover_face AND f.person_id=persons.id))""")
                c.commit()
            finally:
                c.close()
        except sqlite3.Error as e:
            print("fix covers:", e)
        time.sleep(120)


DUPE_NOTICE = os.path.join(DATA, "dupe_notice.json")


def _quiet(fn):
    try:
        fn()
    except Exception as e:
        print("%s: %s" % (fn.__name__, e))


def note_new_dupes():
    """After a scan: how many of the files it added are copies of photos already in the library (or of each other).
    New files are told apart by id (a rescan or a moved file keeps its id), so a full rescan never looks like an import.
    SQLite hands the highest id out again after the newest file is deleted, so the paths of the newest ids are kept too:
    a known id with another path is a new file. The page shows a notice (and a Mac notification) once per result;
    see /api/status 'dupe_notice'."""
    try:
        with open(DUPE_NOTICE) as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        st = {}
    if api_status().get("running"):   # mid-scan the duplicate groups are not up to date yet: wait for the end
        return st
    c = db()
    try:
        top = c.execute("SELECT COALESCE(MAX(id),0) FROM files").fetchone()[0]
        recent = st.get("recent") or {}
        if "max_id" in st and c.execute("SELECT 1 FROM sqlite_master WHERE name='dupe_groups'").fetchone():
            lo = min([st["max_id"]] + [int(k) for k in recent])
            new_ids = {i for i, pth in c.execute("SELECT id, path FROM files WHERE id > ?", (lo,))
                       if i > st["max_id"] or (str(i) in recent and recent[str(i)] != pth)}
            if new_ids:
                n = 0
                groups = {}
                for grp, fid in c.execute("""SELECT d.grp, d.file_id FROM dupe_groups d JOIN files f ON f.id=d.file_id AND f.status='ok'
                        WHERE NOT EXISTS (SELECT 1 FROM cleanup_dismissed x WHERE x.kind='dupe' AND x.key=CAST(d.grp AS TEXT))"""):
                    groups.setdefault(grp, []).append(fid)
                for ids in groups.values():
                    new = sum(1 for i in ids if i in new_ids)
                    if new and len(ids) >= 2:
                        n += new if new < len(ids) else new - 1   # several new copies of one picture: one is the "real" one
                if n:
                    st.update(n=n, at=time.time())
        st.setdefault("n", 0); st.setdefault("at", 0)
        st["max_id"] = top
        st["recent"] = {str(i): pth for i, pth in c.execute("SELECT id, path FROM files ORDER BY id DESC LIMIT 200")}
    finally:
        c.close()
    tmp = DUPE_NOTICE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(st, fh)
    os.replace(tmp, DUPE_NOTICE)
    return st


def lib_setting(k, default=None):
    """one of the library's settings (settings.json in the index folder: the Settings tab's switches)"""
    try:
        with open(os.path.join(APP, "settings.json")) as fh:
            return json.load(fh).get(k, default)
    except (OSError, ValueError):
        return default


def auto_empty_loop():
    """Settings › Automation › "Empty Recently deleted after 30 days": checked a minute after opening, then every hour"""
    time.sleep(60)
    while True:
        c = db()
        try:
            filemgr.auto_empty(c)
        except Exception as e:  # noqa: BLE001
            print("auto empty:", e)
        finally:
            c.close()
        time.sleep(3600)


def watch_scans():
    """A scan started outside the app (run.command) finishes without telling us: when one stops, pair the new
    Live Photos and rewrite the JSON export, like after a scan started from the app."""
    was = False
    while True:
        try:
            now = bool(api_status().get("running"))
            if was and not now:
                _stats_cache["t"] = 0
                note_new_dupes()   # (again after an in-app scan: harmless, nothing new the second time)
                print("Live Photos paired:", refresh_live_pairs())
                export_json()
                scan_again_if_asked()
            was = now
        except Exception as e:
            print("scan watch:", e)
        time.sleep(30)


def warm_cache():
    """Read the databases once so thumbnails come from memory instead of the (slow, shared) USB disk."""
    try:   # first: what search needs (labels, word list, the word-meaning helper), so the first search is quick
        c = db()
        try:
            word_meanings(c, ["photo"]); search_vocab(c)
        finally:
            c.close()
    except Exception as e:
        print("warm search:", e)
    for p in (THUMBS, DB):
        try:
            with open(p, "rb") as fh:
                while fh.read(8 << 20):
                    pass
        except OSError:
            pass


def rows(c, sql, args=()):
    return [dict(r) for r in c.execute(sql, args).fetchall()]


_vp9_cache = {}


def vp9_patches(fp):
    """Same fix as the scanner: Google Takeout VP9 videos carry a wrong 'vpcC' header (profile 3 / 4:4:4)
    that browsers and macOS refuse. Returns {offset: byte} to rewrite while streaming (file is never modified)."""
    key = (fp, os.path.getmtime(fp))
    if key in _vp9_cache:
        return _vp9_cache[key]
    patches = {}
    try:
        size = os.path.getsize(fp)
        with open(fp, "rb") as fh:
            off = 0
            while off + 8 <= size:
                fh.seek(off)
                h = fh.read(16)
                if len(h) < 8:
                    break
                bs = int.from_bytes(h[:4], "big")
                typ = h[4:8]
                if bs == 1 and len(h) >= 16:
                    bs = int.from_bytes(h[8:16], "big")
                if bs == 0:
                    bs = size - off
                if bs < 8:
                    break
                if typ == b"moov" and bs < (64 << 20):
                    fh.seek(off)
                    m = fh.read(bs)
                    i = m.find(b"vpcC")
                    while i >= 0 and i + 12 < len(m):
                        if m[i + 4] == 1:
                            prof, bd, chroma = m[i + 8], m[i + 10] >> 4, (m[i + 10] >> 1) & 7
                            if prof in (1, 3) and chroma == 3:
                                patches[off + i + 8] = 2 if bd > 8 else 0
                                patches[off + i + 10] = (m[i + 10] & 0xF1) | 2
                        i = m.find(b"vpcC", i + 4)
                    break
                off += bs
    except OSError:
        pass
    _vp9_cache[key] = patches
    return patches


_preview_slots = threading.BoundedSemaphore(3)
_preview_locks = {}
_preview_locks_guard = threading.Lock()


def make_preview(src, out):
    """Convert one file to a JPEG preview. At most 3 conversions at once; two requests for the same file share
    one conversion; written to a temp name first so a half-written file is never served."""
    with _preview_locks_guard:
        lk = _preview_locks.setdefault(out, threading.Lock())
    with lk:
        if os.path.exists(out):
            return
        with _preview_slots:
            tmp = out + ".part.jpg"
            try:
                subprocess.run([*BINCMD, "preview", src, tmp, "2400"], timeout=180)
                if os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                    os.replace(tmp, out)
            except subprocess.TimeoutExpired:
                pass
    with _preview_locks_guard:
        _preview_locks.pop(out, None)


def safe_path(rel):
    """Resolve a library-relative path, refusing anything outside the Photos folder."""
    p = os.path.realpath(os.path.join(PHOTOS, rel))
    if not p.startswith(os.path.realpath(PHOTOS) + os.sep):
        raise ValueError("bad path")
    return p


def person_label(r):
    return r.get("name") or (r.get("suggested") and (r["suggested"] + "?")) or ("Person %d" % r["id"])


def json_list(s):
    try:
        return json.loads(s) if s else []
    except Exception:
        return []


# ---------------------------------------------------------------- search: things & text in photos

# what people type -> recognised-thing labels and words to look for in the text read off photos
SEARCH_SYN = {
    "passport": (["passport"], ["passport", "nationality", "<<"]),
    "license": ([], ["license", "licence", "driver", "driving"]),
    "licence": ([], ["license", "licence", "driver", "driving"]),
    "driver": ([], ["driver", "driving", "license", "licence"]),
    "drivers": ([], ["driver", "driving", "license", "licence"]),
    "dl": ([], ["driver", "license", "licence"]),
    "id": (["passport", "credit_card"], ["identification", "license", "licence", "passport", "id card", "student id"]),
    "ids": (["passport", "credit_card"], ["identification", "license", "licence", "passport", "id card"]),
    "identification": (["passport"], ["identification", "license", "licence"]),
    "document": (["document", "receipt", "passport", "newspaper", "checkbook"], []),
    "documents": (["document", "receipt", "passport", "newspaper", "checkbook"], []),
    "paper": (["document", "receipt", "newspaper", "paper_bag"], []),
    "papers": (["document", "receipt", "newspaper"], []),
    "paperwork": (["document", "receipt"], []),
    "receipt": (["receipt"], ["receipt", "subtotal", "total due", "change due"]),
    "receipts": (["receipt"], ["receipt", "subtotal", "total due", "change due"]),
    "screenshot": (["screenshot"], []), "screenshots": (["screenshot"], []),
    "card": (["credit_card", "gift_card", "play_card"], []),
    "money": (["money", "checkbook"], []), "cash": (["money"], []),
    "puppy": (["dog", "puppy"], []), "kitten": (["cat", "adult_cat", "kitten"], []),
    "car": (["car", "automobile"], []), "cars": (["car", "automobile"], []),
    "food": (["food", "meal", "dish"], []), "meal": (["food", "meal", "dish"], []),
    "selfie": (["selfie"], []),
}
SEARCH_STOP = {"a", "an", "the", "of", "in", "at", "on", "my", "me", "and", "with", "photo", "photos", "picture", "pictures", "pic", "pics", "image", "images"}
_label_cache = {"key": None, "labels": []}


def known_labels(c):
    try:
        key = c.execute("SELECT COUNT(*) FROM file_labels").fetchone()[0]
    except sqlite3.Error:
        return []
    if _label_cache["key"] != key:
        _label_cache.update(key=key, labels=[r[0] for r in c.execute("SELECT DISTINCT label FROM file_labels")])
    return _label_cache["labels"]


_mean_cache = {"key": None, "words": {}}


def word_meanings(c, words):
    """Recognised things that mean the same as each word (puppy -> dog, automobile -> car), from macOS's offline
    English word embedding via `bin/facegroups words`. Cached until the set of labels changes."""
    key = len(known_labels(c))
    if _mean_cache["key"] != key:
        _mean_cache.update(key=key, words={})
    cache = _mean_cache["words"]
    todo = [w for w in set(words) if w not in cache and re.fullmatch(r"[a-z]{3,30}", w)]
    if todo and HAVE_SCANNER:
        try:
            out = subprocess.run([*BINCMD, "words", "-"] + todo[:20], input="\n".join(known_labels(c)), capture_output=True,
                                 text=True, timeout=10, cwd=APP).stdout
            res = json.loads(out.strip().splitlines()[-1]) if out.strip() else None
        except Exception:
            res = None
        if res is not None:   # a failed or timed-out lookup is not cached: the next search tries again
            for w in todo[:20]:
                cache[w] = res.get(w, [])
    return {w: cache.get(w, []) for w in words}


def term_labels(c, term, meanings=True):
    """Recognised-thing labels a search word refers to: whole words of the label ('dog' -> dog, 'sunset' -> sunset_sunrise),
    synonyms, and words of similar meaning ('puppy' -> dog)."""
    forms = {term}
    if len(term) > 3 and term.endswith("s"):
        forms.add(term[:-1])
    if len(term) > 4 and term.endswith("es"):
        forms.add(term[:-2])
    out = set(SEARCH_SYN.get(term, ([], []))[0])
    for lb in known_labels(c):
        if forms & set(lb.split("_")):
            out.add(lb)
    if meanings and term not in DATE_WORDS and term not in MEDIA_WORDS and term not in COLOR_TERMS:
        for f in sorted(forms, key=len):
            m = word_meanings(c, [f]).get(f) or []
            if m:
                out.update(m); break
    return out


def has_table(c, name):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


# what the library listing shows: no Live Photo clips, no originals replaced by an edit, no deleted files. Counts use the same rule.
VIS = "status='ok' AND id NOT IN (SELECT video_id FROM live_pairs) AND id NOT IN (SELECT file_id FROM edit_hidden)"
VISF = VIS.replace("status=", "fi.status=").replace("id NOT", "fi.id NOT")


def person_counts(c):
    """{person_id: (photos, videos, newest file id)} of the files that person's page lists; a higher id was added later.
    A hidden person's own photos are hidden everywhere else, so they are counted without that rule."""
    out = {}
    for hid, visf in ((0, VISF), (1, VISF.replace("edit_hidden", "edit_hidden_base"))):
        for pid, ph, vd, last in c.execute("""SELECT d.person_id, SUM(fi.kind='photo'), SUM(fi.kind='video'), MAX(fi.id)
            FROM (SELECT DISTINCT fc.person_id, fc.file_id FROM faces fc JOIN persons p ON p.id=fc.person_id WHERE p.hidden=?) d
            JOIN files fi ON fi.id=d.file_id WHERE %s GROUP BY d.person_id""" % visf, (hid,)):
            out[pid] = (ph or 0, vd or 0, last or 0)
    return out


def add_counts(c, ps):
    pc = person_counts(c)
    for p in ps:
        ph, vd, last = pc.get(p["id"], (0, 0, 0))
        p["nphotos"], p["nvideos"], p["nfiles"], p["last_added"] = ph, vd, ph + vd, last
    return ps


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_LT = "fi.taken, 'unixepoch', 'localtime'"
_M, _MD, _H, _W, _Y = ("strftime('%%%s', %s)" % (f, _LT) for f in ("m", "m-%d", "H", "w", "Y"))
_MD = "strftime('%%m-%%d', %s)" % _LT


def _easter(y):
    a = y % 19; b, cc = divmod(y, 100); d, e = divmod(b, 4); f = (b + 8) // 25; g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30; i, k = divmod(cc, 4); l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451; mo = (h + l - 7 * m + 114) // 31; dy = (h + l - 7 * m + 114) % 31 + 1
    return "%04d-%02d-%02d" % (y, mo, dy)


_EASTER = ",".join("'%s'" % _easter(y) for y in range(1950, 2051))
_DATE = "strftime('%%Y-%%m-%%d', %s)" % _LT
# word (or phrase token) -> SQL condition on the capture date
DATE_WORDS = {
    "christmas": "%s BETWEEN '12-20' AND '12-26'" % _MD, "xmas": "%s BETWEEN '12-20' AND '12-26'" % _MD,
    "halloween": "%s BETWEEN '10-30' AND '11-01'" % _MD,
    "newyear": "(%s IN ('12-31','01-01'))" % _MD, "nye": "%s='12-31'" % _MD,
    "july4": "%s BETWEEN '07-03' AND '07-05'" % _MD, "independence": "%s BETWEEN '07-03' AND '07-05'" % _MD,
    "valentine": "%s BETWEEN '02-13' AND '02-15'" % _MD, "valentines": "%s BETWEEN '02-13' AND '02-15'" % _MD,
    "thanksgiving": "(%s='11' AND CAST(strftime('%%d', %s) AS INT) BETWEEN 22 AND 29 AND %s IN ('4','5','6'))" % (_M, _LT, _W),
    "easter": "%s IN (%s)" % (_DATE, _EASTER),
    "summer": "%s IN ('06','07','08')" % _M, "winter": "%s IN ('12','01','02')" % _M,
    "spring": "%s IN ('03','04','05')" % _M, "fall": "%s IN ('09','10','11')" % _M, "autumn": "%s IN ('09','10','11')" % _M,
    "weekend": "%s IN ('0','6')" % _W, "weekends": "%s IN ('0','6')" % _W,
    "morning": "%s BETWEEN '05' AND '11'" % _H, "afternoon": "%s BETWEEN '12' AND '16'" % _H,
    "evening": "%s BETWEEN '17' AND '20'" % _H, "night": "(%s >= '21' OR %s < '04')" % (_H, _H),
    "today": "date(%s)=date('now','localtime')" % _LT, "yesterday": "date(%s)=date('now','localtime','-1 day')" % _LT,
    "thisyear": "%s=strftime('%%Y','now','localtime')" % _Y, "lastyear": "%s=strftime('%%Y','now','localtime','-1 year')" % _Y,
    "thismonth": "strftime('%%Y-%%m', %s)=strftime('%%Y-%%m','now','localtime')" % _LT,
    "lastmonth": "strftime('%%Y-%%m', %s)=strftime('%%Y-%%m','now','localtime','start of month','-1 month')" % _LT,
    "lastweek": "fi.taken >= strftime('%s','now','-7 days')", "recent": "fi.taken >= strftime('%s','now','-30 days')",
    "lastsummer": "(%s IN ('06','07','08') AND %s=strftime('%%Y','now','localtime', CASE WHEN strftime('%%m','now','localtime')>'08' THEN '+0 years' ELSE '-1 year' END))" % (_M, _Y),
}
for _i, _mn in enumerate(MONTHS):
    DATE_WORDS[_mn] = "%s='%02d'" % (_M, _i + 1)
    if _mn not in ("may", "june", "july"):
        DATE_WORDS[_mn[:3]] = DATE_WORDS[_mn]
DATE_WORDS["sept"] = DATE_WORDS["september"]
# word -> condition on the file itself
MEDIA_WORDS = {
    "video": "fi.kind='video'", "videos": "fi.kind='video'", "movie": "fi.kind='video'", "movies": "fi.kind='video'",
    "clip": "fi.kind='video'", "clips": "fi.kind='video'",
    "live": "fi.id IN (SELECT photo_id FROM live_pairs)",
    "panorama": "fi.width > 2.2 * fi.height", "panoramas": "fi.width > 2.2 * fi.height", "pano": "fi.width > 2.2 * fi.height",
    "favorite": "fi.path IN (SELECT path FROM favorites)", "favorites": "fi.path IN (SELECT path FROM favorites)",
    "favourite": "fi.path IN (SELECT path FROM favorites)", "favourites": "fi.path IN (SELECT path FROM favorites)",
    "group": "fi.nfaces >= 4", "crowd": "fi.nfaces >= 8",
    # selfie / close-up: a photo of 1-3 people where one face fills a good part of the frame
    "selfie": "(fi.kind='photo' AND fi.nfaces BETWEEN 1 AND 3 AND EXISTS (SELECT 1 FROM faces sf WHERE sf.file_id=fi.id AND sf.w*sf.h > 0.06))",
    "selfies": "(fi.kind='photo' AND fi.nfaces BETWEEN 1 AND 3 AND EXISTS (SELECT 1 FROM faces sf WHERE sf.file_id=fi.id AND sf.w*sf.h > 0.06))",
}
# word -> (colour name in file_colors, minimum share of the picture). Small, vivid colours count at a lower share;
# blue and green need more (sky and trees are in most outdoor photos), and black/white/gray much more.
_COL = {"red": 0.08, "orange": 0.08, "yellow": 0.07, "pink": 0.07, "purple": 0.07, "teal": 0.08,
        "green": 0.15, "blue": 0.2, "brown": 0.35, "black": 0.4, "white": 0.35, "gray": 0.45}
COLOR_WORDS = {k: (k, v) for k, v in _COL.items()}
COLOR_WORDS.update({"grey": ("gray", 0.45), "violet": ("purple", 0.07), "lavender": ("purple", 0.07), "magenta": ("pink", 0.07),
                    "turquoise": ("teal", 0.08), "cyan": ("teal", 0.08), "aqua": ("teal", 0.08), "gold": ("yellow", 0.07),
                    "golden": ("yellow", 0.07), "crimson": ("red", 0.08), "scarlet": ("red", 0.08), "maroon": ("red", 0.08),
                    "navy": ("blue", 0.2), "reds": ("red", 0.08), "blues": ("blue", 0.2), "greens": ("green", 0.15)})


def color_cond(term, have_txt=True):
    if term == "bw":
        return "fi.id IN (SELECT file_id FROM file_colors WHERE color='bw')" + (
            " AND fi.id NOT IN (SELECT file_id FROM file_text WHERE length(text) > 80)" if have_txt else "")
    if term == "colorful":
        return "(SELECT COUNT(*) FROM file_colors fc WHERE fc.file_id=fi.id AND fc.color IN ('red','orange','yellow','green','blue','purple','pink','teal') AND fc.frac >= 0.05) >= 4"
    col, mn = COLOR_WORDS[term]
    return "fi.id IN (SELECT file_id FROM file_colors WHERE color='%s' AND frac >= %g)" % (col, mn)


COLOR_TERMS = set(COLOR_WORDS) | {"bw", "colorful", "colourful", "monochrome", "grayscale", "greyscale"}
SEARCH_PHRASES = [  # multi-word phrases -> one token (checked before splitting into words)
    (r"new\s*year'?s?(\s+eve)?", "newyear"), (r"(4th|fourth)\s+of\s+july|july\s+(4th|4|fourth)", "july4"),
    (r"valentine'?s?(\s+day)?", "valentines"), (r"this\s+year", "thisyear"), (r"last\s+year", "lastyear"),
    (r"this\s+month", "thismonth"), (r"last\s+month", "lastmonth"), (r"last\s+week", "lastweek"), (r"last\s+summer", "lastsummer"),
    (r"black\s*(and|&|n)\s*white|b\s*&\s*w|b/w", "bw"), (r"monochrome|gr[ae]yscale", "bw"), (r"colou?rful", "colorful"),
    (r"christmas\s+(eve|day)", "christmas"), (r"group\s+(photo|shot|picture)s?", "group"), (r"live\s+photos?", "live"),
]
_vocab_cache = {"key": None, "words": set()}


def search_vocab(c):
    """Every word search knows about (things, places, people, synonyms, dates): used to correct typos."""
    key = (len(known_labels(c)), c.execute("SELECT COUNT(*) FROM persons WHERE name IS NOT NULL").fetchone()[0])
    if _vocab_cache["key"] != key:
        v = set(SEARCH_SYN) | set(DATE_WORDS) | set(MEDIA_WORDS) | COLOR_TERMS
        for lb in known_labels(c):
            v.update(lb.split("_"))
        for (n,) in c.execute("SELECT name FROM persons WHERE name IS NOT NULL"):
            v.update(re.findall(r"[a-z]+", n.lower()))
        for (a, b, d) in c.execute("SELECT locality, region, country FROM places"):
            for x in (a, b, d):
                if x:
                    v.update(re.findall(r"[a-z]+", x.lower()))
        _vocab_cache.update(key=key, words={w for w in v if len(w) >= 3})
    return _vocab_cache["words"]


def _any_hit(c, w, have_txt):
    like = "%" + w + "%"
    if c.execute("SELECT 1 FROM files WHERE path LIKE ? OR gp_desc LIKE ? LIMIT 1", (like, like)).fetchone():
        return True
    return bool(have_txt and c.execute("SELECT 1 FROM file_text WHERE text LIKE ? LIMIT 1", (like,)).fetchone())


def search_words(text):
    t = text.lower().replace("_", " ")   # '_' is a LIKE wildcard; label words are matched without it anyway
    for pat, tok in SEARCH_PHRASES:
        t = re.sub(r"\b(?:%s)\b" % pat, " " + tok + " ", t)
    words = [w for w in re.findall(r"[\w'<]+", t) if w not in SEARCH_STOP]
    words = [w.replace("'s", "").strip("'") for w in words]
    words = [w for w in words if w]
    if not words:   # only small words ("the", "a"): search for them as typed, but never for bare punctuation
        words = [w for w in re.findall(r"[^\W_]+", t)]
    return words


def search_terms(c, text):
    """[(word, [word, typo correction?])] for each search word."""
    have_txt = has_table(c, "file_text")
    out = []
    for w in search_words(text):
        terms = [w]
        known = w in DATE_WORDS or w in MEDIA_WORDS or w in COLOR_TERMS or w in SEARCH_SYN or re.fullmatch(r"(19|20)\d\d", w)
        if not known and len(w) >= 4 and w not in search_vocab(c) and not _any_hit(c, w, have_txt):
            close = difflib.get_close_matches(w, search_vocab(c), n=1, cutoff=0.8)
            if close:
                terms.append(close[0])
        out.append((w, terms))
    return out


_TOKEN_NAMES = {"newyear": "New Year's (Dec 31–Jan 1)", "nye": "New Year's Eve", "july4": "4th of July (Jul 3–5)",
                "valentine": "Valentine's Day", "valentines": "Valentine's Day", "christmas": "Christmas (Dec 20–26)",
                "xmas": "Christmas (Dec 20–26)", "halloween": "Halloween (Oct 30–Nov 1)", "thanksgiving": "Thanksgiving weekend",
                "easter": "Easter Sunday", "thisyear": "this year", "lastyear": "last year", "thismonth": "this month",
                "lastmonth": "last month", "lastweek": "the last 7 days", "recent": "the last 30 days", "lastsummer": "last summer",
                "morning": "morning (5–11 am)", "afternoon": "afternoon (12–4 pm)", "evening": "evening (5–8 pm)",
                "night": "night (9 pm–4 am)", "weekend": "weekends", "weekends": "weekends",
                "summer": "Jun–Aug", "winter": "Dec–Feb", "spring": "Mar–May", "fall": "Sep–Nov", "autumn": "Sep–Nov",
                "bw": "black & white", "colorful": "colourful", "group": "group photos (4+ faces)", "crowd": "8+ faces",
                "selfie": "selfies & close-ups", "selfies": "selfies & close-ups", "live": "Live Photos",
                "panorama": "panoramas", "panoramas": "panoramas", "pano": "panoramas"}


def search_explain(c, text):
    """How search read each word, for the chips above the results ('puppy' -> dog, 'christmas' -> Dec 20-26)."""
    out = []
    for w, terms in search_terms(c, text):
        t = terms[-1]
        e = {"word": w if w in text.lower() else "", "means": []}   # phrase tokens ('bw') show only their meaning
        if len(terms) > 1:
            e["fixed"] = t
        if t in _TOKEN_NAMES:
            e["means"].append(_TOKEN_NAMES[t])
        elif t in DATE_WORDS:
            e["means"].append(t.capitalize() if t not in MONTHS and t[:3] not in [m[:3] for m in MONTHS] else
                              next(m for m in MONTHS if m.startswith(t[:3])).capitalize())
        elif t in MEDIA_WORDS:
            e["means"].append({"video": "videos", "videos": "videos", "movie": "videos", "movies": "videos", "clip": "videos",
                               "clips": "videos"}.get(t, t))
        if t in COLOR_WORDS:
            e["means"].append("%s in the photo" % COLOR_WORDS[t][0])
        if re.fullmatch(r"(19|20)\d\d", t):
            e["means"].append("taken in " + t)
        if t not in DATE_WORDS and t not in MEDIA_WORDS and t not in COLOR_TERMS and has_table(c, "file_labels"):
            labs = sorted(term_labels(c, t))
            e["means"] += [lb.replace("_", " ") for lb in labs if lb.replace("_", " ") != t][:4]
        out.append(e)
    return out


def search_where(c, text):
    """Every word must match somewhere: file name/folder, camera, Google description or tags, place, person name,
    a recognised thing in the photo (or something that means the same), text read off the photo, a date
    (month, year, season, holiday, time of day, 'last summer') or a kind of file (video, live, panorama, favorite).
    Misspelled words are matched to the closest word search knows."""
    have_lab, have_txt = has_table(c, "file_labels"), has_table(c, "file_text")
    have_meta = has_table(c, "file_meta")
    have_col = has_table(c, "file_colors")
    where, args = [], []
    terms_all = search_terms(c, text)
    if not terms_all:
        return "0", []   # nothing searchable in the text (e.g. just "%" or quotes)
    for w, terms in terms_all:
        ors, a = [], []
        for term in terms:
            if term in DATE_WORDS:
                ors.append(DATE_WORDS[term])
            if term in MEDIA_WORDS:
                ors.append(MEDIA_WORDS[term])
            if term in COLOR_WORDS or term in ("bw", "colorful"):
                if have_col:
                    ors.append(color_cond(term, have_txt))
                if term in ("bw", "colorful"):
                    continue
            if re.fullmatch(r"(19|20)\d\d", term):
                ors.append(_Y + "=?"); a.append(term)
                continue
            if term.startswith(("this", "last")) and term in DATE_WORDS or term in ("today", "yesterday", "recent"):
                continue
            like = "%" + term + "%"
            # file names, descriptions and photo text: the word must start a word there ('red' is not in 'shared')
            cols = ["fi.path", "fi.camera", "fi.gp_desc", "fi.gp_people", "pl.name", "pl.locality", "pl.country", "pl.region"]
            ors += ["(%s LIKE ? AND wstart(%s, ?))" % (col, col) for col in cols]
            ors.append("fi.id IN (SELECT f.file_id FROM faces f JOIN persons p ON p.id=f.person_id WHERE p.name LIKE ? AND wstart(p.name, ?))")
            a += [like, term] * (len(cols) + 1)
            if have_meta:   # your captions (plugins/ratings.py)
                ors.append("fi.path IN (SELECT path FROM file_meta WHERE caption LIKE ? AND wstart(caption, ?))")
                a += [like, term]
            if have_lab:
                labs = sorted(term_labels(c, term))
                if labs:
                    ors.append("fi.id IN (SELECT file_id FROM file_labels WHERE label IN (%s))" % ",".join("?" * len(labs)))
                    a += labs
            if have_txt:
                texts = set(SEARCH_SYN.get(term, ([], []))[1])
                if len(term) >= 3 and term not in DATE_WORDS and term not in MEDIA_WORDS:
                    texts.add(term)
                for tx in sorted(texts):
                    if re.fullmatch(r"\w+", tx):
                        ors.append("fi.id IN (SELECT file_id FROM file_text WHERE text LIKE ? AND wstart(text, ?))")
                        a += ["%" + tx + "%", tx]
                    else:
                        ors.append("fi.id IN (SELECT file_id FROM file_text WHERE text LIKE ?)")
                        a.append("%" + tx + "%")
        where.append("(" + " OR ".join(ors or ["0"]) + ")")
        args += a
    return " AND ".join(where), args


# ---------------------------------------------------------------- queries

FILE_COLS = """fi.id, fi.path, fi.kind, fi.taken, fi.width, fi.height, fi.duration, fi.nfaces, fi.place_id,
   (SELECT lp.video_id FROM live_pairs lp WHERE lp.photo_id=fi.id) AS live,
   COALESCE(pl.locality, pl.name) AS place, pl.country, CAST(fi.scanned_at AS INTEGER) AS v,
   (SELECT e.id FROM edits e WHERE e.edit_path=fi.path) AS edit_id"""
# an original replaced by its edited version ("Save") is shown as the edited version; the original file is untouched
EDIT_HIDE = "fi.id NOT IN (SELECT file_id FROM edit_hidden)"


def file_query(c, where, args, order="fi.taken DESC", limit=200, offset=0, private=False):
    if "fi.id" not in order:   # a fixed order for equal dates, so pages never repeat or skip a photo
        order += ", fi.id " + ("ASC" if order.rstrip().upper().endswith("ASC") else "DESC")
    where = "(%s) AND %s" % (where, "fi.path IN (SELECT path FROM private_files)" if private else EDIT_HIDE)
    sql = """SELECT %s FROM files fi LEFT JOIN places pl ON pl.id=fi.place_id
             WHERE fi.status='ok' AND %s ORDER BY %s LIMIT ? OFFSET ?""" % (FILE_COLS, where, order)
    out = rows(c, sql, list(args) + [limit, offset])
    total = c.execute("SELECT COUNT(*) FROM files fi LEFT JOIN places pl ON pl.id=fi.place_id WHERE fi.status='ok' AND %s" % where, args).fetchone()[0]
    return {"items": out, "total": total}


def api_people(c, q):
    hidden = q.get("hidden", ["0"])[0] == "1"
    if q.get("all", ["0"])[0] == "1":
        ps = rows(c, """SELECT id, name, suggested, hidden, auto, cover_face, nfaces, nfiles FROM persons
                        WHERE nfaces>0""")
    else:
        ps = rows(c, """SELECT id, name, suggested, hidden, auto, cover_face, nfaces, nfiles FROM persons
                        WHERE nfaces>0 AND hidden=?""", (1 if hidden else 0,))
    add_counts(c, ps)
    ps.sort(key=lambda p: ((p["hidden"] if q.get("all", ["0"])[0] == "1" else 0), p["name"] is None, -p["nfiles"], p["id"]))
    for p in ps:
        p["label"] = person_label(p)
    unassigned = c.execute("""SELECT COUNT(*) FROM faces f JOIN files fi ON fi.id=f.file_id
                              WHERE f.person_id IS NULL AND f.ignored=0 AND fi.status='ok'""").fetchone()[0]
    return {"people": ps, "unassigned": unassigned}


def search_faces(c, h):
    """who is in a photo dropped into search: each face with its likely people (named people first when close)"""
    faces = smart.search_image_faces(h) or []
    for f in faces:
        out = []
        for m in f.get("matches", []):
            p = c.execute("SELECT id, name, suggested, hidden, cover_face, nfiles FROM persons WHERE id=? AND nfaces>0", (m["person"],)).fetchone()
            if not p:
                continue
            p = dict(p); p["label"] = person_label(p); p["sim"] = round(m["sim"], 3); p["close"] = m["n"]
            p["sure"] = m["sim"] >= 0.86 or (m["sim"] >= 0.82 and m["n"] >= 3)
            out.append(p)
        f["matches"] = [p for p in out if p["sim"] >= 0.78][:3]
    return {"faces": faces}


def api_person(c, pid):
    p = c.execute("SELECT id, name, suggested, hidden, auto, cover_face, nfaces, nfiles FROM persons WHERE id=?", (pid,)).fetchone()
    if not p:
        return None
    p = dict(p)
    p["label"] = person_label(p)
    add_counts(c, [p])
    years = rows(c, """SELECT strftime('%%Y', fi.taken, 'unixepoch', 'localtime') AS yr, COUNT(DISTINCT fi.id) AS n
                       FROM faces f JOIN files fi ON fi.id=f.file_id WHERE f.person_id=? AND %s GROUP BY yr ORDER BY yr""" % VISF, (pid,))
    years = [{"y": r["yr"], "n": r["n"]} for r in years]
    p["years"] = years
    # people who appear together with this person
    p["review"] = c.execute("""SELECT (SELECT COUNT(*) FROM review_faces WHERE person_id=?) +
                                      (SELECT COUNT(*) FROM person_pairs WHERE a=? OR b=?) +
                                      (SELECT COUNT(*) FROM person_splits WHERE person_id=?)""", (pid, pid, pid, pid)).fetchone()[0]
    p["together"] = rows(c, """SELECT p2.id, p2.name, p2.suggested, p2.cover_face, COUNT(DISTINCT f2.file_id) AS n
        FROM faces f1 JOIN faces f2 ON f2.file_id=f1.file_id AND f2.person_id IS NOT NULL AND f2.person_id<>f1.person_id
        JOIN persons p2 ON p2.id=f2.person_id
        WHERE f1.person_id=? AND p2.hidden=0 GROUP BY p2.id ORDER BY n DESC LIMIT 12""", (pid,))
    for t in p["together"]:
        t["label"] = person_label(t)
    return p


def api_person_faces(c, pid, q):
    off = int(q.get("offset", ["0"])[0])
    order = q.get("order", ["sim"])[0]
    ordsql = {"sim": "f.sim ASC, f.id", "date": "fi.taken DESC, f.id", "best": "f.sim DESC, f.id"}.get(order, "f.sim ASC, f.id")
    items = rows(c, """SELECT f.id, f.file_id, f.sim, f.locked, f.quality, f.t, fi.taken FROM faces f JOIN files fi ON fi.id=f.file_id
                       WHERE f.person_id=? AND fi.status='ok' ORDER BY %s LIMIT 300 OFFSET ?""" % ordsql, (pid, off))
    return {"items": items}


def api_unassigned(c, q):
    off = int(q.get("offset", ["0"])[0])
    items = rows(c, """SELECT f.id, f.file_id, f.quality, fi.taken FROM faces f JOIN files fi ON fi.id=f.file_id
                       WHERE f.person_id IS NULL AND f.ignored=0 AND fi.status='ok' ORDER BY f.quality DESC, f.px DESC, f.id LIMIT 300 OFFSET ?""", (off,))
    return {"items": items}


_like_cache = {}


def similar_ids(fid):
    """Photos that look like this one, best first ([] if the fingerprints are not made yet)."""
    try:   # the index is in WAL mode: its main file changes only at a checkpoint, so look at the WAL too
        mt = max(os.path.getmtime(p) for p in (DB, DB + "-wal") if os.path.exists(p))
    except (OSError, ValueError):
        mt = 0
    key = (fid, mt // 600)   # recomputed at most every 10 min of index changes
    if key not in _like_cache and smart.clip_installed():
        res = smart.clip_ids([{"file": fid, "w": 1}], limit=400, strict="loose")
        if res:
            top = res[0][1] if res[0][0] != fid or len(res) < 2 else res[1][1]
            _like_cache[key] = [i for n, (i, sim) in enumerate(res[:300]) if n < 40 or sim >= top - 0.12]
    if key not in _like_cache:
        try:
            out = subprocess.run([*BINCMD, "similar", str(fid), "400"], capture_output=True, text=True, timeout=60, cwd=APP).stdout
            res = json.loads(out.strip().splitlines()[-1]) if out.strip() else []
        except Exception:
            return []
        if len(_like_cache) > 50:
            _like_cache.clear()
        # similarity scales differ from photo to photo: keep those close to the best match, and always a screenful
        top = res[0][1] if res else 0
        _like_cache[key] = [i for n, (i, sim) in enumerate(res[:300]) if n < 40 or sim >= 0.7 * top]
    return _like_cache[key]


def _structural(c, w):
    """a search word that is a date, a kind of file, a year, a person's name or a place: an exact filter, not a description"""
    if w in DATE_WORDS or w in MEDIA_WORDS or re.fullmatch(r"(19|20)\d\d", w):
        return True
    like = "%" + w + "%"
    if c.execute("SELECT 1 FROM persons WHERE name LIKE ? AND wstart(name, ?) LIMIT 1", (like, w)).fetchone():
        return True
    # a place only when the word is a whole place name ('hanoi', 'texas'), not part of one ('beach' in 'Miami Beach')
    return bool(c.execute("""SELECT 1 FROM places WHERE lower(locality)=? OR lower(country)=? OR lower(region)=? OR lower(name)=? LIMIT 1""",
                          (w.lower(),) * 4).fetchone())


def clip_terms(text):
    """rclip-style query algebra: 'beach + sunset - people', '2:dog'. Returns [{'text', 'w'}] or None for a plain query."""
    if not re.search(r"\s[+-]\s|^\s*\d+(\.\d+)?:", text):
        return None
    out, sign = [], 1.0
    for part in re.split(r"\s([+-])\s", text):
        if part in ("+", "-"):
            sign = 1.0 if part == "+" else -1.0
            continue
        m = re.match(r"^\s*(\d+(?:\.\d+)?):(.*)$", part)
        w, t = (float(m.group(1)), m.group(2)) if m else (1.0, part)
        if t.strip():
            out.append({"text": t.strip(), "w": sign * w})
    return out or None


def semantic_where(c, text, strict="balanced"):
    """Search that understands descriptions ("dog on a beach"): dates, people, places and kinds of file stay exact filters,
    the rest matches either the keyword index (things, text in photos, names) or the on-device image model.
    Returns (where, args, ranked ids) or None when search by description is off."""
    if not smart.clip_installed():
        return None
    terms = clip_terms(text)
    if terms:
        res = smart.clip_ids(terms, strict=strict) or []
        ids = [i for i, _ in res]
        return "fi.id IN (%s)" % (",".join(map(str, ids)) or "0"), [], ids
    words = search_words(text)
    exact = [w for w in words if _structural(c, w)]
    desc = [w for w in words if w not in exact]
    if not desc:
        return None
    phrase = text
    for w in exact:   # what's left of the sentence, in the user's own words, describes the photo
        phrase = re.sub(r"\b%s\b" % re.escape(w), " ", phrase, flags=re.I)
    phrase = re.sub(r"\b(in|at|on|from|with|of|and|during)\s*$", "", re.sub(r"\s+", " ", phrase).strip(), flags=re.I) or " ".join(desc)
    ew, ea, subset = None, [], None
    if exact:   # rank the description only among photos that match the dates/people/places
        ew, ea = search_where(c, " ".join(exact))
        subset = [r[0] for r in c.execute("SELECT fi.id FROM files fi LEFT JOIN places pl ON pl.id=fi.place_id WHERE fi.status='ok' AND (%s)" % ew, ea)]
    res = smart.clip_ids([{"text": phrase, "w": 1}], strict=strict, ids=subset) or []
    ids = [i for i, _ in res]
    kw, kwa = search_where(c, " ".join(desc))
    where, args = "((%s) OR fi.id IN (%s))" % (kw, ",".join(map(str, ids)) or "0"), list(kwa)
    if ew:
        where, args = "(%s) AND (%s)" % (ew, where), list(ea) + args
    return where, args, ids


def screenshots_where(c):
    """Screenshots & recordings: labelled screenshots, phone/Mac screenshot PNGs (Clean up's rule), screenshot file or
    folder names, and screen recordings by their usual names (Screen Recording…, RPReplay…, ScreenRecord…)"""
    parts = ["lower(fi.path) LIKE '%screenshot%'", "lower(fi.path) LIKE '%screen shot%'",
             "(fi.kind='video' AND (lower(fi.path) LIKE '%screen recording%' OR lower(fi.path) LIKE '%screen_recording%'"
             " OR lower(fi.path) LIKE '%screenrecord%' OR lower(fi.path) LIKE '%rpreplay%'))"]
    if has_table(c, "file_labels"):
        parts.append("fi.id IN (SELECT file_id FROM file_labels WHERE label='screenshot')")
    if has_table(c, "file_quality"):
        parts.append("(lower(fi.path) LIKE '%.png' AND fi.id IN (SELECT file_id FROM file_quality WHERE utility=1))")
    return "(" + " OR ".join(parts) + ")"


def _locked_out():
    """the locked folder has a PIN and this request hasn't unlocked it (plugins/locked.py)"""
    lk = sys.modules.get("plugins.locked")
    return bool(lk and not lk.unlocked())


def api_photos(c, q):
    where, args = ["1=1"], []
    g = lambda k: q.get(k, [None])[0]
    if g("private") == "1" and _locked_out():
        return {"items": [], "total": 0, "locked": True}
    if g("person"):
        where.append("fi.id IN (SELECT file_id FROM faces WHERE person_id=?)"); args.append(int(g("person")))
    if g("with"):  # photos with ALL of these people
        for pid in g("with").split(","):
            where.append("fi.id IN (SELECT file_id FROM faces WHERE person_id=?)"); args.append(int(pid))
    if g("year"):
        where.append("strftime('%Y', fi.taken, 'unixepoch', 'localtime')=?"); args.append(g("year"))
    if g("month"):
        where.append("strftime('%m', fi.taken, 'unixepoch', 'localtime')=?"); args.append("%02d" % int(g("month")))
    if g("day"):
        where.append("strftime('%d', fi.taken, 'unixepoch', 'localtime')=?"); args.append("%02d" % int(g("day")))
    if g("onthisday"):
        where.append("strftime('%m-%d', fi.taken, 'unixepoch', 'localtime')=strftime('%m-%d','now','localtime')")
    if g("place"):
        where.append("fi.place_id=?"); args.append(int(g("place")))
    if g("locality"):
        where.append("COALESCE(pl.locality, pl.name, pl.cell)=?"); args.append(g("locality"))
    if g("country"):
        where.append("pl.country=?"); args.append(g("country"))
    elif g("locality") and g("nocountry") == "1":
        where.append("pl.country IS NULL")
    if g("folder") is not None:
        f = g("folder").strip("/")
        if f:
            pat = f.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
            where.append("(fi.path LIKE ? ESCAPE '\\')"); args.append(pat)
            if g("direct") == "1":
                where.append("(fi.path NOT LIKE ? ESCAPE '\\')"); args.append(pat + "/%")
        elif g("direct") == "1":   # directly in the photos folder itself
            where.append("fi.path NOT LIKE '%/%'")
    if g("kind"):
        where.append("fi.kind=?"); args.append(g("kind"))
    if g("before"):
        where.append("fi.taken<?"); args.append(float(g("before")))
    if g("after"):
        where.append("fi.taken>=?"); args.append(float(g("after")))
    if g("album"):
        where.append("""(fi.path IN (SELECT path FROM album_items WHERE album_id=?) OR fi.path IN (SELECT e.edit_path FROM edits e
                        WHERE e.mode='replace' AND e.orig_path IN (SELECT path FROM album_items WHERE album_id=?)))""")
        args += [int(g("album"))] * 2
    if g("fav") == "1":
        where.append("""(fi.path IN (SELECT path FROM favorites) OR fi.path IN (SELECT e.edit_path FROM edits e
                        WHERE e.mode='replace' AND e.orig_path IN (SELECT path FROM favorites)))""")
    if g("rating") and has_table(c, "file_meta"):   # Rated: at least this many stars (plugins/ratings.py)
        where.append("fi.path IN (SELECT path FROM file_meta WHERE rating>=?)"); args.append(int(g("rating")))
    if g("faces") == "1":
        where.append("fi.nfaces>0")
    elif g("faces") == "0":
        where.append("fi.nfaces=0")
    if g("gp"):  # tagged in Google Photos
        where.append("fi.gp_people LIKE ? ESCAPE '\\'"); args.append('%"' + g("gp").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + '"%')
    ranked = None
    if g("q"):
        sem = semantic_where(c, g("q"), g("strict") or "balanced")
        if sem:
            w, a, ranked = sem
        else:
            w, a = search_where(c, g("q"))
        where.append("(" + w + ")"); args += a
    if g("img"):   # search with a photo (dropped, pasted or a cropped part of one), optionally plus words
        terms = [{"image": smart.search_image(g("img")), "w": 1}]
        if terms[0]["image"]:
            res = smart.clip_ids(terms, strict=g("strict") or "balanced") or []
            ranked = [i for i, _ in res]
            where.append("fi.id IN (%s)" % (",".join(map(str, ranked)) or "0"))
    if g("label"):
        where.append("fi.id IN (SELECT file_id FROM file_labels WHERE label=?)"); args.append(g("label"))
    if g("collection") == "screenshots":
        where.append(screenshots_where(c))
    elif g("collection") == "archive":
        where.append("fi.path IN (SELECT path FROM archived)")
    if g("noarchive") == "1" and has_table(c, "archived"):   # the main Photos timeline leaves archived photos out (plugins/collections.py)
        where.append("fi.path NOT IN (SELECT path FROM archived)")
    order = "fi.taken ASC" if g("asc") == "1" else "fi.taken DESC"
    if g("order") == "added":   # Recently added: the order the scanner found files in
        order = "fi.id DESC"
    if ranked is not None and g("sort") not in ("newest", "oldest") and not g("asc"):
        order = "instr('%s', ','||fi.id||','), fi.taken DESC" % ("," + ",".join(map(str, ranked)) + ",")   # best match first
        if ranked:   # keyword-only matches (not found by the image model) come after, newest first
            order = "CASE WHEN instr('%s', ','||fi.id||',')=0 THEN 1 ELSE 0 END, " % ("," + ",".join(map(str, ranked)) + ",") + order
    if g("sort") == "oldest":
        order = "fi.taken ASC"
    if g("like"):   # "More like this": most similar first
        ids = similar_ids(int(g("like")))
        where.append("fi.id IN (%s)" % (",".join(str(int(i)) for i in ids) or "0"))
        order = "instr('%s', ','||fi.id||','), fi.id" % ("," + ",".join(str(int(i)) for i in ids) + ",")
    if g("live") != "1":
        where.append("fi.id NOT IN (SELECT video_id FROM live_pairs)")
    if g("noreview") == "1" and c.execute("SELECT 1 FROM sqlite_master WHERE name='sensitive_review'").fetchone():
        # the Hidden page lists photos the nudity check is still asking about in their own "Needs review" grid
        where.append("fi.path NOT IN (SELECT path FROM sensitive_review WHERE state='hidden')")
    if g("review") == "1":
        has = c.execute("SELECT 1 FROM sqlite_master WHERE name='sensitive_review'").fetchone()
        where.append("fi.path IN (SELECT path FROM sensitive_review WHERE state='hidden')" if has else "0")
    if g("stack") == "1" and g("person"):   # a person's page: only fold shots into a best shot that has them in it too
        where.append("""fi.id NOT IN (SELECT be.file_id FROM burst_extra be JOIN similar_groups b ON b.grp=be.grp AND b.best=1
                        WHERE b.file_id IN (SELECT file_id FROM faces WHERE person_id=?))"""); args.append(int(g("person")))
    elif g("stack") == "1":
        where.append("fi.id NOT IN (SELECT file_id FROM burst_extra)")
    r = file_query(c, " AND ".join(where), args, order=order, limit=max(1, min(1000, int(g("limit") or 240))), offset=int(g("offset") or 0),
                   private=g("private") == "1")
    if g("stack") == "1" and r["items"]:   # the best shot of a burst: how many shots it stands for, and their time span
        ids = [it["id"] for it in r["items"]]
        st = {row[0]: row[1:] for row in c.execute("""SELECT s.file_id, COUNT(*), MIN(f.taken), MAX(f.taken) FROM similar_groups s
                  JOIN similar_groups m ON m.grp=s.grp JOIN files f ON f.id=m.file_id AND f.status='ok'
                  WHERE s.best=1 AND s.file_id IN (%s) AND s.grp IN (SELECT grp FROM burst_extra) GROUP BY s.file_id""" % ",".join("?" * len(ids)), ids)}
        for it in r["items"]:
            if it["id"] in st and st[it["id"]][0] > 1:
                it["stack"], it["stack_from"], it["stack_to"] = st[it["id"]]
    return r


def api_timeline(c):
    return {"months": rows(c, """SELECT strftime('%Y', taken, 'unixepoch', 'localtime') AS y, strftime('%m', taken, 'unixepoch', 'localtime') AS m,
                 COUNT(*) AS n, MIN(id) AS cover FROM files WHERE """ + VIS + """ AND taken IS NOT NULL GROUP BY y, m ORDER BY y DESC, m DESC"""),
            "onthisday": c.execute("""SELECT COUNT(*) FROM files WHERE """ + VIS + """ AND strftime('%m-%d', taken, 'unixepoch', 'localtime')=strftime('%m-%d','now','localtime')
                 AND strftime('%Y', taken, 'unixepoch', 'localtime')<strftime('%Y','now','localtime')""").fetchone()[0]}


def api_scrub(c, q):
    """months with counts for the timeline scrubber on the right of a grid (newest first). Takes the same filters as
    the grid it sits on: kind, noarchive, collection (screenshots|archive), person, fav, album, rating."""
    g = lambda k: (q.get(k) or [""])[0]
    f, args = VIS + " AND taken IS NOT NULL", []
    if g("kind") in ("photo", "video"):
        f += " AND fi.kind=?"; args.append(g("kind"))
    if g("noarchive") == "1" and has_table(c, "archived"):
        f += " AND fi.path NOT IN (SELECT path FROM archived)"
    if g("collection") == "screenshots":
        f += " AND " + screenshots_where(c)
    elif g("collection") == "archive" and has_table(c, "archived"):
        f += " AND fi.path IN (SELECT path FROM archived)"
    if g("person"):
        f += " AND fi.id IN (SELECT file_id FROM faces WHERE person_id=?)"; args.append(int(g("person")))
    if g("fav") == "1":   # the same as the grid's filters (an edit that replaces its original counts too)
        f += """ AND (fi.path IN (SELECT path FROM favorites) OR fi.path IN (SELECT e.edit_path FROM edits e
                 WHERE e.mode='replace' AND e.orig_path IN (SELECT path FROM favorites)))"""
    if g("album"):
        f += """ AND (fi.path IN (SELECT path FROM album_items WHERE album_id=?) OR fi.path IN (SELECT e.edit_path FROM edits e
                 WHERE e.mode='replace' AND e.orig_path IN (SELECT path FROM album_items WHERE album_id=?)))"""
        args += [int(g("album"))] * 2
    if g("rating") and has_table(c, "file_meta"):
        f += " AND fi.path IN (SELECT path FROM file_meta WHERE rating>=?)"; args.append(int(g("rating")))
    return {"months": rows(c, """SELECT CAST(strftime('%Y', taken, 'unixepoch', 'localtime') AS INTEGER) AS y,
                 CAST(strftime('%m', taken, 'unixepoch', 'localtime') AS INTEGER) AS m, COUNT(*) AS n
                 FROM files fi WHERE """ + f + """ GROUP BY y, m ORDER BY y DESC, m DESC""", args)}


def api_places(c, q=None):
    """places with counts; optional map filters: person, year, fav=1, kind=photo|video"""
    q = q or {}
    g = lambda k: (q.get(k) or [""])[0]
    f, args = VISF, []
    if g("person"):
        f += " AND fi.id IN (SELECT file_id FROM faces WHERE person_id=? AND ignored=0)"; args.append(int(g("person")))
    if g("year"):
        f += " AND strftime('%Y', fi.taken, 'unixepoch', 'localtime')=?"; args.append(g("year"))
    if g("fav") == "1":
        f += " AND fi.path IN (SELECT path FROM favorites)"
    if g("kind") in ("photo", "video"):
        f += " AND fi.kind=?"; args.append(g("kind"))
    ps = rows(c, """SELECT COALESCE(pl.locality, pl.name, pl.cell) AS locality, pl.region, pl.country, COUNT(fi.id) AS n,
                    AVG(pl.lat) AS lat, AVG(pl.lon) AS lon, MAX(fi.id) AS cover, MIN(fi.taken) AS first, MAX(fi.taken) AS last
                    FROM places pl JOIN files fi ON fi.place_id=pl.id AND """ + f + """
                    GROUP BY COALESCE(pl.locality, pl.name, pl.cell), pl.country ORDER BY n DESC""", args)
    # covers: each place's best-looking photo (one query for all places), not just its newest file
    best = {(r[0], r[1]): r[2] for r in c.execute("""SELECT k, co, id FROM (SELECT COALESCE(pl.locality, pl.name, pl.cell) AS k, pl.country AS co, fi.id,
                ROW_NUMBER() OVER (PARTITION BY COALESCE(pl.locality, pl.name, pl.cell), pl.country
                                   ORDER BY COALESCE(q.utility,0), COALESCE(q.score,0) + 0.05*MIN(COALESCE(fi.nfaces,0),3) DESC) AS rn
                FROM places pl JOIN files fi ON fi.place_id=pl.id AND """ + f + """ AND fi.kind='photo'
                LEFT JOIN file_quality q ON q.file_id=fi.id) WHERE rn=1""", args)}
    for p in ps:
        p["cover"] = best.get((p["locality"], p["country"]), p["cover"])
    pts = rows(c, """SELECT pl.id, pl.lat, pl.lon, COUNT(fi.id) AS n, COALESCE(pl.locality, pl.name) AS name
                     FROM places pl JOIN files fi ON fi.place_id=pl.id AND """ + f + """ GROUP BY pl.id""", args)
    nogeo = c.execute("SELECT COUNT(*) FROM files fi WHERE " + f + " AND fi.lat IS NULL", args).fetchone()[0]
    est = c.execute("SELECT COUNT(*) FROM files fi WHERE " + f + " AND fi.geo_src='estimated'", args).fetchone()[0]
    return {"places": ps, "points": pts, "without_location": nogeo, "estimated": est}


def api_folders(c, q):
    base = (q.get("path", [""])[0]).strip("/")
    prefix = base + "/" if base else ""
    counts = {}
    covers = {}
    direct = 0
    for r in c.execute("SELECT id, path FROM files WHERE " + VIS + " AND path LIKE ? ESCAPE '\\' ORDER BY taken DESC",
                       (prefix.replace("%", "\\%").replace("_", "\\_") + "%",)):
        rest = r[1][len(prefix):]
        if "/" in rest:
            sub = rest.split("/", 1)[0]
            counts[sub] = counts.get(sub, 0) + 1
            covers.setdefault(sub, r[0])
        else:
            direct += 1
    subs = [{"name": k, "path": prefix + k, "n": v, "cover": covers[k]} for k, v in sorted(counts.items(), key=lambda kv: kv[0].lower())]
    return {"path": base, "folders": subs, "direct": direct}


def api_file(c, fid, full=False):
    f = c.execute("""SELECT fi.*, pl.name AS place_name, pl.locality, pl.region, pl.country FROM files fi
                     LEFT JOIN places pl ON pl.id=fi.place_id WHERE fi.id=?""", (fid,)).fetchone()
    if not f:
        return None
    f = dict(f)
    f["v"] = int(f.get("scanned_at") or 0)
    f["fav"] = bool(c.execute("SELECT 1 FROM favorites WHERE path=?", (f["path"],)).fetchone())
    f["archived"] = has_table(c, "archived") and bool(c.execute("SELECT 1 FROM archived WHERE path=?", (f["path"],)).fetchone())
    lv = c.execute("SELECT video_id FROM live_pairs WHERE photo_id=?", (fid,)).fetchone()
    f["live"] = lv[0] if lv else None
    if lv:
        lr = c.execute("SELECT path, duration, size FROM files WHERE id=?", (lv[0],)).fetchone()
        if lr:
            f["live_info"] = {"name": lr[0].split("/")[-1], "duration": lr[1], "size": lr[2]}
    lp = c.execute("SELECT photo_id FROM live_pairs WHERE video_id=?", (fid,)).fetchone()
    f["live_photo"] = lp[0] if lp else None
    f["gp_people"] = json_list(f.get("gp_people"))
    if has_table(c, "edits"):
        e = c.execute("SELECT id, mode, orig_path FROM edits WHERE edit_path=?", (f["path"],)).fetchone()
        if e:
            o = c.execute("SELECT id FROM files WHERE path=?", (e["orig_path"],)).fetchone()
            f["edit"] = {"id": e["id"], "mode": e["mode"], "orig_id": o[0] if o else None}
            # favourites follow the photo, so an edited version standing in for the original shares its star
            if e["mode"] == "replace":
                f["fav"] = f["fav"] or bool(c.execute("SELECT 1 FROM favorites WHERE path=?", (e["orig_path"],)).fetchone())
        f["edits"] = rows(c, """SELECT e.id, e.mode, f2.id AS file_id FROM edits e LEFT JOIN files f2 ON f2.path=e.edit_path
                                WHERE e.orig_path=? AND COALESCE(f2.status,'ok')='ok' ORDER BY e.updated DESC""", (f["path"],))
    if has_table(c, "file_labels"):
        f["labels"] = [r[0] for r in c.execute("SELECT label FROM file_labels WHERE file_id=? ORDER BY conf DESC", (fid,))]
    if has_table(c, "file_text"):
        t = c.execute("SELECT text FROM file_text WHERE file_id=?", (fid,)).fetchone()
        f["text"] = t[0] if t else None
    f["faces"] = rows(c, """SELECT f.id, f.t, f.x, f.y, f.w, f.h, f.person_id, f.locked, f.quality, p.name, p.suggested
                            FROM faces f LEFT JOIN persons p ON p.id=f.person_id WHERE f.file_id=? AND f.ignored=0 ORDER BY f.t, f.x""", (fid,))
    for x in f["faces"]:
        x["label"] = person_label({"id": x["person_id"], "name": x["name"], "suggested": x["suggested"]}) if x["person_id"] else None
    if f.get("sidecar") and full:
        try:
            with open(safe_path(f["sidecar"])) as fh:
                f["sidecar_json"] = json.load(fh)
        except Exception:
            pass
    return f


_stats_cache = {"t": 0, "v": None}
_stats_lock = threading.Lock()


def api_stats_cached(q):  # noqa
    """The counts scan big tables (slow on the USB disk while a scan runs): serve a copy at most 60 s old."""
    with_problems = q.get("problems", ["0"])[0] == "1"
    # a small library (e.g. the first minutes of a new folder) is cheap to count: keep its numbers fresh
    ttl = 60 if _stats_cache["v"] and (_stats_cache["v"].get("photos") or 0) + (_stats_cache["v"].get("videos") or 0) > 2000 else 3
    if with_problems or not _stats_cache["v"] or time.time() - _stats_cache["t"] > ttl:
        if _stats_lock.acquire(blocking=not _stats_cache["v"] or with_problems):
            try:
                c = db()
                try:
                    v = api_stats(c)
                finally:
                    c.close()
                _stats_cache.update(t=time.time(), v=v)
            finally:
                _stats_lock.release()
    v = dict(_stats_cache["v"])
    if not with_problems:
        v["problems_count"] = len(v.pop("problems", []))
    return v


def api_stats(c):
    s = {}
    for k, sql in [("photos", "SELECT COUNT(*) FROM files WHERE kind='photo' AND %s" % VIS),
                   ("videos", "SELECT COUNT(*) FROM files WHERE kind='video' AND " + VIS),
                   ("live", "SELECT COUNT(*) FROM live_pairs lp JOIN files f ON f.id=lp.photo_id AND f.status='ok'"),
                   ("faces", "SELECT COUNT(*) FROM faces WHERE ignored=0"),
                   ("people", "SELECT COUNT(*) FROM persons WHERE nfaces>0 AND hidden=0"),
                   ("named", "SELECT COUNT(*) FROM persons WHERE nfaces>0 AND name IS NOT NULL"),
                   ("places", "SELECT COUNT(DISTINCT COALESCE(locality,name)) FROM places WHERE geocoded=1"),
                   ("geotagged", "SELECT COUNT(*) FROM files WHERE lat IS NOT NULL AND " + VIS),
                   ("review", "SELECT (SELECT COUNT(*) FROM review_faces)+(SELECT COUNT(*) FROM person_pairs)+(SELECT COUNT(*) FROM person_splits)")]:
        try:
            s[k] = c.execute(sql).fetchone()[0]
        except sqlite3.Error:
            s[k] = 0
    s["problems"] = rows(c, "SELECT path, status, error FROM files WHERE status NOT IN ('ok','deleted','gone') ORDER BY status, path")
    return s


def api_status():
    st = {"running": False}
    try:
        with open(os.path.join(DATA, "progress.json")) as fh:
            st = json.load(fh)
    except Exception:
        pass
    with scan_lock:
        alive = scan_proc is not None and scan_proc.poll() is None
    if st.get("running") and not alive:
        # progress file written by a scan started outside the app (run.command); check its pid
        # (a pid can be reused by another program after a crash or restart, so check it really is the scanner)
        try:
            cmd = subprocess.run(["ps", "-p", str(int(st.get("pid", 0))), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
            if "facegroups" not in cmd:
                st["running"] = False
        except Exception:
            st["running"] = False
    if alive:
        st["running"] = True
    try:   # "12 new photos are copies of ones you already have" (shown once by the page)
        with open(DUPE_NOTICE) as fh:
            dn = json.load(fh)
        if dn.get("n") and time.time() - dn.get("at", 0) < 7 * 86400:
            st["dupe_notice"] = {"n": dn["n"], "at": dn["at"]}
    except (OSError, ValueError):
        pass
    return st


def newest_files(c, q):
    """for the page: the newest file in the index, and (with ?since=<id>) how many photos and videos came in after that
    one, so new photos show up after any scan, even one that started and finished between two status checks."""
    out = {"last_id": c.execute("SELECT COALESCE(MAX(id),0) FROM files").fetchone()[0]}
    since = (q.get("since") or [""])[0]
    if since.isdigit():
        out["added"] = c.execute("SELECT COUNT(*) FROM files WHERE id>? AND " + VIS, (int(since),)).fetchone()[0]
    return out


# ---------------------------------------------------------------- face suggestions, search suggestions, explore

_cent_cache = {"key": None, "ids": [], "vecs": []}


def person_centroids(c):
    key = c.execute("SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(SUM(nfaces),0) FROM persons").fetchone()
    key = tuple(key)
    if _cent_cache["key"] != key:
        ids, vecs = [], []
        for r in c.execute("SELECT id, centroid FROM persons WHERE centroid IS NOT NULL AND nfaces>0"):
            v = r[1]
            ids.append(r[0]); vecs.append(struct.unpack("%df" % (len(v) // 4), v))
        _cent_cache.update(key=key, ids=ids, vecs=vecs)
    return _cent_cache["ids"], _cent_cache["vecs"]


def api_face_suggest(c, fid):
    """People this face most likely is (by face-print similarity to each person), for the 'Who is this?' picker."""
    r = c.execute("SELECT emb, person_id, rejected FROM faces WHERE id=?", (fid,)).fetchone()
    if not r or not r[0]:
        return {"items": []}
    e = struct.unpack("%df" % (len(r[0]) // 4), r[0])
    rej = set(json_list(r[2]))
    ids, vecs = person_centroids(c)
    scored = []
    for pid, v in zip(ids, vecs):
        if pid in rej or len(v) != len(e):
            continue
        scored.append((sum(a * b for a, b in zip(e, v)), pid))
    scored.sort(reverse=True)
    out = []
    for s, pid in scored[:40]:
        p = c.execute("SELECT id, name, suggested, cover_face, nfiles, hidden FROM persons WHERE id=?", (pid,)).fetchone()
        if not p or p["hidden"]:
            continue
        p = dict(p); p["label"] = person_label(p); p["sim"] = round(s, 3)
        out.append(p)
        if len(out) >= 8:
            break
    return {"items": out, "current": r[1]}


def like_esc(t):
    """Text for a LIKE pattern with its wildcards taken literally (use with ESCAPE '\\')."""
    return t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def api_suggest(c, q):
    t = (q.get("q", [""])[0]).strip()
    if not t:
        return {"people": [], "places": [], "folders": [], "dates": [], "things": [], "text_hits": 0}
    like = "%" + like_esc(t) + "%"
    people = rows(c, """SELECT id, name, suggested, cover_face, nfiles FROM persons WHERE nfaces>0 AND hidden=0
                        AND (name LIKE ? ESCAPE '\\' OR (name IS NULL AND suggested LIKE ? ESCAPE '\\')) ORDER BY (name IS NULL), nfiles DESC LIMIT 8""", (like, like))
    words = [w for w in re.findall(r"[^\W_]+", t.lower()) if len(w) >= 2]
    named = None
    if not people or len(words) > 1:
        # one word of the search is a person's name (or nearly: typos like "smah"): "sam beach" -> Sam + beach
        named = c.execute("SELECT id, name FROM persons WHERE name IS NOT NULL AND nfaces>0 AND hidden=0").fetchall()
    fuzzy, combos = [], []
    if named:
        nwords = {}
        for pid, nm in named:
            for nw in re.findall(r"[^\W_]+", nm.lower()):
                nwords.setdefault(nw, set()).add(pid)
        hits, guessed = {}, False   # word in the search -> person ids it names; guessed: only through a typo match
        for w in words:
            ids = set()
            for nw, pids in nwords.items():
                if nw.startswith(w) and len(w) >= 3 or nw == w:
                    ids |= pids
            if not ids and len(w) >= 4:
                for nw in difflib.get_close_matches(w, list(nwords), n=2, cutoff=0.75):
                    ids |= nwords[nw]; guessed = True
            if ids:
                hits[w] = ids
        if not people and hits:   # nothing matched as typed: offer the closest names
            ids = sorted(set().union(*hits.values()))[:8]
            fuzzy = rows(c, "SELECT id, name, suggested, cover_face, nfiles FROM persons WHERE id IN (%s) ORDER BY nfiles DESC" % ",".join("?" * len(ids)), ids)
            people = fuzzy
            fuzzy = fuzzy if guessed else []
        if len(words) > 1 and hits and len(hits) < len(words):
            rest = [w for w in words if w not in hits]
            for w, ids in list(hits.items())[:1]:
                for pid in sorted(ids, key=lambda i: -next((p.get("nfiles") or 0 for p in people if p["id"] == i), 0))[:2]:
                    name = next(nm for i, nm in named if i == pid)
                    query = " ".join([name] + rest)
                    try:
                        n = api_photos(c, {"q": [query], "limit": ["1"]})["total"]
                    except Exception:
                        n = 0
                    if n:
                        p = c.execute("SELECT cover_face FROM persons WHERE id=?", (pid,)).fetchone()
                        combos.append({"person": pid, "name": name, "rest": " ".join(rest), "q": query, "n": n,
                                       "cover_face": p[0] if p else None})
    add_counts(c, people)
    for p in people:
        p["label"] = person_label(p)
    places = rows(c, """SELECT COALESCE(pl.locality, pl.name, pl.cell) AS locality, pl.country, COUNT(fi.id) AS n, MAX(fi.id) AS cover
                        FROM places pl JOIN files fi ON fi.place_id=pl.id AND """ + VISF + """ WHERE pl.locality LIKE ? ESCAPE '\\' OR pl.name LIKE ? ESCAPE '\\' OR pl.country LIKE ? ESCAPE '\\' OR pl.region LIKE ? ESCAPE '\\'
                        GROUP BY 1, 2 ORDER BY n DESC LIMIT 6""", (like, like, like, like))
    folders = {}
    for r in c.execute("SELECT path FROM files WHERE " + VIS + " AND path LIKE ? ESCAPE '\\' LIMIT 3000", (like,)):
        parts = r[0].split("/")[:-1]
        for i in range(len(parts)):
            if t.lower() in parts[i].lower():
                fp = "/".join(parts[:i + 1]); folders[fp] = folders.get(fp, 0) + 1
    folders = [{"path": k, "n": v} for k, v in sorted(folders.items(), key=lambda kv: -kv[1])[:5]]
    dates = []
    months = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
    tl = t.lower()
    m_year = re.search(r"\b(19|20)\d\d\b", tl)
    for i, mn in enumerate(months):
        if len(tl) >= 3 and (mn.startswith(tl.split()[0]) or (" " in tl and mn.startswith(tl.split()[0]))):
            dates.append({"label": mn.capitalize() + (" " + m_year.group(0) if m_year else ""), "month": i + 1, "year": m_year.group(0) if m_year else None})
    if m_year and not dates:
        dates.append({"label": m_year.group(0), "year": m_year.group(0)})
    things = []
    if has_table(c, "file_labels") and len(tl) >= 3:
        labs = [lb for lb in known_labels(c) if any(part.startswith(tl.split()[-1]) for part in lb.split("_"))]
        labs = sorted(set(labs) | (term_labels(c, tl) if " " not in tl else set()))
        if labs:
            things = rows(c, """SELECT label, COUNT(*) AS n, MAX(file_id) AS cover FROM file_labels
                                WHERE label IN (%s) AND file_id IN (SELECT id FROM files WHERE status='ok') GROUP BY label ORDER BY n DESC LIMIT 5""" % ",".join("?" * len(labs)), labs)
    text_hits = 0
    if has_table(c, "file_text") and len(tl) >= 3:
        text_hits = c.execute("SELECT COUNT(*) FROM file_text WHERE text LIKE ? ESCAPE '\\'", (like,)).fetchone()[0]
    out = {"people": people, "places": places, "folders": folders, "dates": dates[:4], "things": things, "text_hits": text_hits,
           "combos": combos, "fuzzy_people": bool(fuzzy)}
    if q.get("explain", [""])[0] == "1":
        out["explain"] = search_explain(c, t)
    return out


def best_cover(c, where, args=()):
    """a good-looking photo for a cover: a photo (not a video, screenshot or document), highest look score, people help"""
    r = c.execute("""SELECT fi.id FROM files fi LEFT JOIN file_quality q ON q.file_id=fi.id WHERE """ + VISF + """ AND fi.kind='photo'
                     AND """ + where + """ ORDER BY COALESCE(q.utility,0), COALESCE(q.score,0) + 0.05*MIN(COALESCE(fi.nfaces,0),3) DESC LIMIT 1""", args).fetchone()
    return r[0] if r else None


def api_explore(c):
    people = rows(c, "SELECT id, name, suggested, cover_face, nfiles FROM persons WHERE nfaces>0 AND hidden=0")
    add_counts(c, people)
    people.sort(key=lambda p: (p["name"] is None, -p["nfiles"], p["id"]))
    people = people[:18]
    for p in people:
        p["label"] = person_label(p)
    places = rows(c, """SELECT COALESCE(pl.locality, pl.name, pl.cell) AS locality, pl.country, COUNT(fi.id) AS n, MAX(fi.id) AS cover
                        FROM places pl JOIN files fi ON fi.place_id=pl.id AND """ + VISF + """ GROUP BY 1, 2 ORDER BY n DESC LIMIT 12""")
    years = rows(c, """SELECT strftime('%Y', taken, 'unixepoch', 'localtime') AS y, COUNT(*) AS n, MAX(id) AS cover
                       FROM files WHERE """ + VIS + """ AND taken IS NOT NULL GROUP BY y ORDER BY y DESC""")
    for pl in places:   # the newest file can be a blurry or odd shot: use the best-looking photo from there
        pl["cover"] = best_cover(c, "fi.place_id IN (SELECT id FROM places WHERE COALESCE(locality, name, cell) IS ? AND country IS ?)",
                                 (pl["locality"], pl["country"])) or pl["cover"]
    ybest = {r[0]: r[1] for r in c.execute("""SELECT y, id FROM (SELECT strftime('%Y', fi.taken, 'unixepoch', 'localtime') AS y, fi.id,
                ROW_NUMBER() OVER (PARTITION BY strftime('%Y', fi.taken, 'unixepoch', 'localtime')
                                   ORDER BY COALESCE(q.utility,0), COALESCE(q.score,0) + 0.05*MIN(COALESCE(fi.nfaces,0),3) DESC) AS rn
                FROM files fi LEFT JOIN file_quality q ON q.file_id=fi.id WHERE """ + VISF + """ AND fi.kind='photo' AND fi.taken IS NOT NULL) WHERE rn=1""")}
    for yr in years:   # each year's best-looking photo
        yr["cover"] = ybest.get(yr["y"], yr["cover"])
    videos = rows(c, "SELECT id FROM files WHERE kind='video' AND %s ORDER BY taken DESC LIMIT 1" % VIS)
    otd = c.execute("""SELECT COUNT(*), MAX(id) FROM files WHERE """ + VIS + """ AND strftime('%m-%d', taken, 'unixepoch', 'localtime')=strftime('%m-%d','now','localtime')
                       AND strftime('%Y', taken, 'unixepoch', 'localtime')<strftime('%Y','now','localtime')""").fetchone()
    nvid = c.execute("SELECT COUNT(*) FROM files WHERE kind='video' AND " + VIS).fetchone()[0]
    things = []
    if has_table(c, "file_labels"):
        generic = ("clothing", "sky", "blue_sky", "plant", "land", "grass", "child", "conveyance", "portal", "art", "cloudy", "wood_processed",
                   "jeans", "shirt", "suit", "head", "hair", "arch", "path", "shrub", "tree", "sign", "room", "furniture", "wall", "building",
                   "container", "optical_equipment", "vehicle", "liquid", "water_body", "road", "night_sky", "foliage", "fence", "decoration")
        things = rows(c, """SELECT label, COUNT(*) AS n, MAX(file_id) AS cover FROM file_labels
                            WHERE conf>=0.5 AND label NOT IN (%s) GROUP BY label HAVING n>=5 ORDER BY n DESC LIMIT 24""" % ",".join("?" * len(generic)), generic)
        docs = c.execute("""SELECT COUNT(DISTINCT file_id), MAX(file_id) FROM file_labels
                            WHERE label IN ('document','receipt','passport','screenshot','newspaper','credit_card','ticket')""").fetchone()
        if docs and docs[0]:
            things.insert(0, {"label": "documents", "n": docs[0], "cover": docs[1]})
    return {"people": people, "places": places, "years": years, "things": things, "video_cover": videos[0]["id"] if videos else None,
            "videos": nvid, "onthisday": otd[0], "onthisday_cover": best_cover(c, """strftime('%m-%d', fi.taken, 'unixepoch', 'localtime')=strftime('%m-%d','now','localtime')
                  AND strftime('%Y', fi.taken, 'unixepoch', 'localtime')<strftime('%Y','now','localtime')""") or otd[1]}


def api_memories(c):
    """'N years ago' cards: photos taken within two days of today's date in earlier years."""
    out = rows(c, """SELECT CAST(strftime('%Y','now','localtime') AS INTEGER) - CAST(strftime('%Y', taken, 'unixepoch', 'localtime') AS INTEGER) AS ago,
                     COUNT(*) AS n, MIN(taken) AS t0, MAX(taken) AS t1,
                     (SELECT f2.id FROM files f2 WHERE f2.status='ok' AND f2.kind='photo' AND f2.nfaces>0 AND f2.id NOT IN (SELECT video_id FROM live_pairs) AND
                        strftime('%Y', f2.taken, 'unixepoch', 'localtime')=strftime('%Y', files.taken, 'unixepoch', 'localtime') AND
                        ABS(julianday(strftime('%Y','now','localtime') || replace(strftime('-%m-%d', f2.taken, 'unixepoch', 'localtime'), '-02-29', '-02-28')) - julianday('now','localtime')) <= 2
                        ORDER BY f2.nfaces DESC LIMIT 1) AS cover,
                     MIN(id) AS anyid
                     FROM files WHERE """ + VIS + """ AND taken IS NOT NULL
                       AND strftime('%Y', taken, 'unixepoch', 'localtime') < strftime('%Y','now','localtime')
                       AND ABS(julianday(strftime('%Y','now','localtime') || replace(strftime('-%m-%d', taken, 'unixepoch', 'localtime'), '-02-29', '-02-28')) - julianday('now','localtime')) <= 2
                     GROUP BY ago ORDER BY ago""")
    for m in out:
        m["cover"] = m["cover"] or m["anyid"]
    return out


def api_albums(c):
    # counts and covers leave out hidden photos (Hidden, people you hid, Google edit originals), like the album itself
    hid = "NOT IN (SELECT file_id FROM edit_hidden)"
    out = rows(c, """SELECT a.id, a.name, a.created, COUNT(fi.id) AS n,
                     COALESCE((SELECT f2.id FROM files f2 WHERE f2.path=a.cover_path AND f2.id %s),
                              (SELECT f3.id FROM album_items i3 JOIN files f3 ON f3.path=i3.path WHERE i3.album_id=a.id AND f3.status='ok' AND f3.id %s
                               ORDER BY f3.taken DESC LIMIT 1)) AS cover,
                     MIN(fi.taken) AS first, MAX(fi.taken) AS last
                     FROM albums a LEFT JOIN album_items i ON i.album_id=a.id LEFT JOIN files fi ON fi.path=i.path AND fi.status='ok' AND fi.id %s
                     GROUP BY a.id ORDER BY a.created DESC""" % (hid, hid, hid))
    return {"albums": out}


_trips_cache = {"key": None, "v": None}
US_STATES = dict(x.split(":") for x in (
    "AL:Alabama AK:Alaska AZ:Arizona AR:Arkansas CA:California CO:Colorado CT:Connecticut DE:Delaware FL:Florida GA:Georgia "
    "HI:Hawaii ID:Idaho IL:Illinois IN:Indiana IA:Iowa KS:Kansas KY:Kentucky LA:Louisiana ME:Maine MD:Maryland MA:Massachusetts "
    "MI:Michigan MN:Minnesota MS:Mississippi MO:Missouri MT:Montana NE:Nebraska NV:Nevada NH:New_Hampshire NJ:New_Jersey "
    "NM:New_Mexico NY:New_York NC:North_Carolina ND:North_Dakota OH:Ohio OK:Oklahoma OR:Oregon PA:Pennsylvania RI:Rhode_Island "
    "SC:South_Carolina SD:South_Dakota TN:Tennessee TX:Texas UT:Utah VT:Vermont VA:Virginia WA:Washington WV:West_Virginia "
    "WI:Wisconsin WY:Wyoming DC:Washington_D.C.").replace("_", "~").split())
US_STATES = {k: v.replace("~", " ") for k, v in US_STATES.items()}


def api_trips(c):
    """Google-style trips: runs of days (gaps of at most 2 days) spent in a city other than the usual ones."""
    key = c.execute("SELECT COUNT(*), COALESCE(MAX(place_id),0), COALESCE(MAX(scanned_at),0), COALESCE(SUM(id),0) FROM files WHERE place_id IS NOT NULL AND status='ok'").fetchone()
    if _trips_cache["key"] == tuple(key):
        return _trips_cache["v"]
    pts = c.execute("""SELECT fi.id, fi.taken, COALESCE(pl.locality, pl.name) AS city, pl.country, pl.region, pl.lat, pl.lon
                       FROM files fi JOIN places pl ON pl.id=fi.place_id
                       WHERE """ + VISF + """ AND fi.taken IS NOT NULL
                       ORDER BY fi.taken""").fetchall()
    # "home": cities where photos were taken over many different months
    months = {}
    for r in pts:
        months.setdefault(r[2], set()).add(time.strftime("%Y-%m", osutil.localtm(r[1])))
    home = {city for city, ms in months.items() if len(ms) >= 8}
    # anything within 80 km of a home city (suburbs, nearby towns) is home too
    centers = {}
    for r in pts:
        if r[2] in home and r[5] is not None:
            centers.setdefault(r[2], []).append((r[5], r[6]))
    centers = [(sum(a for a, _ in v) / len(v), sum(b for _, b in v) / len(v)) for v in centers.values()]

    def near_home(lat, lon):
        if lat is None:
            return False
        for a, b in centers:
            dy = (lat - a) * 111.0
            dx = (lon - b) * 111.0 * math.cos(math.radians(a))
            if dx * dx + dy * dy < 80 * 80:
                return True
        return False
    trips, cur = [], None
    for fid, t, city, country, region, lat, lon in pts:
        if city in home or not city or near_home(lat, lon):
            continue
        if cur and t - cur["end"] <= 5 * 86400 and (cur["country"] == country):
            cur["end"] = t; cur["n"] += 1; cur["ids"].append(fid)
            cur["cities"][city] = cur["cities"].get(city, 0) + 1
            cur["regions"][region] = cur["regions"].get(region, 0) + 1
        else:
            if cur:
                trips.append(cur)
            cur = {"start": t, "end": t, "n": 1, "ids": [fid], "country": country, "cities": {city: 1}, "regions": {region: 1}}
    if cur:
        trips.append(cur)
    out = []
    for tr in trips:
        if tr["n"] < 8:
            continue
        cities = sorted(tr["cities"].items(), key=lambda kv: -kv[1])
        regions = sorted(((k, v) for k, v in tr["regions"].items() if k), key=lambda kv: -kv[1])
        top_city = cities[0][0]
        if (len(cities) == 1 or cities[0][1] > 0.7 * tr["n"]) and "District" not in (top_city or ""):
            name = top_city
        elif regions and regions[0][1] > 0.7 * tr["n"]:
            name = US_STATES.get(regions[0][0], regions[0][0])
        else:
            name = tr["country"] or top_city
        out.append({"title": "Trip to " + (name or "somewhere"), "start": tr["start"], "end": tr["end"], "n": tr["n"],
                    "cover": tr["ids"][len(tr["ids"]) // 2], "cities": [x[0] for x in cities[:4]], "country": tr["country"]})
    out.sort(key=lambda x: -x["start"])
    v = {"trips": out, "home": sorted(h for h in home if h)}
    _trips_cache.update(key=tuple(key), v=v)
    return v


def api_years(c):
    return rows(c, """SELECT strftime('%Y', taken, 'unixepoch', 'localtime') AS y, COUNT(*) AS n FROM files
                      WHERE """ + VIS + """ AND taken IS NOT NULL GROUP BY y ORDER BY y DESC""")


# ---------------------------------------------------------------- review ("is this the same person?")

SMALL_PERSON = 15   # questions: named people first, then big groups; people with fewer photos than this come last


def review_counts(c, only=""):
    """questions left of each kind ("face": is this face X?, "pair": two groups, one person?, "split": one group, two people?)"""
    w, a = (" AND p.id=?", [int(only)]) if only else ("", [])
    return {"face": c.execute("SELECT COUNT(*) FROM review_faces r JOIN persons p ON p.id=r.person_id WHERE p.hidden=0" + w, a).fetchone()[0],
            "pair": c.execute("""SELECT COUNT(*) FROM person_pairs pp JOIN persons p ON p.id=pp.a JOIN persons pb ON pb.id=pp.b
                                 WHERE p.hidden=0 AND pb.hidden=0 AND p.nfaces>0 AND pb.nfaces>0""" + (" AND (pp.a=? OR pp.b=?)" if only else ""), a * 2).fetchone()[0],
            "split": c.execute("SELECT COUNT(*) FROM person_splits ps JOIN persons p ON p.id=ps.person_id WHERE p.hidden=0 AND p.nfaces>0" + w, a).fetchone()[0]}


def api_review_next(c, q):
    """the next question; ?type=face|pair|split asks for that kind only (the page keeps to one kind until it runs out)"""
    out = _review_next(c, q)
    out["counts"] = review_counts(c, q.get("person", [""])[0])
    return out


def _review_next(c, q):
    want = q.get("type", [""])[0]
    skip = [int(x) for x in q.get("skip", [""])[0].split(",") if x]
    # face questions: borderline faces, best candidates first
    sk = ",".join(str(x) for x in skip) or "0"
    only = q.get("person", [""])[0]
    fw, pw, fa, pa = "", "", [], []
    if only:
        fw, fa = " AND r.person_id=?", [int(only)]
        pw, pa = " AND (pp.a=? OR pp.b=?)", [int(only), int(only)]
    fq = rows(c, """SELECT r.face_id, r.person_id, r.sim, r.kind, f.file_id, (p.name IS NOT NULL OR p.nfiles >= ?) AS big FROM review_faces r JOIN faces f ON f.id=r.face_id JOIN files fx ON fx.id=f.file_id AND fx.status='ok'
                    JOIN persons p ON p.id=r.person_id WHERE p.hidden=0 AND r.face_id NOT IN (%s)%s
                    ORDER BY (p.name IS NULL), (p.nfiles < ?), p.nfiles DESC, r.sim DESC LIMIT 1""" % (sk, fw), [SMALL_PERSON] + fa + [SMALL_PERSON])
    pq = rows(c, """SELECT pp.a, pp.b, pp.sim, (pa.name IS NOT NULL OR pb.name IS NOT NULL OR MAX(pa.nfiles, pb.nfiles) >= ?) AS big FROM person_pairs pp JOIN persons pa ON pa.id=pp.a JOIN persons pb ON pb.id=pp.b
                    WHERE pa.hidden=0 AND pb.hidden=0 AND pa.nfaces>0 AND pb.nfaces>0 AND -pp.a*100000-pp.b NOT IN (%s)%s
                    ORDER BY (pa.name IS NULL AND pb.name IS NULL), (MAX(pa.nfiles, pb.nfiles) < ?), pp.sim DESC LIMIT 1""" % (sk, pw), [SMALL_PERSON] + pa + [SMALL_PERSON])
    remaining = c.execute("SELECT (SELECT COUNT(*) FROM review_faces)+(SELECT COUNT(*) FROM person_pairs)+(SELECT COUNT(*) FROM person_splits)").fetchone()[0]

    def sample(pid, n=6):
        return person_samples(c, pid, n)

    sw, sa = (" AND ps.person_id=?", [int(only)]) if only else ("", [])
    for r in (rows(c, """SELECT ps.person_id, ps.a, ps.b FROM person_splits ps JOIN persons p ON p.id=ps.person_id
                         WHERE p.hidden=0 AND p.nfaces>0 AND -2000000000-ps.person_id NOT IN (%s)%s
                         ORDER BY (p.name IS NULL), p.nfiles DESC LIMIT 5""" % (sk, sw), sa) if want in ("", "split") else []):
        q2 = split_question(c, r["person_id"], json_list(r["a"]), json_list(r["b"]))
        if q2:
            q2["remaining"] = remaining
            return q2
    if want == "split":
        return {"type": "done", "remaining": remaining}

    def pinfo(pid):
        p = dict(c.execute("SELECT id, name, suggested, nfaces, nfiles FROM persons WHERE id=?", (pid,)).fetchone())
        p["label"] = person_label(p)
        p["samples"] = sample(pid)
        return p

    # alternate: prefer pair questions when they are strong (they fix many faces at once)
    # ...but a question about named or often-seen people always comes before one about people with only a few photos
    if want in ("face", "pair"):
        use_pair = want == "pair" and bool(pq)
        if want == "pair" and not pq:
            return {"type": "done", "remaining": remaining}
    elif pq and fq and pq[0]["big"] != fq[0]["big"]:
        use_pair = bool(pq[0]["big"])
    else:
        use_pair = bool(pq) and (not fq or pq[0]["sim"] >= (fq[0]["sim"] - 0.02) or len(skip) % 3 == 2)
    if use_pair:
        a, b = pq[0]["a"], pq[0]["b"]
        return {"type": "pair", "a": pinfo(a), "b": pinfo(b), "sim": pq[0]["sim"], "key": -a * 100000 - b, "remaining": remaining}
    if fq:
        r = fq[0]
        return {"type": "face", "face": r["face_id"], "file": r["file_id"], "person": pinfo(r["person_id"]),
                "sim": r["sim"], "kind": r["kind"], "key": r["face_id"], "remaining": remaining}
    return {"type": "done", "remaining": 0}


_review_undo = []   # what each answer changed, newest last (Back on "Is this them?"); kept while the viewer runs


def _rv_tables(pids, fids):
    P = ",".join(str(int(p)) for p in pids) or "-1"
    F = ",".join(str(int(f)) for f in fids) or "-1"
    return {"persons": "id IN (%s)" % P,
            "review_faces": "person_id IN (%s) OR face_id IN (%s)" % (P, F),
            "person_pairs": "a IN (%s) OR b IN (%s)" % (P, P),
            "person_splits": "person_id IN (%s)" % P,
            "not_same": "a IN (%s) OR b IN (%s)" % (P, P)}


def review_snapshot(c, pids, fids):
    """the rows an answer about these people/faces can change, so Back can put them back exactly"""
    pids = sorted({int(p) for p in pids if p})
    fids = sorted({int(f) for f in fids})
    snap = {"pids": pids, "fids": fids, "tables": {},
            "max_person": c.execute("SELECT COALESCE(MAX(id),0) FROM persons").fetchone()[0],
            "answers": c.execute("SELECT COALESCE(MAX(rowid),0) FROM answers").fetchone()[0]}
    for t, w in _rv_tables(pids, fids).items():
        cur = c.execute("SELECT * FROM %s WHERE %s" % (t, w))
        snap["tables"][t] = ([d[0] for d in cur.description], [list(r) for r in cur.fetchall()])
    like = " OR ".join("rejected LIKE '%%%d%%'" % p for p in pids) or "0"
    snap["faces"] = [list(r) for r in c.execute("SELECT id, person_id, locked, ignored, rejected FROM faces WHERE person_id IN (%s) OR id IN (%s) OR %s"
                                               % (",".join(map(str, pids)) or "-1", ",".join(map(str, fids)) or "-1", like))]
    return snap


def review_restore(c, s):
    new = [r[0] for r in c.execute("SELECT id FROM persons WHERE id > ?", (s["max_person"],))]   # a split's new person
    # people first (a merged-away person comes back before its faces point at it again), updated in place
    cols, rws = s["tables"]["persons"]
    for r in rws:
        if c.execute("SELECT 1 FROM persons WHERE id=?", (r[0],)).fetchone():
            c.execute("UPDATE persons SET %s WHERE id=?" % ",".join("%s=?" % k for k in cols[1:]), list(r[1:]) + [r[0]])
        else:
            c.execute("INSERT INTO persons (%s) VALUES (%s)" % (",".join(cols), ",".join("?" * len(cols))), r)
    for fid, pid, locked, ignored, rej in s["faces"]:
        c.execute("UPDATE faces SET person_id=?, locked=?, ignored=?, rejected=? WHERE id=?", (pid, locked, ignored, rej, fid))
    if new:
        q = ",".join(str(int(n)) for n in new)
        c.execute("UPDATE faces SET person_id=NULL WHERE person_id IN (%s)" % q)
        for t in ("not_same", "person_pairs"):
            c.execute("DELETE FROM %s WHERE a IN (%s) OR b IN (%s)" % (t, q, q))
        c.execute("DELETE FROM review_faces WHERE person_id IN (%s)" % q)
        c.execute("DELETE FROM persons WHERE id IN (%s)" % q)
    for t, w in _rv_tables(s["pids"], s["fids"]).items():
        if t == "persons":
            continue
        cols, rws = s["tables"][t]
        c.execute("DELETE FROM %s WHERE %s" % (t, w))
        for r in rws:
            c.execute("INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (t, ",".join(cols), ",".join("?" * len(cols))), r)
    c.execute("DELETE FROM answers WHERE rowid > ?", (s["answers"],))


def split_samples(c, pid, ids, n=8):
    """Clear faces of this person among ids, one per photo, spread over time."""
    if not ids:
        return []
    cand = rows(c, """SELECT f.id, MAX(COALESCE(f.quality,0)) AS q, fi.taken FROM faces f JOIN files fi ON fi.id=f.file_id WHERE f.person_id=?
                      AND fi.status='ok' AND f.id IN (%s) GROUP BY f.file_id ORDER BY q DESC"""
                % ",".join(str(int(x)) for x in ids), (pid,))
    cand = cand[:max(n * 3, len(cand) // 2)]
    cand.sort(key=lambda r: r["taken"] or 0)
    if len(cand) <= n:
        return [r["id"] for r in cand]
    step = len(cand) / float(n)
    return [cand[int(i * step + step / 2)]["id"] for i in range(n)]


def split_question(c, pid, a, b):
    """'Looks like two people?' (found by the scanner, src/SplitCheck.swift). Halves are re-checked against the current
    faces, since the user may have moved some since the last regroup."""
    cur = set(r[0] for r in c.execute("SELECT id FROM faces WHERE person_id=?", (pid,)))
    a, b = [x for x in a if x in cur], [x for x in b if x in cur]
    if len(a) < 3 or len(b) < 3:
        c.execute("DELETE FROM person_splits WHERE person_id=?", (pid,))
        return None
    p = dict(c.execute("SELECT id, name, suggested, nfaces, nfiles FROM persons WHERE id=?", (pid,)).fetchone())
    p["label"] = person_label(p)
    return {"type": "split", "person": p, "a": split_samples(c, pid, a), "b": split_samples(c, pid, b),
            "na": len(a), "nb": len(b), "key": -2000000000 - pid}


def person_samples(c, pid, n=6):
    """Representative faces from different photos, spread over time (best match per photo)."""
    cand = rows(c, """SELECT f.id, MAX(f.sim) AS s, fi.taken FROM faces f JOIN files fi ON fi.id=f.file_id
                      WHERE f.person_id=? AND fi.status='ok' AND f.px>=56 GROUP BY f.file_id ORDER BY s DESC""", (pid,))
    cand = cand[:max(12, len(cand) * 2 // 3)]   # well-matched photos only, but from the whole time span
    if len(cand) < n:
        cand = rows(c, """SELECT f.id, MAX(f.sim) AS s, fi.taken FROM faces f JOIN files fi ON fi.id=f.file_id
                          WHERE f.person_id=? AND fi.status='ok' GROUP BY f.file_id ORDER BY s DESC LIMIT 60""", (pid,))
    cand.sort(key=lambda r: r["taken"] or 0)
    if len(cand) <= n:
        return [r["id"] for r in cand]
    step = len(cand) / float(n)
    return [cand[int(i * step + step / 2)]["id"] for i in range(n)]


def album_add(c, aid, files):
    if not c.execute("SELECT 1 FROM albums WHERE id=?", (aid,)).fetchone():
        raise ValueError("This album no longer exists")
    n = 0
    for fid in files:
        r = c.execute("SELECT path FROM files WHERE id=?", (int(fid),)).fetchone()
        if r:
            n += c.execute("INSERT OR IGNORE INTO album_items (album_id, path, added) VALUES (?,?,?)", (aid, r[0], time.time())).rowcount
    return n


def add_rejected(c, face_id, pid):
    r = c.execute("SELECT rejected FROM faces WHERE id=?", (face_id,)).fetchone()
    rej = set(json_list(r[0] if r else None))
    rej.add(int(pid))
    c.execute("UPDATE faces SET rejected=? WHERE id=?", (json.dumps(sorted(rej)), face_id))


def assign_faces(c, face_ids, pid):
    if not c.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
        raise ValueError("This person no longer exists (it was probably merged). Reload the page.")
    for fid in face_ids:
        r = c.execute("SELECT rejected FROM faces WHERE id=?", (fid,)).fetchone()
        rej = json_list(r[0] if r else None)
        if int(pid) in rej:
            rej = [x for x in rej if x != int(pid)]
            c.execute("UPDATE faces SET rejected=? WHERE id=?", (json.dumps(rej) if rej else None, fid))
        c.execute("UPDATE faces SET person_id=?, locked=1 WHERE id=?", (pid, fid))
        c.execute("DELETE FROM review_faces WHERE face_id=?", (fid,))
    refresh_person(c, pid)


def refresh_person(c, pid):
    if pid is None:
        return
    n = c.execute("""SELECT COUNT(*), COUNT(DISTINCT f.file_id) FROM faces f JOIN files fi ON fi.id=f.file_id
                     WHERE f.person_id=? AND """ + VISF, (pid,)).fetchone()
    c.execute("UPDATE persons SET nfaces=?, nfiles=? WHERE id=?", (n[0], n[1], pid))
    cov = c.execute("SELECT cover_face FROM persons WHERE id=?", (pid,)).fetchone()
    if cov and (cov[0] is None or not c.execute("SELECT 1 FROM faces WHERE id=? AND person_id=?", (cov[0], pid)).fetchone()):
        best = c.execute("SELECT id FROM faces WHERE person_id=? ORDER BY locked DESC, sim DESC, quality DESC LIMIT 1", (pid,)).fetchone()
        c.execute("UPDATE persons SET cover_face=? WHERE id=?", (best[0] if best else None, pid))


def merge_people(c, src, dst):
    if src == dst:
        return dst
    s = c.execute("SELECT name FROM persons WHERE id=?", (src,)).fetchone()
    d = c.execute("SELECT name FROM persons WHERE id=?", (dst,)).fetchone()
    if not s or not d:
        raise ValueError("unknown person")
    c.execute("UPDATE faces SET person_id=? WHERE person_id=?", (dst, src))
    # faces that said "not src" now say "not dst"
    for r in c.execute("SELECT id, rejected FROM faces WHERE rejected LIKE ?", ("%" + str(src) + "%",)).fetchall():
        rej = set(json_list(r[1]))
        if src in rej:
            rej.discard(src); rej.add(dst)
            c.execute("UPDATE faces SET rejected=? WHERE id=?", (json.dumps(sorted(rej)), r[0]))
    if d[0] is None and s[0]:
        c.execute("UPDATE persons SET name=? WHERE id=?", (s[0], dst))
    c.execute("UPDATE persons SET auto=0 WHERE id=?", (dst,))
    c.execute("UPDATE review_faces SET person_id=? WHERE person_id=?", (dst, src))
    for (x,) in c.execute("SELECT CASE WHEN a=? THEN b ELSE a END FROM not_same WHERE a=? OR b=?", (src, src, src)).fetchall():
        if x != dst:
            c.execute("INSERT OR IGNORE INTO not_same (a, b) VALUES (?,?)", (min(x, dst), max(x, dst)))
    c.execute("DELETE FROM not_same WHERE a=? OR b=?", (src, src))
    c.execute("DELETE FROM person_pairs WHERE a=? OR b=?", (src, src))
    c.execute("DELETE FROM persons WHERE id=?", (src,))
    refresh_person(c, dst)
    return dst


def handle_post(path, body):
    c = db()
    try:
        out = {"ok": True}
        r = smart.handle_post(path, body, c, edit_source)
        if r is None:
            r = filemgr.handle_post(path, body, c)
        if r is None:
            r = backup.handle_post(path, body, c)
        if r is None:
            r = cleanup.handle_post(path, body, c)
        if r is None:
            r = exporter.handle_post(path, body, c)
        if r is None:
            r = plugins.handle_post(path, body, c)
        if r is not None:
            if path.startswith(("/api/files/", "/api/deleted/")):
                _stats_cache["t"] = 0
            c.commit()   # module and plugin writes are saved like the core ones
            return r
        if path == "/api/person/rename":
            pid, name = int(body["id"]), (body.get("name") or "").strip() or None
            if not c.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
                raise ValueError("This person no longer exists (it was probably merged). Reload the page.")
            if name:
                other = c.execute("SELECT id FROM persons WHERE lower(name)=lower(?) AND id<>?", (name, pid)).fetchone()
                if other:  # same name as an existing person -> they are the same person
                    out["merged_into"] = merge_people(c, pid, other[0])
                    c.commit()
                    return out
            c.execute("UPDATE persons SET name=?, auto=0 WHERE id=?", (name, pid))
        elif path == "/api/person/accept_suggestion":
            pid = int(body["id"])
            r = c.execute("SELECT suggested FROM persons WHERE id=?", (pid,)).fetchone()
            if r and r[0]:
                c.commit(); c.close(); c = None   # handed back: the finally below must not close it again
                return handle_post("/api/person/rename", {"id": pid, "name": r[0]})
        elif path == "/api/person/hide":
            c.execute("UPDATE persons SET hidden=?, auto=0 WHERE id=?", (1 if body.get("hidden", True) else 0, int(body["id"])))
            _stats_cache["t"] = 0   # their photos leave (or come back to) the counts too
        elif path == "/api/person/cover":
            if not c.execute("SELECT 1 FROM faces WHERE id=? AND person_id=?", (int(body["face"]), int(body["id"]))).fetchone():
                raise ValueError("That face is not in this person's photos")
            c.execute("UPDATE persons SET cover_face=?, auto=0 WHERE id=?", (int(body["face"]), int(body["id"])))
        elif path == "/api/person/merge":
            out["id"] = merge_people(c, int(body["src"]), int(body["dst"]))
            c.execute("INSERT INTO answers (at, kind, a, b, answer) VALUES (?,?,?,?,?)", (time.time(), "merge", int(body["src"]), int(body["dst"]), "yes"))
        elif path == "/api/person/new":
            name = (body.get("name") or "").strip() or None
            if name:
                other = c.execute("SELECT id FROM persons WHERE lower(name)=lower(?)", (name,)).fetchone()
                if other:
                    out["id"] = other[0]
            if "id" not in out:
                out["id"] = c.execute("INSERT INTO persons (name, auto, created) VALUES (?,0,?)", (name, time.time())).lastrowid
            if body.get("faces"):
                olds = [r[0] for r in c.execute("SELECT DISTINCT person_id FROM faces WHERE id IN (%s)" % ",".join("?" * len(body["faces"])), body["faces"])]
                for fid in body["faces"]:
                    old = c.execute("SELECT person_id FROM faces WHERE id=?", (fid,)).fetchone()
                    if old and old[0]:
                        add_rejected(c, fid, old[0])
                assign_faces(c, body["faces"], out["id"])
                for o in olds:
                    refresh_person(c, o)
        elif path == "/api/faces/move":
            target = int(body["person"])
            olds = set()
            for fid in body["faces"]:
                old = c.execute("SELECT person_id FROM faces WHERE id=?", (fid,)).fetchone()
                if old and old[0] and old[0] != target:
                    add_rejected(c, fid, old[0]); olds.add(old[0])
            assign_faces(c, body["faces"], target)
            for o in olds:
                refresh_person(c, o)
        elif path == "/api/faces/remove":   # "not this person"
            olds = set()
            for fid in body["faces"]:
                old = c.execute("SELECT person_id FROM faces WHERE id=?", (fid,)).fetchone()
                if old and old[0]:
                    add_rejected(c, fid, old[0]); olds.add(old[0])
                c.execute("UPDATE faces SET person_id=NULL, locked=0 WHERE id=?", (fid,))
                c.execute("DELETE FROM review_faces WHERE face_id=?", (fid,))
            for o in olds:
                refresh_person(c, o)
        elif path == "/api/faces/ignore":
            olds = set()
            for fid in body["faces"]:
                old = c.execute("SELECT person_id FROM faces WHERE id=?", (fid,)).fetchone()
                if old and old[0]:
                    olds.add(old[0])
                c.execute("UPDATE faces SET ignored=1, person_id=NULL WHERE id=?", (fid,))
                c.execute("DELETE FROM review_faces WHERE face_id=?", (fid,))
            for o in olds:
                refresh_person(c, o)
        elif path == "/api/faces/unignore":   # Undo of "Not a face" (the next regroup may put it in a group again)
            for fid in body["faces"]:
                c.execute("UPDATE faces SET ignored=0 WHERE id=?", (int(fid),))
        elif path == "/api/faces/confirm":
            for fid in body["faces"]:
                c.execute("UPDATE faces SET locked=1 WHERE id=? AND person_id IS NOT NULL", (fid,))
        elif path == "/api/review/undo":   # Back: the last answer on "Is this them?" is taken back
            if not _review_undo:
                raise ValueError("Nothing to go back to")
            review_restore(c, _review_undo.pop())
            out["left"] = len(_review_undo)
        elif path == "/api/review/answer":
            ans = body["answer"]
            if body["type"] == "face":
                old = c.execute("SELECT person_id FROM faces WHERE id=?", (int(body["face"]),)).fetchone()
                snap = review_snapshot(c, [body["person"], old and old[0]], [body["face"]])
            else:
                snap = review_snapshot(c, [body.get("person"), body.get("a"), body.get("b")], [])
            _review_undo.append(snap)
            del _review_undo[:-30]
            if body["type"] == "face":
                fid, pid = int(body["face"]), int(body["person"])
                if ans == "yes":
                    old = c.execute("SELECT person_id FROM faces WHERE id=?", (fid,)).fetchone()
                    assign_faces(c, [fid], pid)
                    if old and old[0] and old[0] != pid:
                        refresh_person(c, old[0])
                elif ans == "no":
                    add_rejected(c, fid, pid)
                    cur = c.execute("SELECT person_id FROM faces WHERE id=?", (fid,)).fetchone()
                    if cur and cur[0] == pid:
                        c.execute("UPDATE faces SET person_id=NULL, locked=0 WHERE id=?", (fid,))
                        refresh_person(c, pid)
                    c.execute("DELETE FROM review_faces WHERE face_id=?", (fid,))
                elif ans == "ignore":
                    c.execute("UPDATE faces SET ignored=1, person_id=NULL WHERE id=?", (fid,))
                    c.execute("DELETE FROM review_faces WHERE face_id=?", (fid,))
                c.execute("INSERT INTO answers (at, kind, a, b, answer) VALUES (?,?,?,?,?)", (time.time(), "face", fid, pid, ans))
            elif body["type"] == "split":
                pid = int(body["person"])
                r = c.execute("SELECT b FROM person_splits WHERE person_id=?", (pid,)).fetchone()
                if not r:
                    raise ValueError("This question is out of date. Reload the page.")
                n = c.execute("SELECT nfaces FROM persons WHERE id=?", (pid,)).fetchone()
                if ans == "yes":   # the second half becomes a new, unnamed person who never rejoins this one
                    move = [f for f in json_list(r[0]) if c.execute("SELECT 1 FROM faces WHERE id=? AND person_id=?", (f, pid)).fetchone()]
                    new = c.execute("INSERT INTO persons (name, auto, created) VALUES (NULL,0,?)", (time.time(),)).lastrowid
                    for fid in move:
                        add_rejected(c, fid, pid)
                    assign_faces(c, move, new)
                    refresh_person(c, pid)
                    c.execute("INSERT OR IGNORE INTO not_same (a, b) VALUES (?,?)", (min(pid, new), max(pid, new)))
                    out["new"] = new
                c.execute("DELETE FROM person_splits WHERE person_id=?", (pid,))
                c.execute("INSERT INTO answers (at, kind, a, b, answer) VALUES (?,?,?,?,?)", (time.time(), "split", pid, n[0] if n else 0, ans))
            else:
                a, b = int(body["a"]), int(body["b"])
                if ans == "yes":
                    na = c.execute("SELECT name IS NOT NULL, nfaces FROM persons WHERE id=?", (a,)).fetchone()
                    nb = c.execute("SELECT name IS NOT NULL, nfaces FROM persons WHERE id=?", (b,)).fetchone()
                    if not na or not nb:
                        raise ValueError("One of these people no longer exists (already merged)")
                    # keep the named / bigger one
                    if (nb[0], nb[1]) > (na[0], na[1]):
                        a, b = b, a
                    out["id"] = merge_people(c, b, a)
                elif ans == "no":
                    c.execute("INSERT OR IGNORE INTO not_same (a, b) VALUES (?,?)", (min(a, b), max(a, b)))
                    c.execute("DELETE FROM person_pairs WHERE (a=? AND b=?) OR (a=? AND b=?)", (a, b, b, a))
                c.execute("INSERT INTO answers (at, kind, a, b, answer) VALUES (?,?,?,?,?)", (time.time(), "pair", a, b, ans))
        elif path == "/api/face/add":
            # a face the detector missed: compute its face print with the scanner, then label it
            fid = int(body["file"])
            box = [float(body[k]) for k in ("x", "y", "w", "h")]
            c.commit(); c.close(); c = None
            r = subprocess.run([*BINCMD, "addface", str(fid)] + ["%.5f" % v for v in box], capture_output=True, text=True, timeout=120)
            if r.returncode != 0 or not r.stdout.strip().isdigit():
                raise ValueError("Could not add this face: " + (r.stdout + r.stderr).strip()[-200:])
            new_id = int(r.stdout.strip())
            c = db()
            out["face"] = new_id
            if body.get("person"):
                assign_faces(c, [new_id], int(body["person"]))
            elif body.get("name"):
                nm = body["name"].strip()
                other = c.execute("SELECT id FROM persons WHERE lower(name)=lower(?)", (nm,)).fetchone()
                pid = other[0] if other else c.execute("INSERT INTO persons (name, auto, created) VALUES (?,0,?)", (nm, time.time())).lastrowid
                assign_faces(c, [new_id], pid)
                out["person"] = pid
            c.commit()
            return out
        elif path == "/api/favorite":
            on = bool(body.get("on", True))
            for fid in body["files"]:
                r = c.execute("SELECT path FROM files WHERE id=?", (int(fid),)).fetchone()
                if not r:
                    continue
                if on:
                    c.execute("INSERT OR REPLACE INTO favorites (path, at) VALUES (?,?)", (r[0], time.time()))
                else:
                    c.execute("DELETE FROM favorites WHERE path=?", (r[0],))
        elif path == "/api/person/remove_files":   # Google's "Remove results": this person is not in these photos
            pid = int(body["id"])
            if not body.get("files"):
                return out
            ids = [r[0] for r in c.execute("SELECT id FROM faces WHERE person_id=? AND file_id IN (%s)" % ",".join("?" * len(body["files"])),
                                            [pid] + [int(x) for x in body["files"]])]
            for fid in ids:
                add_rejected(c, fid, pid)
                c.execute("UPDATE faces SET person_id=NULL, locked=0 WHERE id=?", (fid,))
            refresh_person(c, pid)
            out["removed"] = len(ids)
        elif path == "/api/private/remove" and _locked_out():
            return {"error": "Unlock the locked folder first"}
        elif path in ("/api/private/add", "/api/private/remove"):   # Hidden photos (behind Touch ID in the Mac app); files are not moved
            ids = [int(i) for i in body.get("files") or []]
            paths = [r[0] for r in c.execute("SELECT path FROM files WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)] if ids else []
            # a Live Photo's clip and a replaced original go along with the photo
            paths += [r[0] for r in c.execute("SELECT v.path FROM live_pairs lp JOIN files v ON v.id=lp.video_id WHERE lp.photo_id IN (%s)" % ",".join("?" * len(ids)), ids)] if ids else []
            paths += [r[0] for r in c.execute("SELECT e.orig_path FROM edits e WHERE e.mode='replace' AND e.edit_path IN (%s)" % ",".join("?" * len(paths)), paths)] if paths else []
            for pth in set(paths):
                if path.endswith("add"):
                    c.execute("INSERT OR IGNORE INTO private_files (path, added) VALUES (?,?)", (pth, time.time()))
                else:
                    c.execute("DELETE FROM private_files WHERE path=?", (pth,))
            _stats_cache["t"] = 0
            out["n"] = len(ids)
        elif path == "/api/album/new":
            name = (body.get("name") or "").strip() or "Untitled album"
            out["id"] = c.execute("INSERT INTO albums (name, created) VALUES (?,?)", (name, time.time())).lastrowid
            body["id"] = out["id"]
            album_add(c, out["id"], body.get("files") or [])
        elif path == "/api/album/add":
            out["added"] = album_add(c, int(body["id"]), body["files"])
        elif path == "/api/album/remove":
            for fid in body["files"]:
                c.execute("DELETE FROM album_items WHERE album_id=? AND path=(SELECT path FROM files WHERE id=?)", (int(body["id"]), int(fid)))
        elif path == "/api/album/rename":
            c.execute("UPDATE albums SET name=? WHERE id=?", ((body.get("name") or "").strip() or "Untitled album", int(body["id"])))
        elif path == "/api/album/cover":
            c.execute("UPDATE albums SET cover_path=(SELECT path FROM files WHERE id=?) WHERE id=?", (int(body["file"]), int(body["id"])))
        elif path == "/api/album/delete":   # deletes the album only; the photos are untouched
            c.execute("DELETE FROM album_items WHERE album_id=?", (int(body["id"]),))
            c.execute("DELETE FROM albums WHERE id=?", (int(body["id"]),))
        elif path == "/api/edit/presets":   # your saved looks
            pf = os.path.join(DATA, "edit_presets.json")
            try:
                with open(pf) as fh:
                    lst = json.load(fh)
            except (OSError, ValueError):
                lst = []
            name = (body.get("name") or body.get("delete") or "").strip()[:60]
            lst = [x for x in lst if x.get("name") != name]
            if body.get("name") and isinstance(body.get("recipe"), dict):
                lst.append({"name": name, "recipe": body["recipe"]})
            with open(pf + ".tmp", "w") as fh:
                json.dump(lst, fh)
            os.replace(pf + ".tmp", pf)
            return {"ok": True, "presets": lst}
        elif path == "/api/edit/revert":
            return edit_revert(c, int(body["edit_id"]))
        elif path == "/api/edit/mode":   # use this edited version in place of the original, or keep it as a separate copy
            e = c.execute("SELECT orig_path FROM edits WHERE id=?", (int(body["edit_id"]),)).fetchone()
            if not e:
                return {"error": "not found"}
            mode = "copy" if body.get("mode") == "copy" else "replace"
            if mode == "replace":
                c.execute("UPDATE edits SET mode='copy' WHERE orig_path=? AND mode='replace'", (e[0],))
            c.execute("UPDATE edits SET mode=? WHERE id=?", (mode, int(body["edit_id"])))
            c.commit()
            _stats_cache["t"] = 0
            return {"ok": True}
        elif path == "/api/scan":
            out["started"] = start_scan(body.get("mode", "all"), queue=bool(body.get("queue")))
        elif path == "/api/export":
            out["files"] = export_json()
        elif path == "/api/reveal":
            ids = [int(x) for x in (body.get("ids") or [body["id"]])][:10]
            paths = []
            for fid in ids:
                r = c.execute("SELECT path FROM files WHERE id=?", (fid,)).fetchone()
                if r:
                    paths.append(safe_path(r[0]))
            if paths:
                osutil.reveal(paths)
        elif path == "/api/reveal_path":   # a file inside the photos folder, by its path (e.g. a just-saved edit)
            fp = safe_path(body["path"])
            if os.path.exists(fp):
                osutil.reveal(fp)
        elif path == "/api/reveal_library":
            osutil.open_path(PHOTOS)
        elif path == "/api/settings":
            sp = os.path.join(APP, "settings.json")
            cur = {}
            if os.path.exists(sp):
                with open(sp) as fh:
                    cur = json.load(fh)
            if "similarity" in body:
                cur["similarity"] = max(0.6, min(0.95, float(body["similarity"])))
            for k in ("memory_autoname", "dupes_sameshot", "trash_autoempty"):   # on/off switches on the Settings tab
                if k in body:
                    cur[k] = bool(body[k])
            with open(sp, "w") as fh:
                json.dump(cur, fh, indent=2)
            out["settings"] = cur
        else:
            return None
        c.commit()
        return out
    finally:
        if c is not None:
            c.close()


_scan_again = threading.Event()   # the photos folder changed while a scan ran: look once more when it ends


def scan_again_if_asked():
    if _scan_again.is_set():
        _scan_again.clear()
        time.sleep(1)
        start_scan("all", queue=True)


def start_scan(mode, queue=False):
    """queue=True (the folder watcher): if a scan is already running, run one more after it instead of dropping the request."""
    global scan_proc
    with scan_lock:
        if (scan_proc is not None and scan_proc.poll() is None) or api_status().get("running"):
            if queue:
                _scan_again.set()
                return "queued"
            return False
        logf = open(os.path.join(DATA, "scan.log"), "a")
        cmd = {"all": [*BINCMD, "all"], "rescan": [*BINCMD, "all", "--all"], "edits": [*BINCMD, "all", "--only", EDIT_DIR]}.get(mode, [*BINCMD, "cluster"])
        if mode == "edits" and not os.path.isdir(safe_path(EDIT_DIR)):
            return True
        # its own session: quitting the Mac app (which ends everything it started) must not stop a scan halfway
        scan_proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=APP, start_new_session=True, stdin=subprocess.DEVNULL)

        def after(p=scan_proc):
            p.wait()
            _stats_cache["t"] = 0   # the counts changed
            try:
                note_new_dupes()
            except Exception as e:
                print("new duplicates:", e)
            try:
                refresh_live_pairs()
            except Exception as e:
                print("live photos:", e)
            try:
                export_json()
            except Exception as e:
                print("export failed:", e)
            try:
                smart.clip_index()   # learn what's in new photos (only if search by description is turned on)
            except Exception as e:
                print("clip index:", e)
            try:
                cleanup.refresh(wait=smart.clip_busy)   # photo quality + similar-shot groups, after search has learned new photos
            except Exception as e:
                print("cleanup:", e)
            plugins.after_scan()
            try:
                backup.make("scan")
            except Exception as e:
                print("backup:", e)
            if _edit_index_pending.is_set():   # edits saved while that scan ran
                _edit_index_pending.clear()
                time.sleep(1)
                index_edits()
            scan_again_if_asked()
        threading.Thread(target=after, daemon=True).start()
        return True


# ---------------------------------------------------------------- photo editor
# Edits are new files in <photos>/Edited Photos from App/ (mirroring the original's folders). The original is never changed.
# "Save" (mode replace) shows the edited version in place of the original everywhere; "Save as copy" (mode copy) keeps both.
# Each edit keeps its full recipe, so it can be changed again later or reverted (the edited file then goes to the Trash).
EDIT_DIR = "Edited Photos from App"
EDIT_CACHE = os.path.join(DATA, "editcache")
_edit_index_pending = threading.Event()


def _file_row(c, fid):
    return c.execute("SELECT id, path, kind, size, mtime, scanned_at, width, height FROM files WHERE id=?", (fid,)).fetchone()


def _cache_key(r):
    return hashlib.sha1(("%s|%s|%s|%s" % (r["path"], r["size"], r["mtime"], r["scanned_at"])).encode()).hexdigest()[:20]


def _trim_edit_cache(limit=3 << 30):
    """Keep the editor's cache of full-size sources under ~3 GB (oldest first)."""
    try:
        fs = []
        for root, _, names in os.walk(EDIT_CACHE):
            for n in names:
                fp = os.path.join(root, n)
                st = os.stat(fp)
                fs.append((st.st_atime, st.st_size, fp))
        total = sum(x[1] for x in fs)
        for _, size, fp in sorted(fs):
            if total <= limit:
                break
            os.remove(fp)
            total -= size
    except OSError:
        pass


def edit_source(c, fid, maxpx):
    """An upright sRGB JPEG of the photo at up to maxpx pixels, made once and cached."""
    r = _file_row(c, fid)
    if not r or r["kind"] != "photo":
        return None
    os.makedirs(EDIT_CACHE, exist_ok=True)
    out = os.path.join(EDIT_CACHE, "%s-%d.jpg" % (_cache_key(r), maxpx))
    if not os.path.exists(out):
        tmp = "%s.%s.part" % (out, uuid.uuid4().hex[:8])   # own temp file per request: two requests never write the same one
        try:
            subprocess.run([*BINCMD, "editsource", safe_path(r["path"]), tmp, str(maxpx)], timeout=300, cwd=APP)
            if os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                os.replace(tmp, out)
        except subprocess.TimeoutExpired:
            return None
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        threading.Thread(target=_trim_edit_cache, daemon=True).start()
    return out if os.path.exists(out) else None


_mask_lock = threading.Lock()


def edit_masks(c, fid):
    """Subject and person masks for the photo (Apple Vision on a Mac; ISNet/U²-Net models elsewhere, see facemodels)."""
    r = _file_row(c, fid)
    if not r:
        return None
    d = os.path.join(EDIT_CACHE, "masks", _cache_key(r))
    info = os.path.join(d, "info.json")
    if not os.path.exists(info):
        with _mask_lock:   # one mask job at a time, so two requests never write the same folder
            try:
                if not os.path.exists(info):
                    out = subprocess.run([*BINCMD, "masks", safe_path(r["path"]), d, "2048"], timeout=180, cwd=APP,
                                         capture_output=True, text=True).stdout
                    if not os.path.exists(info) and '"error"' in out:
                        return json.loads(out.strip().splitlines()[-1])
            except subprocess.TimeoutExpired:
                return {"error": "timed out"}
    try:
        with open(info) as fh:
            j = json.load(fh)
    except (OSError, ValueError):
        return {"error": "no masks"}
    j["dir"] = d
    return j


def _orig_of(c, path):
    """(original path, edit row or None) for any file: an edited version maps back to the photo it came from."""
    e = c.execute("SELECT * FROM edits WHERE edit_path=?", (path,)).fetchone()
    return (e["orig_path"], dict(e)) if e else (path, None)


def api_edit_info(c, fid):
    r = _file_row(c, fid)
    if not r:
        return None
    orig_path, e = _orig_of(c, r["path"])
    o = c.execute("SELECT id, width, height FROM files WHERE path=?", (orig_path,)).fetchone()
    edits = rows(c, """SELECT e.id, e.mode, e.edit_path, e.updated, f.id AS file_id FROM edits e LEFT JOIN files f ON f.path=e.edit_path
                       WHERE e.orig_path=? AND COALESCE(f.status,'ok')='ok' ORDER BY e.updated DESC""", (orig_path,))
    out = {"file_id": fid, "orig_id": o["id"] if o else None, "orig_path": orig_path, "edits": edits,
           "orig_exists": bool(o) and os.path.exists(safe_path(orig_path)), "edit": None}
    if e:
        out["edit"] = {"id": e["id"], "mode": e["mode"], "recipe": json_obj(e["recipe"]), "path": e["edit_path"]}
    return out


def json_obj(s):
    try:
        return json.loads(s) if s else None
    except ValueError:
        return None


def _unique_edit_path(c, orig_path):
    d, name = os.path.split(orig_path)
    if d == EDIT_DIR or d.startswith(EDIT_DIR + "/"):   # editing something already in the edits folder: stay there
        d = d[len(EDIT_DIR):].strip("/")
    stem = re.sub(r" \(edited( \d+)?\)$", "", os.path.splitext(name)[0])
    for n in range(1, 1000):
        rel = "/".join(x for x in (EDIT_DIR, d, "%s (edited%s).jpg" % (stem, "" if n == 1 else " %d" % n)) if x)
        if not os.path.exists(safe_path(rel)) and not c.execute("SELECT 1 FROM edits WHERE edit_path=?", (rel,)).fetchone():
            return rel
    raise ValueError("too many edited versions")


def index_edits():
    """Add newly saved edits to the library now (or right after the scan that is running)."""
    if not start_scan("edits"):
        _edit_index_pending.set()


def edit_save(head, jpg):
    """Write an edited photo. head: {file_id, edit_id?, mode: replace|copy, recipe}. Returns the edit."""
    if not jpg or jpg[:2] != b"\xff\xd8":
        raise ValueError("the edited image is missing")
    mode = "copy" if head.get("mode") == "copy" else "replace"
    c = db()
    try:
        r = _file_row(c, int(head["file_id"]))
        if not r:
            raise ValueError("photo not found")
        orig_path, cur = _orig_of(c, r["path"])
        e = None
        if head.get("edit_id"):
            e = c.execute("SELECT * FROM edits WHERE id=?", (int(head["edit_id"]),)).fetchone()
        elif cur:
            e = cur
        if head.get("new"):
            e = None
        rel = e["edit_path"] if e else _unique_edit_path(c, orig_path)
        out = safe_path(rel)
        if not (rel.startswith(EDIT_DIR + "/")):
            raise ValueError("bad edit path")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        os.makedirs(EDIT_CACHE, exist_ok=True)
        tmp = os.path.join(EDIT_CACHE, "save-%d-%d.jpg" % (os.getpid(), threading.get_ident()))
        with open(tmp, "wb") as fh:
            fh.write(jpg)
        try:
            src = safe_path(orig_path)
            res = subprocess.run([*BINCMD, "savemeta", src if os.path.exists(src) else tmp, tmp, out], timeout=120, cwd=APP, capture_output=True)
            if res.returncode != 0 or not os.path.exists(out):
                raise ValueError("could not write the edited photo")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        now = time.time()
        recipe = json.dumps(head.get("recipe") or {})
        if mode == "replace":   # only one version can stand in for the original
            c.execute("UPDATE edits SET mode='copy' WHERE orig_path=? AND mode='replace' AND edit_path<>?", (orig_path, rel))
        if e:
            c.execute("UPDATE edits SET mode=?, recipe=?, updated=? WHERE id=?", (mode, recipe, now, e["id"]))
            eid = e["id"]
        else:
            eid = c.execute("INSERT INTO edits (orig_path, edit_path, mode, recipe, created, updated) VALUES (?,?,?,?,?,?)",
                            (orig_path, rel, mode, recipe, now, now)).lastrowid
        c.commit()
    finally:
        c.close()
    _stats_cache["t"] = 0
    index_edits()
    return {"ok": True, "edit_id": eid, "path": rel, "mode": mode, "abs": out}


def edit_revert(c, eid):
    """Go back to the original: the edited file goes to the Trash (it can be put back from there)."""
    e = c.execute("SELECT * FROM edits WHERE id=?", (eid,)).fetchone()
    if not e:
        return {"error": "not found"}
    rel = e["edit_path"]
    if not rel.startswith(EDIT_DIR + "/"):   # never touch anything outside the app's own edits folder
        return {"error": "bad edit path"}
    fp = safe_path(rel)
    # through Recently deleted like any other delete, so it can be put back from the app; the edits row stays, so
    # restoring brings the edit back exactly as it was (edit_hidden only counts edited files that are still 'ok')
    ef = c.execute("SELECT id FROM files WHERE path=? AND status='ok'", (rel,)).fetchone()
    grp = None
    if ef:
        r = filemgr.delete(c, [ef[0]])
        if r["errors"]:
            return {"error": "Couldn't move the edited file to the Trash: " + r["errors"][0]}
        grp = (r["groups"] or [None])[0]
    elif os.path.exists(fp):   # saved moments ago and not indexed yet
        try:
            tp = filemgr._trash(fp)
        except Exception as ex:  # noqa: BLE001
            return {"error": "Couldn't move the edited file to the Trash: %s" % ex}
        grp = uuid.uuid4().hex[:12]
        c.execute("INSERT INTO deleted (grp, file_id, path, trash_path, deleted_at, main) VALUES (?,?,?,?,?,1)", (grp, None, rel, tp, time.time()))
        c.execute("DELETE FROM edits WHERE id=?", (eid,))
    d = os.path.dirname(fp)   # tidy up folders the app made that are now empty
    top = os.path.realpath(safe_path(EDIT_DIR))
    while os.path.realpath(d).startswith(top) and os.path.isdir(d):
        try:
            leftovers = [n for n in os.listdir(d) if n != ".DS_Store"]
            if leftovers:
                break
            if os.path.exists(os.path.join(d, ".DS_Store")):
                os.remove(os.path.join(d, ".DS_Store"))
            os.rmdir(d)
        except OSError:
            break
        if os.path.realpath(d) == top:
            break
        d = os.path.dirname(d)
    c.commit()
    _stats_cache["t"] = 0
    o = c.execute("SELECT id FROM files WHERE path=?", (e["orig_path"],)).fetchone()
    return {"ok": True, "orig_id": o[0] if o else None, "groups": [grp] if grp else []}


# ---------------------------------------------------------------- JSON export

def export_json():
    os.makedirs(EXPORT, exist_ok=True)
    c = db()
    try:
        people = rows(c, "SELECT id, name, suggested, hidden, nfaces, nfiles FROM persons WHERE nfaces>0 ORDER BY nfiles DESC")
        pf = {}
        for r in c.execute("SELECT DISTINCT f.person_id, fi.path FROM faces f JOIN files fi ON fi.id=f.file_id WHERE f.person_id IS NOT NULL ORDER BY fi.taken"):
            pf.setdefault(r[0], []).append(r[1])
        for p in people:
            p["label"] = person_label(p)
            p["files"] = pf.get(p["id"], [])
        places = api_places(c)["places"]
        pl_files = {}
        for r in c.execute("""SELECT COALESCE(pl.locality, pl.name, pl.cell), pl.country, fi.path FROM files fi JOIN places pl ON pl.id=fi.place_id ORDER BY fi.taken"""):
            pl_files.setdefault((r[0], r[1]), []).append(r[2])
        for p in places:
            p["files"] = pl_files.get((p["locality"], p["country"]), [])
            for k in ("first", "last"):
                p[k] = time.strftime("%Y-%m-%d", osutil.localtm(p[k])) if p.get(k) else None
        photos = []
        names = {}
        for r in c.execute("SELECT f.file_id, COALESCE(p.name, p.suggested || '?', 'Person ' || p.id) FROM faces f JOIN persons p ON p.id=f.person_id WHERE p.hidden=0"):
            names.setdefault(r[0], set()).add(r[1])
        for r in c.execute("""SELECT fi.id, fi.path, fi.kind, fi.taken, fi.taken_src, fi.lat, fi.lon, COALESCE(pl.locality, pl.name) AS place, pl.region, pl.country,
                              fi.camera, fi.width, fi.height, fi.duration, fi.nfaces, fi.gp_people, fi.gp_desc, fi.status, fi.error
                              FROM files fi LEFT JOIN places pl ON pl.id=fi.place_id ORDER BY fi.taken"""):
            d = dict(r)
            d["date"] = time.strftime("%Y-%m-%d %H:%M:%S", osutil.localtm(d["taken"])) if d["taken"] else None
            d["people"] = sorted(names.get(d["id"], []))
            d["google_photos_people"] = json_list(d.pop("gp_people"))
            d["description"] = d.pop("gp_desc")
            d.pop("taken")
            photos.append({k: v for k, v in d.items() if v not in (None, [], "")})
        timeline = {}
        for p in photos:
            if p.get("date"):
                y, m = p["date"][:4], p["date"][5:7]
                timeline.setdefault(y, {}).setdefault(m, 0)
                timeline[y][m] += 1
        out = {}
        albums = rows(c, "SELECT id, name, created FROM albums ORDER BY created")
        for a in albums:
            a["files"] = [r[0] for r in c.execute("SELECT path FROM album_items WHERE album_id=? ORDER BY added", (a["id"],))]
        favorites = [r[0] for r in c.execute("SELECT path FROM favorites ORDER BY at")]
        for name, data in [("people.json", people), ("places.json", places), ("photos.json", photos), ("timeline.json", timeline),
                           ("albums.json", albums), ("favorites.json", favorites)]:
            fp = os.path.join(EXPORT, name)
            tmp = "%s.%d.%d.tmp" % (fp, os.getpid(), threading.get_ident())   # unique: two exports may overlap
            with open(tmp, "w") as fh:
                json.dump(data, fh, indent=1, ensure_ascii=False)
            os.replace(tmp, fp)
            out[name] = len(data)
        return out
    finally:
        c.close()


# ---------------------------------------------------------------- HTTP

class H(BaseHTTPRequestHandler):
    server_version = "FaceGroups"
    protocol_version = "HTTP/1.1"     # keep-alive: hundreds of thumbnails over a few connections

    def log_message(self, fmt, *a):
        pass

    def send_json(self, obj, code=200):
        b = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        ck = getattr(plugins.REQ, "cookie", None)
        if ck:   # e.g. the locked folder's unlock (plugins/locked.py)
            self.send_header("Set-Cookie", ck)
            plugins.REQ.cookie = None
        self.end_headers()
        self.wfile.write(b)

    def send_bytes(self, b, ctype, cache=True):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        if cache:
            # URLs carry a version (?v=scan time) so they can be cached for good
            self.send_header("Cache-Control", "max-age=31536000, immutable")
        self.end_headers()
        self.wfile.write(b)

    def send_file(self, fp, ctype=None, cache=False, download=None):
        ctype = ctype or mimetypes.guess_type(fp)[0] or "application/octet-stream"
        try:
            size = os.path.getsize(fp)
        except OSError:
            return self.send_error(404)   # missing / unreadable file: no path in the answer
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
            if start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        if download:   # save as a file (export downloads)
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(download))
        if fp.startswith(WEB):
            self.send_header("Cache-Control", "no-cache")
        elif cache:
            self.send_header("Cache-Control", "max-age=604800")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        patches = vp9_patches(fp) if ctype and ctype.startswith("video/") else {}
        with open(fp, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            pos = start
            while left > 0:
                chunk = fh.read(min(1 << 20, left))
                if not chunk:
                    break
                if patches:
                    hit = [(o, v) for o, v in patches.items() if pos <= o < pos + len(chunk)]
                    if hit:
                        chunk = bytearray(chunk)
                        for o, v in hit:
                            chunk[o - pos] = v
                        chunk = bytes(chunk)
                pos += len(chunk)
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)

    def _foreign(self):
        """A request that did not come from our own page: another website (DNS rebinding) or a page on another origin."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in ("127.0.0.1", "localhost", "::1", ""):
            return True
        origin = self.headers.get("Origin")
        if origin and not re.match(r"^http://(127\.0\.0\.1|localhost|\[::1\]):\d+$", origin):
            return True
        return self.headers.get("Sec-Fetch-Site") == "cross-site"

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        p = u.path
        if self._foreign():
            return self.send_error(403)
        plugins.REQ.headers, plugins.REQ.cookie = self.headers, None
        if plugins.blocked(p):   # a hidden photo while the locked folder is locked
            return self.send_error(404)
        try:
            if p.startswith("/editsource/"):   # the photo, upright and full size, for the editor
                c = db()
                try:
                    mx = max(256, min(16384, int(q.get("max", ["4096"])[0])))
                    out = edit_source(c, int(p.split("/")[2]), mx)
                finally:
                    c.close()
                return self.send_file(out, "image/jpeg", cache=True) if out else self.send_error(404)
            m = re.match(r"^/editmask/(\d+)/(subject|person)\.png$", p)
            if m:
                c = db()
                try:
                    j = edit_masks(c, int(m.group(1)))
                finally:
                    c.close()
                fp = os.path.join(j["dir"], m.group(2) + ".png") if j and j.get("dir") else None
                return self.send_file(fp, "image/png", cache=True) if fp and os.path.exists(fp) else self.send_error(404)
            if p == "/" or p == "/index.html":   # with every web/plugins/*.js and *.css added (feature files)
                with open(os.path.join(WEB, "index.html"), encoding="utf-8") as fh:
                    page = fh.read()
                pdir = os.path.join(WEB, "plugins")
                names = sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []
                css = "".join('<link rel="stylesheet" href="/web/plugins/%s">\n' % n for n in names if n.endswith(".css"))
                js = "".join('<script src="/web/plugins/%s"></script>\n' % n for n in names if n.endswith(".js"))
                page = page.replace("<!--plugin-css-->", css).replace("<!--plugin-js-->", js)
                b = page.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                return self.wfile.write(b)
            if p.startswith("/web/"):
                fp = os.path.realpath(os.path.join(WEB, p[5:]))
                if fp.startswith(os.path.realpath(WEB) + os.sep) and os.path.isfile(fp):
                    return self.send_file(fp)
            if p.startswith("/facethumb/"):
                c = db()
                r = c.execute("SELECT jpg FROM face_thumbs WHERE face_id=?", (int(p.split("/")[2]),)).fetchone()
                c.close()
                if r:
                    return self.send_bytes(r[0], "image/jpeg")
                return self.send_error(404)
            if p.startswith("/thumb/"):
                fid = int(p.split("/")[2])
                c = tdb()
                r = c.execute("SELECT jpg FROM thumbs WHERE file_id=?", (fid,)).fetchone()
                c.close()
                if r:
                    return self.send_bytes(r[0], "image/jpeg")
                return self.send_error(404)
            if p.startswith("/preview/"):   # full-size, orientation-correct JPEG of any photo (HEIC etc.)
                fid = int(p.split("/")[2])
                c = db()
                r = c.execute("SELECT path, kind, size, mtime, scanned_at, width, height FROM files WHERE id=?", (fid,)).fetchone()
                c.close()
                if not r:
                    return self.send_error(404)
                ext = os.path.splitext(r[0])[1].lower()
                if r[1] == "photo" and ext in (".jpg", ".jpeg", ".png", ".gif", ".webp") and (r[5] or 0) * (r[6] or 0) < 40e6:
                    # browsers decode these natively and apply the EXIF orientation themselves: no conversion needed
                    return self.send_file(safe_path(r[0]), mimetypes.guess_type(r[0])[0], cache=True)
                os.makedirs(CACHE, exist_ok=True)
                key = hashlib.sha1(("%s|%s|%s|%s" % (r[0], r[2], r[3], r[4])).encode()).hexdigest()[:20]
                out = os.path.join(CACHE, key + ".jpg")
                if not os.path.exists(out):
                    if not os.path.isfile(safe_path(r[0])):
                        return self.send_error(404)
                    make_preview(safe_path(r[0]), out)
                if os.path.exists(out):
                    return self.send_file(out, "image/jpeg", cache=True)
                return self.send_error(404)
            if p.startswith(("/playable/", "/tiles/")):   # plugins: playable copies of old videos (videoprev.py), map tiles kept for offline (maptiles.py)
                r = plugins.handle_file(p)
                return self.send_file(r[0], r[1], cache=True) if r else self.send_error(404)
            if p.startswith("/original/"):
                fid = int(p.split("/")[2])
                c = db()
                r = c.execute("SELECT path FROM files WHERE id=?", (fid,)).fetchone()
                c.close()
                if not r:
                    return self.send_error(404)
                fp = safe_path(r[0])
                if not os.path.isfile(fp):
                    return self.send_error(404)
                ct = mimetypes.guess_type(fp)[0]
                if fp.lower().endswith((".mov", ".qt")):
                    ct = "video/quicktime"
                return self.send_file(fp, ct)
            m = re.match(r"^/api/smart/img/(\w+)$", p)
            if m:
                fp = smart.search_image(m.group(1))
                return self.send_file(fp, "image/jpeg", cache=True) if fp else self.send_error(404)
            m = re.match(r"^/api/export/download/(\w+)$", p)
            if m:
                fp = exporter.download_file(m.group(1))
                return self.send_file(fp, "application/zip", download=os.path.basename(fp)) if fp else self.send_error(404)
            m = re.match(r"^/airesult/([0-9a-f]+)/([\w.-]+)$", p)
            if m:
                fp = smart.ai_result_file(m.group(1), m.group(2))
                return self.send_file(fp, cache=True) if fp else self.send_error(404)
            c = db()
            try:
                m = re.match(r"^/api/smart/faces/(\w+)$", p)
                if m:
                    return self.send_json(search_faces(c, m.group(1)))
                r = smart.handle_get(p, q, c) or filemgr.handle_get(p, c) or backup.handle_get(p, c) or cleanup.handle_get(p, q, c) or insights.handle_get(p, q, c) or exporter.handle_get(p, q, c) or plugins.handle_get(p, q, c)
                if r is not None:
                    return self.send_json(r)
                if p == "/api/stats":
                    return self.send_json(api_stats_cached(q))
                if p == "/api/status":
                    return self.send_json(dict(api_status(), **newest_files(c, q)))
                if p == "/api/info":
                    return self.send_json({"app": "FaceGroups", "library": PHOTOS, "store": APP, "export": EXPORT,
                                           "name": os.path.basename(PHOTOS.rstrip("/")) or PHOTOS})
                if p == "/api/people":
                    return self.send_json(api_people(c, q))
                m = re.match(r"^/api/person/(\d+)$", p)
                if m:
                    r = api_person(c, int(m.group(1)))
                    return self.send_json(r) if r else self.send_json({"error": "not found"}, 404)
                m = re.match(r"^/api/person/(\d+)/faces$", p)
                if m:
                    return self.send_json(api_person_faces(c, int(m.group(1)), q))
                if p == "/api/unassigned":
                    return self.send_json(api_unassigned(c, q))
                if p == "/api/photos":
                    return self.send_json(api_photos(c, q))
                if p == "/api/timeline":
                    return self.send_json(api_timeline(c))
                if p == "/api/places":
                    return self.send_json(api_places(c, q))
                if p == "/api/folders":
                    return self.send_json(api_folders(c, q))
                if p == "/api/edit/presets":
                    try:
                        with open(os.path.join(DATA, "edit_presets.json")) as fh:
                            return self.send_json({"presets": json.load(fh)})
                    except (OSError, ValueError):
                        return self.send_json({"presets": []})
                m = re.match(r"^/api/edit/(\d+)$", p)
                if m:
                    r = api_edit_info(c, int(m.group(1)))
                    return self.send_json(r) if r else self.send_json({"error": "not found"}, 404)
                m = re.match(r"^/api/edit/masks/(\d+)$", p)
                if m:
                    j = edit_masks(c, int(m.group(1))) or {"error": "not found"}
                    j.pop("dir", None)
                    return self.send_json(j)
                m = re.match(r"^/api/edit/horizon/(\d+)$", p)
                if m:
                    r = _file_row(c, int(m.group(1)))
                    if not r:
                        return self.send_json({"error": "not found"}, 404)
                    out = subprocess.run([*BINCMD, "horizon", safe_path(r["path"])], capture_output=True, text=True, timeout=60).stdout.strip()
                    try:
                        return self.send_json({"angle": float(out.splitlines()[-1])})
                    except (ValueError, IndexError):
                        return self.send_json({"angle": 0})
                m = re.match(r"^/api/file/(\d+)$", p)
                if m:
                    r = api_file(c, int(m.group(1)), q.get("full", ["0"])[0] == "1")
                    return self.send_json(r) if r else self.send_json({"error": "not found"}, 404)
                m = re.match(r"^/api/face/(\d+)/suggest$", p)
                if m:
                    return self.send_json(api_face_suggest(c, int(m.group(1))))
                if p == "/api/suggest":
                    return self.send_json(api_suggest(c, q))
                if p == "/api/explore":
                    return self.send_json(api_explore(c))
                if p == "/api/memories":
                    return self.send_json(api_memories(c))
                if p == "/api/albums":
                    return self.send_json(api_albums(c))
                m = re.match(r"^/api/album/(\d+)$", p)
                if m:
                    a = c.execute("SELECT id, name FROM albums WHERE id=?", (int(m.group(1)),)).fetchone()
                    return self.send_json(dict(a)) if a else self.send_json({"error": "This album no longer exists"}, 404)
                if p == "/api/trips":
                    return self.send_json(api_trips(c))
                if p == "/api/scrub":
                    return self.send_json(api_scrub(c, q))
                if p == "/api/years":
                    return self.send_json(api_years(c))
                if p == "/api/review/next":
                    return self.send_json(api_review_next(c, q))
                if p == "/api/settings":
                    sp = os.path.join(APP, "settings.json")
                    return self.send_json(json.load(open(sp)) if os.path.exists(sp) else {})
            finally:
                c.close()
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except ValueError as e:
            try:
                self.send_json({"error": "bad request: %s" % e}, 400)
            except Exception:
                pass
        except Exception as e:
            try:
                self.send_json({"error": _err_text(e)}, 500)
            except Exception:
                pass

    def do_POST(self):
        # only accept requests from our own page (blocks other websites from driving the local API)
        if self._foreign():
            return self.send_json({"error": "forbidden"}, 403)
        plugins.REQ.headers, plugins.REQ.cookie = self.headers, None
        n = int(self.headers.get("Content-Length") or 0)
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/edit/save":   # one JSON line, then the edited JPEG
            try:
                data = self.rfile.read(n)
                nl = data.index(b"\n")
                return self.send_json(edit_save(json.loads(data[:nl]), data[nl + 1:]))
            except Exception as e:
                return self.send_json({"error": str(e)}, 500)
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if path == "/api/smart/upload" and ctype.startswith("image/"):   # a photo to search with (dropped or pasted)
            try:
                return self.send_json(smart.save_search_image(self.rfile.read(n)))
            except Exception as e:
                return self.send_json({"error": str(e)}, 500)
        if ctype and ctype != "application/json":   # a plain form post from another page can't reach the API
            return self.send_json({"error": "forbidden"}, 403)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            r = handle_post(urllib.parse.urlparse(self.path).path, body)
            if r is None:
                return self.send_json({"error": "not found"}, 404)
            self.send_json(r)
        except Exception as e:
            self.send_json({"error": _err_text(e)}, 500)


def _err_text(e):
    """error text for the page; file errors never carry absolute paths"""
    if isinstance(e, OSError):
        return e.strerror or "file error"
    return str(e)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # the page dropping a request it no longer needs (scrolling past a thumbnail, skipping a video) is normal
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def main():
    os.makedirs(DATA, exist_ok=True)
    filemgr.init(PHOTOS, APP, BINCMD, safe_path, tdb)
    cleanup.init(BINCMD, DATA)
    cleanup.SETTING = filemgr.SETTING = lib_setting

    def _user_data_changed():
        _stats_cache["t"] = 0
    backup.init(db=db, photos=PHOTOS, store=APP, refresh_person=refresh_person, after_change=_user_data_changed)

    def thumb_jpg(fid):
        t = tdb()
        try:
            r = t.execute("SELECT jpg FROM thumbs WHERE file_id=?", (fid,)).fetchone()
            return r[0] if r else None
        finally:
            t.close()
    exporter.init(BINCMD, EXPORT, PHOTOS, EDIT_DIR, db, thumb_jpg, make_preview, None)
    plugins.init(dict(bin=BIN, bincmd=BINCMD, native=NATIVE_SCANNER, data=DATA, photos=PHOTOS, app=APP, export=EXPORT, edit_dir=EDIT_DIR, db=db, tdb=tdb,
                      thumb_jpg=thumb_jpg, safe_path=safe_path, make_preview=make_preview, person_label=person_label,
                      support=SUPPORT, code=CODE, clip_busy=smart.clip_busy, edit_source=edit_source, edit_save=edit_save, start_scan=start_scan))
    try:   # so a store folder in Application Support says which photos folder it belongs to
        with open(os.path.join(APP, "library.txt"), "w") as fh:
            fh.write(PHOTOS + "\n")
    except OSError:
        pass
    need_init = not os.path.exists(DB)
    if not need_init:   # an older / partial index: add the tables it lacks (bin init only does CREATE ... IF NOT EXISTS)
        try:
            c = sqlite3.connect(DB)
            have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            c.close()
            need_init = bool(REQUIRED_TABLES - have)
        except sqlite3.Error:
            pass
    if need_init and HAVE_SCANNER:
        try:
            subprocess.run([*BINCMD, "init"], cwd=APP, timeout=120)   # empty index, so every page works before the first scan finishes
        except (OSError, subprocess.SubprocessError) as e:
            print("index upgrade:", e)
    if not os.path.exists(DB):
        print("No index yet — run ./run.command (or bin/facegroups all) first.")
    else:
        c = db(); c.executescript(EXTRA_SCHEMA + filemgr.SCHEMA + cleanup.SCHEMA + plugins.schema()); c.commit(); c.close()
    if "--export" in sys.argv:
        print(export_json()); return
    threading.Thread(target=warm_cache, daemon=True).start()
    threading.Thread(target=fix_covers_loop, daemon=True).start()
    threading.Thread(target=watch_scans, daemon=True).start()
    threading.Thread(target=auto_empty_loop, daemon=True).start()
    threading.Thread(target=lambda: _quiet(note_new_dupes), daemon=True).start()   # files added while the app was closed
    if os.path.exists(DB):
        def pair_live():
            try:
                print("Live Photos paired:", refresh_live_pairs())
            except sqlite3.Error as e:
                print("live photos:", e)
        c = db()
        have = c.execute("SELECT COUNT(*) FROM live_pairs").fetchone()[0]
        c.close()
        if have:
            threading.Thread(target=pair_live, daemon=True).start()   # refresh in the background
        else:
            pair_live()   # first run: pair before showing anything
    port = PORT
    for _ in range(20):
        try:
            srv = _Server(("127.0.0.1", port), H)
            break
        except OSError:
            # already running? then just open it
            # already running for this same photos folder? then just open it (another folder: try the next port)
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/api/info" % port, timeout=2) as r:
                    info = json.loads(r.read())
                if info.get("app") == "FaceGroups" and os.path.realpath(info.get("library", "")) == os.path.realpath(PHOTOS):
                    print("FaceGroups is already running on port %d" % port, flush=True)
                    if "--no-browser" not in sys.argv:
                        webbrowser.open("http://127.0.0.1:%d/" % port)
                    return
            except Exception:
                pass
            port += 1
    else:   # twenty ports in a row taken: let the system pick a free one
        srv = _Server(("127.0.0.1", 0), H)
        port = srv.server_address[1]
    url = "http://127.0.0.1:%d/" % port
    print("VisView running at " + url + "  (press Ctrl+C to stop)", flush=True)
    if "--scan" in sys.argv and HAVE_SCANNER:   # the Mac app: look for new photos every time it opens
        threading.Timer(1.5, lambda: start_scan("all")).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
