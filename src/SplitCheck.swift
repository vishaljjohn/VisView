// "Looks like two people?": find people groups that mix two people (runs after every regroup, any library).
// Each person's clear faces are split in two (2-means); halves with almost no grouping-strength links between them are
// flagged in person_splits. The app asks; only the user splits. "Same person" answers (answers.kind='split') are asked
// again only after the group grows by half. Why and how it was checked: docs/face-matching.md.
import Foundation
import Accelerate

let SPLIT_SCHEMA = "CREATE TABLE IF NOT EXISTS person_splits (person_id INTEGER PRIMARY KEY, score REAL, a TEXT, b TEXT, nfaces INTEGER)"
let SPLIT_MAX_LINKS: Float = 0.01    // at most 1 in 100 cross pairs may match at grouping strength
let SPLIT_MIN_APART: Float = 0.5     // at least half the clear faces have no grouping-strength match in the other half

/// Spherical 2-means; rows of X are L2-normalised. Returns labels and the two centres.
func twoMeans(_ X: [Float], n: Int, dim: Int) -> ([Int], [[Float]]) {
    func row(_ i: Int) -> ArraySlice<Float> { X[(i * dim)..<((i + 1) * dim)] }
    func dot(_ a: ArraySlice<Float>, _ b: [Float]) -> Float { var s: Float = 0; for (x, y) in zip(a, b) { s += x * y }; return s }
    var best: (Float, [Int], [[Float]])? = nil
    for seed in 0..<6 {
        let i0 = (seed * n) / 6
        let c0 = Array(row(i0))
        var i1 = 0; var lo: Float = 9
        for i in 0..<n { let s = dot(row(i), c0); if s < lo { lo = s; i1 = i } }   // farthest face from the start
        var C = [c0, Array(row(i1))]
        var a = [Int](repeating: 0, count: n)
        for _ in 0..<25 {
            var changed = false
            for i in 0..<n {
                let k = dot(row(i), C[0]) >= dot(row(i), C[1]) ? 0 : 1
                if k != a[i] { a[i] = k; changed = true }
            }
            var S = [[Float]](repeating: [Float](repeating: 0, count: dim), count: 2)
            for i in 0..<n { let r = row(i); for d in 0..<dim { S[a[i]][d] += r[r.startIndex + d] } }
            if S[0].allSatisfy({ $0 == 0 }) || S[1].allSatisfy({ $0 == 0 }) { break }
            C = S.map(l2norm)
            if !changed { break }
        }
        var fit: Float = 0
        for i in 0..<n { fit += max(dot(row(i), C[0]), dot(row(i), C[1])) }
        if best == nil || fit > best!.0 { best = (fit, a, C) }
    }
    return (best!.1, best!.2)
}

func findSplits(_ db: DB, _ P: ClusterParams) throws {
    try db.exec(SPLIT_SCHEMA)
    var said: [Int: Int] = [:]   // person -> group size when the user said "same person"
    try db.query("SELECT a, MAX(b) FROM answers WHERE kind='split' AND answer='no' GROUP BY a") { r in said[r.int(0)] = r.int(1) }
    var by: [Int: [(id: Int, e: [Float], core: Bool, locked: Bool)]] = [:]
    try db.query("""
        SELECT f.person_id, f.id, f.emb, f.locked, COALESCE(f.quality,0), COALESCE(f.px,0) FROM faces f JOIN files fi ON fi.id=f.file_id
        WHERE f.person_id IS NOT NULL AND f.ignored=0 AND f.model=? AND f.emb IS NOT NULL AND fi.status='ok'
        """, EMB_MODEL) { r in
        let locked = r.int(3) == 1
        let core = locked || (Float(r.double(4)) >= P.minCoreQ && r.int(5) >= P.minCorePx)
        by[r.int(0), default: []].append((r.int(1), l2norm(embFrom(r.blob(2)!)), core, locked))
    }
    var found: [(Int, Float, [Int], [Int], Int)] = []
    for (pid, fs) in by {
        if let n0 = said[pid], fs.count * 2 < n0 * 3 { continue }
        var core = fs.filter { $0.core }
        if core.count < 8 { continue }
        if core.count > 2500 { let step = Double(core.count) / 2500; core = (0..<2500).map { core[Int(Double($0) * step)] } }
        let dim = core[0].e.count, n = core.count
        guard core.allSatisfy({ $0.e.count == dim }) else { continue }
        var X = [Float](); X.reserveCapacity(n * dim)
        for f in core { X.append(contentsOf: f.e) }
        let (lab, C) = twoMeans(X, n: n, dim: dim)
        let ia = (0..<n).filter { lab[$0] == 0 }, ib = (0..<n).filter { lab[$0] == 1 }
        if min(ia.count, ib.count) < 3 { continue }
        // the user confirmed faces on both sides: they already said these are one person
        if ia.contains(where: { core[$0].locked }) && ib.contains(where: { core[$0].locked }) { continue }
        var XA = [Float](), XB = [Float]()
        for i in ia { XA.append(contentsOf: core[i].e) }
        for i in ib { XB.append(contentsOf: core[i].e) }
        var S = [Float](repeating: 0, count: ia.count * ib.count)
        cblas_sgemm(CblasRowMajor, CblasNoTrans, CblasTrans, Int32(ia.count), Int32(ib.count), Int32(dim), 1, XA, Int32(dim), XB, Int32(dim), 0, &S, Int32(ib.count))
        var links = 0
        var bestA = [Float](repeating: -1, count: ia.count), bestB = [Float](repeating: -1, count: ib.count)
        for i in 0..<ia.count {
            for j in 0..<ib.count {
                let s = S[i * ib.count + j]
                if s >= P.linkSim { links += 1 }
                if s > bestA[i] { bestA[i] = s }
                if s > bestB[j] { bestB[j] = s }
            }
        }
        let linkFrac = Float(links) / Float(S.count)
        let apart = Float(bestA.filter { $0 < P.linkSim }.count + bestB.filter { $0 < P.linkSim }.count) / Float(n)
        guard linkFrac <= SPLIT_MAX_LINKS && apart >= SPLIT_MIN_APART else { continue }
        // every face of the person (blurry ones too) goes with the nearer half; locked faces stay where the user put them
        var A: [Int] = [], B: [Int] = []
        for f in fs {
            if f.locked { A.append(f.id); continue }
            if cosine(f.e, C[0]) >= cosine(f.e, C[1]) { A.append(f.id) } else { B.append(f.id) }
        }
        if B.count > A.count && !fs.contains(where: { $0.locked }) { swap(&A, &B) }
        if B.count < 3 { continue }
        found.append((pid, linkFrac, A, B, fs.count))
    }
    func js(_ a: [Int]) -> String { "[" + a.map(String.init).joined(separator: ",") + "]" }
    try db.transaction {
        try db.exec("DELETE FROM person_splits")
        for (pid, s, a, b, n) in found { try db.run("INSERT INTO person_splits (person_id,score,a,b,nfaces) VALUES (?,?,?,?,?)", pid, s, js(a), js(b), n) }
    }
    log("Mixed-group check: \(found.count) people look like two people")
}
