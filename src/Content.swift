// What is in each picture (things, scenes, documents) and any text in it, for search.
// Uses Apple's on-device Vision models: image classification (≈1,300 everyday labels) and text recognition (OCR).
// Photos are only read (orientation applied by loadImage); results go to index.sqlite.
import Foundation
import Vision
import CoreImage
import ImageIO

let CONTENT_VERSION = 1

let CONTENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_labels (file_id INTEGER, label TEXT, conf REAL, PRIMARY KEY(file_id, label));
CREATE INDEX IF NOT EXISTS file_labels_label ON file_labels(label);
CREATE TABLE IF NOT EXISTS file_text (file_id INTEGER PRIMARY KEY, text TEXT);
CREATE TABLE IF NOT EXISTS live_pairs (video_id INTEGER PRIMARY KEY, photo_id INTEGER);
CREATE TABLE IF NOT EXISTS content_scan (file_id INTEGER PRIMARY KEY, v INTEGER, mtime REAL, at REAL);
"""

struct ContentResult { var labels: [(String, Float)] = []; var text: String? = nil }

/// Labels that are true but useless for search (they are on almost every photo).
let boringLabels: Set<String> = ["people", "adult", "person", "structure", "material", "textile", "indoor", "outdoor", "machine", "consumer_electronics"]

func analyzeContent(_ img: CGImage) -> ContentResult {
    var out = ContentResult()
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    let classify = VNClassifyImageRequest()
    let textBoxes = VNDetectTextRectanglesRequest()
    textBoxes.reportCharacterBoxes = false
    try? handler.perform([classify, textBoxes])
    if let obs = classify.results {
        // (Vision's hasMinimumPrecision filter turned out to reject nearly every correct label; a confidence
        //  cut-off checked on sample photos works better)
        var keep: [(String, Float)] = []
        for o in obs where o.confidence >= 0.3 {
            if boringLabels.contains(o.identifier) { continue }
            keep.append((o.identifier, o.confidence))
        }
        out.labels = Array(keep.sorted { $0.1 > $1.1 }.prefix(20))
    }
    // OCR is slow: only where the fast detector sees some text
    let nBoxes = textBoxes.results?.count ?? 0
    if nBoxes > 0 {
        let ocr = VNRecognizeTextRequest()
        ocr.recognitionLevel = .accurate
        ocr.usesLanguageCorrection = true
        ocr.minimumTextHeight = 0.012
        try? handler.perform([ocr])
        let lines = (ocr.results ?? []).compactMap { r -> String? in
            guard let c = r.topCandidates(1).first, c.confidence >= 0.35 else { return nil }
            let s = c.string.trimmingCharacters(in: .whitespacesAndNewlines)
            return s.count >= 2 ? s : nil
        }
        // words of one or two letters scattered on a photo are mostly noise; keep the text if it has a real word
        let joined = lines.joined(separator: "\n")
        let alnum = joined.unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) }.count
        if alnum >= 6, joined.range(of: "[A-Za-z0-9]{3,}", options: .regularExpression) != nil {
            out.text = String(joined.prefix(6000))
        }
    }
    return out
}

func runContent(_ p: Paths, workers: Int, limit: Int?, everything: Bool = false) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(CONTENT_SCHEMA)
    let prog = Progress(p.progress)
    prog.phase = "Recognizing things & text"; prog.write(force: true)

    struct Item { let id: Int; let rel: String; let kind: String; let mtime: Double }
    var todo: [Item] = []
    try db.query("""
        SELECT fi.id, fi.path, fi.kind, fi.mtime FROM files fi LEFT JOIN content_scan cs ON cs.file_id=fi.id
        WHERE fi.status='ok' AND (\(everything ? "1" : "0") OR cs.file_id IS NULL OR cs.v < ? OR ABS(cs.mtime - fi.mtime) > 1)
          AND fi.id NOT IN (SELECT video_id FROM live_pairs)
        ORDER BY fi.taken DESC
        """, CONTENT_VERSION) { r in
        todo.append(Item(id: r.int(0), rel: r.text(1)!, kind: r.text(2) ?? "photo", mtime: r.double(3)))
    }
    if let l = limit { todo = Array(todo.prefix(l)) }
    log("\(todo.count) files to look at for things & text")
    prog.total = todo.count; prog.started = Date(); prog.write(force: true)
    if todo.isEmpty { return }

    let next = NSLock(); var idx = 0
    let statLock = NSLock()
    let group = DispatchGroup()
    var nText = 0
    for _ in 0..<workers {
        group.enter()
        let th = Thread {
            defer { group.leave() }
            while true {
                next.lock(); let i = idx; idx += 1; next.unlock()
                if i >= todo.count { return }
                autoreleasepool {
                    let it = todo[i]
                    var img: CGImage? = nil
                    if it.kind == "photo" {
                        img = loadImage(url: p.photos.appendingPathComponent(it.rel), maxPixel: 1600)?.0
                    } else {
                        // videos: their poster frame (already stored as the grid thumbnail)
                        var d: Data? = nil
                        try? tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", it.id) { r in d = r.blob(0) }
                        if let d = d, let src = CGImageSourceCreateWithData(d as CFData, nil) {
                            img = CGImageSourceCreateImageAtIndex(src, 0, nil)
                        }
                    }
                    let res = img.map(analyzeContent) ?? ContentResult()
                    do {
                        try db.transaction {
                            _ = try db.run("DELETE FROM file_labels WHERE file_id=?", it.id)
                            for (l, c) in res.labels {
                                _ = try db.run("INSERT OR REPLACE INTO file_labels (file_id, label, conf) VALUES (?,?,?)", it.id, l, c)
                            }
                            if let t = res.text {
                                _ = try db.run("INSERT OR REPLACE INTO file_text (file_id, text) VALUES (?,?)", it.id, t)
                            } else {
                                _ = try db.run("DELETE FROM file_text WHERE file_id=?", it.id)
                            }
                            _ = try db.run("INSERT OR REPLACE INTO content_scan (file_id, v, mtime, at) VALUES (?,?,?,?)",
                                           it.id, CONTENT_VERSION, it.mtime, Date().timeIntervalSince1970)
                        }
                    } catch { log("DB error (content) for \(it.rel): \(error)") }
                    statLock.lock()
                    prog.done += 1; prog.current = it.rel
                    if res.text != nil { nText += 1 }
                    if prog.done % 200 == 0 {
                        let el = Date().timeIntervalSince(prog.started)
                        log("things & text: \(prog.done)/\(prog.total), \(nText) with text, \(String(format: "%.1f", Double(prog.done) / el)) files/s")
                    }
                    prog.write()
                    statLock.unlock()
                }
            }
        }
        th.stackSize = 8 << 20
        th.start()
    }
    group.wait()
    prog.write(force: true)
    log("Things & text finished: \(prog.done) files, \(nText) with readable text")
}

/// content <image> : print what the models see (debugging)
func debugContent(_ path: String) {
    guard let (img, _) = loadImage(url: URL(fileURLWithPath: path), maxPixel: 1600) else { print("cannot read"); return }
    let h = VNImageRequestHandler(cgImage: img, options: [:]); let rq = VNClassifyImageRequest(); try? h.perform([rq])
    for o in (rq.results ?? []).prefix(12) {
        print(String(format: "raw %.3f p.5r.1=%d p.7r.05=%d", o.confidence, o.hasMinimumPrecision(0.5, forRecall: 0.1) ? 1 : 0, o.hasMinimumPrecision(0.7, forRecall: 0.05) ? 1 : 0), o.identifier)
    }
    let r = analyzeContent(img)
    for (l, c) in r.labels { print(String(format: "%.2f", c), l) }
    print("--- text ---"); print(r.text ?? "(none)")
}

// MARK: - word meanings for search (offline: macOS's built-in English word embedding)
import NaturalLanguage

/// `facegroups words w1 w2 …` prints {"w1": ["label", …], …}: the recognised things in this library that mean the
/// same as each word (puppy → dog, automobile → car, ocean → sea). Used by the app's search.
func runWords(_ p: Paths, _ words: [String]) throws {
    var out: [String: [String]] = [:]
    defer {
        let d = (try? JSONSerialization.data(withJSONObject: out, options: [])) ?? Data("{}".utf8)
        print(String(data: d, encoding: .utf8) ?? "{}")
    }
    guard let e = NLEmbedding.wordEmbedding(for: .english) else { return }
    var labels: [String] = []
    if words.first == "-" {   // labels come on stdin, one per line (the app already has them; reading the index cold takes seconds)
        while let l = readLine() { if !l.isEmpty { labels.append(l) } }
    } else {
        let db = try DB(path: p.db.path)
        _ = try? db.query("SELECT label FROM file_labels GROUP BY label") { r in labels.append(r.text(0) ?? "") }
    }
    let words = words.first == "-" ? Array(words.dropFirst()) : words
    func wv(_ w: String) -> [Double]? { e.vector(for: w) ?? e.vector(for: w.capitalized) ?? e.vector(for: w.uppercased()) }
    func vec(_ s: String) -> [Double]? {
        let parts = s.split(whereSeparator: { $0 == "_" || $0 == " " }).map(String.init).compactMap(wv)
        guard !parts.isEmpty else { return nil }
        var v = [Double](repeating: 0, count: e.dimension)
        for x in parts { for i in 0..<v.count { v[i] += x[i] } }
        let n = sqrt(v.reduce(0) { $0 + $1 * $1 }); return n > 0 ? v.map { $0 / n } : nil
    }
    let LV = labels.compactMap { l in vec(l).map { (l, $0) } }
    for w in words {
        let key = w.lowercased()
        guard let q = vec(key) else { out[key] = []; continue }
        let r = LV.map { ($0.0, zip($0.1, q).reduce(0) { $0 + $1.0 * $1.1 }) }.sorted { $0.1 > $1.1 }
        var pick = r.filter { $0.1 >= 0.75 }.prefix(6).map { $0.0 }
        if pick.isEmpty, let b = r.first, b.1 >= 0.62 { pick = r.filter { $0.1 >= b.1 - 0.015 }.prefix(2).map { $0.0 } }
        out[key] = Array(pick)
    }
}
