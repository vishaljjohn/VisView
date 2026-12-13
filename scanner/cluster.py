"""Grouping faces into people: the same steps as src/Cluster.swift and src/QuickName.swift (without the Mac-only extras:
AdaFace second prints and clothing prints).
1. clear "core" faces are linked to their nearest neighbours; label propagation forms groups (faces you assigned are fixed)
2. groups keep the person most of their faces belonged to before (names stick), else become new people
3. the remaining faces join a person only when they closely match one of that person's clear faces
4. one person per photo / video frame; review questions; Google tag name suggestions; Quick name suggestions"""
import json
import random
import time

import numpy as np

from .common import Tx, emb_bytes, emb_from, log, open_dbs, settings, Progress
from .faces import MODEL


class P:
    linkSim = 0.80; k = 12; minCoreQ = 0.32; minCorePx = 48; attachSim = 0.82; minPersonFaces = 2; minStickyFaces = 1
    supportSim = 0.78; twinSim = 0.80; blurryQ = 0.2; blurrySim = 0.84; autoMerge = 0.87


def l2(v):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, 1e-9)


def knn(A, B, k, min_sim, exclude_self=False):
    """for each row of A: [(j, sim)] of the k most similar rows of B with sim >= min_sim, best first"""
    out = [[] for _ in range(len(A))]
    if len(A) == 0 or len(B) == 0:
        return out
    block = max(64, min(4096, (256 << 20) // max(1, len(B) * 4)))
    for i0 in range(0, len(A), block):
        S = A[i0:i0 + block] @ B.T
        if exclude_self:
            for r in range(S.shape[0]):
                if i0 + r < S.shape[1]:
                    S[r, i0 + r] = -9
        kk = min(k, S.shape[1])
        idx = np.argpartition(-S, kk - 1, axis=1)[:, :kk]
        for r in range(S.shape[0]):
            js = idx[r]
            ss = S[r, js]
            order = np.argsort(-ss)
            out[i0 + r] = [(int(js[o]), float(ss[o])) for o in order if ss[o] >= min_sim]
    return out


def propagate(n, nbrs, seeds, rejected, link, iterations=30):
    adj = [dict() for _ in range(n)]
    for i in range(n):
        for j, s in nbrs[i]:
            if s >= link:
                adj[i][j] = max(adj[i].get(j, 0), s)
                adj[j][i] = max(adj[j].get(i, 0), s)
    label = [(-seeds[i] if seeds[i] is not None else i) for i in range(n)]
    fixed = [s is not None for s in seeds]
    order = list(range(n))
    for _ in range(iterations):
        random.shuffle(order)
        changed = 0
        for i in order:
            if fixed[i] or not adj[i]:
                continue
            score = {}
            for j, s in adj[i].items():
                w = (s - link + 0.02) * (1.5 if fixed[j] else 1)
                score[label[j]] = score.get(label[j], 0) + w
            best_l, best_s = label[i], -1
            for l, s in score.items():
                if s > best_s:
                    if l < 0 and -l in rejected[i]:
                        continue
                    best_s, best_l = s, l
            if best_l != label[i]:
                label[i] = best_l
                changed += 1
        if not changed:
            break
    return label


def _rej(s):
    try:
        return set(json.loads(s)) if s else set()
    except ValueError:
        return set()


def run(p, threshold=None):
    db, _ = open_dbs(p)
    prog = Progress(p.progress)
    prog.phase = "Grouping faces"
    prog.write(force=True)
    PP = P()
    st = settings(p)
    if threshold is not None:
        PP.linkSim, PP.attachSim = threshold, threshold + 0.02
    elif "similarity" in st:
        PP.linkSim, PP.attachSim = float(st["similarity"]), float(st["similarity"]) + 0.02
    rows = db.execute("""SELECT id, file_id, COALESCE(quality,0), px, person_id, locked, rejected, emb, COALESCE(t,0),
                         (SELECT kind FROM files WHERE files.id=faces.file_id)='video'
                         FROM faces WHERE ignored=0 AND model=? AND emb IS NOT NULL ORDER BY id""", (MODEL,)).fetchall()
    if not rows:
        log("No faces to group")
        _after(db, PP)
        return
    dim = len(emb_from(rows[0][7]))
    rows = [r for r in rows if len(r[7]) == dim * 4]
    n = len(rows)
    E = l2(np.stack([emb_from(r[7]) for r in rows]).astype(np.float32))
    ids = [r[0] for r in rows]
    fileId = [r[1] for r in rows]
    q = [float(r[2]) for r in rows]
    px = [int(r[3] or 0) for r in rows]
    person = [r[4] for r in rows]
    locked = [r[5] == 1 for r in rows]
    rejected = [_rej(r[6]) for r in rows]
    tt = [r[8] for r in rows]
    log("%d faces, embedding dim %d; link similarity %.2f" % (n, dim, PP.linkSim))

    # previous person, only where the face resembles another face of that person
    prev = [None] * n
    byPerson = {}
    for i in range(n):
        if person[i] is not None:
            byPerson.setdefault(person[i], []).append(i)
    for pp, idx in byPerson.items():
        if len(idx) < 2:
            for i in idx:
                if locked[i]:
                    prev[i] = pp
            continue
        PE = E[idx]
        nb = knn(PE, PE, 1, PP.twinSim, exclude_self=True)
        for a, i in enumerate(idx):
            if locked[i] or nb[a]:
                prev[i] = pp
    isCore = [locked[i] or (q[i] >= PP.minCoreQ and px[i] >= PP.minCorePx) for i in range(n)]
    coreIdx = [i for i in range(n) if isCore[i]]
    CE = E[coreIdx] if coreIdx else np.zeros((0, dim), np.float32)
    log("%d core faces; computing neighbours …" % len(coreIdx))
    nb = knn(CE, CE, PP.k, PP.linkSim, exclude_self=True)
    seeds = [person[i] if locked[i] else None for i in coreIdx]
    lab = propagate(len(coreIdx), nb, seeds, [rejected[i] for i in coreIdx], PP.linkSim)
    groups = {}
    for ci, l in enumerate(lab):
        groups.setdefault(l, []).append(coreIdx[ci])
    existing = {r[0] for r in db.execute("SELECT id FROM persons")}
    assign = [None] * n
    nextTemp = -1
    for l, members in groups.items():
        if l < 0:
            for i in members:
                assign[i] = -l
            continue
        votes = {}
        for i in members:
            if prev[i] is not None and prev[i] in existing:
                votes[prev[i]] = votes.get(prev[i], 0) + 1
        if len(members) >= PP.minStickyFaces and votes:
            pp, c = max(votes.items(), key=lambda kv: kv[1])
            if c * 2 >= len(members) and (not any(pp in rejected[i] for i in members) or c * 2 > len(members)):
                for i in members:
                    if pp not in rejected[i]:
                        assign[i] = pp
                continue
        if len(members) < PP.minPersonFaces:
            continue
        t = nextTemp
        nextTemp -= 1
        for i in members:
            assign[i] = t
    for i in range(n):
        if locked[i]:
            assign[i] = person[i]

    members = {}
    for i in range(n):
        if assign[i] is not None:
            members.setdefault(assign[i], []).append(i)
    ckeys = list(members)
    C = l2(np.stack([E[members[k]].sum(0) for k in ckeys])) if ckeys else np.zeros((0, dim), np.float32)
    un = [i for i in range(n) if assign[i] is None]
    if un and ckeys:
        UE = E[un]
        nbC = knn(UE, C, 3, PP.attachSim - 0.06)
        nbF = knn(UE, CE, 8, min(PP.attachSim, PP.supportSim))
        attached = 0
        for u, i in enumerate(un):
            vote = {}
            blurry = q[i] < PP.blurryQ and not locked[i]
            support = set()
            for j, s in nbF[u]:
                if coreIdx[j] == i:
                    continue
                a = assign[coreIdx[j]]
                if a is None:
                    continue
                if s >= (PP.blurrySim if blurry else PP.supportSim):
                    support.add(a)
                if s >= (PP.blurrySim if blurry else PP.attachSim):
                    vote[a] = vote.get(a, 0) + s
            for j, s in nbC[u]:
                if s >= PP.attachSim - 0.04 and ckeys[j] in support:
                    vote[ckeys[j]] = vote.get(ckeys[j], 0) + s
            cand = {a: v for a, v in vote.items() if not (a > 0 and a in rejected[i])}
            if cand:
                assign[i] = max(cand.items(), key=lambda kv: kv[1])[0]
                attached += 1
        log("attached %d of %d remaining faces" % (attached, len(un)))

    # one person per frame
    mem = {}
    for i in range(n):
        if assign[i] is not None:
            mem.setdefault(assign[i], []).append(i)
    byFrame = {}
    for i in range(n):
        if assign[i] is not None:
            byFrame.setdefault((fileId[i], tt[i]), []).append(i)
    cents = {}
    dropped = 0
    for idx in byFrame.values():
        if len(idx) < 2:
            continue
        byP = {}
        for i in idx:
            byP.setdefault(assign[i], []).append(i)
        for a, dup in byP.items():
            if len(dup) < 2:
                continue
            if a not in cents:
                cents[a] = l2(E[mem[a]].sum(0))
            keep = max(dup, key=lambda x: (9 if locked[x] else 0) + float(E[x] @ cents[a]))
            for i in dup:
                if i != keep and not locked[i]:
                    assign[i] = None
                    dropped += 1
    log("one person per frame: %d duplicate faces let go" % dropped)

    final_members = {}
    for i in range(n):
        if assign[i] is not None:
            final_members.setdefault(assign[i], []).append(i)
    now = time.time()
    with Tx(db):
        tempToReal = {}
        used = {k for k in final_members if k > 0}
        for k, m in sorted(final_members.items(), key=lambda kv: -len(kv[1])):
            if k >= 0:
                continue
            if len(m) < PP.minPersonFaces:
                for i in m:
                    assign[i] = None
                continue
            votes = {}
            for i in m:
                if prev[i] is not None and prev[i] in existing:
                    votes[prev[i]] = votes.get(prev[i], 0) + 1
            if votes:
                pp, c = max(votes.items(), key=lambda kv: kv[1])
                if c * 2 > len(m) and pp not in used:
                    used.add(pp)
                    tempToReal[k] = pp
                    continue
            tempToReal[k] = db.execute("INSERT INTO persons (auto, created) VALUES (1, ?)", (now,)).lastrowid
        db.execute("UPDATE faces SET person_id=NULL, sim=NULL WHERE locked=0 AND model=?", (MODEL,))
        final = {}
        for i in range(n):
            a = assign[i]
            if a is None:
                continue
            if a < 0:
                a = tempToReal.get(a)
                if a is None:
                    continue
            final.setdefault(a, []).append(i)
        for pid, m in final.items():
            c = l2(E[m].sum(0))
            sims = E[m] @ c
            best, bs = m[0], -9
            for i, s in zip(m, sims):
                db.execute("UPDATE faces SET person_id=?, sim=? WHERE id=?", (pid, float(s), ids[i]))
                sc = float(s) + 0.3 * q[i] + (0.05 if px[i] > 120 else 0)
                if sc > bs:
                    bs, best = sc, i
            db.execute("""UPDATE persons SET nfaces=?, nfiles=?, centroid=?, cover_face=COALESCE((SELECT cover_face FROM persons
                          WHERE id=? AND auto=0 AND cover_face IN (SELECT id FROM faces WHERE person_id=?)), ?) WHERE id=?""",
                       (len(m), len({fileId[i] for i in m}), emb_bytes(c), pid, pid, ids[best], pid))
        db.execute("DELETE FROM persons WHERE id NOT IN (SELECT DISTINCT person_id FROM faces WHERE person_id IS NOT NULL) AND name IS NULL AND auto=1")
        db.execute("UPDATE persons SET nfaces=0, nfiles=0 WHERE id NOT IN (SELECT DISTINCT person_id FROM faces WHERE person_id IS NOT NULL)")
    _after(db, PP)
    np_ = db.execute("SELECT COUNT(*) FROM persons WHERE nfaces>0").fetchone()[0]
    nf = db.execute("SELECT COUNT(*) FROM faces WHERE person_id IS NOT NULL").fetchone()[0]
    log("Grouping done: %d people, %d of %d faces assigned" % (np_, nf, n))
    prog.phase = "Grouping done"
    prog.write(force=True)


def _after(db, PP):
    suggest_names(db)
    build_review(db, PP)
    quick_names(db, PP)


def suggest_names(db):
    """names suggested from Google Photos people tags (see src/Cluster.swift suggestNames)"""
    tagged, counts, weight = {}, {}, {}
    for pid, fid, gp, npeople in db.execute("""
            SELECT DISTINCT f.person_id, fi.id, fi.gp_people,
                   (SELECT COUNT(DISTINCT f2.person_id) FROM faces f2 WHERE f2.file_id=fi.id AND f2.person_id IS NOT NULL AND f2.t=0)
            FROM faces f JOIN files fi ON fi.id=f.file_id
            WHERE f.person_id IS NOT NULL AND fi.gp_people IS NOT NULL AND fi.kind='photo' AND f.t=0"""):
        try:
            names = {x.strip() for x in json.loads(gp) if isinstance(x, str) and x.strip()}
        except (ValueError, TypeError):
            continue
        if not names or len(names) < npeople:
            continue
        tagged[pid] = tagged.get(pid, 0) + 1
        for nm in names:
            counts.setdefault(pid, {})[nm] = counts.get(pid, {}).get(nm, 0) + 1
            weight.setdefault(nm, {})[pid] = weight.get(nm, {}).get(pid, 0) + 1.0 / len(names)
    total = {nm: sum(m.values()) for nm, m in weight.items()}
    namedC, cent = [], {}
    for pid, name, c in db.execute("SELECT id, name, centroid FROM persons WHERE nfaces>0 AND centroid IS NOT NULL"):
        v = emb_from(c)
        cent[pid] = v
        if name:
            namedC.append((name.lower(), v))

    def plausible(pid, nm):
        key = nm.lower()
        if not any(n == key for n, _ in namedC) or pid not in cent:
            return True
        best_n, best_s, sim_to = "", -1, -1
        for n_, v in namedC:
            if len(v) != len(cent[pid]):
                continue
            s = float(cent[pid] @ v)
            if s > best_s:
                best_s, best_n = s, n_
            if n_ == key:
                sim_to = max(sim_to, s)
        return sim_to >= 0.75 and best_n == key
    with Tx(db):
        db.execute("UPDATE persons SET suggested=NULL")
        for pid, m in counts.items():
            t = float(tagged.get(pid, 1))
            best = None
            for nm, c in m.items():
                if c < 2:
                    continue
                share = c / t
                purity = weight[nm].get(pid, 0) / max(1e-9, total.get(nm, 1))
                if share < 0.6 or not plausible(pid, nm):
                    continue
                score = share * (0.3 + 0.7 * min(1, purity * 4))
                if best is None or score > best[1]:
                    best = (nm, score)
            if best:
                db.execute("UPDATE persons SET suggested=? WHERE id=? AND name IS NULL", (best[0], pid))


def refresh_people(db):
    byP = {}
    for pid, fid_, e, qq, pxx, file_id in db.execute(
            "SELECT person_id, id, emb, COALESCE(quality,0), px, file_id FROM faces WHERE person_id IS NOT NULL AND model=?", (MODEL,)):
        byP.setdefault(pid, []).append((fid_, emb_from(e), qq, pxx or 0, file_id))
    with Tx(db):
        for pid, fs in byP.items():
            M = l2(np.stack([f[1] for f in fs]))
            c = l2(M.sum(0))
            sims = M @ c
            best, bs = fs[0][0], -9
            for f, s in zip(fs, sims):
                db.execute("UPDATE faces SET sim=? WHERE id=?", (float(s), f[0]))
                sc = float(s) + 0.3 * f[2] + (0.05 if f[3] > 120 else 0)
                if sc > bs:
                    bs, best = sc, f[0]
            db.execute("""UPDATE persons SET nfaces=?, nfiles=?, centroid=?, cover_face=CASE WHEN auto=0 AND cover_face IN
                          (SELECT id FROM faces WHERE person_id=?) THEN cover_face ELSE ? END WHERE id=?""",
                       (len(fs), len({f[4] for f in fs}), emb_bytes(c), pid, best, pid))


def build_review(db, PP, allow_merge=True):
    """questions for 'Is this the same person?' and confident automatic merges (never two different names)"""
    pids, C = [], []
    for pid, c in db.execute("SELECT id, centroid FROM persons WHERE nfaces>0 AND hidden=0 AND centroid IS NOT NULL"):
        v = emb_from(c)
        if C and len(v) != len(C[0]):
            continue
        pids.append(pid)
        C.append(v)
    C = l2(np.stack(C)) if C else np.zeros((0, 1), np.float32)
    notSame = {(a, b) for a, b in db.execute("SELECT a, b FROM not_same")}
    pairs = []
    if len(pids) > 1:
        faces = {}
        for pid, e in db.execute("SELECT person_id, emb FROM faces WHERE person_id IS NOT NULL AND model=? ORDER BY person_id, quality DESC", (MODEL,)):
            lst = faces.setdefault(pid, [])
            if len(lst) < 60:
                lst.append(emb_from(e))
        faces = {k: l2(np.stack(v)) for k, v in faces.items()}
        cand = knn(C, C, 6, PP.linkSim - 0.25, exclude_self=True)
        seen = set()
        for i, lst in enumerate(cand):
            for j, _ in lst:
                a, b = min(pids[i], pids[j]), max(pids[i], pids[j])
                if (a, b) in seen or (a, b) in notSame or a not in faces or b not in faces:
                    continue
                seen.add((a, b))
                best = np.sort((faces[a] @ faces[b].T).max(1))[::-1][:5]
                s = float(best.mean()) if len(best) else 0
                if s >= PP.linkSim - 0.08:
                    pairs.append((a, b, s))
    faceQs = []
    un, UE, rej = [], [], []
    for fid_, e, r in db.execute("SELECT id, emb, rejected FROM faces WHERE person_id IS NULL AND ignored=0 AND model=? AND quality>=0.2 AND px>=40", (MODEL,)):
        un.append(fid_)
        UE.append(emb_from(e))
        rej.append(_rej(r))
    if un and pids:
        nb = knn(l2(np.stack(UE)), C, 3, PP.attachSim - 0.2)
        for u, lst in enumerate(nb):
            for j, s in lst:
                if pids[j] not in rej[u]:
                    faceQs.append((un[u], pids[j], s, "unassigned"))
                    break
    for fid_, pid, s in db.execute("SELECT id, person_id, sim FROM faces WHERE person_id IS NOT NULL AND locked=0 AND sim < ? ORDER BY sim LIMIT 1500", (PP.attachSim - 0.12,)):
        faceQs.append((fid_, pid, s, "verify"))
    if allow_merge:
        names = {pid: n for pid, n in db.execute("SELECT id, name FROM persons WHERE name IS NOT NULL")}
        size = {pid: n for pid, n in db.execute("SELECT id, nfaces FROM persons")}
        parent = {}

        def find(x):
            while parent.get(x, x) != x:
                x = parent[x]
            return x
        merges = 0
        for a, b, s in sorted(pairs, key=lambda x: -x[2]):
            if s < PP.autoMerge:
                continue
            ra, rb = find(a), find(b)
            if ra == rb or (names.get(ra) and names.get(rb) and names[ra] != names[rb]):
                continue
            keep = ra if names.get(ra) else rb if names.get(rb) else (ra if size.get(ra, 0) >= size.get(rb, 0) else rb)
            drop = rb if keep == ra else ra
            parent[drop] = keep
            parent[keep] = keep
            size[keep] = size.get(keep, 0) + size.get(drop, 0)
            if not names.get(keep) and names.get(drop):
                names[keep] = names[drop]
            merges += 1
        if merges:
            with Tx(db):
                for x in list(parent):
                    if find(x) != x:
                        keep = find(x)
                        db.execute("UPDATE faces SET person_id=? WHERE person_id=?", (keep, x))
                        db.execute("UPDATE persons SET name=COALESCE(name,(SELECT name FROM persons WHERE id=?)) WHERE id=?", (x, keep))
                        db.execute("DELETE FROM persons WHERE id=?", (x,))
            log("Merged %d look-alike groups automatically" % merges)
            refresh_people(db)
            return build_review(db, PP, allow_merge=False)
    with Tx(db):
        db.execute("DELETE FROM person_pairs")
        db.execute("DELETE FROM review_faces")
        db.executemany("INSERT OR REPLACE INTO person_pairs (a,b,sim) VALUES (?,?,?)", pairs)
        db.executemany("INSERT OR REPLACE INTO review_faces (face_id,person_id,sim,kind) VALUES (?,?,?,?)", faceQs)
    log("Review questions: %d possible same-person pairs, %d faces to confirm" % (len(pairs), len(faceQs)))


def _best_people(Q, refE, refP, skip):
    out = [None] * len(Q)
    if len(Q) == 0 or len(refE) == 0:
        return out
    for c0 in range(0, len(Q), 400):
        S = Q[c0:c0 + 400] @ refE.T
        for i in range(S.shape[0]):
            top = {}
            for j in np.nonzero(S[i] > 0.45)[0]:
                pid = refP[j]
                if pid is None or skip(c0 + i, pid):
                    continue
                t = top.setdefault(pid, [])
                t.append(float(S[i, j]))
            best = None
            for pid, t in top.items():
                m = sum(sorted(t, reverse=True)[:3]) / 3
                if best is None or m > best[1]:
                    best = (pid, m)
            out[c0 + i] = best
    return out


def quick_names(db, PP):
    hidden = {r[0] for r in db.execute("SELECT id FROM persons WHERE hidden=1")}
    allf = []
    for fid_, pid, e, lk, qq, pxx, r in db.execute("""SELECT f.id, f.person_id, f.emb, f.locked, COALESCE(f.quality,0), COALESCE(f.px,0), f.rejected
            FROM faces f JOIN files fi ON fi.id=f.file_id WHERE f.ignored=0 AND f.model=? AND f.emb IS NOT NULL AND fi.status='ok'""", (MODEL,)):
        if pid is not None and pid in hidden:
            continue
        allf.append((fid_, pid, l2(emb_from(e)), lk == 1 or (qq >= PP.minCoreQ and pxx >= PP.minCorePx), _rej(r)))
    if not allf:
        with Tx(db):
            db.execute("DELETE FROM quick_faces")
            db.execute("DELETE FROM quick_persons")
        return
    byP = {}
    for f in allf:
        if f[1] is not None and f[3]:
            byP.setdefault(f[1], []).append(f)
    refs = []
    for fs in byP.values():
        if len(fs) <= 300:
            refs += fs
        else:
            st = len(fs) / 300
            refs += [fs[int(i * st)] for i in range(300)]
    refE = np.stack([r[2] for r in refs]) if refs else np.zeros((0, len(allf[0][2])), np.float32)
    refP = [r[1] for r in refs]
    loose = [f for f in allf if f[1] is None]
    LE = np.stack([f[2] for f in loose]) if loose else np.zeros((0, refE.shape[1]), np.float32)
    lb = _best_people(LE, refE, refP, lambda i, pid: pid in loose[i][4])
    order = sorted(range(len(loose)), key=lambda i: -(lb[i][1] if lb[i] else 0))
    leaders, grp = [], [-1] * len(loose)
    for i in order:
        g = -1
        for l in leaders:
            if float(LE[i] @ LE[l]) >= 0.75:
                g = l
                break
        if g < 0:
            leaders.append(i)
            g = i
        grp[i] = g
    notSame = {(a, b) for a, b in db.execute("SELECT a, b FROM not_same")}
    named = {r[0] for r in db.execute("SELECT id FROM persons WHERE name IS NOT NULL")}
    allByP = {}
    for f in allf:
        if f[1] is not None:
            allByP.setdefault(f[1], []).append(f)
    tinyOut = []
    for pid, fs in allByP.items():
        if len(fs) > 5 or pid in named:
            continue
        mask = [rp != pid for rp in refP]
        rE = refE[mask] if len(refE) else refE
        rP = [rp for rp in refP if rp != pid]
        r = _best_people(np.stack([f[2] for f in fs]), rE, rP, lambda _i, qq: (min(pid, qq), max(pid, qq)) in notSame)
        votes = {}
        for x in r:
            if x:
                votes.setdefault(x[0], []).append(x[1])
        if votes:
            qq, ss = max(votes.items(), key=lambda kv: sum(kv[1]))
            tinyOut.append((pid, qq, sum(ss) / len(fs)))
    with Tx(db):
        db.execute("DELETE FROM quick_faces")
        db.execute("DELETE FROM quick_persons")
        for i, f in enumerate(loose):
            db.execute("INSERT INTO quick_faces (face_id, grp, person_id, sim) VALUES (?,?,?,?)",
                       (f[0], loose[grp[i]][0], lb[i][0] if lb[i] else None, lb[i][1] if lb[i] else None))
        db.executemany("INSERT INTO quick_persons (person_id, target, sim) VALUES (?,?,?)", tinyOut)
    log("Quick naming: %d loose faces in %d bundles, %d tiny groups with a likely match" % (len(loose), len(leaders), len(tinyOut)))
