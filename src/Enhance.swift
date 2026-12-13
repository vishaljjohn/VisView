// Enhance: open-source models that run on this Mac with Core ML (downloaded only when the user installs them).
//   enhance faces <src.jpg> <out.jpg> <mask.png>     restore blurry faces (GFPGAN, Apache-2.0); prints {"faces":n}
//   enhance upscale <src> <out.jpg> <2|4>              enlarge with Real-ESRGAN x4 (BSD-3); prints {"w":..,"h":..}
//   enhance colorize <src> <out.jpg>                   colour a black-and-white photo (DDColor Tiny, Apache-2.0)
//   enhance erase <crop.png> <mask.png> <out.png>      fill the masked part (LaMa, Apache-2.0); `enhance serve` = resident
// Models (Core ML, huggingface.co/mlboydaisuke): FG_ENHANCE_MODELS or ~/Library/Application Support/VisView/models/enhance/
import Foundation
import CoreML
import CoreImage
import Vision
import ImageIO

func enhanceDir() -> URL {
    if let e = ProcessInfo.processInfo.environment["FG_ENHANCE_MODELS"] { return URL(fileURLWithPath: e) }
    return URL(fileURLWithPath: NSHomeDirectory() + "/Library/Application Support/VisView/models/enhance")
}

/// Load a .mlpackage, compiling it once next to itself (<name>.mlmodelc).
func loadCoreMLPackage(_ pkg: URL, units: MLComputeUnits = .all) throws -> MLModel {
    let cached = pkg.deletingPathExtension().appendingPathExtension("mlmodelc")
    let fm = FileManager.default
    func compile() throws {
        guard fm.fileExists(atPath: pkg.path) else { throw DBError(description: "missing \(pkg.lastPathComponent)") }
        let tmp = try MLModel.compileModel(at: pkg)
        try? fm.removeItem(at: cached)
        try fm.moveItem(at: tmp, to: cached)
    }
    let cfg = MLModelConfiguration(); cfg.computeUnits = units
    if !fm.fileExists(atPath: cached.path) { try compile() }
    do { return try MLModel(contentsOf: cached, configuration: cfg) }
    catch { try compile(); return try MLModel(contentsOf: cached, configuration: cfg) }
}

/// Enhance models stay loaded for the life of the process (`enhance serve` reuses them across requests).
private var loadedModels: [String: MLModel] = [:]
func enhanceModel(_ name: String, units: MLComputeUnits = .all) throws -> MLModel {
    if let m = loadedModels[name] { return m }
    let m = try loadCoreMLPackage(enhanceDir().appendingPathComponent(name + ".mlpackage"), units: units)
    loadedModels[name] = m
    return m
}

/// Run an image -> image model on a 512x512 CIImage (already cropped to 0,0,512,512).
private func runImageModel(_ m: MLModel, input: String, _ img: CIImage, side: Int) -> CIImage? {
    guard let cg = ciContext.createCGImage(img, from: CGRect(x: 0, y: 0, width: side, height: side), format: .RGBA8, colorSpace: sRGB),
          let fv = try? MLFeatureValue(cgImage: cg, pixelsWide: side, pixelsHigh: side, pixelFormatType: kCVPixelFormatType_32BGRA, options: nil),
          let inp = try? MLDictionaryFeatureProvider(dictionary: [input: fv]),
          let out = try? m.prediction(from: inp),
          let name = m.modelDescription.outputDescriptionsByName.keys.first,
          let buf = out.featureValue(for: name)?.imageBufferValue else { return nil }
    return CIImage(cvPixelBuffer: buf)
}

private func loadSRGB(_ url: URL, maxPixel: Int = 12000) throws -> CGImage {
    guard let (img, _) = loadImage(url: url, maxPixel: maxPixel) else { throw DBError(description: "cannot read image") }
    return toSRGB(img)
}

private func writeJPEG(_ ci: CIImage, _ rect: CGRect, to url: URL) throws {
    guard let cg = ciContext.createCGImage(ci, from: rect, format: .RGBA8, colorSpace: sRGB), let d = jpegData(cg, quality: 0.95) else {
        throw DBError(description: "cannot write image") }
    try d.write(to: url)
}

// ---------------------------------------------------------------------------------------------------- faces

/// FFHQ 512 px layout used by GFPGAN (facexlib): eyes, nose tip, mouth corners.
private let FFHQ_512: [CGPoint] = [CGPoint(x: 192.98138, y: 239.94708), CGPoint(x: 318.90277, y: 240.1936), CGPoint(x: 256.63416, y: 314.01935),
                                   CGPoint(x: 201.26117, y: 371.41043), CGPoint(x: 313.08905, y: 371.15118)]

/// Five landmarks (top-left pixel coordinates) of a Vision face, or nil.
func fiveLandmarks(_ f: VNFaceObservation, width W: CGFloat, height H: CGFloat) -> [CGPoint]? {
    guard let lm = f.landmarks, let le = lm.leftEye, let re = lm.rightEye, let nose = lm.nose, let lips = lm.outerLips else { return nil }
    func P(_ r: VNFaceLandmarkRegion2D) -> [CGPoint] { r.pointsInImage(imageSize: CGSize(width: W, height: H)).map { CGPoint(x: $0.x, y: H - $0.y) } }
    func mean(_ q: [CGPoint]) -> CGPoint { CGPoint(x: q.map { $0.x }.reduce(0, +) / CGFloat(q.count), y: q.map { $0.y }.reduce(0, +) / CGFloat(q.count)) }
    let e = [mean(P(le)), mean(P(re))].sorted { $0.x < $1.x }
    let np = P(nose), lp = P(lips)
    guard !np.isEmpty, !lp.isEmpty else { return nil }
    let tip = np.max(by: { $0.y < $1.y })!
    return [e[0], e[1], CGPoint(x: mean(np).x, y: (mean(np).y + tip.y) / 2), lp.min(by: { $0.x < $1.x })!, lp.max(by: { $0.x < $1.x })!]
}

func runEnhanceFaces(src: URL, out: URL, maskOut: URL) throws {
    // the Neural Engine's 16-bit maths overflows in this model (flat brown faces); the GPU gets it right
    let model = try enhanceModel("GFPGAN", units: .cpuAndGPU)
    let input = model.modelDescription.inputDescriptionsByName.keys.first ?? "x_1"
    let cg = try loadSRGB(src)
    let W = CGFloat(cg.width), H = CGFloat(cg.height)
    let req = VNDetectFaceLandmarksRequest()
    try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
    let srcCI = CIImage(cgImage: cg)
    let extent = srcCI.extent
    var result = srcCI
    var mask = CIImage(color: .black).cropped(to: extent)
    // soft oval over the face in the 512 layout (forehead to chin), feathered so the restored face blends in
    let oval = CIFilter(name: "CIRadialGradient", parameters: [
        "inputCenter": CIVector(x: 256, y: 512 - 280), "inputRadius0": 150, "inputRadius1": 235,
        "inputColor0": CIColor.white, "inputColor1": CIColor.black])!.outputImage!
        .transformed(by: CGAffineTransform(translationX: -256, y: -(512 - 280)).concatenating(CGAffineTransform(scaleX: 0.92, y: 1.12))
            .concatenating(CGAffineTransform(translationX: 256, y: 512 - 280)))
        .cropped(to: CGRect(x: 0, y: 0, width: 512, height: 512))
    var n = 0
    let flipSrc = CGAffineTransform(a: 1, b: 0, c: 0, d: -1, tx: 0, ty: H)      // CI (bottom-left) <-> top-left pixels
    let flip512 = CGAffineTransform(a: 1, b: 0, c: 0, d: -1, tx: 0, ty: 512)
    for f in (req.results ?? []) {
        let side = min(f.boundingBox.width * W, f.boundingBox.height * H)
        guard side >= 20, let pts = fiveLandmarks(f, width: W, height: H) else { continue }
        let m = similarityFit(pts, FFHQ_512)                      // top-left src -> top-left 512
        let toFace = flipSrc.concatenating(m).concatenating(flip512)  // CI src -> CI 512
        let crop = srcCI.clampedToExtent().transformed(by: toFace).cropped(to: CGRect(x: 0, y: 0, width: 512, height: 512))
        guard let restored = runImageModel(model, input: input, crop, side: 512) else { continue }
        let back = toFace.inverted()
        let rBack = restored.transformed(by: back).cropped(to: extent)
        let mBack = oval.transformed(by: back).cropped(to: extent)
        result = rBack.applyingFilter("CIBlendWithMask", parameters: [kCIInputBackgroundImageKey: result, kCIInputMaskImageKey: mBack]).cropped(to: extent)
        mask = mBack.applyingFilter("CIMaximumCompositing", parameters: [kCIInputBackgroundImageKey: mask]).cropped(to: extent)
        n += 1
    }
    try writeJPEG(result, extent, to: out)
    writeMaskPNG(mask, width: cg.width, height: cg.height, to: maskOut)
    print("{\"faces\":\(n)}")
}

// ---------------------------------------------------------------------------------------------------- upscale

let UPSCALE_MAX_OUT = 8192   // longest side of an enlarged copy

func runEnhanceUpscale(src: URL, out: URL, scale: Int) throws {
    let model = try enhanceModel("RealESRGAN_x4")
    let input = model.modelDescription.inputDescriptionsByName.keys.first ?? "input"
    let cg = try loadSRGB(src)
    let W = cg.width, H = cg.height
    let s = scale >= 4 ? 4 : 2
    guard max(W, H) * s <= UPSCALE_MAX_OUT else { throw DBError(description: "photo is already large") }
    let OW = W * s, OH = H * s
    guard let ctx = CGContext(data: nil, width: OW, height: OH, bitsPerComponent: 8, bytesPerRow: 0, space: sRGB,
                              bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { throw DBError(description: "out of memory") }
    ctx.interpolationQuality = .high
    let tile = 512, pad = 24, step = tile - 2 * pad
    let srcCI = CIImage(cgImage: cg).clampedToExtent()
    // tiles in top-left coordinates; each output tile keeps only its centre (its padding gave the model context)
    var y0 = 0
    while y0 < H {
        var x0 = 0
        while x0 < W {
            try autoreleasepool {
                let tx = x0 - pad, ty = y0 - pad
                // CI origin is bottom-left: the tile's bottom edge in CI = H - (ty + tile)
                let crop = srcCI.transformed(by: CGAffineTransform(translationX: CGFloat(-tx), y: CGFloat(-(H - ty - tile))))
                    .cropped(to: CGRect(x: 0, y: 0, width: tile, height: tile))
                guard let o = runImageModel(model, input: input, crop, side: tile) else { throw DBError(description: "enhance failed") }
                let keepW = min(step, W - x0), keepH = min(step, H - y0)
                // centre region in the 4x output (top-left coords): (pad*4, pad*4, keep*4)
                let r4 = CGRect(x: pad * 4, y: tile * 4 - (pad + keepH) * 4, width: keepW * 4, height: keepH * 4)   // CI coords
                guard let part = ciContext.createCGImage(o, from: r4, format: .RGBA8, colorSpace: sRGB) else { return }
                // draw into the output (CGContext origin is bottom-left too)
                let dst = CGRect(x: x0 * s, y: OH - (y0 + keepH) * s, width: keepW * s, height: keepH * s)
                ctx.draw(part, in: dst)
            }
            x0 += step
        }
        y0 += step
    }
    guard let img = ctx.makeImage(), let d = jpegData(img, quality: 0.93) else { throw DBError(description: "cannot write image") }
    try d.write(to: out)
    print("{\"w\":\(OW),\"h\":\(OH)}")
}

// ---------------------------------------------------------------------------------------------------- colorize

private func rgba8(_ cg: CGImage) -> [UInt8] {
    var px = [UInt8](repeating: 0, count: cg.width * cg.height * 4)
    px.withUnsafeMutableBytes { b in
        let ctx = CGContext(data: b.baseAddress, width: cg.width, height: cg.height, bitsPerComponent: 8, bytesPerRow: cg.width * 4,
                            space: sRGB, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: cg.width, height: cg.height))
    }
    return px
}
private func cgFrom(_ px: [UInt8], _ w: Int, _ h: Int) -> CGImage? {
    let prov = CGDataProvider(data: Data(px) as CFData)!
    return CGImage(width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: w * 4, space: sRGB,
                   bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue), provider: prov, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
}
private let LIN: [Float] = (0..<256).map { i -> Float in let c = Float(i) / 255; return c <= 0.04045 ? c / 12.92 : powf((c + 0.055) / 1.055, 2.4) }
@inline(__always) private func toS(_ c: Float) -> UInt8 {
    let v = c <= 0.0031308 ? c * 12.92 : 1.055 * powf(max(c, 0), 1 / 2.4) - 0.055
    return UInt8(max(0, min(255, v * 255 + 0.5)))
}

/// `enhance colorize <src> <out.jpg>`: DDColor Tiny (Apache-2.0) guesses colours at 512 px; the photo's own lightness is
/// kept at full size, so detail is untouched and only colour is added.
func runEnhanceColorize(src: URL, out: URL) throws {
    let model = try enhanceModel("DDColor_Tiny")
    let cg = try loadSRGB(src, maxPixel: 8192)
    let W = cg.width, H = cg.height, px = rgba8(cg)
    var Y = [Float](repeating: 0, count: W * H)
    var gray = [UInt8](repeating: 255, count: W * H * 4)
    for i in 0..<(W * H) {
        let y = 0.2126 * LIN[Int(px[i * 4])] + 0.7152 * LIN[Int(px[i * 4 + 1])] + 0.0722 * LIN[Int(px[i * 4 + 2])]
        Y[i] = y; let g = toS(y); gray[i * 4] = g; gray[i * 4 + 1] = g; gray[i * 4 + 2] = g
    }
    // 512x512 grey copy -> model input (RGB 0..1)
    let S = 512
    var small = [UInt8](repeating: 0, count: S * S * 4)
    small.withUnsafeMutableBytes { b in
        let ctx = CGContext(data: b.baseAddress, width: S, height: S, bitsPerComponent: 8, bytesPerRow: S * 4, space: sRGB, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
        ctx.interpolationQuality = .high
        ctx.draw(cgFrom(gray, W, H)!, in: CGRect(x: 0, y: 0, width: S, height: S))
    }
    let inp = try MLMultiArray(shape: [1, 3, NSNumber(value: S), NSNumber(value: S)], dataType: .float32)
    let ip = inp.dataPointer.bindMemory(to: Float.self, capacity: 3 * S * S)
    for i in 0..<(S * S) { let g = Float(small[i * 4]) / 255; ip[i] = g; ip[S * S + i] = g; ip[2 * S * S + i] = g }
    let res = try model.prediction(from: MLDictionaryFeatureProvider(dictionary: ["image": inp]))
    guard let ab = res.featureValue(for: "ab_channels")?.multiArrayValue else { throw DBError(description: "no colour") }
    var A = [Float](repeating: 0, count: 2 * S * S)
    if ab.dataType == .float32 { let p = ab.dataPointer.bindMemory(to: Float.self, capacity: 2 * S * S); for i in 0..<(2 * S * S) { A[i] = p[i] } }
    else { for i in 0..<(2 * S * S) { A[i] = ab[i].floatValue } }
    // full size: L from the photo, a/b sampled (bilinear) from the model, Lab -> sRGB
    var o = [UInt8](repeating: 255, count: W * H * 4)
    let Xn: Float = 0.95047, Zn: Float = 1.08883
    o.withUnsafeMutableBufferPointer { ob in
        let op = ob.baseAddress!
        DispatchQueue.concurrentPerform(iterations: H) { y in
            let fy0 = max(0, min(Float(S - 1), (Float(y) + 0.5) * Float(S) / Float(H) - 0.5)), y0 = Int(fy0), y1 = min(S - 1, y0 + 1), ty = fy0 - Float(y0)
            for x in 0..<W {
                let fx0 = max(0, min(Float(S - 1), (Float(x) + 0.5) * Float(S) / Float(W) - 0.5)), x0 = Int(fx0), x1 = min(S - 1, x0 + 1), tx = fx0 - Float(x0)
                func s(_ c: Int) -> Float {
                    let b = c * S * S
                    return (A[b + y0 * S + x0] * (1 - tx) + A[b + y0 * S + x1] * tx) * (1 - ty) + (A[b + y1 * S + x0] * (1 - tx) + A[b + y1 * S + x1] * tx) * ty
                }
                let i = y * W + x, yy = Y[i]
                let fy = yy > 0.008856 ? cbrtf(yy) : 7.787 * yy + 16 / 116
                let fx = fy + s(0) / 500, fz = fy - s(1) / 200
                func finv(_ t: Float) -> Float { t > 0.206893 ? t * t * t : (t - 16 / 116) / 7.787 }
                let X = Xn * finv(fx), Z = Zn * finv(fz)
                let r = 3.2406 * X - 1.5372 * yy - 0.4986 * Z, g = -0.9689 * X + 1.8758 * yy + 0.0415 * Z, bb = 0.0557 * X - 0.2040 * yy + 1.0570 * Z
                op[i * 4] = toS(r); op[i * 4 + 1] = toS(g); op[i * 4 + 2] = toS(bb)
            }
        }
    }
    guard let oc = cgFrom(o, W, H), let d = jpegData(oc, quality: 0.95) else { throw DBError(description: "cannot write image") }
    try d.write(to: out)
    print("{\"w\":\(W),\"h\":\(H)}")
}

// ---------------------------------------------------------------------------------------------------- erase

/// `enhance erase <crop.png> <mask.png> <out.png>`: LaMa (Apache-2.0) fills the white part of the mask. The editor sends
/// the area around a brush stroke (up to ~720 px); it's run at the model's 800x800 and scaled back.
func runEnhanceErase(img: URL, mask: URL, out: URL) throws {
    let model = try enhanceModel("LaMa")
    guard let (ci0, _) = loadImage(url: img, maxPixel: 4000), let (mk, _) = loadImage(url: mask, maxPixel: 4000) else { throw DBError(description: "cannot read") }
    let cg = toSRGB(ci0), w = cg.width, h = cg.height, side = max(w, h)
    // LaMa works on 800x800: pad the crop to a square (edges stretched, mask empty) so nothing is squashed
    let sq = CGRect(x: 0, y: 0, width: side, height: side)
    let ciImg = CIImage(cgImage: cg).transformed(by: CGAffineTransform(translationX: 0, y: CGFloat(side - h))).clampedToExtent().cropped(to: sq)
    let ciMask = CIImage(cgImage: mk).transformed(by: CGAffineTransform(scaleX: CGFloat(w) / CGFloat(mk.width), y: CGFloat(h) / CGFloat(mk.height)))
        .transformed(by: CGAffineTransform(translationX: 0, y: CGFloat(side - h))).composited(over: CIImage(color: .black).cropped(to: sq)).cropped(to: sq)
    guard let sqImg = ciContext.createCGImage(ciImg, from: sq, format: .RGBA8, colorSpace: sRGB),
          let sqMask = ciContext.createCGImage(ciMask, from: sq, format: .L8, colorSpace: CGColorSpaceCreateDeviceGray()) else { throw DBError(description: "cannot prepare") }
    let fv = try MLFeatureValue(cgImage: sqImg, pixelsWide: 800, pixelsHigh: 800, pixelFormatType: kCVPixelFormatType_32BGRA, options: nil)
    let fm = try MLFeatureValue(cgImage: sqMask, pixelsWide: 800, pixelsHigh: 800, pixelFormatType: kCVPixelFormatType_OneComponent8, options: nil)
    let res = try model.prediction(from: MLDictionaryFeatureProvider(dictionary: ["image": fv, "mask": fm]))
    guard let buf = res.featureValue(for: "output")?.imageBufferValue else { throw DBError(description: "no result") }
    let o = CIImage(cvPixelBuffer: buf)
    // back to the square's size; the crop is its top-left w x h (CI origin is bottom-left)
    let scaled = o.transformed(by: CGAffineTransform(scaleX: CGFloat(side) / o.extent.width, y: CGFloat(side) / o.extent.height))
    guard let oc = ciContext.createCGImage(scaled, from: CGRect(x: 0, y: CGFloat(side - h), width: CGFloat(w), height: CGFloat(h)), format: .RGBA8, colorSpace: sRGB),
          let dst = CGImageDestinationCreateWithURL(out as CFURL, "public.png" as CFString, 1, nil) else { throw DBError(description: "cannot write") }
    CGImageDestinationAddImage(dst, oc, nil); CGImageDestinationFinalize(dst)
    print("{\"w\":\(w),\"h\":\(h)}")
}

// ---------------------------------------------------------------------------------------------------- commands

/// `enhance <op> ...` (arguments after "enhance").
func runEnhanceCommand(_ a: [String]) throws {
    if a.first == "warm" { for n in a.dropFirst() { _ = try enhanceModel(n, units: n == "GFPGAN" ? .cpuAndGPU : .all) }; print("{}"); return }   // load ahead of use
    guard a.count >= 3 else { throw DBError(description: "bad arguments") }
    func u(_ i: Int) -> URL { URL(fileURLWithPath: a[i]) }
    switch a[0] {
    case "faces" where a.count >= 4: try runEnhanceFaces(src: u(1), out: u(2), maskOut: u(3))
    case "colorize": try runEnhanceColorize(src: u(1), out: u(2))
    case "erase" where a.count >= 4: try runEnhanceErase(img: u(1), mask: u(2), out: u(3))
    case "upscale": try runEnhanceUpscale(src: u(1), out: u(2), scale: a.count > 3 ? Int(a[3]) ?? 2 : 2)
    default: throw DBError(description: "unknown enhance command")
    }
}

/// `enhance serve`: the app keeps this running so each Erase stroke or Unblur skips process start and model loading.
/// Each stdin line is {"args":[...]}; the reply is the command's output, then a line "@@end". Ends at stdin EOF.
func runEnhanceServe() {
    while let line = readLine() {
        if let d = line.data(using: .utf8), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any], let args = j["args"] as? [String] {
            do { try autoreleasepool { try runEnhanceCommand(args) } }
            catch {
                let msg = "\(error)".replacingOccurrences(of: "\\", with: "/").replacingOccurrences(of: "\"", with: "'")
                print("{\"error\":\"\(msg)\"}")
            }
        } else { print("{\"error\":\"bad request\"}") }
        loadedModels = loadedModels.filter { $0.key == "LaMa" }   // only Erase repeats quickly; the others free their memory
        print("@@end"); fflush(stdout)
    }
}
