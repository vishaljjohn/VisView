// Clothing / upper-body print, used like Apple Photos does: two faces taken close together in time (same "moment") whose
// clothes look the same are more likely the same person, so grouping may accept a slightly weaker face match for them.
// The print comes from a crop below each face (head to about the waist) run through OSNet-AIN x1.0, a person
// re-identification model (github.com/KaiyangZhou/deep-person-reid, MIT; MSMT17 weights), converted to Core ML (4.6 MB, in models/).
import Foundation
import CoreML
import CoreImage
import Accelerate

let BODY_MODEL = "osnet-ain-x1-msmt17"

final class BodyNet {
    let model: MLModel
    let lock = NSLock()
    static let shared: BodyNet? = {
        let env = ProcessInfo.processInfo.environment
        let exe = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath().deletingLastPathComponent()
        let cands: [String?] = [env["FG_BODY_MODEL"], exe.appendingPathComponent("../models/osnet_ain.mlpackage").standardized.path]
        guard let pkg = cands.compactMap({ $0 }).first(where: { FileManager.default.fileExists(atPath: $0) }) else { return nil }
        do { return try BodyNet(URL(fileURLWithPath: pkg)) } catch { log("body model: \(error)"); return nil }
    }()

    init(_ pkg: URL) throws {
        // compile once into Application Support (the app bundle stays untouched)
        let fm = FileManager.default
        let dir = URL(fileURLWithPath: NSHomeDirectory() + "/Library/Application Support/VisView/models/body")
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        let mtime = ((try? fm.attributesOfItem(atPath: pkg.appendingPathComponent("Manifest.json").path))?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        let cached = dir.appendingPathComponent("osnet_ain_\(Int(mtime)).mlmodelc")
        let cfg = MLModelConfiguration(); cfg.computeUnits = .all
        if !fm.fileExists(atPath: cached.path) {
            let tmp = try MLModel.compileModel(at: pkg)
            try? fm.removeItem(at: cached)
            try fm.moveItem(at: tmp, to: cached)
        }
        model = try MLModel(contentsOf: cached, configuration: cfg)
    }

    func embed(_ img: CGImage) -> [Float]? {
        guard let fv = try? MLFeatureValue(cgImage: img, pixelsWide: 128, pixelsHigh: 256, pixelFormatType: kCVPixelFormatType_32BGRA, options: nil),
              let inp = try? MLDictionaryFeatureProvider(dictionary: ["image": fv]) else { return nil }
        lock.lock(); defer { lock.unlock() }
        guard let out = try? model.prediction(from: inp), let a = out.featureValue(for: "embedding")?.multiArrayValue else { return nil }
        var v = [Float](repeating: 0, count: a.count)
        for i in 0..<a.count { v[i] = a[i].floatValue }
        return l2norm(v)
    }
}

/// 128x256 crop from just above the face down to about the waist (face box normalized, top-left origin).
/// nil when too little of the body is in the frame (close-ups): there are no clothes to compare.
func bodyCrop(_ img: CGImage, box: CGRect) -> CGImage? {
    let W = CGFloat(img.width), H = CGFloat(img.height)
    let fw = box.width * W, fh = box.height * H
    guard fw >= 16 else { return nil }
    let cx = box.midX * W, top = box.minY * H - fh * 0.25
    let ch = fh * 5.5, cw = ch / 2
    let visibleBelow = min(H, top + ch) - box.maxY * H
    guard visibleBelow >= fh * 1.6 else { return nil }
    // CoreImage is bottom-left origin
    let r = CGRect(x: cx - cw / 2, y: H - (top + ch), width: cw, height: ch)
    let gray = CIImage(color: CIColor(red: 0.5, green: 0.5, blue: 0.5)).cropped(to: r)
    let ci = CIImage(cgImage: img).cropped(to: r).composited(over: gray)
        .transformed(by: CGAffineTransform(translationX: -r.minX, y: -r.minY))
        .transformed(by: CGAffineTransform(scaleX: 128 / cw, y: 256 / ch))
    return ciContext.createCGImage(ci, from: CGRect(x: 0, y: 0, width: 128, height: 256), format: .RGBA8, colorSpace: sRGB)
}

/// `bodyprints [limit]`: clothing print for every face that has none yet (reads each photo / video once).
/// Grouping calls it with a time limit, so an existing library fills in over a few regroups without a long wait.
func runBodyPrints(_ p: Paths, limit: Int? = nil, quiet: Bool = false, seconds: Double? = nil) throws {
    guard let net = BodyNet.shared else { if !quiet { log("bodyprints: model not found") }; return }
    let (db, _) = try openDBs(p)
    struct F { let id: Int; let t: Double; let box: CGRect }
    var byFile: [(String, String, [F])] = []; var idx: [Int: Int] = [:]
    try db.query("""
      SELECT fa.id, fa.file_id, COALESCE(fa.t,0), fa.x, fa.y, fa.w, fa.h, fi.path, fi.kind
      FROM faces fa JOIN files fi ON fi.id=fa.file_id
      WHERE fi.status='ok' AND fa.ignored=0 AND (fa.body_model IS NULL OR fa.body_model<>?) ORDER BY fa.file_id
      """, BODY_MODEL) { r in
        let fid = r.int(1)
        let f = F(id: r.int(0), t: r.double(2), box: CGRect(x: r.double(3), y: r.double(4), width: r.double(5), height: r.double(6)))
        if let i = idx[fid] { byFile[i].2.append(f) } else { idx[fid] = byFile.count; byFile.append((r.text(7)!, r.text(8)!, [f])) }
    }
    if byFile.isEmpty { return }
    let total = byFile.reduce(0) { $0 + $1.2.count }
    log("bodyprints: \(total) faces in \(byFile.count) files")
    var done = 0, n = 0
    let start = Date()
    _ = try db.run("BEGIN")
    for (rel, kind, faces) in byFile {
        if let l = limit, n >= l { break }
        if let s = seconds, Date().timeIntervalSince(start) > s { log("bodyprints: time's up, the rest next time"); break }
        n += 1
        try autoreleasepool {
            let url = p.photos.appendingPathComponent(rel)
            var frames: [(Double, CGImage)] = []
            if kind == "photo" { if let (img, _) = loadImage(url: url, maxPixel: 1600) { frames = [(0, toSRGB(img))] } }
            else if let v = try? readVideo(url: url, maxPixel: 1280) { frames = v.frames }
            for f in faces {
                var e: [Float]? = nil
                if let img = frames.min(by: { abs($0.0 - f.t) < abs($1.0 - f.t) })?.1, let c = bodyCrop(img, box: f.box) { e = net.embed(c) }
                if let e = e { _ = try db.run("UPDATE faces SET body=?, body_model=? WHERE id=?", embData(e), BODY_MODEL, f.id); done += 1 }
                else { _ = try db.run("UPDATE faces SET body=NULL, body_model=? WHERE id=?", BODY_MODEL, f.id) }
            }
        }
        if n % 500 == 0 { _ = try db.run("COMMIT"); _ = try db.run("BEGIN"); log("bodyprints: \(n)/\(byFile.count) files, \(done) prints") }
    }
    _ = try db.run("COMMIT")
    log("bodyprints: done, \(done) clothing prints")
}

// ---------------------------------------------------------------------------------------------------- grouping

let CLOTHES_HOURS = 3.0
let CLOTHES_SIM: Float = ProcessInfo.processInfo.environment["FG_CLOTHES_SIM"].flatMap(Float.init) ?? 0.72        // clothing print similarity
let CLOTHES_FACE: Float = ProcessInfo.processInfo.environment["FG_CLOTHES_FACE"].flatMap(Float.init) ?? 0.72      // face similarity (Apple scale; normal attach needs ~0.82)

/// Faces with no person yet join one if, within CLOTHES_HOURS, a face of that person looks somewhat alike and wears the
/// same clothes. Two rounds, so a newly matched face can vouch for the next photo of the same moment.
func clothesPass(_ db: DB, _ recs: [FaceRec], _ E: [Float], _ dim: Int, _ M: (Float) -> Float,
                 _ assign: inout [Int?], _ frameKey: (Int) -> String, _ P: ClusterParams) throws {
    var body: [Int: [Float]] = [:]
    try db.query("SELECT id, body FROM faces WHERE ignored=0 AND body IS NOT NULL AND body_model=?", BODY_MODEL) { r in
        if let b = r.blob(1) { body[r.int(0)] = embFrom(b) }
    }
    if body.count < 50 { return }
    var taken: [Int: Double] = [:]
    try db.query("SELECT id, taken FROM files WHERE taken IS NOT NULL") { r in taken[r.int(0)] = r.double(1) }
    let n = recs.count
    let idx = (0..<n).filter { body[recs[$0].id] != nil && taken[recs[$0].fileId] != nil }
        .sorted { taken[recs[$0].fileId]! < taken[recs[$1].fileId]! }
    let tt = idx.map { taken[recs[$0].fileId]! }
    func dot(_ a: ArraySlice<Float>, _ b: ArraySlice<Float>) -> Float { var s: Float = 0; vDSP_dotpr(Array(a), 1, Array(b), 1, &s, vDSP_Length(a.count)); return s }
    var total = 0
    for round in 0..<2 {
        var add: [(Int, Int)] = []
        var lo = 0
        // only faces the face print can't judge well (blurry, small or turned away): a clear face that matched no one
        // was already compared properly, and letting clothes overrule that joined look-alikes in similar shirts
        for (k, i) in idx.enumerated() where assign[i] == nil && !recs[i].locked && (recs[i].q < P.minCoreQ || recs[i].px < P.minCorePx) {
            while tt[lo] < tt[k] - CLOTHES_HOURS * 3600 { lo += 1 }
            let bi = body[recs[i].id]!, ei = E[(i * dim)..<((i + 1) * dim)]
            var vote: [Int: Float] = [:]
            var kk = lo
            while kk < idx.count && tt[kk] <= tt[k] + CLOTHES_HOURS * 3600 {
                let j = idx[kk]; kk += 1
                guard j != i, let a = assign[j], frameKey(j) != frameKey(i) else { continue }
                if a > 0 && recs[i].rejected.contains(a) { continue }
                let fs = dot(ei, E[(j * dim)..<((j + 1) * dim)])
                guard fs >= M(CLOTHES_FACE) else { continue }
                var bs: Float = 0; vDSP_dotpr(bi, 1, body[recs[j].id]!, 1, &bs, vDSP_Length(bi.count))
                if bs >= CLOTHES_SIM { vote[a, default: 0] += fs + bs }
            }
            // only when the moment points to one person
            if vote.count == 1, let (a, _) = vote.first { add.append((i, a)) }
        }
        // the face itself must agree: of everyone, the chosen person's average face is the closest one to it
        if !add.isEmpty {
            var mem: [Int: [Int]] = [:]
            for i in 0..<n { if let a = assign[i] { mem[a, default: []].append(i) } }
            let keys = Array(mem.keys)
            var C = [Float](); C.reserveCapacity(keys.count * dim)
            for k in keys { C.append(contentsOf: centroid(mem[k]!, E, dim: dim)) }
            var UE = [Float](); UE.reserveCapacity(add.count * dim)
            for (i, _) in add { UE.append(contentsOf: E[(i * dim)..<((i + 1) * dim)]) }
            let best = knn(UE, n: add.count, C, m: keys.count, dim: dim, k: 1, minSim: -1, excludeSelf: false)
            let before = add.count
            add = add.enumerated().filter { u, x in best[u].first.map { keys[$0.0] == x.1 } ?? false }.map { $0.1 }
            if before != add.count { log("same clothes: \(before - add.count) faces closer to someone else, skipped") }
        }
        // one person per frame still holds: don't add a face to a person already in that frame
        var inFrame = Set<String>()
        for i in 0..<n { if let a = assign[i] { inFrame.insert("\(a)@\(frameKey(i))") } }
        var added = 0
        for (i, a) in add where !inFrame.contains("\(a)@\(frameKey(i))") { assign[i] = a; inFrame.insert("\(a)@\(frameKey(i))"); added += 1 }
        total += added
        log("same clothes, round \(round + 1): \(added) faces joined a person")
        if added == 0 { break }
    }
    _ = total
}
