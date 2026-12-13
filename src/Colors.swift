// Main colours of each photo, for searches like "red", "blue sky" or "black and white".
// Works from the grid thumbnails already in thumbs.sqlite, so it never re-reads the photos and takes about a minute.
import Foundation
import CoreGraphics
import ImageIO

let COLOR_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_colors (file_id INTEGER, color TEXT, frac REAL, PRIMARY KEY(file_id, color));
CREATE INDEX IF NOT EXISTS file_colors_color ON file_colors(color, frac);
CREATE TABLE IF NOT EXISTS color_scan (file_id INTEGER PRIMARY KEY, sig INTEGER);
"""

/// Colour name of one pixel (r, g, b in 0...1), or nil for pixels too dull to name.
@inline(__always) func colorName(_ r: Double, _ g: Double, _ b: Double) -> String? {
    let mx = max(r, g, b), mn = min(r, g, b), v = mx, d = mx - mn
    let s = mx > 0 ? d / mx : 0
    if v < 0.16 { return "black" }
    if s < 0.14 || d < 0.07 { return v > 0.83 ? "white" : (v < 0.3 ? "black" : "gray") }
    if s < 0.28 { return nil }   // washed-out: neither clearly a colour nor gray
    var h: Double
    if mx == r { h = (g - b) / d } else if mx == g { h = (b - r) / d + 2 } else { h = (r - g) / d + 4 }
    h *= 60; if h < 0 { h += 360 }
    switch h {
    case ..<14, 345...:
        if s < 0.55 { return v > 0.75 ? "pink" : (v < 0.6 ? "brown" : nil) }   // skin tones fall here
        return v < 0.4 ? "brown" : "red"
    case 14..<42:
        return (v < 0.62 || s < 0.55) ? "brown" : "orange"
    case 42..<68: return v < 0.5 ? "brown" : "yellow"
    case 68..<160: return "green"
    case 160..<195: return "teal"
    case 195..<255: return "blue"
    case 255..<290: return "purple"
    default: return "pink"   // 290..<345 magenta / pink
    }
}

/// Fractions of the picture in each colour. The middle counts double (that is usually the subject).
/// "bw" is set when the whole picture has almost no colour (black-and-white or sepia-free grayscale).
func colorFractions(_ img: CGImage) -> [String: Double] {
    let W = 40, H = 40
    var px = [UInt8](repeating: 0, count: W * H * 4)
    guard let ctx = CGContext(data: &px, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W * 4,
                              space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return [:] }
    ctx.interpolationQuality = .medium
    ctx.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H))
    var acc: [String: Double] = [:]
    var total = 0.0, satSum = 0.0
    for y in 0..<H {
        for x in 0..<W {
            let i = (y * W + x) * 4
            let r = Double(px[i]) / 255, g = Double(px[i + 1]) / 255, b = Double(px[i + 2]) / 255
            let mid = abs(Double(x) - Double(W - 1) / 2) < Double(W) / 4 && abs(Double(y) - Double(H - 1) / 2) < Double(H) / 4
            let w = mid ? 2.0 : 1.0
            total += w
            let mx = max(r, g, b), mn = min(r, g, b)
            satSum += (mx - mn) * w
            if let n = colorName(r, g, b) { acc[n, default: 0] += w }
        }
    }
    guard total > 0 else { return [:] }
    var out: [String: Double] = [:]
    for (k, v) in acc where v / total >= 0.02 { out[k] = v / total }
    // black-and-white photos: no colour, yet not just a dark night shot or a white page / screenshot
    if satSum / total < 0.035 && (out["black"] ?? 0) < 0.55 && (out["white"] ?? 0) < 0.45 && (out["gray"] ?? 0) >= 0.25 { out["bw"] = 1 }
    return out
}

func runColors(_ p: Paths, everything: Bool = false) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(COLOR_SCHEMA)
    var have: [Int: Int] = [:]
    if !everything { try db.query("SELECT file_id, sig FROM color_scan") { r in have[r.int(0)] = r.int(1) } }
    // a file's thumbnail is remade whenever the file is re-analysed, so its analysis time tells us when to redo the colours
    // (reading the thumbnails themselves just to check would mean reading ~1 GB from the disk every scan)
    struct T { let id: Int; let sig: Int }
    var todo: [T] = []
    try db.query("SELECT id, CAST(COALESCE(scanned_at, 0) AS INTEGER) FROM files WHERE status='ok'") { r in
        let id = r.int(0), sig = r.int(1)
        if have[id] != sig { todo.append(T(id: id, sig: sig)) }
    }
    log("\(todo.count) photos to look at for colours")
    if todo.isEmpty { return }
    let prog = Progress(p.progress)
    prog.phase = "Finding colours"; prog.total = todo.count; prog.done = 0; prog.started = Date(); prog.write(force: true)
    let t0 = Date()
    for chunk in stride(from: 0, to: todo.count, by: 500) {
        let part = Array(todo[chunk..<min(chunk + 500, todo.count)])
        var results = [(Int, Int, [String: Double])](repeating: (0, 0, [:]), count: part.count)
        var blobs = [Data?](repeating: nil, count: part.count)
        for (k, t) in part.enumerated() {
            try tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", t.id) { r in blobs[k] = r.blob(0) }
        }
        results.withUnsafeMutableBufferPointer { out in
        DispatchQueue.concurrentPerform(iterations: part.count) { k in
            autoreleasepool {
                var f: [String: Double] = [:]
                if let d = blobs[k], let src = CGImageSourceCreateWithData(d as CFData, nil) {
                    let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                                 kCGImageSourceThumbnailMaxPixelSize: 80]
                    if let img = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) { f = colorFractions(img) }
                }
                out[k] = (part[k].id, part[k].sig, f)
            }
        }
        }
        try db.transaction {
            for (id, sig, f) in results {
                _ = try db.run("DELETE FROM file_colors WHERE file_id=?", id)
                for (c, v) in f { _ = try db.run("INSERT INTO file_colors (file_id, color, frac) VALUES (?,?,?)", id, c, v) }
                _ = try db.run("INSERT OR REPLACE INTO color_scan (file_id, sig) VALUES (?,?)", id, sig)
            }
        }
        prog.done += part.count; prog.write()
    }
    prog.write(force: true)
    try db.exec("DELETE FROM file_colors WHERE file_id NOT IN (SELECT id FROM files); DELETE FROM color_scan WHERE file_id NOT IN (SELECT id FROM files);")
    log("Colours finished: \(todo.count) photos in \(String(format: "%.0f", Date().timeIntervalSince(t0))) s")
}
