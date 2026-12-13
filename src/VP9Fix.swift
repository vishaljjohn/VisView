// Google Photos Takeout re-encodes many videos as VP9 with a wrong 'vpcC' header (claims profile 3 / 4:4:4 while the
// bitstream is profile 2 / 4:2:0). macOS refuses those. We serve the file to AVFoundation through a resource loader
// that fixes those header bytes in memory — the original file is only read, never written.
import Foundation
import AVFoundation
import VideoToolbox
import UniformTypeIdentifiers

let vp9Registered: Bool = {
    VTRegisterSupplementalVideoDecoderIfAvailable(kCMVideoCodecType_VP9)
    return true
}()

/// Offsets of bytes to rewrite (offset -> new value) so that wrongly tagged VP9 tracks decode.
func vp9HeaderPatches(_ url: URL) -> [Int: UInt8] {
    guard let fh = try? FileHandle(forReadingFrom: url) else { return [:] }
    defer { try? fh.close() }
    let size = (try? fh.seekToEnd()).map { Int($0) } ?? 0
    var off = 0
    var patches: [Int: UInt8] = [:]
    while off + 8 <= size {
        try? fh.seek(toOffset: UInt64(off))
        guard let h = try? fh.read(upToCount: 16), h.count >= 8 else { break }
        let b = [UInt8](h)
        var bs = Int(b[0]) << 24 | Int(b[1]) << 16 | Int(b[2]) << 8 | Int(b[3])
        let type = String(bytes: b[4..<8], encoding: .ascii) ?? ""
        if bs == 1, b.count >= 16 { bs = b[8..<16].reduce(0) { $0 << 8 | Int($1) } }
        if bs == 0 { bs = size - off }
        if bs < 8 { break }
        if type == "moov" && bs < 64 << 20 {
            try? fh.seek(toOffset: UInt64(off))
            guard let moov = try? fh.read(upToCount: bs) else { break }
            let m = [UInt8](moov)
            var i = 0
            let tag: [UInt8] = Array("vpcC".utf8)
            while i + 12 < m.count {
                if m[i] == tag[0] && m[i+1] == tag[1] && m[i+2] == tag[2] && m[i+3] == tag[3] && m[i+4] == 1 {
                    let profile = m[i+8], bd = m[i+10] >> 4, chroma = (m[i+10] >> 1) & 7
                    if (profile == 3 || profile == 1) && chroma == 3 {
                        // re-derive a 4:2:0 profile matching the bit depth; the decoder will reject it if the guess is wrong
                        patches[off + i + 8] = bd > 8 ? 2 : 0
                        patches[off + i + 10] = (m[i+10] & 0xF1) | (1 << 1)
                    }
                }
                i += 1
            }
            break
        }
        off += bs
    }
    return patches
}

final class PatchedFileLoader: NSObject, AVAssetResourceLoaderDelegate {
    let fh: FileHandle; let size: Int; let patches: [Int: UInt8]; let uti: String
    let queue = DispatchQueue(label: "patched-loader")
    init?(url: URL, patches: [Int: UInt8]) {
        guard let f = try? FileHandle(forReadingFrom: url) else { return nil }
        fh = f; size = Int((try? f.seekToEnd()) ?? 0); self.patches = patches
        uti = url.pathExtension.lowercased() == "mov" ? UTType.quickTimeMovie.identifier : UTType.mpeg4Movie.identifier
    }
    deinit { try? fh.close() }
    func resourceLoader(_ loader: AVAssetResourceLoader, shouldWaitForLoadingOfRequestedResource req: AVAssetResourceLoadingRequest) -> Bool {
        if let info = req.contentInformationRequest {
            info.contentType = uti; info.contentLength = Int64(size); info.isByteRangeAccessSupported = true
        }
        if let dr = req.dataRequest {
            var pos = Int(dr.currentOffset != 0 ? dr.currentOffset : dr.requestedOffset)
            let end = dr.requestsAllDataToEndOfResource ? size : min(size, Int(dr.requestedOffset) + dr.requestedLength)
            while pos < end {
                let n = min(1 << 20, end - pos)
                do { try fh.seek(toOffset: UInt64(pos)) } catch { req.finishLoading(with: error); return true }
                guard var chunk = try? fh.read(upToCount: n), !chunk.isEmpty else { break }
                for (o, v) in patches where o >= pos && o < pos + chunk.count { chunk[chunk.startIndex + (o - pos)] = v }
                dr.respond(with: chunk)
                pos += chunk.count
            }
        }
        req.finishLoading()
        return true
    }
}
