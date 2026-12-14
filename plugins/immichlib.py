"""The whole VisView library in the Immich phone app: its timeline, map, albums, people and search, at home or away
(through Tailscale). Used by plugins/immichapi.py, which answers the app's login and backup.

The app keeps its own copy of the server's list and asks only for what changed since it last acknowledged
(POST /api/sync/stream). So for each phone this keeps a mirror of what it was sent: every photo, album, album entry,
named person and face, with a digest of what was sent and a change number (seq). Each sync compares the library
with the mirror, numbers what changed or went away, and streams those rows (deletions first, then new and changed),
type by type in the order the app asks. Acknowledgements are "Type|m<seq>".

Never sent: photos in Hidden (the locked folder), deleted ones, originals replaced by an edit. Photos this phone
backed up stay listed even after that, but hidden, so the app still counts them as backed up and doesn't send them
again; their files are not served if they are in Hidden. Archived photos go to the app's Archive.

The app matches backups by SHA-1; VisView's index doesn't have it, so a background thread works it out once per file
(kept in immich.sqlite). Until then a photo is sent with a placeholder and updated when its SHA-1 is known; photos
already in VisView then show as backed up on the phone, so the app doesn't send them again.

POST /api/search/smart and /api/search/metadata use VisView's own search; GET /api/people/<id>/thumbnail."""
import base64
import hashlib
import json
import os
import threading
import time
import urllib.parse
import urllib.request
import uuid

from plugins import immichapi as A
from plugins import phoneimport as P

LOCK = threading.Lock()
_hash = {"queue": [], "busy": False}
SCHEMA = """CREATE TABLE IF NOT EXISTS mirror (owner TEXT, kind TEXT, key TEXT, ref TEXT, digest TEXT, seq INTEGER,
  gone INTEGER DEFAULT 0, PRIMARY KEY (owner, kind, key));
CREATE INDEX IF NOT EXISTS mirror_ref ON mirror (owner, kind, ref);
CREATE TABLE IF NOT EXISTS sha1 (path TEXT PRIMARY KEY, size INTEGER, mtime REAL, sum TEXT);
CREATE TABLE IF NOT EXISTS counters (owner TEXT PRIMARY KEY, seq INTEGER);"""
# (requested type, entity type, deletion type, deletion data from the key); the app asks in this order
KINDS = [("AssetsV2", "AssetV2", "AssetDeleteV1", lambda k: {"assetId": k}),
         ("AlbumsV2", "AlbumV2", "AlbumDeleteV1", lambda k: {"albumId": k}),
         ("AlbumUsersV1", "AlbumUserV1", "AlbumUserDeleteV1", lambda k: dict(zip(("albumId", "userId"), k.split("|")))),
         ("AlbumToAssetsV1", "AlbumToAssetV1", "AlbumToAssetDeleteV1", lambda k: dict(zip(("albumId", "assetId"), k.split("|")))),
         ("PeopleV1", "PersonV1", "PersonDeleteV1", lambda k: {"personId": k}),
         ("AssetFacesV3", "AssetFaceV3", "AssetFaceDeleteV1", lambda k: {"assetFaceId": k})]


def _db():
    c = A._db()
    c.executescript(SCHEMA)
    return c


def _uid(kind, key):
    return str(uuid.uuid5(A.NS, "%s:%s" % (kind, key)))


def _local(t):
    """Immich's "local date": the wall-clock time where the photo was taken, written as if it were UTC"""
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.localtime(t))


def _has(c, table):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone())


# ------------------------------------------------------------------ SHA-1 of library files (background, once per file)
def _hasher():
    while True:
        with LOCK:
            if not _hash["queue"]:
                _hash["busy"] = False
                return
            batch, _hash["queue"] = _hash["queue"][:200], _hash["queue"][200:]
        done = []
        for rel, size, mtime in batch:
            try:
                h = hashlib.sha1()
                with open(os.path.join(P.CTX["photos"], rel), "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        h.update(chunk)
                done.append((rel, size, mtime, base64.b64encode(h.digest()).decode()))
            except OSError:
                continue
        with _db() as c:
            c.executemany("INSERT OR REPLACE INTO sha1 (path, size, mtime, sum) VALUES (?,?,?,?)", done)


def _want_hashes(todo):
    with LOCK:
        known = {t[0] for t in _hash["queue"]}
        _hash["queue"] += [t for t in todo if t[0] not in known]
        if _hash["queue"] and not _hash["busy"]:
            _hash["busy"] = True
            threading.Thread(target=_hasher, daemon=True, name="immich-sha1").start()


def hashing_left():
    return len(_hash["queue"])


# ------------------------------------------------------------------ what the phone should have now
FILE_SQL = """SELECT f.id, f.path, f.kind, f.width, f.height, f.duration, f.taken, f.mtime, f.size, f.lat, f.lon, f.camera,
  COALESCE(pl.locality, pl.name), pl.region, pl.country, %s, %s, %s
  FROM files f LEFT JOIN places pl ON pl.id=f.place_id WHERE f.status='ok' AND f.kind IN ('photo', 'video')"""


def _library(lib, paths=None):
    """library rows: (id, path, kind, w, h, duration, taken, mtime, size, lat, lon, camera, city, state, country,
    shown: 'timeline' | 'archive' | 'live' (the video half of a Live Photo) | 'gone' (Hidden, replaced by an edit), fav)"""
    gone = "f.path IN (SELECT path FROM private_files) OR f.id IN (SELECT file_id FROM edit_hidden)"
    arch = "f.path IN (SELECT path FROM archived)" if _has(lib, "archived") else "0"
    shown = ("CASE WHEN %s THEN 'gone' WHEN f.id IN (SELECT video_id FROM live_pairs) THEN 'live' WHEN %s THEN 'archive' "
             "ELSE 'timeline' END" % (gone, arch))
    fav = "f.path IN (SELECT path FROM favorites)" if _has(lib, "favorites") else "0"
    if paths is None:   # plain tuples: the app's connection returns sqlite3.Row, whose repr changes every time
        return [tuple(r) for r in lib.execute(FILE_SQL % (shown, fav, "0"))]
    out = []
    for i in range(0, len(paths), 500):
        part = paths[i:i + 500]
        out += [tuple(r) for r in lib.execute(FILE_SQL % (shown, fav, "0") + " AND f.path IN (%s)" % ",".join("?" * len(part)), part)]
    return out


def _payload(r, uid, owner, checksum, vis, live=None):
    """(SyncAssetV2, SyncAssetExifV1) for a library row"""
    fid, rel, kind, w, h, dur, taken, mtime, size, lat, lon, camera, city, state, country = r[:15]
    taken = taken or mtime or 0
    asset = {"checksum": checksum, "createdAt": A._now(mtime or taken), "deletedAt": None,
             "duration": int((dur or 0) * 1000) if kind == "video" else None, "fileCreatedAt": A._now(taken),
             "fileModifiedAt": A._now(mtime or taken), "height": h or None, "id": uid, "isEdited": False,
             "isFavorite": bool(r[16]), "libraryId": None, "livePhotoVideoId": live, "localDateTime": _local(taken),
             "originalFileName": os.path.basename(rel), "ownerId": owner, "stackId": None, "thumbhash": None,
             "type": "VIDEO" if kind == "video" else "IMAGE", "visibility": vis, "width": w or None}
    exif = {"assetId": uid, "city": city, "country": country, "dateTimeOriginal": A._now(taken), "description": None,
            "exifImageHeight": h or None, "exifImageWidth": w or None, "exposureTime": None, "fNumber": None,
            "fileSizeInByte": size, "focalLength": None, "fps": None, "iso": None, "latitude": lat, "lensModel": None,
            "longitude": lon, "make": None, "model": camera, "modifyDate": A._now(mtime or taken), "orientation": None,
            "profileDescription": None, "projectionType": None, "rating": None, "state": state, "timeZone": None}
    return asset, exif


def _asset(p):
    """(SyncAssetV2, SyncAssetExifV1) from what _current keeps: built only when sent, to keep memory low"""
    return _payload(*p[1:]) if p[0] == "lib" else p[1:]


def _current(device, me, paths=None):
    """{entity type: {key: (ref, payload)}} for everything this phone should have now (assets: see _asset);
    with paths: only those library photos"""
    cur = {k[1]: {} for k in KINDS}
    with _db() as c:
        own = {r[2]: r for r in c.execute("SELECT seq, id, rel, checksum, name, type, created, modified, live, visibility, "
                                          "favorite FROM assets WHERE owner=?", (device,))}
        sums = {r[0]: r[1:] for r in c.execute("SELECT path, size, mtime, sum FROM sha1")}
    lib = P.CTX["db"]()
    rows = _library(lib, paths)
    lives = dict(lib.execute("SELECT video_id, photo_id FROM live_pairs").fetchall()) if _has(lib, "live_pairs") else {}
    by_id, assets, todo = {}, cur["AssetV2"], []
    for r in rows:
        own_row = own.pop(r[1], None)
        if r[15] == "gone" and not own_row:
            continue
        by_id[r[0]] = (own_row[1] if own_row else _uid("p", r[1]), r, own_row)
    live_of = {photo: by_id[video][0] for video, photo in lives.items() if video in by_id}
    for fid, (uid, r, own_row) in by_id.items():
        s = sums.get(r[1])
        if own_row:   # backed up from this phone: the SHA-1 the app sent it with
            checksum = own_row[3]
        elif s and s[0] == r[8] and s[1] == r[7]:
            checksum = s[2]
        else:
            checksum = base64.b64encode(hashlib.sha1(("visview-pending:" + r[1]).encode()).digest()).decode()
            todo.append((r[1], r[8], r[7]))
        vis = {"gone": "hidden", "live": "hidden"}.get(r[15], r[15])
        if own_row and own_row[9] == "hidden":   # the video half of a Live Photo the phone sent
            vis = "hidden"
        live = live_of.get(fid) or (own_row[8] if own_row else None)
        assets[uid] = (r[1], ("lib", r, uid, me, checksum, vis, live))
    if paths is not None:
        return cur
    blank = dict.fromkeys(_payload((0, "", "", 0, 0, 0, 0, 0, 0) + (None,) * 6 + ("", 0), "", "", "", "")[1])
    for rel, o in own.items():   # backed up from this phone but not in the library (not scanned yet, or deleted)
        asset = A._asset_json(o, me)
        if not os.path.exists(os.path.join(P.CTX["photos"], rel)):
            asset["visibility"] = "hidden"
        assets[o[1]] = (rel, ("own", asset, dict(blank, assetId=o[1])))
    if todo:
        _want_hashes(todo)
    _albums(lib, cur, me, by_id)
    _people(lib, cur, me, by_id)
    return cur


def _albums(lib, cur, me, by_id):
    if not _has(lib, "albums"):
        return
    shown = {r[1]: uid for uid, r, _ in by_id.values() if r[15] in ("timeline", "archive")}
    repl = dict(lib.execute("SELECT orig_path, edit_path FROM edits WHERE mode='replace'").fetchall()) if _has(lib, "edits") else {}
    items = {}
    for aid, path, added in lib.execute("SELECT album_id, path, added FROM album_items"):
        u = shown.get(repl.get(path, path)) or shown.get(path)
        if u:
            items.setdefault(aid, []).append((added or 0, u))
    for aid, name, created, cover in lib.execute("SELECT id, name, created, cover_path FROM albums"):
        uid, its = _uid("album", aid), sorted(items.get(aid, []))
        thumb = shown.get(cover) if cover else None
        cur["AlbumV2"][uid] = (str(aid), {"createdAt": A._now(created or 0), "description": "", "id": uid, "isActivityEnabled": False,
                                          "name": name or "Album", "order": "desc",
                                          "thumbnailAssetId": thumb or (its[-1][1] if its else None),
                                          "updatedAt": A._now(max([created or 0] + [t for t, _ in its]))})
        cur["AlbumUserV1"]["%s|%s" % (uid, me)] = (str(aid), {"albumId": uid, "role": "owner", "userId": me})
        for _, u in its:
            cur["AlbumToAssetV1"]["%s|%s" % (uid, u)] = (str(aid), {"albumId": uid, "assetId": u})


def _people(lib, cur, me, by_id):
    """named people (not hidden) and their faces in photos the phone has"""
    persons = {r[0]: r for r in lib.execute("SELECT id, name, cover_face, created FROM persons WHERE name IS NOT NULL AND name!='' "
                                            "AND COALESCE(hidden, 0)=0")}
    if not persons:
        return
    faces = lib.execute("SELECT id, file_id, person_id, x, y, w, h FROM faces WHERE person_id IN (%s) AND COALESCE(ignored, 0)=0"
                        % ",".join("?" * len(persons)), list(persons)).fetchall()
    covers = {}
    for fid_, file_id, pid, x, y, w, h in faces:
        a = by_id.get(file_id)
        if not a or a[1][15] not in ("timeline", "archive") or not a[1][3] or not a[1][4]:
            continue
        W, H, uid = a[1][3], a[1][4], _uid("face", fid_)
        cur["AssetFaceV3"][uid] = (str(fid_), {"assetId": a[0], "boundingBoxX1": int(x * W), "boundingBoxX2": int((x + w) * W),
                                               "boundingBoxY1": int(y * H), "boundingBoxY2": int((y + h) * H), "deletedAt": None,
                                               "id": uid, "imageHeight": H, "imageWidth": W, "isVisible": True,
                                               "personId": _uid("person", pid), "sourceType": "machine-learning"})
        if pid not in covers or fid_ == persons[pid][2]:
            covers[pid] = uid
    for pid, (_, name, cover, created) in persons.items():
        if pid not in covers:
            continue
        uid = _uid("person", pid)
        cur["PersonV1"][uid] = (str(pid), {"birthDate": None, "color": None, "createdAt": A._now(created or 0), "faceAssetId": covers[pid],
                                           "id": uid, "isFavorite": False, "isHidden": False, "name": name, "ownerId": me,
                                           "updatedAt": A._now(created or 0)})
    # faces must come after their person: the app stores faces with a link to the person
    cur["AssetFaceV3"] = {u: v for u, v in cur["AssetFaceV3"].items() if v[1]["personId"] in cur["PersonV1"]}


def _digest(payload):
    return hashlib.sha1((repr(payload) if isinstance(payload, tuple) and payload[0] == "lib" else json.dumps(payload, sort_keys=True)).encode()).hexdigest()


def _reconcile(device, cur):
    """number what changed since the mirror was last updated"""
    with LOCK, _db() as c:
        seq = (c.execute("SELECT seq FROM counters WHERE owner=?", (device,)).fetchone() or [0])[0]
        old = {(k, key): (dg, gone) for k, key, dg, gone in c.execute("SELECT kind, key, digest, gone FROM mirror WHERE owner=?", (device,))}
        up, gone = [], []
        for kind, items in cur.items():
            for key, (ref, payload) in items.items():
                dg = _digest(payload)
                o = old.get((kind, key))
                if not o or o[0] != dg or o[1]:
                    seq += 1
                    up.append((device, kind, key, ref, dg, seq))
        for (kind, key), (dg, g) in old.items():
            if not g and key not in cur.get(kind, {}):
                seq += 1
                gone.append((seq, device, kind, key))
        c.executemany("INSERT OR REPLACE INTO mirror (owner, kind, key, ref, digest, seq, gone) VALUES (?,?,?,?,?,?,0)", up)
        c.executemany("UPDATE mirror SET gone=1, seq=? WHERE owner=? AND kind=? AND key=?", gone)
        c.execute("INSERT OR REPLACE INTO counters (owner, seq) VALUES (?,?)", (device, seq))


def _ack_no(v):
    """an acknowledged position ("m123") or None (absent, or from before the mirror)"""
    v = str(v or "")
    return int(v[1:]) if v[:1] == "m" and v[1:].isdigit() else None


def stream(h, s, types, acks, head):
    """write the sync stream: head lines (the users), then every change the phone hasn't acknowledged"""
    me = A.user_id(s["device"])
    cur = _current(s["device"], me)
    _reconcile(s["device"], cur)
    h.send_response(200)
    h.send_header("Content-Type", "application/jsonlines+json")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Connection", "close")
    h.end_headers()
    h.close_connection = True
    buf = list(head)

    def emit(typ, data, seq):
        buf.append(json.dumps({"type": typ, "data": data, "ack": "%s|m%d" % (typ, seq)}))
        if len(buf) >= 500:
            h.wfile.write(("\n".join(buf) + "\n").encode())
            buf.clear()
    with _db() as c:
        for req, kind, dkind, dkey in KINDS:
            if req not in types:
                continue
            after = _ack_no(acks.get(kind))
            dafter = _ack_no(acks.get(dkind))
            dafter = after if dafter is None else dafter
            if dafter is not None:
                for key, seq in c.execute("SELECT key, seq FROM mirror WHERE owner=? AND kind=? AND gone=1 AND seq>? ORDER BY seq",
                                          (s["device"], kind, dafter)).fetchall():
                    emit(dkind, dkey(key), seq)
            rows = c.execute("SELECT key, seq FROM mirror WHERE owner=? AND kind=? AND gone=0 AND seq>? ORDER BY seq",
                             (s["device"], kind, after or 0)).fetchall()
            for key, seq in rows:
                p = cur[kind].get(key)
                if p:
                    emit(kind, _asset(p[1])[0] if kind == "AssetV2" else p[1], seq)
            if kind == "AssetV2" and "AssetExifsV1" in types:
                ea = _ack_no(acks.get("AssetExifV1")) or 0
                for key, seq in c.execute("SELECT key, seq FROM mirror WHERE owner=? AND kind='AssetV2' AND gone=0 AND seq>? ORDER BY seq",
                                          (s["device"], ea)).fetchall():
                    p = cur[kind].get(key)
                    if p:
                        emit("AssetExifV1", _asset(p[1])[1], seq)
    buf.append(json.dumps({"type": "SyncCompleteV1", "data": {}, "ack": "SyncCompleteV1|m%d" % int(time.time())}))
    h.wfile.write(("\n".join(buf) + "\n").encode())


# ------------------------------------------------------------------ files, people pictures, search
def path_for(device, aid):
    """the library path of an asset this phone was sent, or None"""
    with _db() as c:
        r = c.execute("SELECT ref FROM mirror WHERE owner=? AND kind='AssetV2' AND key=? AND gone=0", (device, aid)).fetchone()
        if not r:
            r = c.execute("SELECT rel FROM assets WHERE owner=? AND id=?", (device, aid)).fetchone()
    return r[0] if r else None


def person_thumb(h, s, pid):
    with _db() as c:
        r = c.execute("SELECT ref FROM mirror WHERE owner=? AND kind='PersonV1' AND key=? AND gone=0", (s["device"], pid)).fetchone()
    lib = P.CTX["db"]()
    j = None
    if r:
        j = lib.execute("""SELECT t.jpg FROM persons p JOIN face_thumbs t ON t.face_id=p.cover_face WHERE p.id=?""", (int(r[0]),)).fetchone() \
            or lib.execute("""SELECT t.jpg FROM faces f JOIN face_thumbs t ON t.face_id=f.id WHERE f.person_id=? LIMIT 1""", (int(r[0]),)).fetchone()
    if not j or not j[0]:
        return A._err(h, 404, "not found")
    h.send_response(200)
    h.send_header("Content-Type", "image/jpeg")
    h.send_header("Content-Length", str(len(j[0])))
    h.send_header("Cache-Control", "private, max-age=86400")
    h.end_headers()
    h.wfile.write(j[0])


def _asset_dto(a, ex):
    """AssetResponseDto (search results) from what the phone was sent"""
    d = {k: a[k] for k in ("checksum", "createdAt", "duration", "fileCreatedAt", "fileModifiedAt", "height", "id", "isEdited",
                           "isFavorite", "livePhotoVideoId", "localDateTime", "originalFileName", "ownerId", "thumbhash", "type",
                           "visibility", "width")}
    d.update(hasMetadata=True, isArchived=a["visibility"] == "archive", isOffline=False, isTrashed=False, originalPath="",
             updatedAt=a["fileModifiedAt"], people=[], exifInfo={k: ex[k] for k in ("city", "state", "country", "latitude", "longitude",
                                                                                    "dateTimeOriginal", "exifImageWidth", "exifImageHeight",
                                                                                    "fileSizeInByte", "model", "make", "description")})
    return d


def search(h, s, body, smart):
    """POST /api/search/smart (VisView's search by description, words, places, people) and /api/search/metadata (file name)"""
    size = max(1, min(250, int(body.get("size") or 100)))
    page = max(1, int(body.get("page") or 1))
    if smart:
        q = str(body.get("query") or "").strip()
        port = int(os.environ.get("FACEGROUPS_PORT", "8766"))
        url = "http://127.0.0.1:%d/api/photos?%s" % (port, urllib.parse.urlencode({"q": q, "limit": size + 1, "offset": (page - 1) * size}))
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                paths = [it.get("path") for it in json.loads(r.read()).get("items", [])]
        except (OSError, ValueError):
            paths = []
    else:
        name = str(body.get("originalFileName") or "").strip().replace("%", "").replace("_", "\\_")
        rows = P.CTX["db"]().execute("SELECT path FROM files WHERE status='ok' AND path LIKE ? ESCAPE '\\' ORDER BY taken DESC LIMIT ? OFFSET ?",
                                     ("%" + name + "%", size + 1, (page - 1) * size)).fetchall() if name else []
        paths = [r[0] for r in rows]
    more = len(paths) > size
    with _db() as c:   # only photos this phone has been sent
        sent = {r[0] for r in c.execute("SELECT ref FROM mirror WHERE owner=? AND kind='AssetV2' AND gone=0", (s["device"],))}
    paths = [p for p in paths[:size] if p in sent]
    cur = _current(s["device"], A.user_id(s["device"]), paths)["AssetV2"]
    by_path = {ref: _asset(p) for ref, p in cur.values()}
    items = [_asset_dto(*by_path[p]) for p in paths if p in by_path and by_path[p][0]["visibility"] in ("timeline", "archive")]
    return A._json(h, 200, {"albums": {"count": 0, "facets": [], "items": [], "total": 0},
                            "assets": {"count": len(items), "facets": [], "items": items, "nextCursor": None,
                                       "nextPage": str(page + 1) if more else None, "total": len(items)}})
