// Places: group GPS positions into ~1 km cells and look up their names (Apple's geocoder, cached forever).
import Foundation
import CoreLocation

func cellKey(_ lat: Double, _ lon: Double) -> String {
    String(format: "%.2f,%.2f", (lat * 100).rounded() / 100, (lon * 100).rounded() / 100)
}

func reverseGeocode(_ lat: Double, _ lon: Double) -> (String?, String?, String?, String?)? {
    let g = CLGeocoder()
    let sem = DispatchSemaphore(value: 0)
    var out: (String?, String?, String?, String?)? = nil
    var failed = false
    g.reverseGeocodeLocation(CLLocation(latitude: lat, longitude: lon), preferredLocale: Locale(identifier: "en_US")) { pm, err in
        if let p = pm?.first {
            let locality = p.locality ?? p.subAdministrativeArea ?? p.administrativeArea ?? p.ocean ?? p.inlandWater
            let name = p.areasOfInterest?.first ?? p.subLocality ?? locality
            out = (name, locality, p.administrativeArea, p.country)
        } else if let e = err as? CLError, e.code == .network { failed = true }
        sem.signal()
    }
    // the completion handler is delivered on the main run loop, so keep it spinning while we wait
    let deadline = Date().addingTimeInterval(20)
    while sem.wait(timeout: .now()) == .timedOut {
        if Date() > deadline { g.cancelGeocode(); return nil }
        RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.05))
    }
    if failed { return nil }
    return out ?? (nil, nil, nil, nil)
}

// MARK: - Estimated places (like Google Photos): a photo with no GPS (a scan, screenshot, a friend's photo, a camera
// without GPS) borrows the position of your own GPS photos taken close in time. Only the index is changed
// (geo_src = 'estimated'); files are never written. Recomputed every run, so estimates follow new and deleted photos.
// Times from EXIF are local clock times and Takeout / video times are UTC, so a photo is only compared with photos
// whose time came from the same kind of clock (otherwise a time-zone gap could look like an hour).

let ESTIMATE_WINDOW = 3600.0        // nearest GPS photo within an hour
let ESTIMATE_SANDWICH = 6 * 3600.0  // or GPS photos before AND after within 6 h that agree within 10 km
let ESTIMATE_AGREE_KM = 10.0
let ESTIMATE_CONFLICT_KM = 25.0     // nearest-within-an-hour, but the other side is far away: only if within 10 min

func clockKind(_ src: String?) -> String? {
    switch src { case "exif", "filename", "set": return "local"; case "takeout", "video": return "utc"; default: return nil }
}

func distanceKm(_ a: Double, _ b: Double, _ c: Double, _ d: Double) -> Double {
    let r = Double.pi / 180
    let h = pow(sin((c - a) * r / 2), 2) + cos(a * r) * cos(c * r) * pow(sin((d - b) * r / 2), 2)
    return 6371 * 2 * asin(min(1, sqrt(h)))
}

/// the borrowed position for a photo taken at `t`, from GPS photos `pts` (sorted by time) of the same clock kind
func estimatePosition(_ t: Double, _ pts: [(Double, Double, Double)]) -> (Double, Double)? {
    var lo = 0, hi = pts.count
    while lo < hi { let m = (lo + hi) / 2; if pts[m].0 < t { lo = m + 1 } else { hi = m } }
    let b = lo > 0 ? pts[lo - 1] : nil, a = lo < pts.count ? pts[lo] : nil
    let nb = b.map { t - $0.0 <= ESTIMATE_WINDOW } ?? false, na = a.map { $0.0 - t <= ESTIMATE_WINDOW } ?? false
    if nb || na {
        if let b = b, let a = a, nb && na, distanceKm(b.1, b.2, a.1, a.2) > ESTIMATE_CONFLICT_KM {
            let near = (t - b.0) <= (a.0 - t) ? b : a
            return abs(near.0 - t) <= 600 ? (near.1, near.2) : nil    // moving fast (a flight): only very close ones
        }
        let near = nb && (!na || (t - b!.0) <= (a!.0 - t)) ? b! : a!
        return (near.1, near.2)
    }
    if let b = b, let a = a, t - b.0 <= ESTIMATE_SANDWICH, a.0 - t <= ESTIMATE_SANDWICH,
       distanceKm(b.1, b.2, a.1, a.2) <= ESTIMATE_AGREE_KM {
        return ((t - b.0) <= (a.0 - t)) ? (b.1, b.2) : (a.1, a.2)
    }
    return nil
}

func estimatePlaces(_ db: DB) throws -> (Int, Int) {
    var known: [String: [(Double, Double, Double)]] = [:]
    try db.query("""
        SELECT taken, taken_src, lat, lon FROM files WHERE status='ok' AND lat IS NOT NULL AND taken IS NOT NULL
        AND COALESCE(geo_src,'') <> 'estimated' ORDER BY taken
        """) { r in
        if let k = clockKind(r.text(1)) { known[k, default: []].append((r.double(0), r.double(2), r.double(3))) }
    }
    var changes: [(Int, Double?, Double?)] = []
    try db.query("""
        SELECT id, taken, taken_src, lat, lon, geo_src FROM files
        WHERE status='ok' AND (lat IS NULL OR geo_src='estimated')
        """) { r in
        let had = r.text(5) == "estimated" ? (r.double(3), r.double(4)) : nil
        var est: (Double, Double)? = nil
        if !r.isNull(1), let k = clockKind(r.text(2)), let pts = known[k] { est = estimatePosition(r.double(1), pts) }
        if let e = est {
            if had == nil || abs(had!.0 - e.0) > 1e-7 || abs(had!.1 - e.1) > 1e-7 { changes.append((r.int(0), e.0, e.1)) }
        } else if had != nil { changes.append((r.int(0), nil, nil)) }
    }
    var added = 0, removed = 0
    if !changes.isEmpty {
        try db.transaction {
            for (fid, la, lo) in changes {
                if let la = la, let lo = lo {
                    try db.run("UPDATE files SET lat=?, lon=?, geo_src='estimated', place_id=NULL WHERE id=?", la, lo, fid); added += 1
                } else {
                    try db.run("UPDATE files SET lat=NULL, lon=NULL, geo_src=NULL, place_id=NULL WHERE id=? AND geo_src='estimated'", fid); removed += 1
                }
            }
        }
    }
    return (added, removed)
}

/// Dates and locations you set in the app (plugins/filefixes.py) win over what a rescanned file says. The files are never changed.
func applyFileFixes(_ db: DB) throws {
    var has = false
    try db.query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_fixes'") { _ in has = true }
    guard has else { return }
    try db.run("""
        UPDATE files SET taken=(SELECT x.taken FROM file_fixes x WHERE x.file_id=files.id), taken_src='set'
        WHERE id IN (SELECT file_id FROM file_fixes WHERE taken IS NOT NULL)
          AND (taken IS NOT (SELECT x.taken FROM file_fixes x WHERE x.file_id=files.id) OR taken_src IS NOT 'set')
        """)
    try db.run("""
        UPDATE files SET lat=(SELECT x.lat FROM file_fixes x WHERE x.file_id=files.id),
                         lon=(SELECT x.lon FROM file_fixes x WHERE x.file_id=files.id), geo_src='set', place_id=NULL
        WHERE id IN (SELECT file_id FROM file_fixes WHERE lat IS NOT NULL) AND COALESCE(geo_src,'') <> 'set'
        """)
}

func runPlaces(_ p: Paths) throws {
    let (db, _) = try openDBs(p)
    let prog = Progress(p.progress); prog.phase = "Looking up places"
    try applyFileFixes(db)
    let (added, removed) = try estimatePlaces(db)
    if added + removed > 0 { log("Estimated places: \(added) set from photos taken nearby in time, \(removed) cleared") }
    // assign cells
    var pending: [(Int, Double, Double)] = []
    try db.query("SELECT id, lat, lon FROM files WHERE lat IS NOT NULL AND place_id IS NULL") { r in pending.append((r.int(0), r.double(1), r.double(2))) }
    if !pending.isEmpty {
        try db.transaction {
            for (fid, la, lo) in pending {
                let key = cellKey(la, lo)
                var pid = try db.scalarInt("SELECT id FROM places WHERE cell=?", key)
                if pid == nil { pid = Int(try db.run("INSERT INTO places (cell, lat, lon) VALUES (?,?,?)", key, (la * 100).rounded() / 100, (lo * 100).rounded() / 100)) }
                try db.run("UPDATE files SET place_id=? WHERE id=?", pid!, fid)
            }
        }
    }
    var todo: [(Int, Double, Double)] = []
    try db.query("SELECT id, lat, lon FROM places WHERE geocoded=0") { r in todo.append((r.int(0), r.double(1), r.double(2))) }
    log("\(todo.count) places to look up")
    prog.total = todo.count; prog.started = Date(); prog.write(force: true)
    var misses = 0
    for (pid, la, lo) in todo {
        guard let (name, loc, reg, country) = reverseGeocode(la, lo) else {
            misses += 1
            if misses >= 5 { log("Place lookup unavailable (offline or rate-limited) — will retry next run"); break }
            Thread.sleep(forTimeInterval: 5); continue
        }
        misses = 0
        try db.run("UPDATE places SET name=?, locality=?, region=?, country=?, geocoded=1 WHERE id=?", name, loc, reg, country, pid)
        prog.done += 1; prog.current = [loc, country].compactMap { $0 }.joined(separator: ", "); prog.write()
        Thread.sleep(forTimeInterval: 1.3)   // stay under Apple's geocoding rate limit
    }
    log("Places done (\(prog.done) looked up)")
}
