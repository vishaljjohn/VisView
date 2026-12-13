"""Media tools: lossless video trim (saves a new copy under the edited-photos folder; the original is never touched)."""
import os
import subprocess
import threading
import time
import uuid

CTX = {}
JOBS = {}
_scan_lock = threading.Lock()


def init(ctx):
    CTX.update(ctx)


def _unique(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists("%s %d%s" % (stem, n, ext)):
        n += 1
    return "%s %d%s" % (stem, n, ext)


def _run_job(jid, src_rel, dst_rel, start, end):
    job = JOBS[jid]
    try:
        src = CTX["safe_path"](src_rel)
        dst = CTX["safe_path"](dst_rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        job["state"] = "trimming"
        r = subprocess.run([*CTX["bincmd"], "trim", src, dst, "%.3f" % start, "%.3f" % end], cwd=CTX["app"],
                           capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL)
        if r.returncode != 0 or not os.path.exists(dst):
            raise RuntimeError((r.stdout + r.stderr).strip()[-300:] or "trim failed")
        job["state"] = "adding"
        folder = os.path.dirname(dst_rel)
        with _scan_lock:   # one folder scan at a time
            subprocess.run([*CTX["bincmd"], "scan", "--only", folder], cwd=CTX["app"], capture_output=True, timeout=1800,
                           stdin=subprocess.DEVNULL)
        c = CTX["db"]()
        try:
            row = c.execute("SELECT id FROM files WHERE path=?", (dst_rel,)).fetchone()
        finally:
            c.close()
        job["new_id"] = row[0] if row else None
        job["path"] = dst_rel
        job["state"] = "done"
    except Exception as e:
        job["state"] = "error"
        job["error"] = str(e)[:300]


def handle_post(path, body, c):
    if path != "/api/mediatools/trim":
        return None
    r = c.execute("SELECT path, kind, duration FROM files WHERE id=?", (int(body.get("file_id", 0)),)).fetchone()
    if not r or r["kind"] != "video":
        return {"error": "not a video"}
    start, end = float(body.get("start", 0)), float(body.get("end", 0))
    if end - start < 0.1:
        return {"error": "selection too short"}
    rel = r["path"]
    ed = CTX["edit_dir"]
    sub = os.path.dirname(rel)
    if sub == ed or sub.startswith(ed + "/"):
        sub = sub[len(ed):].lstrip("/")
    stem, ext = os.path.splitext(os.path.basename(rel))
    dst_rel = _unique(CTX["safe_path"](os.path.join(ed, sub, "%s (trimmed)%s" % (stem, ext))))
    dst_rel = os.path.relpath(dst_rel, CTX["photos"]).replace(os.sep, "/")
    jid = uuid.uuid4().hex[:10]
    JOBS[jid] = {"id": jid, "state": "queued", "t": time.time()}
    threading.Thread(target=_run_job, args=(jid, rel, dst_rel, start, end), daemon=True).start()
    return {"job": jid}


def handle_get(path, q, c):
    if path.startswith("/api/mediatools/job/"):
        return JOBS.get(path.rsplit("/", 1)[1]) or {"state": "error", "error": "unknown job"}
    return None
