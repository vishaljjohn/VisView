// "More like this": an image fingerprint (Vision feature print, 768 numbers) for every photo, made from the grid
// thumbnails in thumbs.sqlite, so the photos are never re-read. `similar <fileId>` prints the closest photos as JSON.
import Foundation
import Vision
import Accelerate

let FEATURE_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_features (file_id INTEGER PRIMARY KEY, sig INTEGER, fp BLOB);
"""

func featurePrint(_ jpg: Data) -> [Float]? {
    let h = VNImageRequestHandler(data: jpg, options: [:])
    let r = VNGenerateImageFeaturePrintRequest()
    guard (try? h.perform([r])) != nil, let o = r.results?.first, o.elementType == .float else { return nil }
    var v = o.data.withUnsafeBytes { Array($0.bindMemory(to: Float.self).prefix(o.elementCount)) }
    var n: Float = 0
    vDSP_svesq(v, 1, &n, vDSP_Length(v.count)); n = sqrt(n)
    guard n > 0 else { return nil }
    vDSP_vsdiv(v, 1, &n, &v, 1, vDSP_Length(v.count))
    return v
}

func runFeatures(_ p: Paths, everything: Bool = false) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(FEATURE_SCHEMA)
    var have: [Int: Int] = [:]
    if !everything { try db.query("SELECT file_id, sig FROM file_features") { r in have[r.int(0)] = r.int(1) } }
    // the thumbnail is remade whenever a file is re-analysed, so the analysis time says when to redo the fingerprint
    struct T { let id: Int; let sig: Int }
    var todo: [T] = []
    try db.query("SELECT id, CAST(COALESCE(scanned_at, 0) AS INTEGER) FROM files WHERE status='ok'") { r in
        let id = r.int(0), sig = r.int(1)
        if have[id] != sig { todo.append(T(id: id, sig: sig)) }
    }
    log("\(todo.count) photos to fingerprint for “More like this”")
    if todo.isEmpty { return }
    let prog = Progress(p.progress)
    prog.phase = "Fingerprinting photos"; prog.total = todo.count; prog.done = 0; prog.started = Date(); prog.write(force: true)
    let t0 = Date()
    for chunk in stride(from: 0, to: todo.count, by: 400) {
        let part = Array(todo[chunk..<min(chunk + 400, todo.count)])
        var blobs = [Data?](repeating: nil, count: part.count)
        for (k, t) in part.enumerated() {
            try tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", t.id) { r in blobs[k] = r.blob(0) }
        }
        var fps = [[Float]?](repeating: nil, count: part.count)
        fps.withUnsafeMutableBufferPointer { out in
            DispatchQueue.concurrentPerform(iterations: part.count) { k in
                autoreleasepool { if let d = blobs[k] { out[k] = featurePrint(d) } }
            }
        }
        try db.transaction {
            for (k, t) in part.enumerated() {
                if let v = fps[k] {
                    let d = v.withUnsafeBufferPointer { Data(buffer: $0) }
                    _ = try db.run("INSERT OR REPLACE INTO file_features (file_id, sig, fp) VALUES (?,?,?)", t.id, t.sig, d)
                } else {
                    _ = try db.run("INSERT OR REPLACE INTO file_features (file_id, sig, fp) VALUES (?,?,NULL)", t.id, t.sig)
                }
            }
        }
        prog.done += part.count; prog.write()
    }
    prog.write(force: true)
    try db.exec("DELETE FROM file_features WHERE file_id NOT IN (SELECT id FROM files)")
    log("Fingerprints finished: \(todo.count) photos in \(String(format: "%.0f", Date().timeIntervalSince(t0))) s")
}

/// similar <fileId> [count] : the most similar photos, best first, as JSON [[id, similarity], …]
func runSimilar(_ p: Paths, fileId: Int, count: Int) throws {
    let db = try DB(path: p.db.path)
    var ids: [Int] = []
    var mat: [Float] = []
    var dim = 0
    var q: [Float]? = nil
    try db.query("SELECT file_id, fp FROM file_features WHERE fp IS NOT NULL AND file_id IN (SELECT id FROM files WHERE status='ok')") { r in
        guard let d = r.blob(1) else { return }
        let v = d.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
        if dim == 0 { dim = v.count }
        guard v.count == dim else { return }
        let id = r.int(0)
        if id == fileId { q = v }
        ids.append(id); mat.append(contentsOf: v)
    }
    guard let qv = q, dim > 0 else { print("[]"); return }
    var sims = [Float](repeating: 0, count: ids.count)
    cblas_sgemv(CblasRowMajor, CblasNoTrans, Int32(ids.count), Int32(dim), 1, mat, Int32(dim), qv, 1, 0, &sims, 1)
    let order = sims.indices.filter { ids[$0] != fileId }.sorted { sims[$0] > sims[$1] }.prefix(count)
    let out = order.map { "[\(ids[$0]),\(String(format: "%.4f", sims[$0]))]" }.joined(separator: ",")
    print("[\(out)]")
}
