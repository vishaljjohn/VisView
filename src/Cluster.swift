// Group faces into people.
//
// 1. "Core" faces (big and sharp enough) are linked to their nearest neighbours (cosine similarity, Accelerate).
// 2. Label propagation (Chinese-whispers style) over that graph forms groups. Faces the user assigned
//    are fixed seeds and never move; a face never joins a person the user removed it from.
// 3. Groups are mapped to existing people by majority of their previous owners (so names stick across runs),
//    otherwise become new unnamed people.
// 4. Remaining small/blurry faces join a person only if they are very close to it.
// Everything is written in one transaction.
import Foundation
import Accelerate

struct FaceRec {
    let id: Int; let fileId: Int; let q: Float; let px: Int
    var person: Int?; let locked: Bool; let rejected: Set<Int>
    var t: Double = 0; var video = false
}

func loadFaces(_ db: DB) throws -> ([FaceRec], [Float], Int) {
    var recs: [FaceRec] = []; var embs: [Float] = []; var dim = 0
    try db.query("SELECT id,file_id,COALESCE(quality,0),px,person_id,locked,rejected,emb,COALESCE(t,0),(SELECT kind FROM files WHERE files.id=faces.file_id)='video' FROM faces WHERE ignored=0 AND model=? AND emb IS NOT NULL ORDER BY id", EMB_MODEL) { r in
        guard let e = r.blob(7) else { return }
        let v = embFrom(e)
        if dim == 0 { dim = v.count }
        guard v.count == dim else { return }
        var rej = Set<Int>()
        if let s = r.text(6), let d = s.data(using: .utf8), let a = try? JSONSerialization.jsonObject(with: d) as? [Int] { rej = Set(a) }
        recs.append(FaceRec(id: r.int(0), fileId: r.int(1), q: Float(r.double(2)), px: r.int(3), person: r.intOpt(4), locked: r.int(5) == 1, rejected: rej,
                            t: r.double(8), video: r.int(9) == 1))
        embs.append(contentsOf: v)
    }
    return (recs, embs, dim)
}

/// For each row of A (n x d), the k most similar rows of B (m x d) with similarity >= minSim. Blocked SGEMM.
func knn(_ A: [Float], n: Int, _ B: [Float], m: Int, dim: Int, k: Int, minSim: Float, excludeSelf: Bool) -> [[(Int, Float)]] {
    var out = [[(Int, Float)]](repeating: [], count: n)
    let block = max(64, min(2048, (256 << 20) / max(1, m * 4)))   // keep the similarity block under ~256 MB however many faces there are
    var sims = [Float](repeating: 0, count: block * m)
    var i0 = 0
    while i0 < n {
        let bn = min(block, n - i0)
        A.withUnsafeBufferPointer { ap in
            B.withUnsafeBufferPointer { bp in
                cblas_sgemm(CblasRowMajor, CblasNoTrans, CblasTrans, Int32(bn), Int32(m), Int32(dim), 1,
                            ap.baseAddress! + i0 * dim, Int32(dim), bp.baseAddress!, Int32(dim), 0, &sims, Int32(m))
            }
        }
        out.withUnsafeMutableBufferPointer { outp in
        DispatchQueue.concurrentPerform(iterations: bn) { r in
            var top: [(Int, Float)] = []
            top.reserveCapacity(k + 1)
            var worst: Float = minSim
            let base = r * m
            for j in 0..<m {
                let s = sims[base + j]
                if s < worst { continue }
                if excludeSelf && j == i0 + r { continue }
                if top.count < k {
                    top.append((j, s))
                    if top.count == k { top.sort { $0.1 > $1.1 }; worst = top[k - 1].1 }
                } else {
                    top[k - 1] = (j, s)
                    var p = k - 1
                    while p > 0 && top[p].1 > top[p - 1].1 { top.swapAt(p, p - 1); p -= 1 }
                    worst = top[k - 1].1
                }
            }
            top.sort { $0.1 > $1.1 }
            outp[i0 + r] = top
        }
        }
        i0 += bn
    }
    return out
}

struct ClusterParams {
    var linkSim: Float = 0.80        // min similarity for an edge between two core faces
    var k = 12                        // neighbours per face
    var minCoreQ: Float = 0.32        // capture quality needed to be a "core" face
    var minCorePx = 48
    var attachSim: Float = 0.82      // min similarity for a non-core face to join a person
    var minPersonFaces = 2
    var minStickyFaces = 1           // core-face groups smaller than this don't inherit their previous person
    var supportSim: Float = 0.78     // >0: a person's average face only counts if the face also matches one of their clear faces this well
    var twinSim: Float = 0.80        // a face keeps its previous person only if it resembles another face of that person this well
    var blurryQ: Float = 0.2         // faces below this capture quality (tiny/blurry video frames) need a close match
    var blurrySim: Float = 0.84      // ...to at least one clear face; a person's average alone is not enough
    var autoMerge: Float = 0.87      // people whose best face matches average above this are merged automatically
}

/// Returns a group label per core face.
func propagate(n: Int, nbrs: [[(Int, Float)]], seeds: [Int?], rejected: [Set<Int>], linkSim: Float, iterations: Int = 30) -> [Int] {
    // symmetric weighted graph
    var adj = [[(Int, Float)]](repeating: [], count: n)
    for i in 0..<n { for (j, s) in nbrs[i] where s >= linkSim { adj[i].append((j, s)); adj[j].append((i, s)) } }
    // dedupe
    for i in 0..<n {
        var best: [Int: Float] = [:]
        for (j, s) in adj[i] { best[j] = max(best[j] ?? 0, s) }
        adj[i] = best.map { ($0.key, $0.value) }
    }
    // labels: seeded faces use negative person ids so they never collide with node ids
    var label = (0..<n).map { i -> Int in if let p = seeds[i] { return -p } else { return i } }
    let fixed = seeds.map { $0 != nil }
    var order = Array(0..<n)
    var rng = SystemRandomNumberGenerator()
    for _ in 0..<iterations {
        order.shuffle(using: &rng)
        var changed = 0
        for i in order where !fixed[i] && !adj[i].isEmpty {
            var score: [Int: Float] = [:]
            for (j, s) in adj[i] {
                let w = (s - linkSim + 0.02) * (fixed[j] ? 1.5 : 1)
                score[label[j], default: 0] += w
            }
            var bestL = label[i]; var bestS: Float = -1
            for (l, s) in score where s > bestS {
                if l < 0 && rejected[i].contains(-l) { continue }
                bestS = s; bestL = l
            }
            if bestL != label[i] { label[i] = bestL; changed += 1 }
        }
        if changed == 0 { break }
    }
    return label
}

func centroid(_ idx: [Int], _ E: [Float], dim: Int) -> [Float] {
    var c = [Float](repeating: 0, count: dim)
    for i in idx { for d in 0..<dim { c[d] += E[i * dim + d] } }
    return l2norm(c)
}

func runCluster(_ p: Paths, threshold: Float?) throws {
    let (db, _) = try openDBs(p)
    let prog = Progress(p.progress); prog.phase = "Grouping faces"; prog.write(force: true)
    var P = ClusterParams()
    if let t = threshold { P.linkSim = t; P.attachSim = t + 0.02 }
    if let s = try? String(contentsOf: p.app.appendingPathComponent("settings.json"), encoding: .utf8),
       let d = s.data(using: .utf8), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
        if threshold == nil, let v = j["similarity"] as? Double { P.linkSim = Float(v); P.attachSim = Float(v) + 0.02 }
    }
    let env = ProcessInfo.processInfo.environment
    if let v = env["FG_SUPPORT"].flatMap(Float.init) { P.supportSim = v }
    if let v = env["FG_STICKY"].flatMap(Int.init) { P.minStickyFaces = v }
    if let v = env["FG_TWIN"].flatMap(Float.init) { P.twinSim = v }
    try? runFace2(p, quiet: true)   // second face print for new faces (only when the face model is installed)
    if env["FG_CLOTHES"] != "0" { prog.phase = "Reading clothes"; prog.write(force: true); try? runBodyPrints(p, quiet: true, seconds: 240); prog.phase = "Grouping faces"; prog.write(force: true) }
    log("Loading faces …")
    let (recs, EA, dimA) = try loadFaces(db)
    let n = recs.count
    if n == 0 { return }
    // Both face prints when available: similarity = (Apple + AdaFace) / 2; thresholds are mapped (fusedThreshold)
    var E = EA, dim = dimA, fused = false
    var untrusted = [Bool](repeating: false, count: n)
    if Face2.shared != nil {
        var e2: [Int: [Float]] = [:]
        try db.query("SELECT id, emb2 FROM faces WHERE ignored=0 AND model=? AND emb2 IS NOT NULL AND model2=?", EMB_MODEL, FACE2_MODEL) { r in
            if let b = r.blob(1) { e2[r.int(0)] = embFrom(b) }
        }
        let d2 = e2.values.first?.count ?? 0
        if d2 > 0 && e2.count * 100 >= n * 95 {
            fused = true; dim = dimA + d2
            // Faces too blurry to recognise all look alike to AdaFace (they gather around one "unrecognisable" point;
            // Deng et al. 2019). Its centre = the average print of the lowest-quality faces. Faces close to it keep only
            // Apple's print ([apple, 0]: against a clear face this gives about Apple's own score on the mapped scale)
            // and can't start a group.
            var ui = [Float](repeating: 0, count: d2); var nlow = 0
            for i in 0..<n where recs[i].q < 0.08 { if let v = e2[recs[i].id], v.count == d2 { for j in 0..<d2 { ui[j] += v[j] }; nlow += 1 } }
            ui = nlow >= 30 ? l2norm(ui) : []
            let h = Float(0.5).squareRoot()
            var F = [Float](repeating: 0, count: n * dim)
            var nUn = 0
            for i in 0..<n {
                var v = e2[recs[i].id]
                if let w = v, !ui.isEmpty, zip(w, ui).reduce(Float(0), { $0 + $1.0 * $1.1 }) > 0.18 { v = nil }
                if let w = v, w.count == d2 {
                    for j in 0..<dimA { F[i * dim + j] = EA[i * dimA + j] * h }
                    for j in 0..<d2 { F[i * dim + dimA + j] = w[j] * h }
                } else {
                    for j in 0..<dimA { F[i * dim + j] = EA[i * dimA + j] }
                    untrusted[i] = true; nUn += 1
                }
            }
            E = F
            log("AdaFace: \(nUn) faces too blurry to trust its print")
        }
    }
    func M(_ t: Float) -> Float { fused ? fusedThreshold(t) : t }
    log("\(n) faces, embedding dim \(dim)\(fused ? " (Apple + AdaFace prints)" : ""); link similarity \(P.linkSim)")

    // previous person, but only where the face really resembles another face of that person: a stranger that once
    // slipped into a group (and dragged its average towards a generic face) does not stay there forever
    var prev = [Int?](repeating: nil, count: n)
    do {
        var byPerson: [Int: [Int]] = [:]
        for i in 0..<n { if let pp = recs[i].person { byPerson[pp, default: []].append(i) } }
        var kept = 0, dropped = 0
        for (pp, idx) in byPerson {
            if idx.count < 2 { for i in idx where recs[i].locked { prev[i] = pp }; continue }
            var PE = [Float](); PE.reserveCapacity(idx.count * dim)
            for i in idx { PE.append(contentsOf: E[(i * dim)..<((i + 1) * dim)]) }
            let nbp = knn(PE, n: idx.count, PE, m: idx.count, dim: dim, k: 1, minSim: M(P.twinSim), excludeSelf: true)
            for (a, i) in idx.enumerated() {
                if recs[i].locked || !nbp[a].isEmpty { prev[i] = pp; kept += 1 } else { dropped += 1 }
            }
        }
        log("previous groups: \(kept) faces kept their person, \(dropped) unlike the rest of their group were let go")
    }
    let isCore = (0..<n).map { i in recs[i].locked || (recs[i].q >= P.minCoreQ && recs[i].px >= P.minCorePx && !untrusted[i]) }
    let coreIdx = (0..<n).filter { isCore[$0] }
    var CE = [Float](); CE.reserveCapacity(coreIdx.count * dim)
    for i in coreIdx { CE.append(contentsOf: E[(i * dim)..<((i + 1) * dim)]) }
    let nc = coreIdx.count
    log("\(nc) core faces; computing neighbours …")
    let t0 = Date()
    let nb = knn(CE, n: nc, CE, m: nc, dim: dim, k: P.k, minSim: M(P.linkSim), excludeSelf: true)
    log("neighbours done in \(Int(Date().timeIntervalSince(t0)))s")

    let seeds: [Int?] = coreIdx.map { recs[$0].locked ? recs[$0].person : nil }
    let rejected = coreIdx.map { recs[$0].rejected }
    let lab = propagate(n: nc, nbrs: nb, seeds: seeds, rejected: rejected, linkSim: M(P.linkSim))

    // groups of core faces
    var groups: [Int: [Int]] = [:]    // label -> indices into recs
    for (ci, l) in lab.enumerated() { groups[l, default: []].append(coreIdx[ci]) }

    // existing people
    var named = Set<Int>(), userMade = Set<Int>(), existingPeople = Set<Int>()
    try db.query("SELECT id, name, auto FROM persons") { r in
        existingPeople.insert(r.int(0))
        if r.text(1) != nil { named.insert(r.int(0)) }
        if r.int(2) == 0 { userMade.insert(r.int(0)) }
    }

    var assign = [Int?](repeating: nil, count: n)   // recs index -> person id (existing) or negative temp id
    var nextTemp = -1
    var tempMembers: [Int: [Int]] = [:]
    for (l, members) in groups {
        let locked = members.filter { recs[$0].locked }
        if l < 0 {   // group seeded by a user-assigned person
            for i in members { assign[i] = -l }
            continue
        }
        _ = locked
        // majority of previous owners (sticky identities)
        var votes: [Int: Int] = [:]
        for i in members { if let pp = prev[i], existingPeople.contains(pp) { votes[pp, default: 0] += 1 } }
        // only a real group (several clear faces linked by similarity) keeps its previous person automatically;
        // a loner must earn its place again in the attach step below, so one wrong merge doesn't stick forever
        if members.count >= P.minStickyFaces, let (pp, c) = votes.max(by: { $0.value < $1.value }), c * 2 >= members.count,
           !members.contains(where: { recs[$0].rejected.contains(pp) }) || c * 2 > members.count {
            for i in members where !recs[i].rejected.contains(pp) { assign[i] = pp }
            continue
        }
        if members.count < P.minPersonFaces { continue }
        let t = nextTemp; nextTemp -= 1
        tempMembers[t] = members
        for i in members { assign[i] = t }
    }
    // user-locked faces always keep their person, wherever propagation put them
    for i in 0..<n where recs[i].locked { assign[i] = recs[i].person }

    // centroids of every person-in-progress
    var members: [Int: [Int]] = [:]
    for i in 0..<n { if let a = assign[i] { members[a, default: []].append(i) } }
    // drop tiny unnamed groups produced by voting
    let keys = Array(members.keys)
    var C = [Float](); var ckeys: [Int] = []
    for k in keys {
        let m = members[k]!
        ckeys.append(k); C.append(contentsOf: centroid(m, E, dim: dim))
    }
    // attach everything still unassigned (non-core faces and singleton core faces) to the closest person
    let un = (0..<n).filter { assign[$0] == nil }
    if !un.isEmpty && !ckeys.isEmpty {
        var UE = [Float](); UE.reserveCapacity(un.count * dim)
        for i in un { UE.append(contentsOf: E[(i * dim)..<((i + 1) * dim)]) }
        // compare against both centroids and individual core faces (people vary a lot across years)
        let nbC = knn(UE, n: un.count, C, m: ckeys.count, dim: dim, k: 3, minSim: M(P.attachSim - 0.06), excludeSelf: false)
        let nbF = knn(UE, n: un.count, CE, m: nc, dim: dim, k: 8, minSim: P.supportSim > 0 ? M(min(P.attachSim, P.supportSim)) : M(P.attachSim), excludeSelf: false)
        var attached = 0
        for (u, i) in un.enumerated() {
            var vote: [Int: Float] = [:]
            let blurry = recs[i].q < P.blurryQ && !recs[i].locked
            var support = Set<Int>()          // people with at least one clear face that this face resembles
            for (j, s) in nbF[u] where coreIdx[j] != i {
                guard let a = assign[coreIdx[j]] else { continue }
                if s >= (blurry ? M(P.blurrySim) : M(max(P.supportSim, 0))) || (!blurry && P.supportSim <= 0) { support.insert(a) }
                if s >= (blurry ? M(P.blurrySim) : M(P.attachSim)) { vote[a, default: 0] += s }
            }
            for (j, s) in nbC[u] where s >= M(P.attachSim - 0.04) && (support.contains(ckeys[j]) || (!blurry && P.supportSim <= 0)) { vote[ckeys[j], default: 0] += s }
            if let (a, _) = vote.filter({ !($0.key > 0 && recs[i].rejected.contains($0.key)) }).max(by: { $0.value < $1.value }) {
                assign[i] = a; attached += 1
            }
        }
        log("attached \(attached) of \(un.count) remaining faces")
    }

    func frameKey(_ i: Int) -> String { "\(recs[i].fileId)|\(recs[i].t)" }
    // Same clothes in the same moment (Apple Photos' upper-body idea): a face still without a person may join one whose
    // face it resembles a little less than usual, if photos of that person taken within 3 hours show the same clothes.
    // On Google-tagged faces, face 0.70-0.80 + clothing >= 0.70 within 3 h was the same person 99-100% of the time.
    if env["FG_CLOTHES"] != "0" { try clothesPass(db, recs, E, dim, M, &assign, frameKey, P) }
    // (Tried: letting a video face join someone already found in the same video at a lower bar, as Apple/Google do
    // within a "moment". Checked by eye it added many wrong faces, because Vision's face prints are weak on small,
    // blurry video frames, so it is not done.)
    // One person per frame: two faces in the same photo (or video frame) are never the same person. Keep the face
    // that is locked or most like the rest of that person; the others are let go.
    do {
        var mem: [Int: [Int]] = [:]
        for i in 0..<n { if let a = assign[i] { mem[a, default: []].append(i) } }
        var cents: [Int: [Float]] = [:]
        var byFrame: [String: [Int]] = [:]
        for i in 0..<n where assign[i] != nil { byFrame[frameKey(i), default: []].append(i) }
        var dropped = 0
        for (_, idx) in byFrame where idx.count > 1 {
            var byP: [Int: [Int]] = [:]
            for i in idx { byP[assign[i]!, default: []].append(i) }
            for (a, dup) in byP where dup.count > 1 {
                if cents[a] == nil { cents[a] = centroid(mem[a]!, E, dim: dim) }
                let c = cents[a]!
                let keep = dup.max(by: { x, y in
                    (recs[x].locked ? 9 : 0) + cosine(Array(E[(x * dim)..<((x + 1) * dim)]), c) <
                    (recs[y].locked ? 9 : 0) + cosine(Array(E[(y * dim)..<((y + 1) * dim)]), c) })!
                for i in dup where i != keep && !recs[i].locked { assign[i] = nil; dropped += 1 }
            }
        }
        log("one person per frame: \(dropped) duplicate faces let go")
    }

    // final membership
    members = [:]
    for i in 0..<n { if let a = assign[i] { members[a, default: []].append(i) } }

    let now = Date().timeIntervalSince1970
    try db.transaction {
        var tempToReal: [Int: Int] = [:]
        // a new group whose faces mostly belonged to one existing person (not otherwise in use) keeps that person's id,
        // so covers, hidden state and "not the same person" answers stay attached
        var used = Set(members.keys.filter { $0 > 0 })
        for (k, m) in members.sorted(by: { $0.value.count > $1.value.count }) where k < 0 {
            if m.count < P.minPersonFaces { for i in m { assign[i] = nil }; continue }
            var votes: [Int: Int] = [:]
            for i in m { if let pp = prev[i], existingPeople.contains(pp) { votes[pp, default: 0] += 1 } }
            if let (pp, c) = votes.max(by: { $0.value < $1.value }), c * 2 > m.count, !used.contains(pp) {
                used.insert(pp); tempToReal[k] = pp; continue
            }
            let id = Int(try db.run("INSERT INTO persons (auto, created) VALUES (1, ?)", now))
            tempToReal[k] = id
        }
        try db.run("UPDATE faces SET person_id=NULL, sim=NULL WHERE locked=0 AND model=?", EMB_MODEL)   // only the faces this model clustered
        var final: [Int: [Int]] = [:]
        for i in 0..<n {
            guard var a = assign[i] else { continue }
            if a < 0 { guard let r = tempToReal[a] else { continue }; a = r }
            final[a, default: []].append(i)
        }
        for (pid, m) in final {
            let c = centroid(m, EA, dim: dimA)
            var bestFace = m[0]; var bestScore: Float = -9
            for i in m {
                let s = cosine(Array(EA[(i * dimA)..<((i + 1) * dimA)]), c)
                try db.run("UPDATE faces SET person_id=?, sim=? WHERE id=?", pid, s, recs[i].id)
                let score = s + 0.3 * recs[i].q + (recs[i].px > 120 ? 0.05 : 0)
                if score > bestScore { bestScore = score; bestFace = i }
            }
            let nfiles = Set(m.map { recs[$0].fileId }).count
            try db.run("UPDATE persons SET nfaces=?, nfiles=?, centroid=?, cover_face=COALESCE((SELECT cover_face FROM persons WHERE id=? AND auto=0 AND cover_face IN (SELECT id FROM faces WHERE person_id=?)), ?) WHERE id=?",
                       m.count, nfiles, embData(c), pid, pid, recs[bestFace].id, pid)
        }
        // unnamed auto people with no faces left disappear; named / user-made people are kept even if empty
        try db.exec("DELETE FROM persons WHERE id NOT IN (SELECT DISTINCT person_id FROM faces WHERE person_id IS NOT NULL) AND name IS NULL AND auto=1")
        try db.exec("UPDATE persons SET nfaces=0, nfiles=0 WHERE id NOT IN (SELECT DISTINCT person_id FROM faces WHERE person_id IS NOT NULL)")
    }
    try suggestNames(db)
    try buildReview(db, P)
    try findSplits(db, P)   // "Looks like two people?" questions (src/SplitCheck.swift)
    try runQuickNames(db, P)   // suggestions for loose faces and tiny groups (src/QuickName.swift)
    let np = try db.scalarInt("SELECT COUNT(*) FROM persons WHERE nfaces>0") ?? 0
    let nf = try db.scalarInt("SELECT COUNT(*) FROM faces WHERE person_id IS NOT NULL") ?? 0
    log("Grouping done: \(np) people, \(nf) of \(n) faces assigned")
    prog.phase = "Grouping done"; prog.write(force: true)
    _ = named; _ = userMade
}

/// Suggest names from Google Photos people tags.
/// Only photos that carry tags count as evidence. For each person we pick the tagged name that appears on most of their
/// tagged photos (share) and that lives mostly in this person (purity: e.g. the library owner is tagged in many group
/// photos, but most of their tags land in their own group). The same name may be suggested for several groups of one
/// split person; accepting it merges them.
func suggestNames(_ db: DB) throws {
    var tagged: [Int: Int] = [:]                 // person -> files with tags
    var counts: [Int: [String: Int]] = [:]       // person -> name -> files
    var weight: [String: [Int: Double]] = [:]    // name -> person -> weighted votes (1/#tags per file)
    try db.query("""
      SELECT DISTINCT f.person_id, fi.id, fi.gp_people,
             (SELECT COUNT(DISTINCT f2.person_id) FROM faces f2 WHERE f2.file_id=fi.id AND f2.person_id IS NOT NULL AND f2.t=0) AS npeople
      FROM faces f JOIN files fi ON fi.id=f.file_id
      WHERE f.person_id IS NOT NULL AND fi.gp_people IS NOT NULL AND fi.kind='photo' AND f.t=0
      """) { r in
        guard let s = r.text(2), let d = s.data(using: .utf8), let names = try? JSONSerialization.jsonObject(with: d) as? [String] else { return }
        let set = Set(names.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty })
        if set.isEmpty { return }
        // a group photo tagged with fewer names than there are people says nothing about who each face is
        // (otherwise every stranger standing next to the library owner gets the owner's name suggested)
        if set.count < r.int(3) { return }
        let pid = r.int(0)
        tagged[pid, default: 0] += 1
        for nm in set {
            counts[pid, default: [:]][nm, default: 0] += 1
            weight[nm, default: [:]][pid, default: 0] += 1.0 / Double(set.count)
        }
    }
    var nameTotal: [String: Double] = [:]
    for (nm, m) in weight { nameTotal[nm] = m.values.reduce(0, +) }
    // People you already named: a suggestion of their name must also look like them (and like nobody else you named)
    var namedC: [(String, [Float])] = []
    var cent: [Int: [Float]] = [:]
    try db.query("SELECT id, name, centroid FROM persons WHERE nfaces>0 AND centroid IS NOT NULL") { r in
        let v = embFrom(r.blob(2)!)
        cent[r.int(0)] = v
        if let nm = r.text(1) { namedC.append((nm.lowercased(), v)) }
    }
    func plausible(_ pid: Int, _ nm: String) -> Bool {
        let key = nm.lowercased()
        guard namedC.contains(where: { $0.0 == key }), let c = cent[pid] else { return true }   // not a name you gave: keep
        var bestName = "", bestSim: Float = -1, simTo: Float = -1
        for (n, v) in namedC {
            let s = cosine(c, v)
            if s > bestSim { bestSim = s; bestName = n }
            if n == key { simTo = max(simTo, s) }
        }
        return simTo >= 0.75 && bestName == key
    }
    try db.transaction {
        try db.exec("UPDATE persons SET suggested=NULL")
        for (pid, m) in counts {
            let t = Double(tagged[pid] ?? 1)
            var best: (String, Double)? = nil
            for (nm, c) in m where c >= 2 {
                let share = Double(c) / t
                let purity = (weight[nm]?[pid] ?? 0) / max(1e-9, nameTotal[nm] ?? 1)
                // the person should be clearly the most frequent tag here
                guard share >= 0.6, plausible(pid, nm) else { continue }
                let score = share * (0.3 + 0.7 * min(1, purity * 4))
                if best == nil || score > best!.1 { best = (nm, score) }
            }
            if let (nm, _) = best { try db.run("UPDATE persons SET suggested=? WHERE id=? AND name IS NULL", nm, pid) }
        }
    }
}

// Diagnostics: how well do embeddings separate people tagged in Google Photos?
func runEval(_ p: Paths) throws {
    let (db, _) = try openDBs(p)
    var labels: [String] = []; var E: [Float] = []; var dim = 0
    try db.query("""
      SELECT fi.gp_people, f.emb FROM faces f JOIN files fi ON fi.id=f.file_id
      WHERE fi.nfaces=1 AND fi.gp_people IS NOT NULL AND f.quality>=0.25 AND f.px>=48 AND f.model=?
      """, EMB_MODEL) { r in
        guard let s = r.text(0), let d = s.data(using: .utf8), let names = try? JSONSerialization.jsonObject(with: d) as? [String],
              names.count == 1, let e = r.blob(1) else { return }
        let v = embFrom(e); dim = v.count
        labels.append(names[0]); E.append(contentsOf: v)
    }
    let n = labels.count
    print("labelled faces: \(n), people: \(Set(labels).count)")
    if n < 10 { return }
    var same: [Float] = [], diff: [Float] = []
    for i in 0..<n { for j in (i + 1)..<n {
        var s: Float = 0; for d in 0..<dim { s += E[i * dim + d] * E[j * dim + d] }
        if labels[i] == labels[j] { same.append(s) } else { diff.append(s) }
    } }
    same.sort(); diff.sort()
    func pct(_ a: [Float], _ q: Double) -> Float { a.isEmpty ? .nan : a[min(a.count - 1, Int(Double(a.count) * q))] }
    print("same-person sim  p10 \(pct(same, 0.1)) p50 \(pct(same, 0.5)) p90 \(pct(same, 0.9))  (\(same.count) pairs)")
    print("diff-person sim  p50 \(pct(diff, 0.5)) p90 \(pct(diff, 0.9)) p99 \(pct(diff, 0.99)) p99.9 \(pct(diff, 0.999))  (\(diff.count) pairs)")
    for t in stride(from: Float(0.70), through: 0.92, by: 0.02) {
        let tp = same.filter { $0 >= t }.count, fp = diff.filter { $0 >= t }.count
        print(String(format: "t=%.2f  same-recall %.3f  false-match-rate %.5f  precision %.3f", t, Double(tp) / Double(max(1, same.count)),
                     Double(fp) / Double(max(1, diff.count)), Double(tp) / Double(max(1, tp + fp))))
    }
    // nearest-neighbour identification accuracy
    var correct = 0
    for i in 0..<n {
        var best = -1; var bs: Float = -2
        for j in 0..<n where j != i {
            var s: Float = 0; for d in 0..<dim { s += E[i * dim + d] * E[j * dim + d] }
            if s > bs { bs = s; best = j }
        }
        if labels[best] == labels[i] { correct += 1 }
    }
    print("1-NN accuracy: \(Double(correct) / Double(n))")
    let counts = Dictionary(grouping: labels, by: { $0 }).mapValues { $0.count }.sorted { $0.value > $1.value }
    print("top labels:", counts.prefix(10))
}


/// Questions for the "Is this the same person?" screen.
///  - pairs of people whose faces look alike (answer yes = merge)
///  - unassigned faces that are close to a person, and assigned faces that fit their person worst
func buildReview(_ db: DB, _ P: ClusterParams, allowMerge: Bool = true) throws {
    var pids: [Int] = []; var C: [Float] = []; var dim = 0
    var faceRows: [Int: [Int]] = [:]
    try db.query("SELECT id, centroid FROM persons WHERE nfaces>0 AND hidden=0 AND centroid IS NOT NULL") { r in
        let v = embFrom(r.blob(1)!); dim = v.count
        pids.append(r.int(0)); C.append(contentsOf: v)
    }
    var notSame = Set<String>()
    try db.query("SELECT a, b FROM not_same") { r in notSame.insert("\(r.int(0)),\(r.int(1))") }
    var pairs: [(Int, Int, Float)] = []
    if pids.count > 1 {
        // person-level similarity: average of the 5 best face-to-face matches between the two people
        // (robust to people who look different across poses / years, unlike a single centroid)
        var faces: [Int: [Float]] = [:]
        try db.query("SELECT person_id, emb FROM faces WHERE person_id IS NOT NULL AND model=? ORDER BY person_id, quality DESC", EMB_MODEL) { r in
            let pid = r.int(0)
            if (faceRows[pid]?.count ?? 0) >= 60 { return }     // the 60 best faces per person are enough
            faceRows[pid, default: []].append(0)
            faces[pid, default: []].append(contentsOf: embFrom(r.blob(1)!))
        }
        let cand = knn(C, n: pids.count, C, m: pids.count, dim: dim, k: 6, minSim: P.linkSim - 0.25, excludeSelf: true)
        var seen = Set<String>()
        for (i, list) in cand.enumerated() {
            for (j, _) in list {
                let a = min(pids[i], pids[j]), b = max(pids[i], pids[j])
                let key = "\(a),\(b)"
                if seen.contains(key) || notSame.contains(key) { continue }
                seen.insert(key)
                guard let fa = faces[a], let fb = faces[b] else { continue }
                let na = fa.count / dim, nb = fb.count / dim
                let best = knn(fa, n: na, fb, m: nb, dim: dim, k: 1, minSim: -1, excludeSelf: false).compactMap { $0.first?.1 }.sorted(by: >)
                let top = best.prefix(5)
                let s = top.reduce(0, +) / Float(max(1, top.count))
                if s >= P.linkSim - 0.08 { pairs.append((a, b, s)) }
            }
        }
    }
    // faces
    var faceQs: [(Int, Int, Float, String)] = []
    var un: [Int] = []; var UE: [Float] = []; var rej: [Set<Int>] = []
    try db.query("SELECT id, emb, rejected FROM faces WHERE person_id IS NULL AND ignored=0 AND model=? AND quality>=0.2 AND px>=40", EMB_MODEL) { r in
        un.append(r.int(0)); UE.append(contentsOf: embFrom(r.blob(1)!))
        var s = Set<Int>()
        if let t = r.text(2), let d = t.data(using: .utf8), let a = try? JSONSerialization.jsonObject(with: d) as? [Int] { s = Set(a) }
        rej.append(s)
    }
    if !un.isEmpty && !pids.isEmpty {
        let nb = knn(UE, n: un.count, C, m: pids.count, dim: dim, k: 3, minSim: P.attachSim - 0.2, excludeSelf: false)
        for (u, list) in nb.enumerated() {
            if let (j, s) = list.first(where: { !rej[u].contains(pids[$0.0]) }) { faceQs.append((un[u], pids[j], s, "unassigned")) }
        }
    }
    try db.query("SELECT id, person_id, sim FROM faces WHERE person_id IS NOT NULL AND locked=0 AND sim < ? ORDER BY sim LIMIT 1500", P.attachSim - 0.12) { r in
        faceQs.append((r.int(0), r.int(1), Float(r.double(2)), "verify"))
    }
    // confident pairs are merged right away (never two differently named people)
    if allowMerge {
        var names: [Int: String] = [:]
        try db.query("SELECT id, name FROM persons WHERE name IS NOT NULL") { r in names[r.int(0)] = r.text(1) }
        var size: [Int: Int] = [:]
        try db.query("SELECT id, nfaces FROM persons") { r in size[r.int(0)] = r.int(1) }
        // (Tried: also merging groups that Google tags name alike. Removed: when the library owner is tagged on most
        //  photos, strangers in group shots inherit the owner's name and got merged into them.)
        var parent: [Int: Int] = [:]
        func find(_ x: Int) -> Int { var x = x; while let p = parent[x], p != x { x = p }; return x }
        var merges = 0
        for (a, b, s) in pairs.sorted(by: { $0.2 > $1.2 }) where s >= P.autoMerge {
            let ra = find(a), rb = find(b)
            if ra == rb { continue }
            if let na = names[ra], let nb = names[rb], na != nb { continue }
            // keep the named one, else the bigger one
            let keep = names[ra] != nil ? ra : names[rb] != nil ? rb : ((size[ra] ?? 0) >= (size[rb] ?? 0) ? ra : rb)
            let drop = keep == ra ? rb : ra
            parent[drop] = keep; parent[keep] = keep
            size[keep, default: 0] += size[drop] ?? 0
            if names[keep] == nil, let n = names[drop] { names[keep] = n }
            merges += 1
        }
        if merges > 0 {
            try db.transaction {
                for (x, _) in parent where find(x) != x {
                    let keep = find(x)
                    try db.run("UPDATE faces SET person_id=? WHERE person_id=?", keep, x)
                    try db.run("UPDATE persons SET name=COALESCE(name,(SELECT name FROM persons WHERE id=?)) WHERE id=?", x, keep)
                    try db.run("DELETE FROM persons WHERE id=?", x)
                }
            }
            log("Merged \(merges) look-alike groups automatically")
            try refreshPeople(db)
            try buildReview(db, P, allowMerge: false)
            return
        }
    }
    try db.transaction {
        try db.exec("DELETE FROM person_pairs; DELETE FROM review_faces;")
        for (a, b, s) in pairs { try db.run("INSERT OR REPLACE INTO person_pairs (a,b,sim) VALUES (?,?,?)", a, b, s) }
        for (f, p, s, k) in faceQs { try db.run("INSERT OR REPLACE INTO review_faces (face_id,person_id,sim,kind) VALUES (?,?,?,?)", f, p, s, k) }
    }
    log("Review questions: \(pairs.count) possible same-person pairs, \(faceQs.count) faces to confirm")
}


/// Recompute counts, centroids, per-face similarity and covers after people changed.
func refreshPeople(_ db: DB) throws {
    var byP: [Int: [(Int, [Float], Float, Int, Int)]] = [:]   // face id, emb, quality, px, file
    try db.query("SELECT person_id, id, emb, COALESCE(quality,0), px, file_id FROM faces WHERE person_id IS NOT NULL AND model=?", EMB_MODEL) { r in
        byP[r.int(0), default: []].append((r.int(1), embFrom(r.blob(2)!), Float(r.double(3)), r.int(4), r.int(5)))
    }
    try db.transaction {
        for (pid, fs) in byP {
            let dim = fs[0].1.count
            var c = [Float](repeating: 0, count: dim)
            for f in fs { for d in 0..<dim { c[d] += f.1[d] } }
            c = l2norm(c)
            var best = fs[0].0; var bs: Float = -9
            for f in fs {
                let s = cosine(f.1, c)
                try db.run("UPDATE faces SET sim=? WHERE id=?", s, f.0)
                let sc = s + 0.3 * f.2 + (f.3 > 120 ? 0.05 : 0)
                if sc > bs { bs = sc; best = f.0 }
            }
            try db.run("UPDATE persons SET nfaces=?, nfiles=?, centroid=?, cover_face=CASE WHEN auto=0 AND cover_face IN (SELECT id FROM faces WHERE person_id=?) THEN cover_face ELSE ? END WHERE id=?",
                       fs.count, Set(fs.map { $0.4 }).count, embData(c), pid, best, pid)
        }
    }
}
