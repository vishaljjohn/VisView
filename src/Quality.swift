// Clean up helpers (thumbnails only, photos are never touched):
//   quality : aesthetics score (Vision, macOS 15+) + sharpness for each photo -> file_quality
//   moments : groups of similar shots taken close together, with the best one -> similar_groups
import Foundation
import Vision
import ImageIO
import CoreGraphics

let QUALITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_quality (file_id INTEGER PRIMARY KEY, score REAL, utility INTEGER, sharp REAL);
CREATE TABLE IF NOT EXISTS similar_groups (file_id INTEGER PRIMARY KEY, grp INTEGER, best INTEGER);
"""

/// Variance of a 3x3 Laplacian on a grayscale copy (high = sharp).
private func sharpness(_ cg: CGImage) -> Double? {
    let w = cg.width, h = cg.height
    guard w >= 8, h >= 8 else { return nil }
    var px = [UInt8](repeating: 0, count: w * h)
    let ok = px.withUnsafeMutableBytes { p -> Bool in
        guard let ctx = CGContext(data: p.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w,
                                  space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h)); return true
    }
    guard ok else { return nil }
    var sum = 0.0, sum2 = 0.0
    var n = 0.0
    for y in 1..<(h - 1) {
        let r = y * w
        for x in 1..<(w - 1) {
            let i = r + x
            let l = Double(4 * Int(px[i]) - Int(px[i - 1]) - Int(px[i + 1]) - Int(px[i - w]) - Int(px[i + w]))
            sum += l; sum2 += l * l; n += 1
        }
    }
    let m = sum / n
    return sum2 / n - m * m
}

private func aesthetics(_ cg: CGImage) -> (Double, Int)? {
    if #available(macOS 15.0, *) {
        let req = VNCalculateImageAestheticsScoresRequest()
        let hd = VNImageRequestHandler(cgImage: cg, options: [:])
        guard (try? hd.perform([req])) != nil, let o = req.results?.first else { return nil }
        return (Double(o.overallScore), o.isUtility ? 1 : 0)
    }
    return nil
}

func runQuality(_ p: Paths, everything: Bool) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(QUALITY_SCHEMA)
    var have = Set<Int>()
    if !everything { try db.query("SELECT file_id FROM file_quality") { r in have.insert(r.int(0)) } }
    var todo: [Int] = []
    try db.query("SELECT id FROM files WHERE kind='photo' AND status='ok'") { r in if !have.contains(r.int(0)) { todo.append(r.int(0)) } }
    log("\(todo.count) photos to check for quality")
    let prog = Progress(p.progress)
    prog.phase = "Checking photo quality"; prog.total = todo.count; prog.done = 0; prog.started = Date(); prog.write(force: true)
    let t0 = Date()
    for chunk in stride(from: 0, to: todo.count, by: 128) {
        let part = Array(todo[chunk..<min(chunk + 128, todo.count)])
        var blobs = [Data?](repeating: nil, count: part.count)
        for (k, id) in part.enumerated() { try tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", id) { r in blobs[k] = r.blob(0) } }
        var res = [(Double?, Int?, Double?)](repeating: (nil, nil, nil), count: part.count)
        res.withUnsafeMutableBufferPointer { out in
            DispatchQueue.concurrentPerform(iterations: part.count) { k in
                autoreleasepool {
                    guard let d = blobs[k], let cg = ClipEngine.decode(data: d, maxPixel: 512) else { return }
                    let a = aesthetics(cg)
                    out[k] = (a?.0, a?.1, sharpness(cg))
                }
            }
        }
        try db.transaction {
            for (k, id) in part.enumerated() {
                _ = try db.run("INSERT OR REPLACE INTO file_quality (file_id, score, utility, sharp) VALUES (?,?,?,?)", id, res[k].0, res[k].1, res[k].2)
            }
        }
        prog.done += part.count; prog.write()
    }
    prog.write(force: true)
    try db.exec("DELETE FROM file_quality WHERE file_id NOT IN (SELECT id FROM files)")
    log("Quality finished: \(todo.count) photos in \(String(format: "%.1f", Date().timeIntervalSince(t0))) s")
}

func runMoments(_ p: Paths) throws {
    let (db, _) = try openDBs(p)
    try db.exec(QUALITY_SCHEMA)
    struct P { var id: Int; var taken: Double; var v: [Float]; var area: Int; var score: Double; var sharp: Double
               var nf = 0; var fmin = 0.0; var favg = 0.0 }
    var ps: [P] = []
    // Vision's face capture quality per face (blur, lighting, eyes/expression, pose, occlusion): "does everyone look good"
    var faceQ: [Int: (Int, Double, Double)] = [:]
    try db.query("SELECT file_id, COUNT(*), MIN(quality), AVG(quality) FROM faces WHERE ignored=0 AND quality IS NOT NULL AND px>=40 GROUP BY file_id") { r in
        faceQ[r.int(0)] = (r.int(1), r.double(2), r.double(3))
    }
    try db.query("""
        SELECT f.id, f.taken, c.v, COALESCE(f.width,0)*COALESCE(f.height,0), q.score, q.sharp FROM files f
        JOIN file_clip c ON c.file_id=f.id LEFT JOIN file_quality q ON q.file_id=f.id
        WHERE f.kind='photo' AND f.status='ok' AND f.taken IS NOT NULL AND c.v IS NOT NULL ORDER BY f.taken, f.id
        """) { r in
        guard let d = r.blob(2), d.count == 2048 else { return }
        let v = d.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
        var pp = P(id: r.int(0), taken: r.double(1), v: v, area: r.int(3), score: r.doubleOpt(4) ?? 0, sharp: r.doubleOpt(5) ?? 0)
        if let f = faceQ[pp.id] { pp.nf = f.0; pp.fmin = f.1; pp.favg = f.2 }
        ps.append(pp)
    }
    let n = ps.count
    var parent = Array(0..<n)
    func find(_ x: Int) -> Int { var x = x; while parent[x] != x { parent[x] = parent[parent[x]]; x = parent[x] }; return x }
    for i in 0..<n {
        var j = i + 1
        while j < n && j <= i + 60 && ps[j].taken - ps[i].taken <= 600 {
            var dot: Float = 0
            ps[i].v.withUnsafeBufferPointer { a in ps[j].v.withUnsafeBufferPointer { b in for k in 0..<512 { dot += a[k] * b[k] } } }
            if dot >= 0.94 { let a = find(i), b = find(j); if a != b { parent[a] = b } }
            j += 1
        }
    }
    var comps: [Int: [Int]] = [:]
    for i in 0..<n { comps[find(i), default: []].append(i) }
    // groups of >= 2, split on time (largest gap) if above 60
    var groups: [[Int]] = []
    func split(_ g: [Int]) {
        if g.count <= 60 { groups.append(g); return }
        var cut = 1, gap = -1.0
        for k in 1..<g.count where ps[g[k]].taken - ps[g[k - 1]].taken > gap && k >= 2 && g.count - k >= 2 { gap = ps[g[k]].taken - ps[g[k - 1]].taken; cut = k }
        split(Array(g[..<cut])); split(Array(g[cut...]))
    }
    for (_, g) in comps where g.count >= 2 { split(g.sorted()) }
    var rows: [(Int, Int, Int)] = []
    var extra = 0
    for (gi, g) in groups.enumerated() {
        // Best shot = how good the photo looks (Vision aesthetics) + sharpness, and for photos of people mostly whether
        // EVERYONE looks good: face capture quality of the worst and the average face, and nobody missing from the frame.
        let ls = g.map { log(max(ps[$0].sharp, 0) + 1) }
        let lo = ls.min()!, hi = ls.max()!
        let maxNf = g.map { ps[$0].nf }.max() ?? 0
        let fq = g.map { i -> Double in
            let p = ps[i]; guard maxNf > 0, p.nf > 0 else { return 0 }
            let worst = p.nf < maxNf ? 0 : p.fmin   // someone turned away / out of frame counts as the worst face
            return 0.5 * worst + 0.5 * p.favg * Double(p.nf) / Double(maxNf)
        }
        let flo = fq.min() ?? 0, fhi = fq.max() ?? 0
        var best = g[0], bs = -1e9, ba = -1
        for (k, i) in g.enumerated() {
            var s = ps[i].score + 0.25 * (hi > lo ? (ls[k] - lo) / (hi - lo) : 0)
            if maxNf > 0 && fhi > flo { s += 0.6 * (fq[k] - flo) / (fhi - flo) }
            if s > bs + 1e-9 || (abs(s - bs) <= 1e-9 && ps[i].area > ba) { best = i; bs = s; ba = ps[i].area }
        }
        for i in g { rows.append((ps[i].id, gi + 1, i == best ? 1 : 0)) }
        extra += g.count - 1
    }
    try db.transaction {
        try db.exec("DELETE FROM similar_groups")
        for r in rows { _ = try db.run("INSERT INTO similar_groups (file_id, grp, best) VALUES (?,?,?)", r.0, r.1, r.2) }
    }
    log("Moments: \(groups.count) groups of similar shots, \(extra) extra photos (from \(n) photos)")
}
