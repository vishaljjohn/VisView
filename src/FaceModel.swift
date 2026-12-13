// Optional second face print: AdaFace IR-101 (WebFace12M), trained for low-quality faces. Used only when its Core ML
// file is installed; then each face also gets this print (from its thumbnail, aligned on 5 landmarks) and grouping
// uses both prints. Off by default: in this library it didn't beat Apple's print (see docs/face-matching.md).
// Model: github.com/mk-minchul/AdaFace (MIT code); WebFace12M weights are for non-commercial use.
import Foundation
import CoreML
import Vision
import CoreImage
import ImageIO

let FACE2_MODEL = "adaface-ir101-wf12m"

func face2ModelURL() -> URL? {
    let env = ProcessInfo.processInfo.environment
    let cands = [env["FG_FACE_MODEL"], NSHomeDirectory() + "/Library/Application Support/VisView/models/adaface/adaface_ir101.mlpackage"]
    for c in cands.compactMap({ $0 }) where FileManager.default.fileExists(atPath: c) { return URL(fileURLWithPath: c) }
    return nil
}

final class Face2 {
    let model: MLModel
    let lock = NSLock()
    static let shared: Face2? = {
        guard let url = face2ModelURL() else { return nil }
        do { return try Face2(url) } catch { log("face model: \(error)"); return nil }
    }()

    init(_ pkg: URL) throws {
        let cached = pkg.deletingPathExtension().appendingPathExtension("mlmodelc")
        let fm = FileManager.default
        func compile() throws {
            let tmp = try MLModel.compileModel(at: pkg)
            try? fm.removeItem(at: cached)
            try fm.moveItem(at: tmp, to: cached)
        }
        let cfg = MLModelConfiguration(); cfg.computeUnits = .all
        if !fm.fileExists(atPath: cached.path) { try compile() }
        do { model = try MLModel(contentsOf: cached, configuration: cfg) }
        catch { try compile(); model = try MLModel(contentsOf: cached, configuration: cfg) }
    }

    func embed(_ img: CGImage) -> [Float]? {
        guard let fv = try? MLFeatureValue(cgImage: img, pixelsWide: 112, pixelsHigh: 112, pixelFormatType: kCVPixelFormatType_32BGRA, options: nil),
              let inp = try? MLDictionaryFeatureProvider(dictionary: ["image": fv]) else { return nil }
        lock.lock(); defer { lock.unlock() }
        guard let out = try? model.prediction(from: inp), let a = out.featureValue(for: "embedding")?.multiArrayValue else { return nil }
        var v = [Float](repeating: 0, count: a.count)
        for i in 0..<a.count { v[i] = a[i].floatValue }
        return l2norm(v)
    }
}

private let ARC_T: [CGPoint] = [CGPoint(x: 38.2946, y: 51.6963), CGPoint(x: 73.5318, y: 51.5014), CGPoint(x: 56.0252, y: 71.7366),
                                CGPoint(x: 41.5493, y: 92.3655), CGPoint(x: 70.7299, y: 92.2041)]

/// Least-squares similarity transform (scale, rotation, shift) taking `src` points onto `dst`.
func similarityFit(_ src: [CGPoint], _ dst: [CGPoint]) -> CGAffineTransform {
    let n = CGFloat(src.count)
    let sx = src.reduce(0) { $0 + $1.x } / n, sy = src.reduce(0) { $0 + $1.y } / n
    let dx = dst.reduce(0) { $0 + $1.x } / n, dy = dst.reduce(0) { $0 + $1.y } / n
    var A: CGFloat = 0, B: CGFloat = 0, S: CGFloat = 0
    for (p, q) in zip(src, dst) {
        let px = p.x - sx, py = p.y - sy, qx = q.x - dx, qy = q.y - dy
        A += px * qx + py * qy; B += px * qy - py * qx; S += px * px + py * py
    }
    let a = A / max(S, 1e-6), b = B / max(S, 1e-6)
    return CGAffineTransform(a: a, b: b, c: -b, d: a, tx: dx - (a * sx - b * sy), ty: dy - (b * sx + a * sy))
}

/// 112x112 aligned face from a stored face thumbnail (FACE_THUMB px, face centred at 1/1.7 of the side).
func alignFaceThumb(_ cg: CGImage) -> CGImage? {
    let W = CGFloat(cg.width), H = CGFloat(cg.height)
    let req = VNDetectFaceLandmarksRequest()
    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
    var pts: [CGPoint]? = nil
    func off(_ o: VNFaceObservation) -> CGFloat { hypot(o.boundingBox.midX - 0.5, o.boundingBox.midY - 0.5) }
    if let f = (req.results ?? []).min(by: { off($0) < off($1) }), off(f) < 0.25, let lm = f.landmarks,
       let le = lm.leftEye, let re = lm.rightEye, let nose = lm.nose, let lips = lm.outerLips {
        func P(_ r: VNFaceLandmarkRegion2D) -> [CGPoint] { r.pointsInImage(imageSize: CGSize(width: W, height: H)).map { CGPoint(x: $0.x, y: H - $0.y) } }
        func mean(_ q: [CGPoint]) -> CGPoint { CGPoint(x: q.map { $0.x }.reduce(0, +) / CGFloat(q.count), y: q.map { $0.y }.reduce(0, +) / CGFloat(q.count)) }
        let e = [mean(P(le)), mean(P(re))].sorted { $0.x < $1.x }
        let np = P(nose), tip = np.max(by: { $0.y < $1.y })!
        let lp = P(lips)
        pts = [e[0], e[1], CGPoint(x: mean(np).x, y: (mean(np).y + tip.y) / 2), lp.min(by: { $0.x < $1.x })!, lp.max(by: { $0.x < $1.x })!]
    }
    if pts == nil {   // no landmarks (very blurry): use the thumbnail's own geometry
        let s = W / 1.7, cx = W / 2, cy = H / 2 + s * 0.08
        pts = ARC_T.map { CGPoint(x: cx + ($0.x - 56) / 112 * s * 1.15, y: cy + ($0.y - 64) / 112 * s * 1.15) }
    }
    let m = similarityFit(pts!, ARC_T)
    let flipIn = CGAffineTransform(a: 1, b: 0, c: 0, d: -1, tx: 0, ty: H)
    let flipOut = CGAffineTransform(a: 1, b: 0, c: 0, d: -1, tx: 0, ty: 112)
    let img = CIImage(cgImage: cg).clampedToExtent().transformed(by: flipIn.concatenating(m).concatenating(flipOut))
        .cropped(to: CGRect(x: 0, y: 0, width: 112, height: 112))
    return ciContext.createCGImage(img, from: img.extent, format: .RGBA8, colorSpace: sRGB)
}

func face2FromThumb(_ jpg: Data) -> [Float]? {
    guard let f2 = Face2.shared, let src = CGImageSourceCreateWithData(jpg as CFData, nil),
          let cg = CGImageSourceCreateImageAtIndex(src, 0, nil), let al = alignFaceThumb(cg) else { return nil }
    return f2.embed(al)
}

/// `faceprints2`: compute the second face print for every face that has a thumbnail but no print yet (quick: no photos are read).
func runFace2(_ p: Paths, quiet: Bool = false) throws {
    guard Face2.shared != nil else { if !quiet { log("faceprints2: face model not installed") }; return }
    let (db, _) = try openDBs(p)
    var todo: [Int] = []
    try db.query("SELECT f.id FROM faces f JOIN face_thumbs t ON t.face_id=f.id WHERE f.emb2 IS NULL OR COALESCE(f.model2,'')<>?", FACE2_MODEL) { r in todo.append(r.int(0)) }
    if todo.isEmpty { return }
    log("faceprints2: \(todo.count) faces")
    var done = 0
    for (k, id) in todo.enumerated() {
        try autoreleasepool {
            var jpg: Data? = nil
            try db.query("SELECT jpg FROM face_thumbs WHERE face_id=?", id) { r in jpg = r.blob(0) }
            if let j = jpg, let e = face2FromThumb(j) {
                _ = try db.run("UPDATE faces SET emb2=?, model2=? WHERE id=?", embData(e), FACE2_MODEL, id); done += 1
            }
        }
        if (k + 1) % 2000 == 0 { log("faceprints2: \(k + 1)/\(todo.count)") }
    }
    log("faceprints2: done, \(done) faces")
}

/// Grouping thresholds are tuned for Apple's print. With both prints, similarity = (Apple + AdaFace) / 2; this maps an
/// Apple threshold to the combined score with the same false-match rate (measured on Google-tagged faces).
private let FUSED_MAP: [(Float, Float)] = [(0.0, 0.0), (0.70, 0.42), (0.74, 0.456), (0.76, 0.4815), (0.78, 0.5127), (0.80, 0.5509),
                                            (0.82, 0.5882), (0.84, 0.6489), (0.86, 0.6766), (0.88, 0.705), (0.90, 0.735), (1.0, 1.0)]
func fusedThreshold(_ t: Float) -> Float {
    if t <= FUSED_MAP[0].0 { return t }
    for i in 1..<FUSED_MAP.count where t <= FUSED_MAP[i].0 {
        let (a0, b0) = FUSED_MAP[i - 1], (a1, b1) = FUSED_MAP[i]
        return b0 + (t - a0) / (a1 - a0) * (b1 - b0)
    }
    return t
}
