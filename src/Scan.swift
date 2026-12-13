// Incremental library scan: metadata, Takeout sidecars, faces, thumbnails.
import Foundation
import ImageIO
import CoreImage
import Vision

let SCAN_VERSION = 4       // bump to re-try files that failed
let MIN_OK_VERSION = 4     // bump to re-analyse every file (e.g. new face model)

struct Paths {
    let photos: URL      // the Photos folder
    let app: URL         // _FaceGroups
    var data: URL { app.appendingPathComponent("data") }
    var db: URL { data.appendingPathComponent("index.sqlite") }
    var thumbsDB: URL { data.appendingPathComponent("thumbs.sqlite") }
    var progress: URL { data.appendingPathComponent("progress.json") }
}

let skipTopLevel: Set<String> = ["Duplicates", "_FaceGroups"]
/// Folders that are really packages (apps, other photo apps' libraries): their insides are never photos of yours to index.
let skipPackageExts: Set<String> = ["app", "photoslibrary", "aplibrary", "migratedphotolibrary", "photolibrary", "lrdata", "lrcat-data",
                                    "fcpbundle", "imovielibrary", "tvlibrary", "musiclibrary", "bundle", "framework", "xcarchive"]

struct Candidate { let rel: String; let url: URL; let size: Int64; let mtime: Double; let kind: String; let sidecar: String?; var dataless = false }

/// iCloud Drive, Dropbox, Google Drive and OneDrive leave "online only" files on disk as empty placeholders (SF_DATALESS).
/// Reading one downloads it, so the scan leaves those alone instead of pulling a whole cloud library down.
func isDataless(_ path: String) -> Bool {
    var st = stat()
    return lstat(path, &st) == 0 && (st.st_flags & 0x40000000) != 0
}

/// Folders the last walk could not read (unplugged drive, no permission): files under them must not be treated as deleted.
var unreadableDirs: [String] = []

func walkLibrary(_ p: Paths, only: String? = nil) -> [Candidate] {
    var out: [Candidate] = []
    unreadableDirs = []
    let fm = FileManager.default
    let appPath = p.app.standardizedFileURL.resolvingSymlinksInPath().path
    let keys: [URLResourceKey] = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey, .isHiddenKey]
    func visit(_ dir: URL, rel: String) {
        guard let items = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: keys, options: [.skipsHiddenFiles]) else { unreadableDirs.append(rel); return }
        let names = items.map { $0.lastPathComponent }
        let sidecars = SidecarIndex(names.filter { $0.lowercased().hasSuffix(".json") })
        for u in items.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
            let name = u.lastPathComponent
            if name.hasPrefix(".") || name.hasPrefix("._") { continue }
            let r = rel.isEmpty ? name : rel + "/" + name
            let v = try? u.resourceValues(forKeys: Set(keys))
            if v?.isDirectory == true {
                if rel.isEmpty && skipTopLevel.contains(name) { continue }
                if u.standardizedFileURL.resolvingSymlinksInPath().path == appPath { continue }   // never index the app's own folder, whatever it is called
                if skipPackageExts.contains(u.pathExtension.lowercased()) { continue }
                visit(u, rel: r)
                continue
            }
            let ext = u.pathExtension.lowercased()
            let kind: String
            if photoExts.contains(ext) { kind = "photo" } else if videoExts.contains(ext) { kind = "video" } else { continue }
            let sc = sidecars.find(name).map { rel.isEmpty ? $0 : rel + "/" + $0 }
            out.append(Candidate(rel: r, url: u, size: Int64(v?.fileSize ?? 0),
                                 mtime: v?.contentModificationDate?.timeIntervalSince1970 ?? 0, kind: kind, sidecar: sc,
                                 dataless: isDataless(u.path)))
        }
    }
    if let o = only?.trimmingCharacters(in: CharacterSet(charactersIn: "/")), !o.isEmpty, !o.split(separator: "/").contains("..") {
        visit(p.photos.appendingPathComponent(o), rel: o)
    } else {
        visit(p.photos, rel: "")
    }
    return out
}

struct Processed {
    var c: Candidate
    var status = "ok"; var error: String?
    var meta = Meta()
    var takeout: Takeout?
    var faces: [FaceResult] = []
    var thumb: Data?; var tw = 0, th = 0
}

func process(_ c: Candidate, photosRoot: URL) -> Processed {
    var r = Processed(c: c)
    if let sc = c.sidecar { r.takeout = readTakeout(photosRoot.appendingPathComponent(sc), rel: sc) }
    if c.kind == "photo" {
        guard let (img, props) = loadImage(url: c.url, maxPixel: ANALYSIS_MAX) else {
            r.status = "error"; r.error = "could not decode image"; return r
        }
        r.meta = photoMeta(props, img: img)
        r.faces = detectFaces(img, t: 0)
        let g = scaled(img, maxSide: GRID_THUMB)
        r.thumb = jpegData(g, quality: 0.72); r.tw = g.width; r.th = g.height
    } else {
        do {
            let v: VideoInfo
            do { v = try readVideo(url: c.url, maxPixel: 1280) } catch {
                // a format macOS can't open (real WMV, MKV, FLV, RealVideo …): read it through the ffmpeg add-on, if installed
                guard let fv = readVideoWithFFmpeg(url: c.url, maxPixel: 1280) else { throw error }
                v = fv
            }
            r.meta = v.meta
            var kept: [FaceResult] = []
            for (t, img) in v.frames {
                for f in detectFaces(img, t: t) {
                    // the same person in consecutive frames: keep only the best-quality, clearly different shots
                    if let j = kept.firstIndex(where: { cosine($0.emb, f.emb) > 0.88 }) {
                        if (f.quality ?? 0) > (kept[j].quality ?? 0) + 0.1 { kept[j] = f }
                    } else { kept.append(f) }
                }
            }
            r.faces = kept
            if let first = v.frames.first?.1 {
                let g = scaled(first, maxSide: GRID_THUMB)
                r.thumb = jpegData(g, quality: 0.72); r.tw = g.width; r.th = g.height
            }
        } catch {
            let ext = c.url.pathExtension.lowercased()
            r.status = ["avi", "wmv", "vob", "3gp", "3gpp", "mkv", "webm", "flv", "asf", "mpg", "mpeg"].contains(ext) ? "unsupported" : "error"
            r.error = "\(error.localizedDescription)"
        }
    }
    // Choose date / location by priority (a date in the future or before 1900 is a broken clock: skip it)
    let plausible: (Double) -> Bool = { $0 > -2_208_988_800 && $0 < Date().timeIntervalSince1970 + 2 * 86400 }
    if let t = r.meta.taken, !plausible(t) { r.meta.taken = nil; r.meta.takenSrc = nil }
    if r.meta.taken == nil, let t = r.takeout?.taken, plausible(t) { r.meta.taken = t; r.meta.takenSrc = "takeout" }
    if r.meta.taken == nil, let t = dateFromFilename(c.url.lastPathComponent), plausible(t) { r.meta.taken = t; r.meta.takenSrc = "filename" }
    if r.meta.taken == nil, c.mtime > 0, plausible(c.mtime) { r.meta.taken = c.mtime; r.meta.takenSrc = "mtime" }
    if r.meta.lat == nil, let la = r.takeout?.lat, let lo = r.takeout?.lon { r.meta.lat = la; r.meta.lon = lo; r.meta.geoSrc = "takeout" }
    return r
}

func embData(_ v: [Float]) -> Data { v.withUnsafeBufferPointer { Data(buffer: $0) } }
func embFrom(_ d: Data) -> [Float] {
    d.withUnsafeBytes { p in Array(p.bindMemory(to: Float.self)) }
}

func iou(_ a: CGRect, _ b: CGRect) -> Double {
    let i = a.intersection(b); if i.isNull { return 0 }
    let ia = Double(i.width * i.height)
    return ia / Double(a.width * a.height + b.width * b.height - i.width * i.height)
}

final class Progress {
    let url: URL; var phase = ""; var done = 0; var total = 0; var faces = 0; var errors = 0; var started = Date()
    var lastWrite = Date.distantPast; var current = ""
    init(_ u: URL) { url = u }
    func write(force: Bool = false, finished: Bool = false) {
        if !force && Date().timeIntervalSince(lastWrite) < 2 { return }
        lastWrite = Date()
        let el = Date().timeIntervalSince(started)
        let eta = done > 0 ? el / Double(done) * Double(total - done) : 0
        let o: [String: Any] = ["phase": phase, "done": done, "total": total, "faces": faces, "errors": errors,
                                "elapsed": Int(el), "eta": Int(eta), "current": current, "running": !finished,
                                "pid": Int(getpid()), "updated": Date().timeIntervalSince1970]
        if let d = try? JSONSerialization.data(withJSONObject: o) { try? d.write(to: url, options: .atomic) }
    }
}

func log(_ s: String) {
    let f = DateFormatter(); f.dateFormat = "HH:mm:ss"
    print("[\(f.string(from: Date()))] \(s)"); fflush(stdout)
}

func openDBs(_ p: Paths) throws -> (DB, DB) {
    try FileManager.default.createDirectory(at: p.data, withIntermediateDirectories: true)
    let db = try DB(path: p.db.path)
    try db.exec(SCHEMA)
    try db.exec(REVIEW_SCHEMA)
    // migrations for databases created by older versions
    _ = try? db.exec("ALTER TABLE faces ADD COLUMN manual INTEGER DEFAULT 0")
    _ = try? db.exec("ALTER TABLE faces ADD COLUMN emb2 BLOB")       // second face print (FaceModel.swift), optional
    _ = try? db.exec("ALTER TABLE faces ADD COLUMN body BLOB")       // clothing print (BodyModel.swift)
    _ = try? db.exec("ALTER TABLE faces ADD COLUMN body_model TEXT")
    _ = try? db.exec("ALTER TABLE faces ADD COLUMN model2 TEXT")
    let tdb = try DB(path: p.thumbsDB.path)
    try tdb.exec(THUMB_SCHEMA)
    return (db, tdb)
}

func runScan(_ p: Paths, workers: Int, limit: Int?, only: String?, everything: Bool = false) throws {
    let (db, tdb) = try openDBs(p)
    let prog = Progress(p.progress)
    prog.phase = "Listing files"; prog.write(force: true)
    log("Listing files in \(p.photos.path) …")
    let cands = walkLibrary(p, only: only)
    log("Found \(cands.count) photos/videos")

    var existing: [String: (Int, Int64, Double, Int, String)] = [:]
    try db.query("SELECT id, path, size, mtime, COALESCE(scan_version,0), COALESCE(status,'') FROM files") { r in
        existing[r.text(1)!] = (r.int(0), Int64(r.int(2)), r.double(3), r.int(4), r.text(5) ?? "")
    }
    // Remove files that disappeared (only when scanning the whole library)
    if only == nil {
        let present = Set(cands.map { $0.rel })
        // files deleted in the app wait in the Trash (Recently deleted): keep their faces and names in case they come back
        var gone = existing.filter { !present.contains($0.key) && $0.value.4 != "deleted" }
        // Safety: an unplugged or unreadable drive looks like "everything was deleted". Never drop the index (and the
        // names you gave faces) for that: skip files under folders we couldn't read, and stop if most of the library vanished.
        if unreadableDirs.contains("") || !FileManager.default.fileExists(atPath: p.photos.path) {
            log("The library folder can't be read (is the drive connected?) — nothing removed from the index")
            gone = [:]
        } else if !unreadableDirs.isEmpty {
            gone = gone.filter { g in !unreadableDirs.contains { g.key.hasPrefix($0 + "/") } }
        }
        if !gone.isEmpty {
            // Files that were moved or renamed keep their faces, names, things/text, favorites and albums:
            // match a vanished entry to a new file with the same size and modified time (same name preferred).
            func mkey(_ size: Int64, _ mt: Double) -> String { "\(size)|\(Int(mt.rounded()))" }
            var goneBy: [String: [String]] = [:]
            for (rel, v) in gone { goneBy[mkey(v.1, v.2), default: []].append(rel) }
            var freshBy: [String: [Candidate]] = [:]
            for c in cands where existing[c.rel] == nil { freshBy[mkey(c.size, c.mtime), default: []].append(c) }
            var moves: [(old: String, new: Candidate)] = []
            for (k, olds) in goneBy {
                guard let news = freshBy[k] else { continue }
                var used = Set<String>(); var leftOld: [String] = []
                for o in olds.sorted() {
                    let name = (o as NSString).lastPathComponent
                    if let n = news.first(where: { !used.contains($0.rel) && ($0.rel as NSString).lastPathComponent == name }) {
                        used.insert(n.rel); moves.append((o, n))
                    } else { leftOld.append(o) }
                }
                let leftNew = news.filter { !used.contains($0.rel) }
                if leftOld.count == 1 && leftNew.count == 1 { moves.append((leftOld[0], leftNew[0])) }   // renamed
            }
            if !moves.isEmpty {
                log("Keeping \(moves.count) moved or renamed files (no re-analysis needed)")
                try db.transaction {
                    for m in moves {
                        let v = gone[m.old]!
                        let folder = String(m.new.rel.split(separator: "/").first ?? "")
                        try db.run("UPDATE files SET path=?, folder=?, sidecar=COALESCE(?, sidecar) WHERE id=?", m.new.rel, folder, m.new.sidecar, v.0)
                        _ = try? db.run("UPDATE favorites SET path=? WHERE path=?", m.new.rel, m.old)
                        _ = try? db.run("UPDATE OR IGNORE album_items SET path=? WHERE path=?", m.new.rel, m.old)
                        _ = try? db.run("UPDATE albums SET cover_path=? WHERE cover_path=?", m.new.rel, m.old)
                        existing.removeValue(forKey: m.old); existing[m.new.rel] = v; gone.removeValue(forKey: m.old)
                    }
                }
            }
        }
        let live = existing.values.filter { $0.4 != "deleted" }.count
        if gone.count > 500 && gone.count * 2 > live && !CommandLine.arguments.contains("--allow-mass-removal") {
            log("\(gone.count) of \(live) files seem to be missing — that looks like a disconnected drive or a moved library, so nothing was removed from the index")
            gone = [:]
        }
        if !gone.isEmpty {
            log("Removing \(gone.count) files no longer in the library from the index")
            try db.transaction {
                for (_, v) in gone { try db.run("DELETE FROM files WHERE id=?", v.0) }
            }
            try tdb.transaction { for (_, v) in gone { try tdb.run("DELETE FROM thumbs WHERE file_id=?", v.0) } }
        }
        // tables without foreign keys: drop rows that point at files/faces that no longer exist
        for sql in ["DELETE FROM file_labels WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM file_text WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM content_scan WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM file_colors WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM color_scan WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM file_features WHERE file_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM live_pairs WHERE video_id NOT IN (SELECT id FROM files) OR photo_id NOT IN (SELECT id FROM files)",
                    "DELETE FROM review_faces WHERE face_id NOT IN (SELECT id FROM faces)"] { _ = try? db.exec(sql) }
    }
    // online-only files that were never analysed (or changed since) wait until they are downloaded; ones already in the
    // index stay there with their thumbnail, faces and names
    var cloudOnly = 0
    var todo = cands.filter { c in
        if c.dataless {
            let e = existing[c.rel]
            if e == nil || e!.1 != c.size || abs(e!.2 - c.mtime) > 1 || e!.4 != "ok" { cloudOnly += 1; return false }
            return false
        }
        if everything { return true }
        guard let e = existing[c.rel] else { return true }
        // "unsupported" videos are tried again once the ffmpeg add-on is installed
        // "error" files are tried again every scan: most come from a drive or iCloud hiccup, and a truly broken file fails fast
        return e.1 != c.size || abs(e.2 - c.mtime) > 1 || e.3 < MIN_OK_VERSION || (e.4 != "ok" && e.3 < SCAN_VERSION) || e.4 == "error" || (e.4 == "unsupported" && ffmpegPath != nil)
    }
    // photos first (fast, most faces), then videos
    todo.sort { ($0.kind == "photo" ? 0 : 1, $0.rel) < ($1.kind == "photo" ? 0 : 1, $1.rel) }
    let upToDate = cands.count - todo.count - cloudOnly
    if let l = limit { todo = Array(todo.prefix(l)) }
    if cloudOnly > 0 { log("\(cloudOnly) files are online-only (iCloud Drive or similar, not downloaded) — left alone until they are downloaded") }
    // a short report the app shows on its Library & help page (last scan, online-only files)
    func report(stopped: Bool, errors: Int) {
        let o: [String: Any] = ["finished": Date().timeIntervalSince1970, "files": cands.count, "analysed": prog.done,
                                "cloud_only": cloudOnly, "stopped": stopped, "errors": errors, "only": only ?? ""]
        if let d = try? JSONSerialization.data(withJSONObject: o) { try? d.write(to: p.data.appendingPathComponent("scan_report.json"), options: .atomic) }
    }
    log("\(todo.count) new or changed files to analyse (\(upToDate) already up to date)")
    prog.phase = "Analysing photos & videos"; prog.total = todo.count; prog.started = Date(); prog.write(force: true)
    if todo.isEmpty { report(stopped: false, errors: 0); return }   // (not "finished": in `all` the places, grouping and content steps still follow)

    let next = NSLock(); var idx = 0
    let group = DispatchGroup()
    let statLock = NSLock()
    var stopped = false, vanished = 0   // the drive was unplugged (or the folder moved) during the scan
    for _ in 0..<workers {
        group.enter()
        let th = Thread {
            defer { group.leave() }
            while true {
                next.lock(); let i = idx; idx += 1; next.unlock()
                if i >= todo.count { return }
                statLock.lock(); let stop = stopped; statLock.unlock()
                if stop { return }
                autoreleasepool {
                    let c = todo[i]
                    let r = process(c, photosRoot: p.photos)
                    // a file that failed because it is no longer there is not "broken": record nothing, so it is
                    // analysed normally once the drive is back. If the whole library folder went away, stop the scan.
                    if r.status != "ok" && !FileManager.default.fileExists(atPath: c.url.path) {
                        statLock.lock(); vanished += 1
                        if !FileManager.default.fileExists(atPath: p.photos.path) && !stopped {
                            stopped = true
                            log("The library folder went away during the scan (drive unplugged?) — stopped; the rest is analysed next time")
                        }
                        statLock.unlock(); return
                    }
                    do { try store(r, db: db, tdb: tdb) } catch { log("DB error for \(c.rel): \(error)") }
                    statLock.lock()
                    prog.done += 1; prog.faces += r.faces.count; prog.current = c.rel
                    if r.status != "ok" { prog.errors += 1; log("\(r.status): \(c.rel) — \(r.error ?? "")") }
                    if prog.done % 100 == 0 {
                        let el = Date().timeIntervalSince(prog.started)
                        log("\(prog.done)/\(prog.total) files, \(prog.faces) faces, \(String(format: "%.1f", Double(prog.done) / el)) files/s")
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
    report(stopped: stopped, errors: prog.errors)
    if vanished > 0 { log("\(vanished) file\(vanished == 1 ? "" : "s") disappeared while being analysed — nothing recorded for them") }
    log("Scan \(stopped ? "stopped" : "finished"): \(prog.done) files, \(prog.faces) faces, \(prog.errors) errors/unsupported")
}

func store(_ r: Processed, db: DB, tdb: DB) throws {
    let c = r.c
    let folder = String(c.rel.split(separator: "/").first ?? "")
    let gp = r.takeout.map { $0.people }.flatMap { $0.isEmpty ? nil : (try? JSONSerialization.data(withJSONObject: $0)).flatMap { String(data: $0, encoding: .utf8) } }
    try db.transaction {
        var fileId: Int? = try db.scalarInt("SELECT id FROM files WHERE path=?", c.rel)
        // Remember user decisions on the previous version of this file's faces
        struct Old { var box: CGRect; var t: Double; var emb: [Float]; var person: Int?; var locked: Int; var rejected: String?; var ignored: Int }
        var old: [Old] = []
        // a file that failed to decode (drive hiccup) must not wipe its faces and the user's decisions on them
        let keepFaces = r.status != "ok" && fileId != nil
        if let fid = fileId, !keepFaces {
            try db.query("SELECT x,y,w,h,t,emb,person_id,locked,rejected,ignored FROM faces WHERE file_id=? AND COALESCE(manual,0)=0", fid) { row in
                old.append(Old(box: CGRect(x: row.double(0), y: row.double(1), width: row.double(2), height: row.double(3)),
                               t: row.double(4), emb: row.blob(5).map(embFrom) ?? [], person: row.intOpt(6), locked: row.int(7),
                               rejected: row.text(8), ignored: row.int(9)))
            }
            try db.run("DELETE FROM faces WHERE file_id=? AND COALESCE(manual,0)=0", fid)   // faces the user drew are kept
        }
        let m = r.meta
        let args: [DBBindable] = [c.rel, folder, c.size, c.mtime, c.kind, r.status, r.error, m.width, m.height, m.duration,
                                  m.taken, m.takenSrc, m.lat, m.lon, m.geoSrc, m.camera, c.sidecar, gp, r.takeout?.desc,
                                  keepFaces ? ((try? db.scalarInt("SELECT nfaces FROM files WHERE id=?", fileId!)) ?? 0) : r.faces.count, SCAN_VERSION, Date().timeIntervalSince1970]
        if let fid = fileId {
            try db.runArgs("""
              UPDATE files SET path=?,folder=?,size=?,mtime=?,kind=?,status=?,error=?,width=?,height=?,duration=?,taken=?,taken_src=?,
              lat=?,lon=?,geo_src=?,camera=?,sidecar=?,gp_people=?,gp_desc=?,nfaces=?,scan_version=?,scanned_at=?,place_id=NULL WHERE id=?
              """, args + [fid])
        } else {
            fileId = Int(try db.runArgs("""
              INSERT INTO files (path,folder,size,mtime,kind,status,error,width,height,duration,taken,taken_src,lat,lon,geo_src,camera,
              sidecar,gp_people,gp_desc,nfaces,scan_version,scanned_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              """, args))
        }
        var used = Set<Int>()
        for f in r.faces {
            var inherit: Old? = nil
            if !old.isEmpty {
                var best = -1; var bestScore = 0.0
                for (k, o) in old.enumerated() where !used.contains(k) {
                    let s = abs(o.t - f.t) < 0.6 ? iou(o.box, f.box) : 0
                    let e = o.emb.isEmpty ? 0 : Double(cosine(o.emb, f.emb))
                    let score = max(s >= 0.5 ? s + 1 : 0, e >= 0.85 ? e + 1 : 0)
                    if score > bestScore { bestScore = score; best = k }
                }
                if best >= 0 { used.insert(best); inherit = old[best] }
            }
            let faceId = try db.run("""
              INSERT INTO faces (file_id,t,x,y,w,h,px,conf,quality,yaw,roll,model,emb,person_id,locked,rejected,ignored,body,body_model)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              """, fileId!, f.t, Double(f.box.minX), Double(f.box.minY), Double(f.box.width), Double(f.box.height), f.px,
                 f.conf, f.quality, f.yaw, f.roll, EMB_MODEL, embData(f.emb),
                 inherit?.person, inherit?.locked ?? 0, inherit?.rejected, inherit?.ignored ?? 0,
                 f.body.map(embData), BodyNet.shared != nil ? BODY_MODEL : nil)
            if let t = f.thumb { try db.run("INSERT OR REPLACE INTO face_thumbs (face_id,jpg) VALUES (?,?)", faceId, t) }
        }
    }
    if let t = r.thumb, let fid = try db.scalarInt("SELECT id FROM files WHERE path=?", c.rel) {
        try tdb.run("INSERT OR REPLACE INTO thumbs (file_id,w,h,jpg) VALUES (?,?,?,?)", fid, r.tw, r.th, t)
    }
}

/// A face the detector missed, drawn by the user. Computes its face print and thumbnail and stores it.
func addManualFace(_ p: Paths, fileId: Int, box: CGRect) throws -> Int {
    let (db, _) = try openDBs(p)
    var rel: String? = nil; var kind = "photo"
    try db.query("SELECT path, kind FROM files WHERE id=?", fileId) { r in rel = r.text(0); kind = r.text(1) ?? "photo" }
    guard let path = rel, kind == "photo" else { throw DBError(description: "only photos are supported") }
    guard let (img, _) = loadImage(url: p.photos.appendingPathComponent(path), maxPixel: ANALYSIS_MAX) else { throw DBError(description: "cannot read image") }
    let bb = CGRect(x: box.minX, y: 1 - box.maxY, width: box.width, height: box.height)   // Vision: bottom-left origin
    let obs = VNFaceObservation(requestRevision: VNDetectFaceRectanglesRequestRevision3, boundingBox: bb, roll: 0, yaw: 0, pitch: 0)
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    var emb = facePrints(handler, [obs]).first ?? nil
    let ci = CIImage(cgImage: img)
    if emb == nil { emb = faceEmbedding(ci, obs: obs) }
    guard let e = emb else { throw DBError(description: "could not compute a face print") }
    let thumb = alignedCrop(ci, obs: obs, scale: 1.7, out: CGFloat(FACE_THUMB)).flatMap { jpegData($0, quality: 0.8) }
    let px = Int(min(box.width * Double(img.width), box.height * Double(img.height)))
    let id = Int(try db.run("""
      INSERT INTO faces (file_id,t,x,y,w,h,px,conf,quality,model,emb,locked,manual) VALUES (?,0,?,?,?,?,?,1,0.5,?,?,0,1)
      """, fileId, Double(box.minX), Double(box.minY), Double(box.width), Double(box.height), px, EMB_MODEL, embData(e)))
    if let t = thumb { try db.run("INSERT OR REPLACE INTO face_thumbs (face_id,jpg) VALUES (?,?)", id, t) }
    try db.run("UPDATE files SET nfaces=(SELECT COUNT(*) FROM faces WHERE file_id=?) WHERE id=?", fileId, fileId)
    return id
}

/// Re-make face thumbnails whose crop reaches past the frame edge (they used to show stretched edge pixels).
/// `refacethumbs [limit]` — prints progress; safe to stop and run again (already-fixed faces are recorded).
func runRefaceThumbs(_ p: Paths, limit: Int?) throws {
    let (db, _) = try openDBs(p)
    _ = try db.run("CREATE TABLE IF NOT EXISTS face_thumb_fixed (face_id INTEGER PRIMARY KEY)")
    struct F { let id: Int; let t: Double; let box: CGRect; let roll: Double }
    var byFile: [(Int, String, String, [F])] = []; var idx: [Int: Int] = [:]
    try db.query("""
      SELECT fa.id, fa.file_id, fa.t, fa.x, fa.y, fa.w, fa.h, COALESCE(fa.roll,0), fi.width, fi.height, fi.path, fi.kind
      FROM faces fa JOIN files fi ON fi.id=fa.file_id
      WHERE fi.status='ok' AND fi.width>0 AND fi.height>0 AND fa.id NOT IN (SELECT face_id FROM face_thumb_fixed)
      ORDER BY fa.file_id
      """) { r in
        let x = r.double(3), y = r.double(4), w = r.double(5), h = r.double(6)
        let W = Double(r.int(8)), H = Double(r.int(9))
        let side = max(w * W, h * H) * 1.7 * 1.42        // ×√2 covers any roll
        let cx = x + w / 2, cy = y + h / 2 - h * 0.08
        let hx = side / 2 / W, hy = side / 2 / H
        guard cx - hx < 0 || cx + hx > 1 || cy - hy < 0 || cy + hy > 1 else { return }
        let fid = r.int(1)
        let f = F(id: r.int(0), t: r.double(2), box: CGRect(x: x, y: y, width: w, height: h), roll: r.double(7))
        if let i = idx[fid] { byFile[i].3.append(f) } else { idx[fid] = byFile.count; byFile.append((fid, r.text(10)!, r.text(11)!, [f])) }
    }
    let total = byFile.reduce(0) { $0 + $1.3.count }
    log("refacethumbs: \(total) faces in \(byFile.count) files")
    var done = 0, files = 0
    for (_, rel, kind, faces) in byFile {
        if let l = limit, files >= l { break }
        files += 1
        let url = p.photos.appendingPathComponent(rel)
        var frames: [(Double, CGImage)] = []
        if kind == "photo" {
            if let (img, _) = loadImage(url: url, maxPixel: ANALYSIS_MAX) { frames = [(0, img)] }
        } else if let v = try? readVideo(url: url, maxPixel: 1280) { frames = v.frames }
        guard !frames.isEmpty else { continue }
        for f in faces {
            let img = frames.min(by: { abs($0.0 - f.t) < abs($1.0 - f.t) })!.1
            let bb = CGRect(x: f.box.minX, y: 1 - f.box.maxY, width: f.box.width, height: f.box.height)
            let obs = VNFaceObservation(requestRevision: VNDetectFaceRectanglesRequestRevision3, boundingBox: bb,
                                        roll: NSNumber(value: f.roll), yaw: 0, pitch: 0)
            if let tc = alignedCrop(CIImage(cgImage: img), obs: obs, scale: 1.7, out: CGFloat(FACE_THUMB)), let j = jpegData(tc, quality: 0.8) {
                _ = try db.run("INSERT OR REPLACE INTO face_thumbs (face_id,jpg) VALUES (?,?)", f.id, j)
                _ = try db.run("UPDATE faces SET emb2=NULL WHERE id=?", f.id)
                done += 1
            }
            _ = try db.run("INSERT OR IGNORE INTO face_thumb_fixed (face_id) VALUES (?)", f.id)
        }
        if files % 50 == 0 { log("refacethumbs: \(files)/\(byFile.count) files, \(done) thumbnails") }
    }
    log("refacethumbs: done, \(done) thumbnails remade")
}
