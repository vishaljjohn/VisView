// Minimal SQLite wrapper (system libsqlite3, no dependencies).
import Foundation
import SQLite3

let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

enum DBValue {
    case null, int(Int64), real(Double), text(String), blob(Data)
}

protocol DBBindable { var dbValue: DBValue { get } }
extension Int: DBBindable { var dbValue: DBValue { .int(Int64(self)) } }
extension Int64: DBBindable { var dbValue: DBValue { .int(self) } }
extension Double: DBBindable { var dbValue: DBValue { .real(self) } }
extension Float: DBBindable { var dbValue: DBValue { .real(Double(self)) } }
extension String: DBBindable { var dbValue: DBValue { .text(self) } }
extension Data: DBBindable { var dbValue: DBValue { .blob(self) } }
extension Bool: DBBindable { var dbValue: DBValue { .int(self ? 1 : 0) } }
extension Optional: DBBindable where Wrapped: DBBindable {
    var dbValue: DBValue { self?.dbValue ?? .null }
}
struct DBNull: DBBindable { var dbValue: DBValue { .null } }

final class Row {
    let stmt: OpaquePointer
    init(_ s: OpaquePointer) { stmt = s }
    func isNull(_ i: Int32) -> Bool { sqlite3_column_type(stmt, i) == SQLITE_NULL }
    func int(_ i: Int32) -> Int { Int(sqlite3_column_int64(stmt, i)) }
    func intOpt(_ i: Int32) -> Int? { isNull(i) ? nil : int(i) }
    func double(_ i: Int32) -> Double { sqlite3_column_double(stmt, i) }
    func doubleOpt(_ i: Int32) -> Double? { isNull(i) ? nil : double(i) }
    func text(_ i: Int32) -> String? {
        guard let p = sqlite3_column_text(stmt, i) else { return nil }
        return String(cString: p)
    }
    func blob(_ i: Int32) -> Data? {
        let n = Int(sqlite3_column_bytes(stmt, i))
        guard n > 0, let p = sqlite3_column_blob(stmt, i) else { return nil }
        return Data(bytes: p, count: n)
    }
}

struct DBError: Error, CustomStringConvertible { let description: String }

final class DB {
    var handle: OpaquePointer?
    let lock = NSRecursiveLock()

    init(path: String) throws {
        if sqlite3_open_v2(path, &handle, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX, nil) != SQLITE_OK {
            throw DBError(description: "cannot open \(path)")
        }
        sqlite3_busy_timeout(handle, 30000)
        try exec("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;")
    }
    deinit { sqlite3_close(handle) }

    var errmsg: String { String(cString: sqlite3_errmsg(handle)) }

    func exec(_ sql: String) throws {
        lock.lock(); defer { lock.unlock() }
        var err: UnsafeMutablePointer<CChar>?
        if sqlite3_exec(handle, sql, nil, nil, &err) != SQLITE_OK {
            let m = err.map { String(cString: $0) } ?? "?"
            sqlite3_free(err)
            throw DBError(description: "\(m) in: \(sql.prefix(200))")
        }
    }

    private func prepare(_ sql: String, _ args: [DBBindable]) throws -> OpaquePointer {
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(handle, sql, -1, &stmt, nil) != SQLITE_OK || stmt == nil {
            throw DBError(description: "\(errmsg) in: \(sql.prefix(200))")
        }
        for (i, a) in args.enumerated() {
            let idx = Int32(i + 1)
            switch a.dbValue {
            case .null: sqlite3_bind_null(stmt, idx)
            case .int(let v): sqlite3_bind_int64(stmt, idx, v)
            case .real(let v): sqlite3_bind_double(stmt, idx, v)
            case .text(let v): sqlite3_bind_text(stmt, idx, v, -1, SQLITE_TRANSIENT)
            case .blob(let v):
                v.withUnsafeBytes { p in
                    _ = sqlite3_bind_blob(stmt, idx, p.baseAddress, Int32(v.count), SQLITE_TRANSIENT)
                }
            }
        }
        return stmt!
    }

    @discardableResult
    func run(_ sql: String, _ args: DBBindable...) throws -> Int64 {
        try runArgs(sql, args)
    }

    @discardableResult
    func runArgs(_ sql: String, _ args: [DBBindable]) throws -> Int64 {
        lock.lock(); defer { lock.unlock() }
        let stmt = try prepare(sql, args)
        defer { sqlite3_finalize(stmt) }
        let rc = sqlite3_step(stmt)
        if rc != SQLITE_DONE && rc != SQLITE_ROW {
            throw DBError(description: "\(errmsg) in: \(sql.prefix(200))")
        }
        return sqlite3_last_insert_rowid(handle)
    }

    func query(_ sql: String, _ args: DBBindable..., each: (Row) throws -> Void) throws {
        lock.lock(); defer { lock.unlock() }
        let stmt = try prepare(sql, args)
        defer { sqlite3_finalize(stmt) }
        let row = Row(stmt)
        while true {
            let rc = sqlite3_step(stmt)
            if rc == SQLITE_ROW { try each(row) }
            else if rc == SQLITE_DONE { break }
            else { throw DBError(description: "\(errmsg) in: \(sql.prefix(200))") }
        }
    }

    func scalarInt(_ sql: String, _ args: DBBindable...) throws -> Int? {
        lock.lock(); defer { lock.unlock() }
        let stmt = try prepare(sql, args)
        defer { sqlite3_finalize(stmt) }
        if sqlite3_step(stmt) == SQLITE_ROW, sqlite3_column_type(stmt, 0) != SQLITE_NULL {
            return Int(sqlite3_column_int64(stmt, 0))
        }
        return nil
    }

    func transaction<T>(_ body: () throws -> T) throws -> T {
        lock.lock(); defer { lock.unlock() }
        try exec("BEGIN IMMEDIATE")
        do {
            let r = try body()
            try exec("COMMIT")
            return r
        } catch {
            try? exec("ROLLBACK")
            throw error
        }
    }
}

let SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE NOT NULL,          -- relative to the Photos folder
  folder TEXT,                        -- top-level folder
  size INTEGER, mtime REAL,
  kind TEXT,                          -- photo | video
  status TEXT,                        -- ok | error | unsupported
  error TEXT,
  width INTEGER, height INTEGER, duration REAL,
  taken REAL, taken_src TEXT,         -- unix time; exif|takeout|video|filename|mtime
  lat REAL, lon REAL, geo_src TEXT,
  place_id INTEGER,
  camera TEXT,
  sidecar TEXT,                       -- relative path of Google Takeout JSON, if any
  gp_people TEXT,                     -- JSON array of names tagged in Google Photos
  gp_desc TEXT,
  nfaces INTEGER DEFAULT 0,
  scan_version INTEGER,
  scanned_at REAL
);
CREATE INDEX IF NOT EXISTS files_taken ON files(taken);
CREATE INDEX IF NOT EXISTS files_place ON files(place_id);
CREATE TABLE IF NOT EXISTS faces (
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  t REAL DEFAULT 0,                   -- seconds into video (0 for photos)
  x REAL, y REAL, w REAL, h REAL,     -- normalized box, top-left origin, orientation applied
  px INTEGER,                         -- face size in pixels (of analysed image)
  conf REAL, quality REAL, yaw REAL, roll REAL,
  model TEXT,                         -- embedding model id
  emb BLOB,                           -- float32 L2-normalized embedding
  person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
  locked INTEGER DEFAULT 0,           -- 1 = assigned by the user, never changed by clustering
  rejected TEXT,                      -- JSON array of person ids this face must not join
  ignored INTEGER DEFAULT 0,          -- 1 = user said "not a face / ignore"
  sim REAL,                           -- similarity to its person's centroid
  manual INTEGER DEFAULT 0            -- 1 = box drawn by the user
);
CREATE INDEX IF NOT EXISTS faces_file ON faces(file_id);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);
CREATE TABLE IF NOT EXISTS face_thumbs (face_id INTEGER PRIMARY KEY REFERENCES faces(id) ON DELETE CASCADE, jpg BLOB);
CREATE TABLE IF NOT EXISTS persons (
  id INTEGER PRIMARY KEY,
  name TEXT,
  suggested TEXT,                     -- name suggested from Google Photos tags
  hidden INTEGER DEFAULT 0,
  auto INTEGER DEFAULT 1,             -- 1 = created by clustering, 0 = created/edited by user
  cover_face INTEGER,
  nfaces INTEGER DEFAULT 0, nfiles INTEGER DEFAULT 0,
  centroid BLOB,
  created REAL
);
CREATE TABLE IF NOT EXISTS places (
  id INTEGER PRIMARY KEY,
  cell TEXT UNIQUE,                   -- rounded lat,lon grid cell
  lat REAL, lon REAL,
  name TEXT, locality TEXT, region TEXT, country TEXT,
  geocoded INTEGER DEFAULT 0
);
"""

let REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_faces (face_id INTEGER PRIMARY KEY, person_id INTEGER, sim REAL, kind TEXT);
CREATE TABLE IF NOT EXISTS person_pairs (a INTEGER, b INTEGER, sim REAL, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS not_same (a INTEGER, b INTEGER, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS answers (id INTEGER PRIMARY KEY, at REAL, kind TEXT, a INTEGER, b INTEGER, answer TEXT);
"""

let THUMB_SCHEMA = """
CREATE TABLE IF NOT EXISTS thumbs (file_id INTEGER PRIMARY KEY, w INTEGER, h INTEGER, jpg BLOB);
"""
