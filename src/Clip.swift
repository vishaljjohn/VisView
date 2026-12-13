// "Search photos by description": Apple MobileCLIP-B (LT) as Core ML, run on the grid thumbnails already in thumbs.sqlite.
//   clip index --models DIR [--all]   : one 512-number vector per photo -> index.sqlite table file_clip
//   clip serve --models DIR           : long-running search process (JSON lines on stdin/stdout)
//   clip text  --models DIR "query"   : print the text vector (testing)
// Files that must be in DIR:  mobileclip_blt_image.mlpackage/  mobileclip_blt_text.mlpackage/  clip-vocab.json  clip-merges.txt
// (the compiled .mlmodelc copies are cached in DIR too). Photos are never touched; only thumbnails are read.
import Foundation
import NaturalLanguage
import Translation
import CoreML
import CoreImage
import ImageIO
import Accelerate

let CLIP_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_clip (file_id INTEGER PRIMARY KEY, sig INTEGER, v BLOB);
"""

// MARK: - Tokenizer (port of the CLIP BPE tokenizer in Apple's ml-mobileclip ios_app)

private struct BytePair: Hashable { let a: String; let b: String }

private let clipByteEncoder: [UInt8: String] = {
    var bs: [Int] = Array(33...126) + Array(161...172) + Array(174...255)
    var cs = bs
    var n = 0
    for b in 0..<256 where !bs.contains(b) { bs.append(b); cs.append(256 + n); n += 1 }
    var d: [UInt8: String] = [:]
    for (b, c) in zip(bs, cs) { d[UInt8(b)] = String(UnicodeScalar(UInt32(c))!) }
    return d
}()

final class CLIPTok {
    private var ranks: [BytePair: Int] = [:]
    private var encoder: [String: Int] = [:]
    private var cache: [String: [String]] = [:]
    private let regex = try! NSRegularExpression(
        pattern: "<\\|startoftext\\|>|<\\|endoftext\\|>|'s|'t|'re|'ve|'m|'ll|'d|[\\p{L}]+|[\\p{N}]|[^\\s\\p{L}\\p{N}]+", options: [])
    let contextLength = 77

    init(dir: URL) throws {
        let vocabURL = dir.appendingPathComponent("clip-vocab.json"), mergesURL = dir.appendingPathComponent("clip-merges.txt")
        guard let vd = try? Data(contentsOf: vocabURL), let v = try? JSONDecoder().decode([String: Int].self, from: vd),
              let mt = try? String(contentsOf: mergesURL, encoding: .utf8) else {
            throw DBError(description: "missing tokenizer files clip-vocab.json / clip-merges.txt in \(dir.path)")
        }
        encoder = v
        // The real CLIP tokenizer uses only the first 48894 merges (the files carry extra lines that make no vocabulary token).
        let lines = mt.split(separator: "\n", omittingEmptySubsequences: true)
        var i = 0
        for l in lines.dropFirst().prefix(48894) {
            let p = l.split(separator: " ")
            if p.count == 2 { ranks[BytePair(a: String(p[0]), b: String(p[1]))] = i }
            i += 1
        }
    }

    private func bpe(_ token: String) -> [String] {
        if let c = cache[token] { return c }
        var word = token.map { String($0) }
        if word.count <= 1 { return [token + "</w>"] }
        word[word.count - 1] += "</w>"
        while word.count > 1 {
            var best: (Int, Int)? = nil     // rank, position
            for k in 0..<(word.count - 1) {
                if let r = ranks[BytePair(a: word[k], b: word[k + 1])], best == nil || r < best!.0 { best = (r, k) }
            }
            guard let (_, _) = best else { break }
            let first = word[best!.1], second = word[best!.1 + 1]
            var nw: [String] = []
            var k = 0
            while k < word.count {
                if k < word.count - 1 && word[k] == first && word[k + 1] == second { nw.append(first + second); k += 2 }
                else { nw.append(word[k]); k += 1 }
            }
            word = nw
        }
        cache[token] = word
        return word
    }

    /// 77 token ids: <start> … <end> then zeros (longer text is cut, keeping <end>)
    func encode(_ text: String) -> [Int32] {
        let s = text.lowercased()
        let ms = regex.matches(in: s, options: [], range: NSRange(location: 0, length: s.utf16.count))
        var ids: [Int] = []
        for m in ms {
            guard let r = Range(m.range, in: s) else { continue }
            let tok = s[r].utf8.map { clipByteEncoder[$0]! }.joined()
            for piece in bpe(tok) { if let id = encoder[piece] { ids.append(id) } }
        }
        var out = [Int32](repeating: 0, count: contextLength)
        out[0] = Int32(encoder["<|startoftext|>"] ?? 49406)
        let n = min(ids.count, contextLength - 2)
        for i in 0..<n { out[i + 1] = Int32(ids[i]) }
        out[n + 1] = Int32(encoder["<|endoftext|>"] ?? 49407)
        return out
    }
}

// MARK: - Models

private let clipCI = CIContext()

private func l2normalize(_ v: inout [Float]) -> Bool {
    var n: Float = 0
    vDSP_svesq(v, 1, &n, vDSP_Length(v.count)); n = sqrt(n)
    guard n > 1e-12 else { return false }
    vDSP_vsdiv(v, 1, &n, &v, 1, vDSP_Length(v.count))
    return true
}

private func floats(_ a: MLMultiArray) -> [Float] {
    if a.dataType == .float32 {
        return a.withUnsafeBufferPointer(ofType: Float.self) { Array($0) }
    }
    return (0..<a.count).map { a[$0].floatValue }
}

final class ClipEngine {
    let imageModel: MLModel, textModel: MLModel
    let tok: CLIPTok
    let size: Int
    let imageIn: String, imageOut: String, textIn: String, textOut: String
    private var textCache: [String: [Float]] = [:]
    private let textLock = NSLock()

    static func load(_ dir: URL, text: Bool = true, image: Bool = true) throws -> ClipEngine { try ClipEngine(dir, text: text, image: image) }

    private static func model(_ dir: URL, _ name: String) throws -> MLModel {
        let pkg = dir.appendingPathComponent("\(name).mlpackage"), cached = dir.appendingPathComponent("\(name).mlmodelc")
        let cfg = MLModelConfiguration(); cfg.computeUnits = .all
        let fm = FileManager.default
        func compile() throws {
            guard fm.fileExists(atPath: pkg.path) else { throw DBError(description: "missing \(pkg.path)") }
            let tmp = try MLModel.compileModel(at: pkg)
            try? fm.removeItem(at: cached)
            try fm.moveItem(at: tmp, to: cached)
        }
        if !fm.fileExists(atPath: cached.path) { try compile() }
        do { return try MLModel(contentsOf: cached, configuration: cfg) }
        catch { try compile(); return try MLModel(contentsOf: cached, configuration: cfg) }
    }

    private init(_ dir: URL, text: Bool, image: Bool) throws {
        imageModel = try ClipEngine.model(dir, "mobileclip_blt_image")
        textModel = try ClipEngine.model(dir, "mobileclip_blt_text")
        tok = try CLIPTok(dir: dir)
        let idesc = imageModel.modelDescription, tdesc = textModel.modelDescription
        imageIn = idesc.inputDescriptionsByName.keys.first ?? "image"
        imageOut = idesc.outputDescriptionsByName.keys.first ?? "final_emb_1"
        textIn = tdesc.inputDescriptionsByName.keys.first ?? "text"
        textOut = tdesc.outputDescriptionsByName.keys.first ?? "final_emb_1"
        size = idesc.inputDescriptionsByName[imageIn]?.imageConstraint?.pixelsWide ?? 224
    }

    /// Centre-crop to a square, scale to the model size, render to a 32ARGB buffer (what Apple's app does).
    func pixelBuffer(_ cg: CGImage) -> CVPixelBuffer? {
        var img = CIImage(cgImage: cg)
        let side = min(img.extent.width, img.extent.height)
        let x = round((img.extent.width - side) / 2), y = round((img.extent.height - side) / 2)
        img = img.cropped(to: CGRect(x: x, y: y, width: side, height: side)).transformed(by: CGAffineTransform(translationX: -x, y: -y))
        let s = CGFloat(size) / side
        img = img.transformed(by: CGAffineTransform(scaleX: s, y: s))
        var out: CVPixelBuffer?
        CVPixelBufferCreate(nil, size, size, kCVPixelFormatType_32ARGB, nil, &out)
        guard let o = out else { return nil }
        clipCI.render(img, to: o)
        return o
    }

    /// Decode JPEG/any image data or file, orientation applied, longest side at most maxPixel.
    static func decode(_ src: CGImageSource, maxPixel: Int) -> CGImage? {
        let o: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                  kCGImageSourceThumbnailMaxPixelSize: maxPixel, kCGImageSourceShouldCacheImmediately: true]
        return CGImageSourceCreateThumbnailAtIndex(src, 0, o as CFDictionary)
    }
    static func decode(data: Data, maxPixel: Int = 512) -> CGImage? {
        guard let s = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        return decode(s, maxPixel: maxPixel)
    }
    static func decode(url: URL, maxPixel: Int = 768) -> CGImage? {
        guard let s = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        return decode(s, maxPixel: maxPixel)
    }

    /// Normalised vectors for prepared pixel buffers (nil where a buffer is nil or prediction failed).
    func embed(buffers: [CVPixelBuffer?]) -> [[Float]?] {
        var res = [[Float]?](repeating: nil, count: buffers.count)
        let idx = buffers.indices.filter { buffers[$0] != nil }
        guard !idx.isEmpty else { return res }
        let providers: [MLFeatureProvider] = idx.map { try! MLDictionaryFeatureProvider(dictionary: [imageIn: MLFeatureValue(pixelBuffer: buffers[$0]!)]) }
        if let outs = try? imageModel.predictions(fromBatch: MLArrayBatchProvider(array: providers)) {
            for (k, i) in idx.enumerated() where k < outs.count {
                if let a = outs.features(at: k).featureValue(for: imageOut)?.multiArrayValue {
                    var v = floats(a)
                    if l2normalize(&v) { res[i] = v }
                }
            }
        }
        return res
    }

    func embedImage(_ cg: CGImage) -> [Float]? {
        guard let b = pixelBuffer(cg) else { return nil }
        return embed(buffers: [b])[0]
    }

    func embedText(_ s: String) throws -> [Float] {
        textLock.lock(); defer { textLock.unlock() }
        if let c = textCache[s] { return c }
        let ids = tok.encode(s)
        let arr = try MLMultiArray(shape: [1, NSNumber(value: tok.contextLength)], dataType: .int32)
        for (i, v) in ids.enumerated() { arr[i] = NSNumber(value: v) }
        let out = try textModel.prediction(from: MLDictionaryFeatureProvider(dictionary: [textIn: MLFeatureValue(multiArray: arr)]))
        guard let a = out.featureValue(for: textOut)?.multiArrayValue else { throw DBError(description: "text model gave no output") }
        var v = floats(a)
        guard l2normalize(&v) else { throw DBError(description: "empty text vector") }
        if textCache.count > 500 { textCache.removeAll() }
        textCache[s] = v
        return v
    }
}

// MARK: - clip index

func runClipIndex(_ p: Paths, models: URL, everything: Bool) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(CLIP_SCHEMA)
    var have: [Int: Int] = [:]
    if !everything { try db.query("SELECT file_id, sig FROM file_clip") { r in have[r.int(0)] = r.int(1) } }
    struct T { let id: Int; let sig: Int }
    var todo: [T] = []
    try db.query("SELECT id, CAST(COALESCE(scanned_at, 0) AS INTEGER) FROM files WHERE status='ok'") { r in
        let id = r.int(0), sig = r.int(1)
        if have[id] != sig { todo.append(T(id: id, sig: sig)) }
    }
    if let lim = Int(arg("--limit") ?? "") { todo = Array(todo.prefix(lim)) }
    log("\(todo.count) photos to describe for search")
    if todo.isEmpty {
        try db.exec("DELETE FROM file_clip WHERE file_id NOT IN (SELECT id FROM files)")
        return
    }
    let prog = Progress(p.progress)
    prog.phase = "Learning what's in your photos"; prog.total = todo.count; prog.done = 0; prog.started = Date(); prog.write(force: true)
    let tl = Date()
    let eng = try ClipEngine.load(models)
    log("Models ready in \(String(format: "%.1f", Date().timeIntervalSince(tl))) s (input \(eng.size)px)")
    let par = max(1, Int(arg("--par") ?? "") ?? 2)
    let t0 = Date()
    var okCount = 0
    for chunk in stride(from: 0, to: todo.count, by: 200) {
        let part = Array(todo[chunk..<min(chunk + 200, todo.count)])
        var blobs = [Data?](repeating: nil, count: part.count)
        for (k, t) in part.enumerated() {
            try tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", t.id) { r in blobs[k] = r.blob(0) }
        }
        var bufs = [CVPixelBuffer?](repeating: nil, count: part.count)
        bufs.withUnsafeMutableBufferPointer { out in
            DispatchQueue.concurrentPerform(iterations: part.count) { k in
                autoreleasepool {
                    if let d = blobs[k], let cg = ClipEngine.decode(data: d) { out[k] = eng.pixelBuffer(cg) }
                }
            }
        }
        var vecs = [[Float]?](repeating: nil, count: part.count)
        let per = (part.count + par - 1) / par
        vecs.withUnsafeMutableBufferPointer { out in
            DispatchQueue.concurrentPerform(iterations: par) { g in
                let lo = g * per, hi = min(part.count, lo + per)
                if lo >= hi { return }
                autoreleasepool {
                    let r = eng.embed(buffers: Array(bufs[lo..<hi]))
                    for (j, v) in r.enumerated() { out[lo + j] = v }
                }
            }
        }
        try db.transaction {
            for (k, t) in part.enumerated() {
                if let v = vecs[k] {
                    let d = v.withUnsafeBufferPointer { Data(buffer: $0) }
                    _ = try db.run("INSERT OR REPLACE INTO file_clip (file_id, sig, v) VALUES (?,?,?)", t.id, t.sig, d)
                    okCount += 1
                } else if bufs[k] == nil {
                    // the thumbnail could not be decoded: record that, so it is not retried every run
                    _ = try db.run("INSERT OR REPLACE INTO file_clip (file_id, sig, v) VALUES (?,?,NULL)", t.id, t.sig)
                }
                // else: the model failed on a good thumbnail (transient ANE/memory error): leave it out so the next run retries
            }
        }
        prog.done += part.count; prog.write()
    }
    prog.write(force: true)
    try db.exec("DELETE FROM file_clip WHERE file_id NOT IN (SELECT id FROM files)")
    let el = Date().timeIntervalSince(t0)
    log("Search index finished: \(okCount)/\(todo.count) photos in \(String(format: "%.1f", el)) s (\(String(format: "%.1f", Double(todo.count) / max(el, 0.001))) photos/s)")
}

// MARK: - clip serve / text

private func jsonLine(_ o: Any) {
    if let d = try? JSONSerialization.data(withJSONObject: o, options: [.fragmentsAllowed]), let s = String(data: d, encoding: .utf8) {
        print(s); fflush(stdout)
    }
}

private final class ClipStore {
    var ids: [Int] = []
    var mat: [Float] = []
    var dim = 0
    var rowOf: [Int: Int] = [:]
    var stamp = (0, 0)
    var lastCheck = Date.distantPast
    let db: DB
    init(_ db: DB) { self.db = db }

    func currentStamp() -> (Int, Int) {
        var s = (0, 0)
        try? db.query("SELECT count(*), COALESCE(max(sig),0) FROM file_clip") { r in s = (r.int(0), r.int(1)) }
        return s
    }
    func reload() throws {
        var ids: [Int] = [], mat: [Float] = [], dim = 0
        let st = currentStamp()
        try db.query("SELECT file_id, v FROM file_clip WHERE v IS NOT NULL") { r in
            guard let d = r.blob(1) else { return }
            let n = d.count / 4
            if dim == 0 { dim = n }
            guard n == dim, n > 0 else { return }
            ids.append(r.int(0))
            d.withUnsafeBytes { mat.append(contentsOf: $0.bindMemory(to: Float.self)) }
        }
        self.ids = ids; self.mat = mat; self.dim = dim; stamp = st
        rowOf = Dictionary(uniqueKeysWithValues: ids.enumerated().map { ($1, $0) })
        lastCheck = Date()
    }
    func maybeReload() {
        guard Date().timeIntervalSince(lastCheck) >= 5 else { return }
        lastCheck = Date()
        let s = currentStamp()
        if s != stamp { try? reload() }
    }
    func vector(of id: Int) -> [Float]? {
        guard let r = rowOf[id] else { return nil }
        return Array(mat[(r * dim)..<((r + 1) * dim)])
    }
}

/// The query in English (MobileCLIP knows English): translated with Apple's on-device Translation (macOS 26+; languages
/// from System Settings › General › Language & Region › Translation Languages) when it is confidently in another installed
/// language, else as it is. Nothing leaves the Mac. `clip serve` runs off the main thread, which Translation needs.
private var translated: [String: String] = [:]
func toEnglish(_ q: String) -> String {
    guard #available(macOS 26.0, *) else { return q }
    if let t = translated[q] { return t }
    let words = q.split(whereSeparator: { $0 == " " }).count
    let r = NLLanguageRecognizer()
    r.processString(q)
    guard let lang = r.dominantLanguage, lang != .english, lang != .undetermined,
          (r.languageHypotheses(withMaximum: 1)[lang] ?? 0) > (words > 1 ? 0.5 : 0.8) else { return q }
    final class Box: @unchecked Sendable { var s: String; init(_ s: String) { self.s = s } }
    let out = Box(q), sem = DispatchSemaphore(value: 0)
    Task.detached {
        let src = Locale.Language(identifier: lang.rawValue), en = Locale.Language(identifier: "en")
        if await LanguageAvailability().status(from: src, to: en) == .installed,
           let t = try? await TranslationSession(installedSource: src, target: en).translate(q).targetText, !t.isEmpty { out.s = t }
        sem.signal()
    }
    if sem.wait(timeout: .now() + 8) == .timedOut { return q }
    if translated.count > 500 { translated.removeAll() }
    translated[q] = out.s
    return out.s
}

func runClipServe(_ p: Paths, models: URL) throws {
    let db = try DB(path: p.db.path)
    try db.exec(CLIP_SCHEMA)
    let store = ClipStore(db)
    try store.reload()
    let eng = try ClipEngine.load(models)
    jsonLine(["ready": true, "count": store.ids.count])
    while let line = readLine(strippingNewline: true) {
        if line.trimmingCharacters(in: .whitespaces).isEmpty { continue }
        autoreleasepool {
            do {
                guard let o = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else { throw DBError(description: "request must be a JSON object") }
                if o["reload"] as? Bool == true {
                    try store.reload()
                    jsonLine(["ok": true, "count": store.ids.count]); return
                }
                store.maybeReload()
                if let t = o["embed_text"] as? String {
                    jsonLine(["vec": try eng.embedText(toEnglish(t)).map { Double($0) }]); return
                }
                guard let terms = o["terms"] as? [[String: Any]], !terms.isEmpty else { throw DBError(description: "no terms") }
                guard store.dim > 0 else { jsonLine(["results": [Any]()]); return }
                var q = [Float](repeating: 0, count: store.dim)
                for t in terms {
                    let w = Float((t["w"] as? NSNumber)?.doubleValue ?? 1)
                    var v: [Float]
                    if let s = t["text"] as? String { v = try eng.embedText(toEnglish(s)) }
                    else if let path = t["image"] as? String {
                        guard let cg = ClipEngine.decode(url: URL(fileURLWithPath: path)), let e = eng.embedImage(cg) else { throw DBError(description: "cannot read image \(path)") }
                        v = e
                    } else if let f = (t["file"] as? NSNumber)?.intValue {
                        guard let e = store.vector(of: f) else { throw DBError(description: "no vector for file \(f)") }
                        v = e
                    } else { throw DBError(description: "bad term") }
                    guard v.count == store.dim else { throw DBError(description: "dimension mismatch") }
                    vDSP_vsma(v, 1, [w], q, 1, &q, 1, vDSP_Length(store.dim))
                }
                guard l2normalize(&q) else { throw DBError(description: "query cancels out") }
                var sims = [Float](repeating: 0, count: store.ids.count)
                cblas_sgemv(CblasRowMajor, CblasNoTrans, Int32(store.ids.count), Int32(store.dim), 1, store.mat, Int32(store.dim), q, 1, 0, &sims, 1)
                let minS = Float((o["min"] as? NSNumber)?.doubleValue ?? -2)
                let limit = (o["limit"] as? NSNumber)?.intValue ?? 500
                var cand: [Int]
                if let sub = o["ids"] as? [NSNumber] {
                    cand = sub.compactMap { store.rowOf[$0.intValue] }.filter { sims[$0] >= minS }
                } else {
                    cand = (0..<sims.count).filter { sims[$0] >= minS }
                }
                if cand.count > limit {
                    cand.sort { sims[$0] > sims[$1] }; cand = Array(cand.prefix(limit))
                } else { cand.sort { sims[$0] > sims[$1] } }
                let body = cand.map { "[\(store.ids[$0]),\(String(format: "%.4f", sims[$0]))]" }.joined(separator: ",")
                print("{\"results\":[\(body)]}"); fflush(stdout)
            } catch {
                jsonLine(["error": "\(error)"])
            }
        }
    }
}

func runClipText(models: URL, text: String) throws {
    let eng = try ClipEngine.load(models)
    let v = try eng.embedText(text)
    print("[" + v.map { String(format: "%.6f", $0) }.joined(separator: ",") + "]")
}
