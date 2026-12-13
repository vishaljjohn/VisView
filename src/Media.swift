// Image / video decoding, metadata, face detection and embeddings (Apple frameworks only).
import Foundation
import ImageIO
import CoreImage
import Vision
import AVFoundation
import UniformTypeIdentifiers
import QuickLookThumbnailing

// Every image type macOS can decode (asked from ImageIO at start-up, so new macOS versions add formats by themselves:
// JPEG, HEIC, PNG, GIF, TIFF, WebP, AVIF, JPEG XL, JPEG 2000, PSD, OpenEXR, HDR, BMP, TGA, ICO, PNM, PICT, DICOM and the
// camera RAW formats: DNG, CR2/CR3/CRW, NEF, ARW, ORF, RW2, RAF, PEF, SRW, 3FR, IIQ …), plus a few kinds read through
// Quick Look instead (SVG, Sigma X3F, Kodak KDC). GPU texture formats (KTX, ASTC, DDS, PVR) are not photos and are left out.
let quickLookPhotoExts: Set<String> = ["svg", "svgz", "x3f", "kdc", "mef", "cap", "eip"]
let photoExts: Set<String> = {
    var s: Set<String> = ["jpg", "jpeg", "jpe", "jfif", "pjpeg", "heic", "heif", "hif", "png", "gif", "bmp", "tif", "tiff", "webp",
                          "dng", "cr2", "cr3", "nef", "arw", "orf", "rw2", "raf", "avif", "jxl"]
    for t in (CGImageSourceCopyTypeIdentifiers() as? [String]) ?? [] {
        if let u = UTType(t) { for e in u.tags[.filenameExtension] ?? [] { s.insert(e.lowercased()) } }
    }
    s.subtract(["astc", "atx", "ktx", "ktx2", "pvr", "dds", "icns"])
    return s.union(quickLookPhotoExts)
}()
let videoExts: Set<String> = ["mov", "mp4", "m4v", "3gp", "3gpp", "3g2", "avi", "wmv", "vob", "mpg", "mpeg", "mpe", "m2v", "m1v",
                               "mts", "m2ts", "ts", "mkv", "webm", "flv", "f4v", "asf", "ogv", "ogm", "divx", "xvid", "dv",
                               "rm", "rmvb", "mxf", "qt", "mod", "tod", "nut", "y4m", "amv", "mjpeg", "mjpg", "h264", "hevc", "264", "265"]

let ANALYSIS_MAX = 2048      // longest side used for face detection (bigger = finds smaller faces in group shots)
let MIN_FACE_PX = 30         // ignore faces smaller than this (in analysis image)
let GRID_THUMB = 360         // longest side of browse thumbnails
let FACE_THUMB = 200

let ciContext = CIContext(options: [.useSoftwareRenderer: false, .cacheIntermediates: false])
let sRGB = CGColorSpace(name: CGColorSpace.sRGB)!

// MARK: - Image loading (orientation always applied)

func loadImage(url: URL, maxPixel: Int) -> (CGImage, [String: Any])? {
    guard let src = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
          CGImageSourceGetCount(src) > 0 else { return quickLookImage(url: url, maxPixel: maxPixel).map { ($0, [:]) } }
    let props = (CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [String: Any]) ?? [:]
    let opts: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: maxPixel,
        kCGImageSourceShouldCacheImmediately: true,
    ]
    guard let img = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else {
        return quickLookImage(url: url, maxPixel: maxPixel).map { ($0, props) }
    }
    return (img, props)
}

/// Quick Look's picture of a file ImageIO can't decode (SVG, some RAW kinds): what Finder shows for it.
func quickLookImage(url: URL, maxPixel: Int) -> CGImage? {
    let ext = url.pathExtension.lowercased()
    guard !videoExts.contains(ext), ext != "pdf" else { return nil }
    let req = QLThumbnailGenerator.Request(fileAt: url, size: CGSize(width: maxPixel, height: maxPixel), scale: 1,
                                           representationTypes: .thumbnail)
    req.iconMode = false
    let sem = DispatchSemaphore(value: 0)
    var out: CGImage? = nil
    QLThumbnailGenerator.shared.generateBestRepresentation(for: req) { rep, _ in
        if let r = rep, r.type == .thumbnail { out = r.cgImage }
        sem.signal()
    }
    let deadline = Date().addingTimeInterval(30)
    while sem.wait(timeout: .now()) == .timedOut {
        if Date() > deadline { QLThumbnailGenerator.shared.cancel(req); return nil }
        RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
    }
    return out
}

func jpegData(_ img: CGImage, quality: Double = 0.78) -> Data? {
    let d = NSMutableData()
    guard let dst = CGImageDestinationCreateWithData(d, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
    CGImageDestinationAddImage(dst, img, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
    guard CGImageDestinationFinalize(dst) else { return nil }
    return d as Data
}

func scaled(_ img: CGImage, maxSide: Int) -> CGImage {
    let w = img.width, h = img.height
    let s = Double(maxSide) / Double(max(w, h))
    if s >= 1 { return img }
    let ci = CIImage(cgImage: img).transformed(by: CGAffineTransform(scaleX: s, y: s))
    return ciContext.createCGImage(ci, from: ci.extent.integral, format: .RGBA8, colorSpace: sRGB) ?? img
}

// MARK: - Metadata

struct Meta {
    var taken: Double?; var takenSrc: String?
    var lat: Double?; var lon: Double?; var geoSrc: String?
    var camera: String?
    var width = 0, height = 0
    var duration: Double?
}

let exifFmt: DateFormatter = {
    let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = "yyyy:MM:dd HH:mm:ss"; f.timeZone = TimeZone.current
    return f
}()

func parseExifDate(_ s: String?) -> Double? {
    guard let s = s, s.count >= 19, !s.hasPrefix("0000") else { return nil }
    return exifFmt.date(from: String(s.prefix(19)))?.timeIntervalSince1970
}

func photoMeta(_ props: [String: Any], img: CGImage?) -> Meta {
    var m = Meta()
    let exif = props[kCGImagePropertyExifDictionary as String] as? [String: Any] ?? [:]
    let tiff = props[kCGImagePropertyTIFFDictionary as String] as? [String: Any] ?? [:]
    if let t = parseExifDate(exif[kCGImagePropertyExifDateTimeOriginal as String] as? String)
        ?? parseExifDate(exif[kCGImagePropertyExifDateTimeDigitized as String] as? String)
        ?? parseExifDate(tiff[kCGImagePropertyTIFFDateTime as String] as? String) {
        if t > 315532800 { m.taken = t; m.takenSrc = "exif" }   // ignore bogus pre-1980 camera clocks
    }
    if let gps = props[kCGImagePropertyGPSDictionary as String] as? [String: Any],
       var lat = gps[kCGImagePropertyGPSLatitude as String] as? Double,
       var lon = gps[kCGImagePropertyGPSLongitude as String] as? Double {
        if (gps[kCGImagePropertyGPSLatitudeRef as String] as? String) == "S" { lat = -lat }
        if (gps[kCGImagePropertyGPSLongitudeRef as String] as? String) == "W" { lon = -lon }
        if abs(lat) > 0.0001 || abs(lon) > 0.0001 { m.lat = lat; m.lon = lon; m.geoSrc = "exif" }
    }
    let make = (tiff[kCGImagePropertyTIFFMake as String] as? String)?.trimmingCharacters(in: .whitespaces) ?? ""
    let model = (tiff[kCGImagePropertyTIFFModel as String] as? String)?.trimmingCharacters(in: .whitespaces) ?? ""
    if !model.isEmpty { m.camera = model.lowercased().hasPrefix(make.lowercased()) || make.isEmpty ? model : "\(make) \(model)" }
    if let img = img { m.width = img.width; m.height = img.height }
    if let w = props[kCGImagePropertyPixelWidth as String] as? Int, let h = props[kCGImagePropertyPixelHeight as String] as? Int {
        let o = props[kCGImagePropertyOrientation as String] as? Int ?? 1
        if o >= 5 { m.width = h; m.height = w } else { m.width = w; m.height = h }
    }
    return m
}

// Dates embedded in file names: 2022-07-10 15_09_14, IMG_20190512_103000, 20190512_103000, VID-20190512-WA0001
let nameDateRegex = try! NSRegularExpression(pattern: #"(19[89]\d|20[0-4]\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?:[ _T-]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?"#)
func dateFromFilename(_ name: String) -> Double? {
    let r = NSRange(name.startIndex..., in: name)
    guard let m = nameDateRegex.firstMatch(in: name, range: r) else { return nil }
    func g(_ i: Int) -> Int? {
        let rr = m.range(at: i); guard rr.location != NSNotFound, let sr = Range(rr, in: name) else { return nil }
        return Int(name[sr])
    }
    var c = DateComponents()
    c.year = g(1); c.month = g(2); c.day = g(3); c.hour = g(4) ?? 12; c.minute = g(5) ?? 0; c.second = g(6) ?? 0
    return Calendar.current.date(from: c)?.timeIntervalSince1970
}

// ISO 6709 "+37.7858-122.4064+010.000/"
func parseISO6709(_ s: String) -> (Double, Double)? {
    let re = try! NSRegularExpression(pattern: #"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)"#)
    guard let m = re.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)),
          let a = Range(m.range(at: 1), in: s), let b = Range(m.range(at: 2), in: s),
          let lat = Double(s[a]), let lon = Double(s[b]) else { return nil }
    if abs(lat) < 0.0001 && abs(lon) < 0.0001 { return nil }
    return (lat, lon)
}

// MARK: - Google Takeout sidecars

struct Takeout {
    var taken: Double?; var lat: Double?; var lon: Double?
    var people: [String] = []; var desc: String?; var path: String
}

/// Index of Takeout JSON files in one folder, keyed by the (possibly truncated) media name they describe.
struct SidecarIndex {
    var exact: [String: [String]] = [:]     // media name -> json names
    var keys: [String] = []                 // all keys (for truncated-name prefix matching)
    init(_ jsonNames: [String]) {
        let counterRe = try! NSRegularExpression(pattern: #"\((\d+)\)\.json$"#)
        for j in jsonNames {
            var k = j
            if k.lowercased().hasSuffix(".json") { k = String(k.dropLast(5)) }
            let r = NSRange(j.startIndex..., in: j)
            if counterRe.firstMatch(in: j, range: r) != nil, let p = k.lastIndex(of: "(") { k = String(k[..<p]) }
            // strip ".supplemental-metadata" (or any truncation of it)
            if let dot = k.lastIndex(of: ".") {
                let tail = k[k.index(after: dot)...].lowercased()
                if !tail.isEmpty && "supplemental-metadata".hasPrefix(tail) { k = String(k[..<dot]) }
            }
            exact[k, default: []].append(j)
        }
        keys = Array(exact.keys)
    }
    func find(_ name: String) -> String? {
        if exact.isEmpty { return nil }
        var bases = [name]
        let ns = name as NSString
        let stem = ns.deletingPathExtension, ext = ns.pathExtension
        for suffix in ["-edited", "-bearbeitet", "-modifié", "-edit"] where stem.lowercased().hasSuffix(suffix) {
            bases.append(String(stem.dropLast(suffix.count)) + "." + ext)
        }
        var counter: String? = nil
        if let m = try? NSRegularExpression(pattern: #"^(.*)\((\d+)\)$"#).firstMatch(in: stem, range: NSRange(stem.startIndex..., in: stem)),
           let a = Range(m.range(at: 1), in: stem), let b = Range(m.range(at: 2), in: stem) {
            counter = "(\(stem[b]))"
            bases.append(String(stem[a]) + "." + ext)
        }
        func pick(_ c: [String]) -> String? {
            if let ct = counter, let h = c.first(where: { $0.contains(ct + ".json") }) { return h }
            return c.first(where: { !$0.hasSuffix(").json") }) ?? c.first
        }
        for b in bases { if let c = exact[b], let h = pick(c) { return h } }
        // truncated: the key is a prefix of the media name (or of name without extension)
        for b in bases {
            var best: String? = nil
            for k in keys where k.count >= 16 && k.count < b.count && b.hasPrefix(k) {
                if best == nil || k.count > best!.count { best = k }
            }
            if let k = best, let c = exact[k], let h = pick(c) { return h }
        }
        return nil
    }
}

func readTakeout(_ url: URL, rel: String) -> Takeout? {
    guard let d = try? Data(contentsOf: url),
          let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return nil }
    var t = Takeout(path: rel)
    if let p = j["photoTakenTime"] as? [String: Any], let ts = p["timestamp"] as? String, let v = Double(ts), v > 0 { t.taken = v }
    for key in ["geoDataExif", "geoData"] {
        if let g = j[key] as? [String: Any], let la = g["latitude"] as? Double, let lo = g["longitude"] as? Double,
           abs(la) > 0.0001 || abs(lo) > 0.0001 { t.lat = la; t.lon = lo; break }
    }
    if let ppl = j["people"] as? [[String: Any]] { t.people = ppl.compactMap { $0["name"] as? String }.filter { !$0.isEmpty } }
    if let ds = j["description"] as? String, !ds.isEmpty { t.desc = ds }
    return t
}

// MARK: - Faces

struct FaceResult {
    var t: Double
    var box: CGRect          // normalized, top-left origin
    var px: Int
    var conf: Float, quality: Float?, yaw: Float?, roll: Float?
    var emb: [Float]
    var thumb: Data?
    var body: [Float]? = nil  // clothing print (BodyModel.swift), when the model is there
}

// Face identity embeddings come from Vision's face-print request (the model Apple Photos uses for People).
// It is not a public API, so it is looked up at runtime; if a future macOS removes it we fall back to
// generic image feature prints of the aligned face crop (much weaker).
let faceprintClass: VNImageBasedRequest.Type? = {
    _ = VNDetectFaceRectanglesRequest()
    guard let cls = NSClassFromString("VNCreateFaceprintRequest") as? VNImageBasedRequest.Type else { return nil }
    // Key-value coding on a private API raises an Objective-C exception (uncatchable from Swift, aborts the whole scan)
    // if a macOS update renames a key, so check that every key we use still exists before relying on it.
    guard cls.init().responds(to: NSSelectorFromString("setInputFaceObservations:")),
          let fpCls = NSClassFromString("VNFaceprint") as? NSObject.Type,
          fpCls.instancesRespond(to: NSSelectorFromString("VNEntityIdentificationModelPrintData")),
          fpCls.instancesRespond(to: NSSelectorFromString("VNEntityIdentificationModelPrintElementType")) else { return nil }
    return cls
}()
let EMB_MODEL = faceprintClass != nil ? "vn-faceprint" : "vnfp-r2-align"

/// Face prints for all observations at once (index-aligned; nil where unavailable).
func facePrints(_ handler: VNImageRequestHandler, _ faces: [VNFaceObservation]) -> [[Float]?] {
    guard let cls = faceprintClass else { return faces.map { _ in nil } }
    let req = cls.init()
    req.setValue(faces, forKey: "inputFaceObservations")
    do { try handler.perform([req]) } catch { return faces.map { _ in nil } }
    var out = [[Float]?](repeating: nil, count: faces.count)
    for r in req.results ?? [] {
        guard let o = r as? VNFaceObservation,
              let fp = o.value(forKey: "faceprint") as? NSObject,
              let d = fp.value(forKey: "VNEntityIdentificationModelPrintData") as? Data,
              (fp.value(forKey: "VNEntityIdentificationModelPrintElementType") as? Int) == 1 else { continue }
        let v = d.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
        // match result to input by box (results keep order in practice, but don't rely on it)
        var best = -1; var bd = CGFloat.greatestFiniteMagnitude
        for (i, f) in faces.enumerated() where out[i] == nil {
            let a = f.boundingBox, b = o.boundingBox
            let dd = abs(a.midX - b.midX) + abs(a.width - b.width) + abs(a.height - b.height)
            if dd < bd { bd = dd; best = i }
        }
        if best >= 0 { out[best] = l2norm(v) }
    }
    return out
}

/// Rotation-aligned square crop around the face. `scale` = side / max(face w,h).
func alignedCrop(_ ci: CIImage, obs: VNFaceObservation, scale: CGFloat, out: CGFloat, flip: Bool = false) -> CGImage? {
    let W = ci.extent.width, H = ci.extent.height
    let b = obs.boundingBox
    let r = CGRect(x: b.minX * W, y: b.minY * H, width: b.width * W, height: b.height * H)
    // Vision boxes sit low on the face (chin to brow); shift up slightly to include forehead.
    let c = CGPoint(x: r.midX, y: r.midY + r.height * 0.08)
    let side = max(r.width, r.height) * scale
    let roll = CGFloat(obs.roll?.doubleValue ?? 0)
    var t = CGAffineTransform(translationX: -c.x, y: -c.y)
    t = t.concatenating(CGAffineTransform(rotationAngle: -roll))
    let s = out / side
    t = t.concatenating(CGAffineTransform(scaleX: flip ? -s : s, y: s))
    t = t.concatenating(CGAffineTransform(translationX: out / 2, y: out / 2))
    let outRect = CGRect(x: 0, y: 0, width: out, height: out)
    let need = outRect.applying(t.inverted())          // source area the crop covers
    var src: CIImage
    if ci.extent.insetBy(dx: -1, dy: -1).contains(need) {
        src = ci.clampedToExtent()
    } else {
        // Face near the frame edge: fill the outside with a soft, darkened blur instead of stretched edge pixels.
        let bg = ci.clampedToExtent().applyingGaussianBlur(sigma: Double(side) * 0.12)
            .applyingFilter("CIColorControls", parameters: [kCIInputSaturationKey: 0.7])
            .applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: -0.6])
        src = ci.composited(over: bg)
    }
    let img = src.transformed(by: t).cropped(to: outRect)
    return ciContext.createCGImage(img, from: img.extent, format: .RGBA8, colorSpace: sRGB)
}

func featurePrint(_ img: CGImage) -> [Float]? {
    let req = VNGenerateImageFeaturePrintRequest()
    req.imageCropAndScaleOption = .scaleFill
    let h = VNImageRequestHandler(cgImage: img, options: [:])
    do { try h.perform([req]) } catch { return nil }
    guard let o = req.results?.first as? VNFeaturePrintObservation else { return nil }
    let n = o.elementCount
    var v = [Float](repeating: 0, count: n)
    if o.elementType == .float {
        o.data.withUnsafeBytes { p in for i in 0..<n { v[i] = p.load(fromByteOffset: i * 4, as: Float.self) } }
    } else {
        o.data.withUnsafeBytes { p in for i in 0..<n { v[i] = Float(p.load(fromByteOffset: i * 8, as: Double.self)) } }
    }
    return l2norm(v)
}

func l2norm(_ v: [Float]) -> [Float] {
    var s: Float = 0; for x in v { s += x * x }
    let n = sqrt(s); if n < 1e-9 { return v }
    return v.map { $0 / n }
}

/// Embedding = mean of feature prints of the aligned crop and its mirror (reduces pose/lighting-side bias).
func faceEmbedding(_ ci: CIImage, obs: VNFaceObservation) -> [Float]? {
    guard let a = alignedCrop(ci, obs: obs, scale: 1.25, out: 224),
          let fa = featurePrint(a) else { return nil }
    guard let b = alignedCrop(ci, obs: obs, scale: 1.25, out: 224, flip: true),
          let fb = featurePrint(b) else { return fa }
    return l2norm(zip(fa, fb).map { $0 + $1 })
}

func detectFaces(_ img: CGImage, t: Double, wantThumbs: Bool = true) -> [FaceResult] {
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    let det = VNDetectFaceRectanglesRequest()
    do { try handler.perform([det]) } catch { return [] }
    let W = Double(img.width), H = Double(img.height)
    let faces = (det.results ?? []).filter { o in
        let px = Int(min(o.boundingBox.width * W, o.boundingBox.height * H))
        return px >= MIN_FACE_PX && o.confidence >= 0.5
    }
    if faces.isEmpty { return [] }
    let q = VNDetectFaceCaptureQualityRequest()
    q.inputFaceObservations = faces
    try? handler.perform([q])
    let qual = (q.results ?? [])
    let prints = facePrints(handler, faces)
    let ci = CIImage(cgImage: img)
    var out: [FaceResult] = []
    for (i, o) in faces.enumerated() {
        let e: [Float]? = faceprintClass != nil ? prints[i] : faceEmbedding(ci, obs: o)
        guard let emb = e else { continue }
        let bb = o.boundingBox
        let box = CGRect(x: bb.minX, y: 1 - bb.maxY, width: bb.width, height: bb.height)
        var thumb: Data? = nil
        if wantThumbs, let tc = alignedCrop(ci, obs: o, scale: 1.7, out: CGFloat(FACE_THUMB)) { thumb = jpegData(tc, quality: 0.8) }
        let qv = i < qual.count ? qual[i].faceCaptureQuality : nil
        var body: [Float]? = nil
        if let net = BodyNet.shared, let c = bodyCrop(img, box: box) { body = net.embed(c) }
        out.append(FaceResult(t: t, box: box, px: Int(min(bb.width * W, bb.height * H)), conf: o.confidence,
                              quality: qv, yaw: o.yaw?.floatValue, roll: o.roll?.floatValue, emb: emb, thumb: thumb, body: body))
    }
    return out
}

func cosine(_ a: [Float], _ b: [Float]) -> Float {
    var s: Float = 0; for i in 0..<min(a.count, b.count) { s += a[i] * b[i] }; return s
}

// MARK: - Video

/// Bridges an async call onto the current (non-cooperative) thread.
func blocking<T>(_ body: @escaping () async throws -> T) throws -> T {
    let sem = DispatchSemaphore(value: 0)
    var result: Result<T, Error>!
    Task.detached {
        do { result = .success(try await body()) } catch { result = .failure(error) }
        sem.signal()
    }
    sem.wait()
    return try result.get()
}

struct VideoInfo { var duration: Double; var meta: Meta; var frames: [(Double, CGImage)] }

func videoFrameTimes(duration: Double) -> [Double] {
    if duration <= 0 { return [0] }
    if duration < 2 { return [duration / 2] }
    // every ~3 s for short clips, sparser for long ones, at most 40 frames
    let step = max(3.0, duration / 40.0)
    var ts: [Double] = []; var t = min(1.0, duration / 2)
    while t < duration - 0.25 && ts.count < 40 { ts.append(t); t += step }
    return ts
}

/// What the file really is, from its first bytes (some old files have the wrong extension).
func sniffContainer(_ url: URL) -> String? {
    guard let fh = try? FileHandle(forReadingFrom: url) else { return nil }
    defer { try? fh.close() }
    guard let d = try? fh.read(upToCount: 16), d.count >= 12 else { return nil }
    let b = [UInt8](d)
    let s4 = String(bytes: b[4..<8], encoding: .ascii) ?? ""
    if s4 == "ftyp" { let brand = String(bytes: b[8..<12], encoding: .ascii) ?? ""; return brand == "qt  " ? "video/quicktime" : "video/mp4" }
    if s4 == "moov" || s4 == "mdat" || s4 == "wide" || s4 == "free" { return "video/quicktime" }
    if String(bytes: b[0..<4], encoding: .ascii) == "RIFF" && String(bytes: b[8..<12], encoding: .ascii) == "AVI " { return "avi" }
    return nil
}

func readVideo(url: URL, maxPixel: Int, posterOnly: Bool = false) throws -> VideoInfo {
    _ = vp9Registered
    do {
        return try readVideoAV(url: url, maxPixel: maxPixel, posterOnly: posterOnly, mime: nil)
    } catch {
        // Mis-tagged VP9 (Google Takeout): fix the header bytes on the fly
        let fix = vp9HeaderPatches(url)
        if !fix.isEmpty, let v = try? readVideoAV(url: url, maxPixel: maxPixel, posterOnly: posterOnly, mime: nil, patches: fix) {
            return v
        }
        // Retry with the type the content says it is (e.g. MP4 data inside a ".avi" file)
        switch sniffContainer(url) {
        case "avi"?: return try readMJPEGAVI(url: url, maxPixel: maxPixel, posterOnly: posterOnly)
        case let m? where !url.pathExtension.lowercased().hasPrefix("mp4") && !url.pathExtension.lowercased().hasPrefix("mov"):
            return try readVideoAV(url: url, maxPixel: maxPixel, posterOnly: posterOnly, mime: m)
        default: throw error
        }
    }
}

/// Motion-JPEG AVI (old digital cameras): frames are plain JPEGs inside '00dc' chunks.
func readMJPEGAVI(url: URL, maxPixel: Int, posterOnly: Bool) throws -> VideoInfo {
    let data = try Data(contentsOf: url, options: .alwaysMapped)
    let n = data.count
    func u32(_ o: Int) -> Int { o + 4 <= n ? Int(data[o]) | Int(data[o+1]) << 8 | Int(data[o+2]) << 16 | Int(data[o+3]) << 24 : 0 }
    func tag(_ o: Int) -> String { o + 4 <= n ? String(bytes: data[o..<(o+4)], encoding: .ascii) ?? "" : "" }
    var usPerFrame = 33333
    var frames: [(Int, Int)] = []    // offset, length of JPEG data
    var codecOK = false
    // walk RIFF chunks recursively (LIST hdrl / movi)
    func walk(_ start: Int, _ end: Int) {
        var o = start
        while o + 8 <= end {
            let t = tag(o), sz = u32(o + 4)
            if sz < 0 || o + 8 + sz > n { break }
            if t == "LIST" || t == "RIFF" { walk(o + 12, min(end, o + 8 + sz)) }
            else if t == "avih" { usPerFrame = max(1000, u32(o + 8)) }
            else if t == "strh", tag(o + 8) == "vids" { let h = tag(o + 12).uppercased(); codecOK = codecOK || ["MJPG", "JPEG", "AVRN", "LJPG", "DMB1"].contains(h) || h.allSatisfy { $0 == "\0" } }
            else if (t.hasSuffix("dc") || t.hasSuffix("db")) && sz > 4 && o + 10 <= n && data[o + 8] == 0xFF && data[o + 9] == 0xD8 { frames.append((o + 8, sz)) }
            o += 8 + sz + (sz & 1)
        }
    }
    walk(12, n)
    guard codecOK, !frames.isEmpty else { throw DBError(description: "AVI codec not supported") }
    let fps = 1_000_000.0 / Double(usPerFrame)
    var meta = Meta()
    meta.duration = Double(frames.count) / fps
    let times = posterOnly ? [min(1.0, meta.duration! / 2)] : videoFrameTimes(duration: meta.duration!)
    var out: [(Double, CGImage)] = []
    for t in times {
        let i = min(frames.count - 1, Int(t * fps))
        let (off, len) = frames[i]
        let jpg = data.subdata(in: off..<(off + len))
        guard let src = CGImageSourceCreateWithData(jpg as CFData, nil),
              let img = CGImageSourceCreateThumbnailAtIndex(src, 0, [kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceThumbnailMaxPixelSize: maxPixel, kCGImageSourceCreateThumbnailWithTransform: true] as CFDictionary) else { continue }
        out.append((t, img))
    }
    guard let first = out.first?.1 else { throw DBError(description: "could not decode AVI frames") }
    meta.width = first.width; meta.height = first.height
    return VideoInfo(duration: meta.duration!, meta: meta, frames: out)
}

func readVideoAV(url: URL, maxPixel: Int, posterOnly: Bool, mime: String?, patches: [Int: UInt8] = [:]) throws -> VideoInfo {
    var loader: PatchedFileLoader? = nil
    var assetURL = url
    if !patches.isEmpty {
        loader = PatchedFileLoader(url: url, patches: patches)
        var c = URLComponents(url: url, resolvingAgainstBaseURL: false)!
        c.scheme = "fgpatched"
        assetURL = c.url!
    }
    defer { _ = loader }
    return try blocking {
        var opts: [String: Any] = [AVURLAssetPreferPreciseDurationAndTimingKey: false]
        if let m = mime { opts[AVURLAssetOverrideMIMETypeKey] = m }
        let asset = AVURLAsset(url: assetURL, options: opts)
        if let l = loader { asset.resourceLoader.setDelegate(l, queue: l.queue) }
        let tracks = try await asset.loadTracks(withMediaType: .video)
        guard let track = tracks.first else { throw DBError(description: "no video track") }
        let dur = try await asset.load(.duration).seconds
        var meta = Meta()
        meta.duration = dur.isFinite ? dur : 0
        let size = try await track.load(.naturalSize), tf = try await track.load(.preferredTransform)
        let r = CGRect(origin: .zero, size: size).applying(tf)
        meta.width = Int(abs(r.width)); meta.height = Int(abs(r.height))
        if let items = try? await asset.load(.metadata) {
            for item in items {
                guard let key = item.commonKey else { continue }
                if key == .commonKeyCreationDate {
                    if let d = try? await item.load(.dateValue) { meta.taken = d.timeIntervalSince1970 }
                    else if let s = try? await item.load(.stringValue) {
                        let f = ISO8601DateFormatter()
                        if let d = f.date(from: s) { meta.taken = d.timeIntervalSince1970 }
                    }
                    if meta.taken != nil { meta.takenSrc = "video" }
                } else if key == .commonKeyLocation, let s = try? await item.load(.stringValue), let (la, lo) = parseISO6709(s) {
                    meta.lat = la; meta.lon = lo; meta.geoSrc = "video"
                } else if key == .commonKeyModel, let s = try? await item.load(.stringValue) {
                    meta.camera = s
                }
            }
        }
        if let t = meta.taken, t < 315532800 { meta.taken = nil; meta.takenSrc = nil }
        let gen = AVAssetImageGenerator(asset: asset)
        gen.appliesPreferredTrackTransform = true
        gen.maximumSize = CGSize(width: maxPixel, height: maxPixel)
        gen.requestedTimeToleranceBefore = CMTime(seconds: 0.5, preferredTimescale: 600)
        gen.requestedTimeToleranceAfter = CMTime(seconds: 0.5, preferredTimescale: 600)
        var frames: [(Double, CGImage)] = []
        let times = posterOnly ? [min(1.0, meta.duration! / 2)] : videoFrameTimes(duration: meta.duration ?? 0)
        var failures = 0
        for t in times {
            do {
                let (img, actual) = try await gen.image(at: CMTime(seconds: t, preferredTimescale: 600))
                frames.append((actual.seconds.isFinite ? actual.seconds : t, img))
            } catch {
                failures += 1
                if frames.isEmpty && failures >= 3 { throw error }
            }
        }
        if frames.isEmpty { throw DBError(description: "could not decode any frame") }
        return VideoInfo(duration: meta.duration ?? 0, meta: meta, frames: frames)
    }
}
