// Pets: find cats and dogs in photos (Vision, on the thumbnails only) and group them into individual pets.
//   pets [--models DIR] [--all] [--threshold 0.xx]
// Embedding of each animal crop: MobileCLIP image model if --models works, else Vision's image feature print.
// Tables: pet_scanned(file_id), pets_seen(one row per animal found), pets(one row per individual pet; names are kept across re-grouping).
// Small crop JPEGs are written to <data>/petcrops/<pets_seen id>.jpg for the web page.
import Foundation
import Vision
import CoreImage
import ImageIO
import Accelerate

let PETS_SCHEMA = """
CREATE TABLE IF NOT EXISTS pet_scanned (file_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS pets_seen (id INTEGER PRIMARY KEY, file_id INTEGER, species TEXT, x REAL, y REAL, w REAL, h REAL, conf REAL, emb BLOB, pet_id INTEGER, locked INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS pets_seen_file ON pets_seen(file_id);
CREATE INDEX IF NOT EXISTS pets_seen_pet ON pets_seen(pet_id);
CREATE TABLE IF NOT EXISTS pets (id INTEGER PRIMARY KEY, species TEXT, name TEXT, cover INTEGER, n INTEGER);
"""

private struct PetFound { var species: String; var box: CGRect; var conf: Float; var crop: CGImage }

private func squareCrop(_ cg: CGImage, box: CGRect) -> CGImage? {
    let W = CGFloat(cg.width), H = CGFloat(cg.height)
    let cx = (box.midX) * W, cy = (box.midY) * H
    var side = max(box.width * W, box.height * H) * 1.2
    side = min(side, min(W, H))
    var x = cx - side / 2, y = cy - side / 2
    x = max(0, min(W - side, x)); y = max(0, min(H - side, y))
    return cg.cropping(to: CGRect(x: x.rounded(), y: y.rounded(), width: side.rounded(), height: side.rounded()))
}

private func detectPets(_ cg: CGImage) -> [PetFound] {
    let req = VNRecognizeAnimalsRequest()
    let hd = VNImageRequestHandler(cgImage: cg, options: [:])
    guard (try? hd.perform([req])) != nil, let obs = req.results else { return [] }
    var out: [PetFound] = []
    for o in obs {
        guard let l = o.labels.first, l.confidence >= 0.6 else { continue }
        let sp = l.identifier.lowercased()
        guard sp == "cat" || sp == "dog" else { continue }
        let b = o.boundingBox        // bottom-left origin
        guard b.width * b.height >= 0.02 else { continue }
        let tl = CGRect(x: b.minX, y: 1 - b.maxY, width: b.width, height: b.height)
        if let c = squareCrop(cg, box: tl) { out.append(PetFound(species: sp, box: tl, conf: l.confidence, crop: c)) }
    }
    return out
}

private func petFeaturePrint(_ cg: CGImage) -> [Float]? {
    let req = VNGenerateImageFeaturePrintRequest()
    let hd = VNImageRequestHandler(cgImage: cg, options: [:])
    guard (try? hd.perform([req])) != nil, let o = req.results?.first as? VNFeaturePrintObservation, o.elementType == .float else { return nil }
    var v = o.data.withUnsafeBytes { Array($0.bindMemory(to: Float.self)).prefix(o.elementCount) }.map { $0 }
    var n: Float = 0
    vDSP_svesq(v, 1, &n, vDSP_Length(v.count)); n = sqrt(n)
    guard n > 1e-9 else { return nil }
    vDSP_vsdiv(v, 1, &n, &v, 1, vDSP_Length(v.count))
    return v
}

private func floatData(_ v: [Float]) -> Data { v.withUnsafeBufferPointer { Data(buffer: $0) } }
private func floatsOf(_ d: Data) -> [Float] { d.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) } }

func runPets(_ p: Paths, models: URL?, everything: Bool, threshold: Float?) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(PETS_SCHEMA)
    let cropDir = p.data.appendingPathComponent("petcrops")
    try FileManager.default.createDirectory(at: cropDir, withIntermediateDirectories: true)
    let prog = Progress(p.data.appendingPathComponent("pets-progress.json"))
    let tStart = Date()

    if everything {
        try db.exec("DELETE FROM pet_scanned; DELETE FROM pets_seen WHERE locked=0")
    }
    var todo: [Int] = []
    try db.query("SELECT id FROM files WHERE kind='photo' AND status='ok' AND id NOT IN (SELECT file_id FROM pet_scanned) ORDER BY id") { r in todo.append(r.int(0)) }
    log("\(todo.count) photos to check for pets")

    var eng: ClipEngine? = nil
    if let m = models {
        let t = Date()
        do { eng = try ClipEngine.load(m, text: false, image: true); log("CLIP ready in \(String(format: "%.1f", Date().timeIntervalSince(t))) s") }
        catch { log("CLIP unavailable (\(error)); using Vision feature prints") }
    }

    prog.phase = "Looking for pets"; prog.total = todo.count; prog.done = 0; prog.started = Date(); prog.write(force: true)
    let t0 = Date()
    var found = 0
    let par = 2
    for chunk in stride(from: 0, to: todo.count, by: 128) {
        let part = Array(todo[chunk..<min(chunk + 128, todo.count)])
        var blobs = [Data?](repeating: nil, count: part.count)
        for (k, id) in part.enumerated() { try tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", id) { r in blobs[k] = r.blob(0) } }
        var dets = [[PetFound]](repeating: [], count: part.count)
        dets.withUnsafeMutableBufferPointer { out in
            DispatchQueue.concurrentPerform(iterations: part.count) { k in
                autoreleasepool {
                    if let d = blobs[k], let cg = ClipEngine.decode(data: d, maxPixel: 640) { out[k] = detectPets(cg) }
                }
            }
        }
        // flatten
        var flat: [(Int, PetFound)] = []
        for (k, ds) in dets.enumerated() { for d in ds { flat.append((k, d)) } }
        var vecs = [[Float]?](repeating: nil, count: flat.count)
        if let e = eng {
            var bufs = [CVPixelBuffer?](repeating: nil, count: flat.count)
            for (i, f) in flat.enumerated() { bufs[i] = e.pixelBuffer(f.1.crop) }
            let per = max(1, (flat.count + par - 1) / par)
            vecs.withUnsafeMutableBufferPointer { out in
                DispatchQueue.concurrentPerform(iterations: par) { g in
                    let lo = g * per, hi = min(flat.count, lo + per)
                    if lo >= hi { return }
                    autoreleasepool {
                        let r = e.embed(buffers: Array(bufs[lo..<hi]))
                        for (j, v) in r.enumerated() { out[lo + j] = v }
                    }
                }
            }
        } else {
            vecs.withUnsafeMutableBufferPointer { out in
                DispatchQueue.concurrentPerform(iterations: flat.count) { i in autoreleasepool { out[i] = petFeaturePrint(flat[i].1.crop) } }
            }
        }
        try db.transaction {
            for (i, f) in flat.enumerated() {
                guard let v = vecs[i] else { continue }
                let fid = part[f.0]
                let id = try db.run("INSERT INTO pets_seen (file_id, species, x, y, w, h, conf, emb) VALUES (?,?,?,?,?,?,?,?)",
                                    fid, f.1.species, Double(f.1.box.minX), Double(f.1.box.minY), Double(f.1.box.width), Double(f.1.box.height), Double(f.1.conf), floatData(v))
                // small crop for the web page
                let c = f.1.crop
                var img = c
                if c.width > 160, let ctx = CGContext(data: nil, width: 160, height: 160, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) {
                    ctx.interpolationQuality = .high
                    ctx.draw(c, in: CGRect(x: 0, y: 0, width: 160, height: 160))
                    if let s = ctx.makeImage() { img = s }
                }
                if let j = jpegData(img, quality: 0.8) { try? j.write(to: cropDir.appendingPathComponent("\(id).jpg")) }
                found += 1
            }
            for id in part { _ = try db.run("INSERT OR REPLACE INTO pet_scanned (file_id) VALUES (?)", id) }
        }
        prog.done += part.count; prog.faces = found; prog.write()
    }
    let tDetect = Date().timeIntervalSince(t0)
    log("Detection: \(found) animals in \(todo.count) photos, \(String(format: "%.1f", tDetect)) s")

    prog.phase = "Grouping pets"; prog.write(force: true)
    let tc = Date()
    try groupPets(db, threshold: threshold)
    log("Grouping took \(String(format: "%.1f", Date().timeIntervalSince(tc))) s")
    // delete orphan crops and pets_seen rows for files that no longer exist
    try db.exec("DELETE FROM pets_seen WHERE file_id NOT IN (SELECT id FROM files)")
    prog.phase = "Done"; prog.done = prog.total; prog.write(force: true, finished: true)
    log("Pets finished in \(String(format: "%.1f", Date().timeIntervalSince(tStart))) s")
}

// MARK: - grouping

private struct Seen { let id: Int; let species: String; let v: [Float]; let conf: Double; let area: Double; let petId: Int?; let locked: Bool }

/// Average-linkage agglomerative clustering. `seed[i]` >= 0 pre-merges rows with the same value (user-confirmed) and
/// forbids merging two different seeded clusters. Returns a cluster label per row.
private func agglomerate(_ vs: [[Float]], seed: [Int], thr: Float) -> [Int] {
    let n = vs.count
    guard n > 0 else { return [] }
    let dim = vs[0].count
    var flat = [Float](repeating: 0, count: n * dim)
    for i in 0..<n { for k in 0..<dim { flat[i * dim + k] = vs[i][k] } }
    var S = [Float](repeating: 0, count: n * n)
    cblas_sgemm(CblasRowMajor, CblasNoTrans, CblasTrans, Int32(n), Int32(n), Int32(dim), 1, flat, Int32(dim), flat, Int32(dim), 0, &S, Int32(n))
    var size = [Float](repeating: 1, count: n)
    var active = [Bool](repeating: true, count: n)
    var seeded = [Bool](repeating: false, count: n)
    var label = Array(0..<n)           // cluster representative per row
    func merge(_ a: Int, _ b: Int) {   // b into a
        for k in 0..<n { S[a * n + k] += S[b * n + k] }
        for k in 0..<n { S[k * n + a] = S[a * n + k] }
        size[a] += size[b]; active[b] = false; seeded[a] = seeded[a] || seeded[b]
        for i in 0..<n where label[i] == b { label[i] = a }
    }
    var firstOfSeed: [Int: Int] = [:]
    for i in 0..<n where seed[i] >= 0 {
        seeded[i] = true
        if let f = firstOfSeed[seed[i]] { merge(f, i) } else { firstOfSeed[seed[i]] = i }
    }
    func avg(_ i: Int, _ j: Int) -> Float {
        if seeded[i] && seeded[j] { return -9 }
        return S[i * n + j] / (size[i] * size[j])
    }
    var nn = [Int](repeating: -1, count: n), nv = [Float](repeating: -9, count: n)
    func recompute(_ i: Int) {
        var b = -1; var bv: Float = -9
        for j in 0..<n where j != i && active[j] { let v = avg(i, j); if v > bv { bv = v; b = j } }
        nn[i] = b; nv[i] = bv
    }
    for i in 0..<n where active[i] { recompute(i) }
    while true {
        var bi = -1; var bv: Float = -9
        for i in 0..<n where active[i] && nv[i] > bv { bv = nv[i]; bi = i }
        if bi < 0 || bv < thr { break }
        let a = bi, b = nn[bi]
        merge(a, b)
        for i in 0..<n where active[i] {
            if i == a || nn[i] == a || nn[i] == b || !active[nn[i]] { recompute(i) }
            else {
                let v = avg(i, a)
                if v > nv[i] { nv[i] = v; nn[i] = a }
            }
        }
    }
    return label
}

func groupPets(_ db: DB, threshold: Float?) throws {
    var rows: [Seen] = []
    try db.query("SELECT id, species, emb, conf, w*h, pet_id, locked FROM pets_seen WHERE emb IS NOT NULL AND NOT (locked=1 AND pet_id IS NULL)") { r in
        guard let d = r.blob(2) else { return }
        rows.append(Seen(id: r.int(0), species: r.text(1) ?? "dog", v: floatsOf(d), conf: r.double(3), area: r.double(4), petId: r.intOpt(5), locked: r.int(6) == 1))
    }
    var oldPets: [Int: (species: String, name: String?, cover: Int?)] = [:]
    try db.query("SELECT id, species, name, cover FROM pets") { r in oldPets[r.int(0)] = (r.text(1) ?? "dog", r.text(2), r.intOpt(3)) }
    var maxPet = oldPets.keys.max() ?? 0
    var assign: [Int: Int] = [:]      // pets_seen id -> pet id
    // cluster per (species, embedding size)
    var groups: [String: [Int]] = [:]
    for (i, r) in rows.enumerated() { groups["\(r.species)/\(r.v.count)", default: []].append(i) }
    for (key, idx) in groups {
        let dim = rows[idx[0]].v.count
        let thr = threshold ?? (dim == 512 ? DEFAULT_PET_THRESHOLD_CLIP : DEFAULT_PET_THRESHOLD_FP)
        let species = rows[idx[0]].species
        var seedMap: [Int: Int] = [:]
        let seed: [Int] = idx.map { i in
            if rows[i].locked, let p = rows[i].petId { return p }
            return -1
        }
        _ = seedMap; seedMap = [:]
        let lab = agglomerate(idx.map { rows[$0].v }, seed: seed, thr: thr)
        var members: [Int: [Int]] = [:]
        for (k, l) in lab.enumerated() { members[l, default: []].append(idx[k]) }
        // map clusters to old pet ids: seeded ones keep their id, others by majority overlap
        var used = Set<Int>()
        var clusterPet: [Int: Int] = [:]
        for (l, ms) in members {
            if let p = ms.compactMap({ rows[$0].locked ? rows[$0].petId : nil }).first { clusterPet[l] = p; used.insert(p) }
        }
        var cands: [(Int, Int, Int)] = []   // overlap, cluster, pet
        for (l, ms) in members where clusterPet[l] == nil {
            var cnt: [Int: Int] = [:]
            for m in ms { if let p = rows[m].petId, oldPets[p]?.species == species { cnt[p, default: 0] += 1 } }
            for (p, c) in cnt { cands.append((c, l, p)) }
        }
        cands.sort { $0.0 > $1.0 }
        for (_, l, p) in cands where clusterPet[l] == nil && !used.contains(p) { clusterPet[l] = p; used.insert(p) }
        for (l, ms) in members {
            if clusterPet[l] == nil { maxPet += 1; clusterPet[l] = maxPet; oldPets[maxPet] = (species, nil, nil) }
            for m in ms { assign[rows[m].id] = clusterPet[l]! }
        }
        _ = key
    }
    try db.transaction {
        try db.exec("UPDATE pets_seen SET pet_id=NULL WHERE locked=0 OR pet_id IS NULL")
        for (sid, pid) in assign { _ = try db.run("UPDATE pets_seen SET pet_id=? WHERE id=?", pid, sid) }
        var cover: [Int: (Int, Double)] = [:]
        var count: [Int: Int] = [:]
        for r in rows {
            guard let pid = assign[r.id] else { continue }
            count[pid, default: 0] += 1
            let score = r.conf * sqrt(r.area) * (r.locked ? 2 : 1)
            if cover[pid] == nil || score > cover[pid]!.1 { cover[pid] = (r.id, score) }
        }
        try db.exec("DELETE FROM pets")
        for (pid, n) in count {
            let old = oldPets[pid]
            var cv = cover[pid]!.0
            if let oc = old?.cover, assign[oc] == pid { cv = oc }
            _ = try db.run("INSERT INTO pets (id, species, name, cover, n) VALUES (?,?,?,?,?)", pid, old?.species ?? "dog", old?.name, cv, n)
        }
    }
    log("Grouped \(rows.count) animals into \(try db.scalarInt("SELECT count(*) FROM pets") ?? 0) pets")
}

var DEFAULT_PET_THRESHOLD_CLIP: Float = 0.80
var DEFAULT_PET_THRESHOLD_FP: Float = 0.60
