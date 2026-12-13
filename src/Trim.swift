import Foundation
import AVFoundation

/// Lossless video trim: copies the samples between start and end (seconds) without re-encoding.
/// Usage: facegroups trim <src> <dst> <startSec> <endSec>
func runTrim(src: URL, dst: URL, start: Double, end: Double) throws {
    let asset = AVURLAsset(url: src)
    let sem = DispatchSemaphore(value: 0)
    var dur = 0.0
    Task { dur = (try? await asset.load(.duration).seconds) ?? 0; sem.signal() }
    sem.wait()
    guard dur > 0 else { throw NSError(domain: "trim", code: 1, userInfo: [NSLocalizedDescriptionKey: "can't read video"]) }
    let s = max(0, min(start, dur)), e = max(s, min(end, dur))
    guard e - s >= 0.1 else { throw NSError(domain: "trim", code: 2, userInfo: [NSLocalizedDescriptionKey: "selection too short"]) }
    guard let ex = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetPassthrough) else {
        throw NSError(domain: "trim", code: 3, userInfo: [NSLocalizedDescriptionKey: "can't export this video"])
    }
    let isMov = dst.pathExtension.lowercased() == "mov"
    let type: AVFileType = isMov ? .mov : .mp4
    guard ex.supportedFileTypes.contains(type) || ex.supportedFileTypes.contains(.mov) else {
        throw NSError(domain: "trim", code: 3, userInfo: [NSLocalizedDescriptionKey: "unsupported format"])
    }
    ex.outputFileType = ex.supportedFileTypes.contains(type) ? type : .mov
    ex.outputURL = dst
    ex.timeRange = CMTimeRange(start: CMTime(seconds: s, preferredTimescale: 600), end: CMTime(seconds: e, preferredTimescale: 600))
    ex.shouldOptimizeForNetworkUse = false
    var md: [AVMetadataItem] = []
    let msem = DispatchSemaphore(value: 0)
    Task { md = (try? await asset.load(.metadata)) ?? []; msem.signal() }
    msem.wait()
    if !md.isEmpty { ex.metadata = md }
    try? FileManager.default.removeItem(at: dst)
    ex.exportAsynchronously { sem.signal() }
    sem.wait()
    guard ex.status == .completed else {
        try? FileManager.default.removeItem(at: dst)
        throw ex.error ?? NSError(domain: "trim", code: 4, userInfo: [NSLocalizedDescriptionKey: "export failed"])
    }
    // keep the original's dates on the new file
    if let a = try? FileManager.default.attributesOfItem(atPath: src.path) {
        var set: [FileAttributeKey: Any] = [:]
        if let d = a[.creationDate] { set[.creationDate] = d }
        if let d = a[.modificationDate] { set[.modificationDate] = d }
        try? FileManager.default.setAttributes(set, ofItemAtPath: dst.path)
    }
}
