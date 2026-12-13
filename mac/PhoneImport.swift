// Importing photos from an iPhone (or iPad, or a camera) connected by cable, with Apple's ImageCaptureCore.
// Settings › iPhone › "Import automatically" (pref iphoneImport) or "Import from iPhone now". New photos and videos
// (originals: HEIC, Live Photo videos, ProRAW …) are copied into <library>/<folder>/<year>/; the viewer's ledger
// (plugins/phoneimport.py) remembers what was imported, so nothing is copied twice. Nothing on the phone is changed.
import Foundation
import ImageCaptureCore

final class PhoneImporter: NSObject, ICDeviceBrowserDelegate, ICCameraDeviceDelegate {
    private let browser = ICDeviceBrowser()
    private var cameras: [ICCameraDevice] = []
    private var busy = false
    private var wanted = false          // "Import now" was pressed (or auto import is on)
    var auto: () -> Bool = { false }
    var server: () -> URL? = { nil }
    var status: (String) -> Void = { _ in }
    var finished: (Int) -> Void = { _ in }

    func start() {
        browser.delegate = self
        let mask = ICDeviceTypeMask.camera.rawValue | ICDeviceLocationTypeMask.local.rawValue
        browser.browsedDeviceTypeMask = ICDeviceTypeMask(rawValue: mask) ?? .camera
        if !browser.isBrowsing { browser.start() }   // macOS asks for permission the first time a device's photos are read
    }

    /// "Import from iPhone now"
    func importNow() {
        wanted = true
        start()
        if let c = cameras.first(where: { $0.hasOpenSession }) { importFrom(c) }
        else if let c = cameras.first { c.requestOpenSession() }
        else { status("No iPhone found. Connect it with a cable, unlock it and tap Trust.") }
    }

    // MARK: device browser
    func deviceBrowser(_ browser: ICDeviceBrowser, didAdd device: ICDevice, moreComing: Bool) {
        guard let c = device as? ICCameraDevice else { return }
        c.delegate = self
        cameras.append(c)
        if auto() || wanted { status("\(c.name ?? "iPhone") connected — reading its photos…"); c.requestOpenSession() }
    }

    func deviceBrowser(_ browser: ICDeviceBrowser, didRemove device: ICDevice, moreGoing: Bool) {
        cameras.removeAll { $0 === device }
    }

    // MARK: device
    func device(_ device: ICDevice, didOpenSessionWithError error: Error?) {
        if let e = error { status("Couldn't open \(device.name ?? "the iPhone"): \(e.localizedDescription). Unlock it and tap Trust.") }
    }
    func device(_ device: ICDevice, didCloseSessionWithError error: Error?) {}
    func didRemove(_ device: ICDevice) { cameras.removeAll { $0 === device } }

    func deviceDidBecomeReady(withCompleteContentCatalog device: ICCameraDevice) {
        if auto() || wanted { importFrom(device) }
    }
    func cameraDeviceDidEnableAccessRestriction(_ device: ICDevice) { status("Unlock \(device.name ?? "your iPhone") to import its photos.") }
    func cameraDeviceDidRemoveAccessRestriction(_ device: ICDevice) {
        if let c = device as? ICCameraDevice, auto() || wanted { c.requestOpenSession() }
    }
    func cameraDevice(_ camera: ICCameraDevice, didAdd items: [ICCameraItem]) {}
    func cameraDevice(_ camera: ICCameraDevice, didRemove items: [ICCameraItem]) {}
    func cameraDevice(_ camera: ICCameraDevice, didReceiveThumbnail thumbnail: CGImage?, for item: ICCameraItem, error: Error?) {}
    func cameraDevice(_ camera: ICCameraDevice, didReceiveMetadata metadata: [AnyHashable: Any]?, for item: ICCameraItem, error: Error?) {}
    func cameraDevice(_ camera: ICCameraDevice, didRenameItems items: [ICCameraItem]) {}
    func cameraDeviceDidChangeCapability(_ camera: ICCameraDevice) {}
    func cameraDevice(_ camera: ICCameraDevice, didReceivePTPEvent eventData: Data) {}

    // MARK: import
    private static let exts: Set<String> = ["jpg", "jpeg", "heic", "heif", "png", "gif", "tif", "tiff", "dng", "webp", "avif", "mov", "mp4", "m4v", "3gp"]

    private func key(_ f: ICCameraFile) -> String {
        "\(f.name ?? "")|\(f.fileSize)|\(Int((f.creationDate ?? f.fileCreationDate ?? Date(timeIntervalSince1970: 0)).timeIntervalSince1970))"
    }

    private func post(_ path: String, _ body: [String: Any], done: @escaping ([String: Any]?) -> Void) {
        guard let base = server(), let url = URL(string: path, relativeTo: base), let d = try? JSONSerialization.data(withJSONObject: body) else { done(nil); return }
        var r = URLRequest(url: url)
        r.httpMethod = "POST"; r.httpBody = d
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.timeoutInterval = 60
        URLSession.shared.dataTask(with: r) { data, _, _ in
            let j = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async { done(j) }
        }.resume()
    }

    private func importFrom(_ cam: ICCameraDevice) {
        guard !busy else { return }
        let files = (cam.mediaFiles ?? []).compactMap { $0 as? ICCameraFile }
            .filter { PhoneImporter.exts.contains(($0.name as NSString?)?.pathExtension.lowercased() ?? "") }
        guard !files.isEmpty else { status("No photos found on \(cam.name ?? "the iPhone")."); wanted = false; return }
        busy = true
        let keys = files.map(key)
        post("api/phone/ledger", ["keys": keys]) { [weak self] j in
            guard let self = self else { return }
            guard let j = j, let dir = j["dir"] as? String, let folder = j["folder"] as? String else {
                self.busy = false; self.status("The viewer isn't running — try again in a moment."); return
            }
            let have = Set((j["have"] as? [String]) ?? [])
            let todo = files.filter { !have.contains(self.key($0)) }
            if todo.isEmpty { self.busy = false; self.wanted = false; self.status("Everything on \(cam.name ?? "the iPhone") is already imported."); return }
            self.status("Importing \(todo.count) new photo\(todo.count == 1 ? "" : "s") from \(cam.name ?? "the iPhone")…")
            self.download(todo, i: 0, dir: dir, folder: folder, done: [], keys: [], name: cam.name ?? "iPhone")
        }
    }

    private func download(_ todo: [ICCameraFile], i: Int, dir: String, folder: String, done: [String], keys: [String], name: String) {
        // report every 50 files (and at the end), so the ledger and the library catch up as it goes
        if (i == todo.count || (i > 0 && i % 50 == 0)) && !done.isEmpty {
            post("api/phone/imported", ["keys": keys, "files": done]) { _ in }
        }
        let doneNow = i % 50 == 0 ? [] : done, keysNow = i % 50 == 0 ? [] : keys
        if i == todo.count {
            busy = false; wanted = false
            status("Imported \(todo.count) photo\(todo.count == 1 ? "" : "s") from \(name) into \(folder)/.")
            finished(todo.count)
            return
        }
        let f = todo[i]
        let date = f.creationDate ?? f.fileCreationDate ?? Date()
        let year = Calendar.current.component(.year, from: date)
        let d = URL(fileURLWithPath: dir).appendingPathComponent(String(year), isDirectory: true)
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        let fname = f.name ?? "IMG_\(i).JPG"
        var out = fname, n = 1
        let stem = (fname as NSString).deletingPathExtension, ext = (fname as NSString).pathExtension
        while FileManager.default.fileExists(atPath: d.appendingPathComponent(out).path) {
            // the same file already there (an earlier import the ledger lost): count it as imported
            if let sz = (try? FileManager.default.attributesOfItem(atPath: d.appendingPathComponent(out).path))?[.size] as? Int64, sz == Int64(f.fileSize) {
                download(todo, i: i + 1, dir: dir, folder: folder, done: doneNow + ["\(folder)/\(year)/\(out)"], keys: keysNow + [key(f)], name: name); return
            }
            n += 1; out = "\(stem) (\(n)).\(ext)"
        }
        if i % 10 == 0 { status("Importing from \(name): \(i + 1) of \(todo.count)…") }
        let target = out
        f.requestDownload(options: [.downloadsDirectoryURL: d, .saveAsFilename: target, .overwrite: false]) { [weak self] _, err in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let e = err {
                    self.status("Stopped at \(i + 1) of \(todo.count): \(e.localizedDescription)")
                    if !doneNow.isEmpty { self.post("api/phone/imported", ["keys": keysNow, "files": doneNow]) { _ in } }
                    self.busy = false; self.wanted = false
                    return
                }
                try? FileManager.default.setAttributes([.modificationDate: date], ofItemAtPath: d.appendingPathComponent(target).path)
                self.download(todo, i: i + 1, dir: dir, folder: folder, done: doneNow + ["\(folder)/\(year)/\(target)"], keys: keysNow + [self.key(f)], name: name)
            }
        }
    }
}
