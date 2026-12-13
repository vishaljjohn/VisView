// Quick naming: suggestions for faces that are in no group (mostly blurry / video faces) and for tiny groups (≤ 5 faces),
// so the user can name many at once. A face's score for a person = mean of its 3 best matches among that person's clear
// faces (people change across years, so an average face alone is too strict). Loose faces that look alike are bundled.
// Runs after every regroup. Tables: quick_faces, quick_persons. `quicknames --eval` prints accuracy by score on faces
// whose person is known (leave-one-out). Why and how it was checked: docs/face-matching.md.
import Foundation
import Accelerate

let QUICK_SCHEMA = """
CREATE TABLE IF NOT EXISTS quick_faces (face_id INTEGER PRIMARY KEY, grp INTEGER, person_id INTEGER, sim REAL);
CREATE TABLE IF NOT EXISTS quick_persons (person_id INTEGER PRIMARY KEY, target INTEGER, sim REAL);
"""
let QUICK_BUNDLE_SIM: Float = 0.75   // loose faces this alike are offered together
let QUICK_TINY = 5

private struct QF { let id: Int; let pid: Int?; let e: [Float]; let core: Bool; let rej: Set<Int> }

/// best person for each query row: mean of the top-3 similarities to each person's reference faces
private func bestPeople(_ Q: [[Float]], refs: [QF], dim: Int, skip: (Int, Int) -> Bool) -> [(Int, Float)?] {
    let R = refs.count
    if R == 0 || Q.isEmpty { return Array(repeating: nil, count: Q.count) }
    var RM = [Float](); RM.reserveCapacity(R * dim)
    for r in refs { RM.append(contentsOf: r.e) }
    var out = [(Int, Float)?](repeating: nil, count: Q.count)
    let chunk = 400
    for c0 in stride(from: 0, to: Q.count, by: chunk) {
        let n = min(chunk, Q.count - c0)
        var QM = [Float](); QM.reserveCapacity(n * dim)
        for i in 0..<n { QM.append(contentsOf: Q[c0 + i]) }
        var S = [Float](repeating: 0, count: n * R)
        cblas_sgemm(CblasRowMajor, CblasNoTrans, CblasTrans, Int32(n), Int32(R), Int32(dim), 1, QM, Int32(dim), RM, Int32(dim), 0, &S, Int32(R))
        for i in 0..<n {
            var top: [Int: [Float]] = [:]
            for j in 0..<R {
                let s = S[i * R + j]
                guard s > 0.45, let pid = refs[j].pid, !skip(c0 + i, pid) else { continue }
                var t = top[pid, default: []]
                if t.count < 3 { t.append(s); t.sort(by: >) } else if s > t[2] { t[2] = s; t.sort(by: >) }
                top[pid] = t
            }
            var best: (Int, Float)? = nil
            for (pid, t) in top {
                let m = t.reduce(0, +) / 3   // fewer than 3 matches count as weaker
                if best == nil || m > best!.1 { best = (pid, m) }
            }
            out[c0 + i] = best
        }
    }
    return out
}

func runQuickNames(_ db: DB, _ P: ClusterParams, eval: Bool = false) throws {
    try db.exec(QUICK_SCHEMA)
    var hidden = Set<Int>()
    try db.query("SELECT id FROM persons WHERE hidden=1") { r in hidden.insert(r.int(0)) }
    var all: [QF] = []
    try db.query("""
        SELECT f.id, f.person_id, f.emb, f.locked, COALESCE(f.quality,0), COALESCE(f.px,0), f.rejected FROM faces f JOIN files fi ON fi.id=f.file_id
        WHERE f.ignored=0 AND f.model=? AND f.emb IS NOT NULL AND fi.status='ok'
        """, EMB_MODEL) { r in
        let pid = r.intOpt(1)
        if let p = pid, hidden.contains(p) { return }
        let core = r.int(3) == 1 || (Float(r.double(4)) >= P.minCoreQ && r.int(5) >= P.minCorePx)
        var rej = Set<Int>()
        if let t = r.text(6), let d = t.data(using: .utf8), let a = try? JSONSerialization.jsonObject(with: d) as? [Int] { rej = Set(a) }
        all.append(QF(id: r.int(0), pid: pid, e: l2norm(embFrom(r.blob(2)!)), core: core, rej: rej))
    }
    guard let dim = all.first?.e.count else { return }
    all = all.filter { $0.e.count == dim }
    // reference faces: each person's clear faces (at most 300, spread over the list)
    var byP: [Int: [QF]] = [:]
    for f in all where f.pid != nil && f.core { byP[f.pid!, default: []].append(f) }
    var refs: [QF] = []
    for (_, fs) in byP {
        if fs.count <= 300 { refs += fs } else { let st = Double(fs.count) / 300; refs += (0..<300).map { fs[Int(Double($0) * st)] } }
    }
    if eval { try quickEval(all, refs: refs, dim: dim); return }

    // 1. loose faces
    let loose = all.filter { $0.pid == nil }
    let lb = bestPeople(loose.map { $0.e }, refs: refs, dim: dim) { i, pid in loose[i].rej.contains(pid) }
    // bundle look-alikes: clearest first, each joins the first bundle whose leader it matches
    let order = loose.indices.sorted { (lb[$0]?.1 ?? 0) > (lb[$1]?.1 ?? 0) }
    var leaders: [Int] = [], grp = [Int](repeating: -1, count: loose.count)
    for i in order {
        var g = -1
        for l in leaders where cosine(loose[i].e, loose[l].e) >= QUICK_BUNDLE_SIM { g = l; break }
        if g < 0 { leaders.append(i); g = i }
        grp[i] = g
    }
    // 2. tiny groups: the person their faces most look like (not one the user said is different)
    var notSame = Set<[Int]>()
    try db.query("SELECT a, b FROM not_same") { r in notSame.insert([r.int(0), r.int(1)]) }
    var allByP: [Int: [QF]] = [:]
    for f in all where f.pid != nil { allByP[f.pid!, default: []].append(f) }
    var named = Set<Int>()
    try db.query("SELECT id FROM persons WHERE name IS NOT NULL") { r in named.insert(r.int(0)) }
    let tiny = allByP.filter { $0.value.count <= QUICK_TINY && !named.contains($0.key) }
    var tinyOut: [(Int, Int, Float)] = []
    for (pid, fs) in tiny {
        let refsOther = refs.filter { $0.pid != pid }
        let r = bestPeople(fs.map { $0.e }, refs: refsOther, dim: dim) { _, q in notSame.contains([min(pid, q), max(pid, q)]) }
        var votes: [Int: [Float]] = [:]
        for x in r { if let (q, s) = x { votes[q, default: []].append(s) } }
        if let (q, ss) = votes.max(by: { $0.value.reduce(0, +) < $1.value.reduce(0, +) }) {
            tinyOut.append((pid, q, ss.reduce(0, +) / Float(fs.count)))
        }
    }
    try db.transaction {
        try db.exec("DELETE FROM quick_faces"); try db.exec("DELETE FROM quick_persons")
        for (i, f) in loose.enumerated() {
            _ = try db.run("INSERT INTO quick_faces (face_id, grp, person_id, sim) VALUES (?,?,?,?)", f.id, loose[grp[i]].id, lb[i]?.0, lb[i].map { Double($0.1) })
        }
        for (p, q, s) in tinyOut { _ = try db.run("INSERT INTO quick_persons (person_id, target, sim) VALUES (?,?,?)", p, q, Double(s)) }
    }
    log("Quick naming: \(loose.count) loose faces in \(leaders.count) bundles, \(tinyOut.count) tiny groups with a likely match")
}

/// leave-one-out: how often the best suggestion is right, by score (faces whose person is known, not clear core faces)
private func quickEval(_ all: [QF], refs: [QF], dim: Int) throws {
    let test = all.filter { $0.pid != nil && !$0.core }
    let pick = stride(from: 0, to: test.count, by: max(1, test.count / 3000)).map { test[$0] }
    let ids = refs.map { $0.id }
    _ = ids
    let r = bestPeople(pick.map { $0.e }, refs: refs, dim: dim) { _, _ in false }
    var buckets: [Int: (Int, Int)] = [:]
    for (i, x) in r.enumerated() {
        guard let (p, s) = x else { continue }
        let b = Int(s * 20)   // 0.05 steps
        var v = buckets[b, default: (0, 0)]; v.0 += 1; if p == pick[i].pid { v.1 += 1 }; buckets[b] = v
    }
    for b in buckets.keys.sorted() {
        let (n, ok) = buckets[b]!
        print(String(format: "score %.2f–%.2f: %4d faces, %3.0f%% right", Double(b) / 20, Double(b + 1) / 20, n, 100 * Double(ok) / Double(n)))
    }
}
