// Nudity check on every grid thumbnail, on this Mac: Marqo/nsfw-image-detection-384 (Apache-2.0, ViT-tiny, 11 MB; long
// pictures as up to 3 square crops) → score; photos scoring ≥ 0.5 also go through AdamCodd/vit-base-nsfw-detector
// (Apache-2.0, ViT-base, 8-bit, 83 MB) → score2. Either alone flags masks, feet and skin close-ups; plugins/sensitive.py
// hides photos where both agree and asks the user to review them. Models in models/ (docs/hidden-photos.md).
import Foundation
import CoreML
import ImageIO
import Vision

let SENSITIVE_SCHEMA = "CREATE TABLE IF NOT EXISTS file_sensitive (file_id INTEGER PRIMARY KEY, sig INTEGER, score REAL, score2 REAL)"
let SENSITIVE_STAGE2: Double = 0.5

func sensitiveModel(_ name: String = "nsfw", env key: String = "FG_SENSITIVE_MODEL") -> MLModel? {
    let env = ProcessInfo.processInfo.environment
    let exe = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath().deletingLastPathComponent()
    let cands: [String?] = [env[key], exe.appendingPathComponent("../models/\(name).mlpackage").standardized.path]
    guard let pkg = cands.compactMap({ $0 }).first(where: { FileManager.default.fileExists(atPath: $0) }) else { return nil }
    // compiled once into Application Support (the app bundle stays untouched)
    let fm = FileManager.default
    let dir = URL(fileURLWithPath: NSHomeDirectory() + "/Library/Application Support/VisView/models/sensitive")
    try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
    let mtime = ((try? fm.attributesOfItem(atPath: pkg + "/Manifest.json"))?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
    let cached = dir.appendingPathComponent("\(name)_\(Int(mtime)).mlmodelc")
    do {
        if !fm.fileExists(atPath: cached.path) {
            let tmp = try MLModel.compileModel(at: URL(fileURLWithPath: pkg))
            try? fm.removeItem(at: cached)
            try fm.moveItem(at: tmp, to: cached)
        }
        let cfg = MLModelConfiguration(); cfg.computeUnits = .all
        return try MLModel(contentsOf: cached, configuration: cfg)
    } catch { log("nudity model \(name): \(error)"); return nil }
}

/// square crops covering the image: 1 for near-square pictures, else start / middle / end along the long side
func squareCrops(_ jpg: Data) -> [CGImage] {
    guard let src = CGImageSourceCreateWithData(jpg as CFData, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return [] }
    let w = img.width, h = img.height, s = min(w, h)
    if s == 0 { return [] }
    if Double(max(w, h)) / Double(s) < 1.25 { return [img] }
    let long = max(w, h) - s
    return [0, long / 2, long].compactMap { o in img.cropping(to: w > h ? CGRect(x: o, y: 0, width: s, height: s) : CGRect(x: 0, y: o, width: s, height: s)) }
}

func runSensitive(_ p: Paths, everything: Bool = false) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(SENSITIVE_SCHEMA)
    _ = try? db.exec("ALTER TABLE file_sensitive ADD COLUMN score2 REAL")
    var have: [Int: Int] = [:]   // (a candidate without its second score is done again)
    if !everything { try db.query("SELECT file_id, sig FROM file_sensitive WHERE NOT (score >= ? AND score2 IS NULL)", SENSITIVE_STAGE2) { r in have[r.int(0)] = r.int(1) } }
    var todo: [(id: Int, sig: Int)] = []   // redone whenever the file is re-analysed (its thumbnail is remade then)
    try db.query("SELECT id, CAST(COALESCE(scanned_at, 0) AS INTEGER) FROM files WHERE status='ok'") { r in
        if have[r.int(0)] != r.int(1) { todo.append((r.int(0), r.int(1))) }
    }
    log("\(todo.count) photos for the nudity check")
    if todo.isEmpty { return }
    guard let model = sensitiveModel() else { log("nudity check skipped: no model"); return }
    let model2 = sensitiveModel("nsfw2", env: "FG_SENSITIVE_MODEL2")
    if model2 == nil { log("nudity check: second model missing, only first scores kept") }
    let prog = Progress(p.progress)
    prog.phase = "Checking for sensitive photos"; prog.total = todo.count; prog.done = 0; prog.started = Date(); prog.write(force: true)
    let t0 = Date()
    for chunk in stride(from: 0, to: todo.count, by: 256) {
        let part = Array(todo[chunk..<min(chunk + 256, todo.count)])
        var blobs = [Data?](repeating: nil, count: part.count)
        for (k, t) in part.enumerated() { try tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", t.id) { r in blobs[k] = r.blob(0) } }
        var crops = [[CGImage]](repeating: [], count: part.count)
        crops.withUnsafeMutableBufferPointer { out in
            DispatchQueue.concurrentPerform(iterations: part.count) { k in autoreleasepool { if let d = blobs[k] { out[k] = squareCrops(d) } } }
        }
        var owner: [Int] = [], inputs: [MLFeatureProvider] = []
        for (k, cs) in crops.enumerated() {
            for c in cs {
                if let fv = try? MLFeatureValue(cgImage: c, pixelsWide: 384, pixelsHigh: 384, pixelFormatType: kCVPixelFormatType_32BGRA, options: nil),
                   let fp = try? MLDictionaryFeatureProvider(dictionary: ["image": fv]) { owner.append(k); inputs.append(fp) }
            }
        }
        var score = [Double?](repeating: nil, count: part.count)
        if !inputs.isEmpty, let res = try? model.predictions(from: MLArrayBatchProvider(array: inputs), options: MLPredictionOptions()) {
            for i in 0..<res.count {
                guard let a = res.features(at: i).featureValue(for: "probs")?.multiArrayValue, a.count >= 2 else { continue }
                score[owner[i]] = max(score[owner[i]] ?? 0, a[0].doubleValue)   // [NSFW, SFW]
            }
        }
        // second opinion on the few that might be sensitive: the whole thumbnail, squashed to 384x384 (as it was trained)
        var score2 = [Double?](repeating: nil, count: part.count)
        if let m2 = model2 {
            let opt: [MLFeatureValue.ImageOption: Any] = [.cropAndScale: VNImageCropAndScaleOption.scaleFill.rawValue]
            for k in 0..<part.count where (score[k] ?? 0) >= SENSITIVE_STAGE2 {
                guard let d = blobs[k], let src = CGImageSourceCreateWithData(d as CFData, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil),
                      let fv = try? MLFeatureValue(cgImage: img, pixelsWide: 384, pixelsHigh: 384, pixelFormatType: kCVPixelFormatType_32BGRA, options: opt),
                      let out = try? m2.prediction(from: MLDictionaryFeatureProvider(dictionary: ["image": fv])),
                      let a = out.featureValue(for: "probs")?.multiArrayValue, a.count >= 2 else { continue }
                score2[k] = a[1].doubleValue   // [sfw, nsfw]
            }
        }
        try db.transaction {
            for (k, t) in part.enumerated() {
                _ = try db.run("INSERT OR REPLACE INTO file_sensitive (file_id, sig, score, score2) VALUES (?,?,?,?)", t.id, t.sig, score[k], score2[k])
            }
        }
        prog.done += part.count; prog.write()
    }
    prog.write(force: true)
    try db.exec("DELETE FROM file_sensitive WHERE file_id NOT IN (SELECT id FROM files)")
    log("Nudity check finished: \(todo.count) photos in \(String(format: "%.0f", Date().timeIntervalSince(t0))) s")
}
