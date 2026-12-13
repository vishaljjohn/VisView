// Duplicates: (1) exact copies (same bytes: files of equal size are hashed, SHA-256, read one at a time for slow drives);
// (2) the same picture saved again (Google Takeout re-encodes): taken within 1 s, same shape, near-identical 16x16 grey
// thumbnail (videos: same length too), and the same file name (ignoring "(1)") or another folder: bursts (IMG_0522, IMG_0523
// in one folder) are not duplicates; "-edited" copies and the app's edits never count. Results: dupe_groups, one suggested keeper per group (the page asks; only the user deletes).
import Foundation
import CryptoKit
import CoreGraphics
import ImageIO

let DUPE_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_hash (file_id INTEGER PRIMARY KEY, sig INTEGER, sha TEXT);
CREATE TABLE IF NOT EXISTS file_tiny (file_id INTEGER PRIMARY KEY, sig INTEGER, g BLOB);
CREATE TABLE IF NOT EXISTS dupe_groups (file_id INTEGER PRIMARY KEY, grp INTEGER, kind TEXT, keep INTEGER);
"""
let DUPE_MAD_PHOTO: Double = 3.0, DUPE_MAD_VIDEO: Double = 4.0   // mean |difference| of the 16x16 grey pixels (0–255)

func sha256File(_ path: String) -> String? {
    guard let h = FileHandle(forReadingAtPath: path) else { return nil }
    defer { try? h.close() }
    var hasher = SHA256()
    while true {
        let d = autoreleasepool { h.readData(ofLength: 4 << 20) }
        if d.isEmpty { break }
        hasher.update(data: d)
    }
    return hasher.finalize().map { String(format: "%02x", $0) }.joined()
}

func tinyGrey(_ jpg: Data) -> Data? {
    guard let src = CGImageSourceCreateWithData(jpg as CFData, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil),
          let ctx = CGContext(data: nil, width: 16, height: 16, bitsPerComponent: 8, bytesPerRow: 16, space: CGColorSpaceCreateDeviceGray(),
                              bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
    ctx.interpolationQuality = .medium
    ctx.draw(img, in: CGRect(x: 0, y: 0, width: 16, height: 16))
    guard let p = ctx.data else { return nil }
    return Data(bytes: p, count: 256)
}

/// keeper preference: an original folder beats a Google album, which beats Takeout's "Photos from YYYY"; then more pixels, bigger file
func keeperRank(_ path: String) -> Int {
    if path.range(of: #"(^|/)Photos from \d{4}/"#, options: .regularExpression) != nil { return 0 }
    if path.hasPrefix("Google Photos/") || path.contains("Takeout/") { return 1 }
    return 2
}

func runDupes(_ p: Paths) throws {
    let (db, tdb) = try openDBs(p)
    try db.exec(DUPE_SCHEMA)
    struct F { let id: Int; let path: String; let size: Int; let kind: String; let taken: Double?; let w: Int; let h: Int; let dur: Double; let sig: Int }
    var fs: [F] = []
    try db.query("""
        SELECT id, path, COALESCE(size,0), kind, taken, COALESCE(width,0), COALESCE(height,0), COALESCE(duration,0), CAST(COALESCE(scanned_at,0) AS INTEGER)
        FROM files WHERE status='ok' AND path NOT LIKE 'Edited Photos from App/%'
        """) { r in
        fs.append(F(id: r.int(0), path: r.text(1) ?? "", size: r.int(2), kind: r.text(3) ?? "", taken: r.doubleOpt(4), w: r.int(5), h: r.int(6), dur: r.double(7), sig: r.int(8)))
    }
    let byId = Dictionary(uniqueKeysWithValues: fs.map { ($0.id, $0) })
    var parent: [Int: Int] = [:]
    func find(_ x: Int) -> Int { var x = x; while let q = parent[x], q != x { x = q }; return x }
    func union(_ a: Int, _ b: Int) {
        if parent[a] == nil { parent[a] = a }
        if parent[b] == nil { parent[b] = b }
        let ra = find(a), rb = find(b)
        if ra != rb { parent[ra] = rb }
    }

    // 1. exact copies: hash files that share their size with another file
    var bySize: [Int: [Int]] = [:]
    for f in fs where f.size > 0 { bySize[f.size, default: []].append(f.id) }
    var cand = bySize.values.filter { $0.count > 1 }.flatMap { $0 }
    var sha: [Int: String] = [:], haveSig: [Int: Int] = [:]
    try db.query("SELECT file_id, sig, sha FROM file_hash") { r in haveSig[r.int(0)] = r.int(1); if let s = r.text(2) { sha[r.int(0)] = s } }
    cand = cand.filter { haveSig[$0] != byId[$0]!.sig }
    log("Duplicates: \(cand.count) same-size files to compare")
    let prog = Progress(p.progress)
    if !cand.isEmpty {
        prog.phase = "Looking for duplicate files"; prog.total = cand.count; prog.done = 0; prog.started = Date(); prog.write(force: true)
        for chunk in stride(from: 0, to: cand.count, by: 50) {
            let part = Array(cand[chunk..<min(chunk + 50, cand.count)])
            var res: [(Int, String?)] = []
            for id in part { res.append((id, sha256File(p.photos.appendingPathComponent(byId[id]!.path).path))) }   // one at a time
            try db.transaction { for (id, s) in res { sha[id] = s; _ = try db.run("INSERT OR REPLACE INTO file_hash (file_id, sig, sha) VALUES (?,?,?)", id, byId[id]!.sig, s) } }
            prog.done += part.count; prog.write()
        }
    }
    var bySha: [String: [Int]] = [:]
    for (id, s) in sha where byId[id] != nil && bySize[byId[id]!.size, default: []].count > 1 { bySha[s, default: []].append(id) }
    for ids in bySha.values where ids.count > 1 { for i in ids.dropFirst() { union(ids[0], i) } }

    // 2. the same picture saved again: tiny grey thumbnails of pictures taken within a second of each other
    var tiny: [Int: [UInt8]] = [:], tinySig: [Int: Int] = [:]
    try db.query("SELECT file_id, sig, g FROM file_tiny") { r in tinySig[r.int(0)] = r.int(1); if let g = r.blob(2) { tiny[r.int(0)] = [UInt8](g) } }
    let dated = fs.filter { $0.taken != nil && $0.taken! > 0 }.sorted { $0.taken! < $1.taken! }
    var near = Set<Int>()   // only pictures with a neighbour in time need a tiny thumbnail
    for i in 0..<dated.count {
        var j = i + 1
        while j < dated.count, dated[j].taken! - dated[i].taken! <= 1 { if dated[j].kind == dated[i].kind { near.insert(dated[i].id); near.insert(dated[j].id) }; j += 1 }
    }
    let todo = near.filter { tinySig[$0] != byId[$0]!.sig }
    if !todo.isEmpty {
        for chunk in stride(from: 0, to: todo.count, by: 400) {
            let part = Array(todo)[chunk..<min(chunk + 400, todo.count)]
            var out: [(Int, Data?)] = []
            for id in part {
                var jpg: Data? = nil
                try tdb.query("SELECT jpg FROM thumbs WHERE file_id=?", id) { r in jpg = r.blob(0) }
                out.append((id, jpg.flatMap(tinyGrey)))
            }
            try db.transaction { for (id, g) in out { if let g = g { tiny[id] = [UInt8](g) }; _ = try db.run("INSERT OR REPLACE INTO file_tiny (file_id, sig, g) VALUES (?,?,?)", id, byId[id]!.sig, g) } }
        }
    }
    func stem(_ path: String) -> String {
        let s = ((path as NSString).lastPathComponent as NSString).deletingPathExtension.lowercased()
        return s.replacingOccurrences(of: #"\s*\(\d+\)$"#, with: "", options: .regularExpression)
    }
    func folder(_ path: String) -> String { (path as NSString).deletingLastPathComponent }
    var resaved = 0
    for i in 0..<dated.count {
        let a = dated[i]
        guard let ga = tiny[a.id], a.w > 0, a.h > 0 else { continue }
        var j = i + 1
        while j < dated.count, dated[j].taken! - a.taken! <= 1 {
            let b = dated[j]; j += 1
            guard b.kind == a.kind, let gb = tiny[b.id], b.w > 0, b.h > 0 else { continue }
            if parent[a.id] != nil && parent[b.id] != nil && find(a.id) == find(b.id) { continue }
            if abs(Double(a.w) / Double(a.h) - Double(b.w) / Double(b.h)) > 0.02 * Double(a.w) / Double(a.h) { continue }
            let sa = stem(a.path), sb = stem(b.path)
            if sa.contains("-edited") != sb.contains("-edited") { continue }   // an edit and its original are both kept
            // same folder: only a copy if the names match and say which picture (IMG_0478 / IMG_0478(1); not lp_image(9) / (10))
            if folder(a.path) == folder(b.path) && (sa != sb || sa.range(of: #"\d{3}"#, options: .regularExpression) == nil) { continue }
            if a.kind == "video" && abs(a.dur - b.dur) > 0.3 { continue }
            var d = 0
            for k in 0..<256 { d += abs(Int(ga[k]) - Int(gb[k])) }
            if Double(d) / 256 <= (a.kind == "video" ? DUPE_MAD_VIDEO : DUPE_MAD_PHOTO) { union(a.id, b.id); resaved += 1 }
        }
    }

    // 3. groups + keeper
    var groups: [Int: [Int]] = [:]
    for id in parent.keys { groups[find(id), default: []].append(id) }
    try db.transaction {
        try db.exec("DELETE FROM dupe_groups")
        for (_, ids) in groups where ids.count > 1 {
            let fsG = ids.map { byId[$0]! }
            let exact = Set(ids.map { sha[$0] ?? "-\($0)" }).count == 1
            let keep = fsG.max { (keeperRank($0.path), $0.w * $0.h, $0.size, -$0.path.count, -$0.id) < (keeperRank($1.path), $1.w * $1.h, $1.size, -$1.path.count, -$1.id) }!.id
            let grp = ids.min()!
            for id in ids { _ = try db.run("INSERT INTO dupe_groups (file_id, grp, kind, keep) VALUES (?,?,?,?)", id, grp, exact ? "exact" : "resaved", id == keep ? 1 : 0) }
        }
    }
    try db.exec("DELETE FROM file_hash WHERE file_id NOT IN (SELECT id FROM files)")
    try db.exec("DELETE FROM file_tiny WHERE file_id NOT IN (SELECT id FROM files)")
    let ng = groups.values.filter { $0.count > 1 }
    log("Duplicates: \(ng.count) groups (\(ng.reduce(0) { $0 + $1.count - 1 }) extra copies; \(resaved) re-saved matches)")
}
