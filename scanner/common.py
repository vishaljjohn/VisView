"""Shared parts of the cross-platform scanner (Windows, Linux; also runs on a Mac with FG_SCANNER=python).

It writes the same index as the Swift scanner (src/*.swift), so server.py and the web app work unchanged:
the same tables, the same meaning of every column. Only the face prints differ (model 'sface-v1', see faces.py)."""
import json
import os
import sqlite3
import sys
import time

SCAN_VERSION = 4
MIN_OK_VERSION = 4

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, folder TEXT, size INTEGER, mtime REAL, kind TEXT, status TEXT, error TEXT,
  width INTEGER, height INTEGER, duration REAL, taken REAL, taken_src TEXT, lat REAL, lon REAL, geo_src TEXT, place_id INTEGER,
  camera TEXT, sidecar TEXT, gp_people TEXT, gp_desc TEXT, nfaces INTEGER DEFAULT 0, scan_version INTEGER, scanned_at REAL
);
CREATE INDEX IF NOT EXISTS files_taken ON files(taken);
CREATE INDEX IF NOT EXISTS files_place ON files(place_id);
CREATE TABLE IF NOT EXISTS faces (
  id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE, t REAL DEFAULT 0,
  x REAL, y REAL, w REAL, h REAL, px INTEGER, conf REAL, quality REAL, yaw REAL, roll REAL, model TEXT, emb BLOB,
  person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL, locked INTEGER DEFAULT 0, rejected TEXT, ignored INTEGER DEFAULT 0,
  sim REAL, manual INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS faces_file ON faces(file_id);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);
CREATE TABLE IF NOT EXISTS face_thumbs (face_id INTEGER PRIMARY KEY REFERENCES faces(id) ON DELETE CASCADE, jpg BLOB);
CREATE TABLE IF NOT EXISTS persons (
  id INTEGER PRIMARY KEY, name TEXT, suggested TEXT, hidden INTEGER DEFAULT 0, auto INTEGER DEFAULT 1, cover_face INTEGER,
  nfaces INTEGER DEFAULT 0, nfiles INTEGER DEFAULT 0, centroid BLOB, created REAL
);
CREATE TABLE IF NOT EXISTS places (
  id INTEGER PRIMARY KEY, cell TEXT UNIQUE, lat REAL, lon REAL, name TEXT, locality TEXT, region TEXT, country TEXT,
  geocoded INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS review_faces (face_id INTEGER PRIMARY KEY, person_id INTEGER, sim REAL, kind TEXT);
CREATE TABLE IF NOT EXISTS person_pairs (a INTEGER, b INTEGER, sim REAL, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS not_same (a INTEGER, b INTEGER, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS answers (id INTEGER PRIMARY KEY, at REAL, kind TEXT, a INTEGER, b INTEGER, answer TEXT);
CREATE TABLE IF NOT EXISTS file_clip (file_id INTEGER PRIMARY KEY, sig INTEGER, v BLOB);
CREATE TABLE IF NOT EXISTS file_colors (file_id INTEGER, color TEXT, frac REAL, PRIMARY KEY(file_id, color));
CREATE INDEX IF NOT EXISTS file_colors_color ON file_colors(color, frac);
CREATE TABLE IF NOT EXISTS color_scan (file_id INTEGER PRIMARY KEY, sig INTEGER);
CREATE TABLE IF NOT EXISTS file_labels (file_id INTEGER, label TEXT, conf REAL, PRIMARY KEY(file_id, label));
CREATE INDEX IF NOT EXISTS file_labels_label ON file_labels(label);
CREATE TABLE IF NOT EXISTS file_text (file_id INTEGER PRIMARY KEY, text TEXT);
CREATE TABLE IF NOT EXISTS live_pairs (video_id INTEGER PRIMARY KEY, photo_id INTEGER);
CREATE TABLE IF NOT EXISTS content_scan (file_id INTEGER PRIMARY KEY, v INTEGER, mtime REAL, at REAL);
CREATE TABLE IF NOT EXISTS file_hash (file_id INTEGER PRIMARY KEY, sig INTEGER, sha TEXT);
CREATE TABLE IF NOT EXISTS file_tiny (file_id INTEGER PRIMARY KEY, sig INTEGER, g BLOB);
CREATE TABLE IF NOT EXISTS dupe_groups (file_id INTEGER PRIMARY KEY, grp INTEGER, kind TEXT, keep INTEGER);
CREATE TABLE IF NOT EXISTS pet_scanned (file_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS pets_seen (id INTEGER PRIMARY KEY, file_id INTEGER, species TEXT, x REAL, y REAL, w REAL, h REAL, conf REAL, emb BLOB, pet_id INTEGER, locked INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS pets_seen_file ON pets_seen(file_id);
CREATE INDEX IF NOT EXISTS pets_seen_pet ON pets_seen(pet_id);
CREATE TABLE IF NOT EXISTS pets (id INTEGER PRIMARY KEY, species TEXT, name TEXT, cover INTEGER, n INTEGER);
CREATE TABLE IF NOT EXISTS file_quality (file_id INTEGER PRIMARY KEY, score REAL, utility INTEGER, sharp REAL);
CREATE TABLE IF NOT EXISTS similar_groups (file_id INTEGER PRIMARY KEY, grp INTEGER, best INTEGER);
CREATE TABLE IF NOT EXISTS quick_faces (face_id INTEGER PRIMARY KEY, grp INTEGER, person_id INTEGER, sim REAL);
CREATE TABLE IF NOT EXISTS quick_persons (person_id INTEGER PRIMARY KEY, target INTEGER, sim REAL);
CREATE TABLE IF NOT EXISTS face_thumb_fixed (face_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS file_sensitive (file_id INTEGER PRIMARY KEY, sig INTEGER, score REAL, score2 REAL);
CREATE TABLE IF NOT EXISTS file_features (file_id INTEGER PRIMARY KEY, sig INTEGER, fp BLOB);
CREATE TABLE IF NOT EXISTS person_splits (person_id INTEGER PRIMARY KEY, score REAL, a TEXT, b TEXT, nfaces INTEGER);
"""
MIGRATIONS = ["ALTER TABLE faces ADD COLUMN manual INTEGER DEFAULT 0", "ALTER TABLE faces ADD COLUMN emb2 BLOB",
              "ALTER TABLE faces ADD COLUMN body BLOB", "ALTER TABLE faces ADD COLUMN body_model TEXT",
              "ALTER TABLE faces ADD COLUMN model2 TEXT"]
THUMB_SCHEMA = "CREATE TABLE IF NOT EXISTS thumbs (file_id INTEGER PRIMARY KEY, w INTEGER, h INTEGER, jpg BLOB);"


class Paths:
    """FG_LIBRARY = the photos folder, FG_STORE = where the index lives (server.py and the apps set both).
    Without them: the portable layout, this code in <Photos>/_FaceGroups/scanner/."""
    def __init__(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.photos = os.environ.get("FG_LIBRARY") or os.path.dirname(here)
        self.app = os.environ.get("FG_STORE") or here
        self.code = here
        self.data = os.path.join(self.app, "data")
        self.db = os.path.join(self.data, "index.sqlite")
        self.thumbs = os.path.join(self.data, "thumbs.sqlite")
        self.progress = os.path.join(self.data, "progress.json")


def connect(path):
    c = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA busy_timeout=30000")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def open_dbs(p):
    os.makedirs(p.data, exist_ok=True)
    db = connect(p.db)
    db.executescript(SCHEMA)
    for m in MIGRATIONS:
        try:
            db.execute(m)
        except sqlite3.OperationalError:
            pass
    tdb = connect(p.thumbs)
    tdb.executescript(THUMB_SCHEMA)
    return db, tdb


class Tx:
    """with Tx(db): ... one transaction (the connections run in autocommit mode otherwise)"""
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, t, v, tb):
        self.db.execute("COMMIT" if t is None else "ROLLBACK")
        return False


class Progress:
    def __init__(self, path):
        self.path = path
        self.phase, self.done, self.total, self.faces, self.errors, self.current = "", 0, 0, 0, 0, ""
        self.started = time.time()
        self.last = 0

    def write(self, force=False, finished=False):
        if not force and time.time() - self.last < 2:
            return
        self.last = time.time()
        el = time.time() - self.started
        eta = el / self.done * (self.total - self.done) if self.done else 0
        o = {"phase": self.phase, "done": self.done, "total": self.total, "faces": self.faces, "errors": self.errors,
             "elapsed": int(el), "eta": int(eta), "current": self.current, "running": not finished, "pid": os.getpid(),
             "updated": time.time()}
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as fh:
                json.dump(o, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass


def log(s):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), s), flush=True)


def finish(p):
    pr = Progress(p.progress)
    pr.phase = "Done"
    pr.write(force=True, finished=True)


def emb_bytes(v):
    import numpy as np
    return np.asarray(v, dtype=np.float32).tobytes()


def emb_from(b):
    import numpy as np
    return np.frombuffer(b, dtype=np.float32)


def settings(p):
    try:
        with open(os.path.join(p.app, "settings.json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def arg(name, default=None):
    a = sys.argv
    if name in a and a.index(name) + 1 < len(a):
        return a[a.index(name) + 1]
    return default
