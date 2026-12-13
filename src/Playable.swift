// Playable copies of videos the browser can't play (AVI, WMV, 3GP, VOB, WebM, MKV …), made with Apple's frameworks; the
// original is only read.   facegroups playable <src> <dst.mp4>   exit 3: macOS can't decode it (the server tries ffmpeg).
// (1) AVFoundation with the scanner's fixes (real MIME type for a wrong extension, mis-tagged VP9): H.264/HEVC + AAC is
// copied as is, anything else encoded to H.264/AAC. (2) Motion-JPEG AVI from old cameras: frames decoded with ImageIO,
// written as H.264 with the PCM sound as AAC. (3) readVideoWithFFmpeg: the scanner's route through the optional add-on.
// More: docs/formats-and-places.md
import Foundation
import AVFoundation
import CoreImage
import ImageIO
import VideoToolbox

struct PlayableError: Error, CustomStringConvertible { let description: String; var unsupported = false }

func runPlayable(src: URL, dst: URL) throws {
    _ = vp9Registered
    try? FileManager.default.removeItem(at: dst)
    if sniffContainer(src) == "avi" {
        do { try writeMJPEGAVI(src: src, dst: dst); return } catch {
            // not Motion-JPEG (DivX, Xvid …) or frames ImageIO can't decode: let AVFoundation try, then ffmpeg
            log("playable: Motion-JPEG path: \(error)")
            try? FileManager.default.removeItem(at: dst)
        }
    }
    var tried: [String] = []
    let ext = src.pathExtension.lowercased()
    var mimes: [String?] = [nil]
    if let m = sniffContainer(src), m != "avi", !ext.hasPrefix("mp4"), !ext.hasPrefix("mov") { mimes.insert(m, at: 0) }
    let patches = vp9HeaderPatches(src)
    for mime in mimes {
        do { try exportAV(src: src, dst: dst, mime: mime, patches: patches); return } catch { tried.append("\(error)") }
    }
    throw PlayableError(description: "macOS can't decode this video (\(tried.last ?? "unknown"))", unsupported: true)
}

private func exportAV(src: URL, dst: URL, mime: String?, patches: [Int: UInt8]) throws {
    var loader: PatchedFileLoader? = nil
    var assetURL = src
    if !patches.isEmpty, let l = PatchedFileLoader(url: src, patches: patches) {
        loader = l
        var c = URLComponents(url: src, resolvingAgainstBaseURL: false)!
        c.scheme = "fgpatched"
        assetURL = c.url!
    }
    defer { _ = loader }
    try blocking {
        var opts: [String: Any] = [:]
        if let m = mime { opts[AVURLAssetOverrideMIMETypeKey] = m }
        let asset = AVURLAsset(url: assetURL, options: opts)
        if let l = loader { asset.resourceLoader.setDelegate(l, queue: l.queue) }
        let vt = try await asset.loadTracks(withMediaType: .video)
        let at = try await asset.loadTracks(withMediaType: .audio)
        guard !vt.isEmpty || !at.isEmpty else { throw PlayableError(description: "no tracks", unsupported: true) }
        func codecs(_ ts: [AVAssetTrack]) async -> [FourCharCode] {
            var out: [FourCharCode] = []
            for t in ts { for f in (try? await t.load(.formatDescriptions)) ?? [] { out.append(CMFormatDescriptionGetMediaSubType(f)) } }
            return out
        }
        let okVideo: Set<FourCharCode> = [kCMVideoCodecType_H264, kCMVideoCodecType_HEVC, 0x68657631 /* hev1 */]
        let okAudio: Set<FourCharCode> = [kAudioFormatMPEG4AAC, kAudioFormatMPEGLayer3]
        let vc = await codecs(vt), ac = await codecs(at)
        let copy = vc.allSatisfy { okVideo.contains($0) } && ac.allSatisfy { okAudio.contains($0) }
        let presets = copy ? [AVAssetExportPresetPassthrough, AVAssetExportPreset1920x1080] : [AVAssetExportPreset1920x1080, AVAssetExportPresetMediumQuality]
        var last: Error = PlayableError(description: "export failed")
        for p in presets {
            guard let ex = AVAssetExportSession(asset: asset, presetName: p) else { continue }
            ex.shouldOptimizeForNetworkUse = true    // 'moov' first: playback starts before the whole copy is read
            try? FileManager.default.removeItem(at: dst)
            do { try await ex.export(to: dst, as: .mp4); return } catch { last = error }
        }
        throw last
    }
}

// MARK: - Motion-JPEG AVI

private struct AVIStream { var type = ""; var handler = ""; var fmtTag = 0; var channels = 0; var rate = 0; var bits = 0 }

private func writeMJPEGAVI(src: URL, dst: URL) throws {
    let data = try Data(contentsOf: src, options: .alwaysMapped)
    let n = data.count
    func u16(_ o: Int) -> Int { o + 2 <= n ? Int(data[o]) | Int(data[o+1]) << 8 : 0 }
    func u32(_ o: Int) -> Int { o + 4 <= n ? Int(data[o]) | Int(data[o+1]) << 8 | Int(data[o+2]) << 16 | Int(data[o+3]) << 24 : 0 }
    func tag(_ o: Int) -> String { o + 4 <= n ? String(bytes: data[o..<(o+4)], encoding: .ascii) ?? "" : "" }
    var usPerFrame = 33333
    var streams: [AVIStream] = []
    var frames: [(Int, Int)] = [], sound: [(Int, Int)] = []
    func walk(_ start: Int, _ end: Int) {
        var o = start
        while o + 8 <= end {
            let t = tag(o), sz = u32(o + 4)
            if sz < 0 || o + 8 + sz > n { break }
            if t == "LIST" || t == "RIFF" {
                if tag(o + 8) == "strl" { streams.append(AVIStream()) }
                walk(o + 12, min(end, o + 8 + sz))
            } else if t == "avih" { usPerFrame = max(1000, u32(o + 8)) }
            else if t == "strh", !streams.isEmpty { streams[streams.count - 1].type = tag(o + 8); streams[streams.count - 1].handler = tag(o + 12).uppercased() }
            else if t == "strf", let s = streams.last, s.type == "auds" {
                streams[streams.count - 1].fmtTag = u16(o + 8); streams[streams.count - 1].channels = u16(o + 10)
                streams[streams.count - 1].rate = u32(o + 12); streams[streams.count - 1].bits = u16(o + 22)
            } else if t.count == 4, let si = Int(t.prefix(2)), si < streams.count, sz > 0 {
                if streams[si].type == "vids", sz > 4, data[o + 8] == 0xFF, data[o + 9] == 0xD8 { frames.append((o + 8, sz)) }
                else if streams[si].type == "auds" { sound.append((o + 8, sz)) }
            }
            o += 8 + sz + (sz & 1)
        }
    }
    walk(12, n)
    guard let vs = streams.first(where: { $0.type == "vids" }),
          ["MJPG", "JPEG", "AVRN", "LJPG", "DMB1"].contains(vs.handler) || vs.handler.allSatisfy({ $0 == "\0" }) || !frames.isEmpty,
          !frames.isEmpty else { throw PlayableError(description: "AVI is not Motion-JPEG", unsupported: true) }
    func decode(_ i: Int) -> CGImage? {
        let (off, len) = frames[i]
        guard let s = CGImageSourceCreateWithData(data.subdata(in: off..<(off + len)) as CFData, nil) else { return nil }
        // old cameras leave out the JPEG Huffman tables; the thumbnail path decodes those frames, the plain one doesn't
        return CGImageSourceCreateImageAtIndex(s, 0, nil) ?? CGImageSourceCreateThumbnailAtIndex(s, 0, [
            kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceThumbnailMaxPixelSize: 4096] as CFDictionary)
    }
    guard let first = decode(0) else { throw PlayableError(description: "could not decode AVI frames") }
    let w = first.width & ~1, h = first.height & ~1
    let fps = 1_000_000.0 / Double(usPerFrame)
    let timescale: CMTimeScale = 600_000

    let writer = try AVAssetWriter(outputURL: dst, fileType: .mp4)
    writer.shouldOptimizeForNetworkUse = true
    let vin = AVAssetWriterInput(mediaType: .video, outputSettings: [
        AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: w, AVVideoHeightKey: h,
        AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: max(1_000_000, w * h * 6)]])
    vin.expectsMediaDataInRealTime = false
    let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: vin, sourcePixelBufferAttributes: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA, kCVPixelBufferWidthKey as String: w, kCVPixelBufferHeightKey as String: h])
    writer.add(vin)
    // camera sound is plain PCM (format tag 1); other kinds (ADPCM) are left out rather than failing the video
    var ain: AVAssetWriterInput? = nil
    var afmt: CMAudioFormatDescription? = nil
    if let a = streams.first(where: { $0.type == "auds" }), a.fmtTag == 1, [8, 16].contains(a.bits), a.channels > 0, a.rate > 0, !sound.isEmpty {
        var asbd = AudioStreamBasicDescription(mSampleRate: Float64(a.rate), mFormatID: kAudioFormatLinearPCM,
            mFormatFlags: a.bits == 16 ? (kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked) : kAudioFormatFlagIsPacked,
            mBytesPerPacket: UInt32(a.channels * a.bits / 8), mFramesPerPacket: 1, mBytesPerFrame: UInt32(a.channels * a.bits / 8),
            mChannelsPerFrame: UInt32(a.channels), mBitsPerChannel: UInt32(a.bits), mReserved: 0)
        if CMAudioFormatDescriptionCreate(allocator: nil, asbd: &asbd, layoutSize: 0, layout: nil, magicCookieSize: 0, magicCookie: nil,
                                          extensions: nil, formatDescriptionOut: &afmt) == noErr {
            let i = AVAssetWriterInput(mediaType: .audio, outputSettings: [AVFormatIDKey: kAudioFormatMPEG4AAC,
                // old cameras record 8–11 kHz, which AAC can't take at a normal bit rate: resample to 44.1 / 48 kHz
                AVSampleRateKey: a.rate >= 48000 ? 48000 : 44100, AVNumberOfChannelsKey: min(2, a.channels),
                AVEncoderBitRateKey: a.channels > 1 ? 128000 : 64000])
            i.expectsMediaDataInRealTime = false
            if writer.canAdd(i) { writer.add(i); ain = i }
        }
    }
    guard writer.startWriting() else { throw writer.error ?? PlayableError(description: "can't write video") }
    writer.startSession(atSourceTime: .zero)
    let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: sRGB,
                        bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
    var last = first
    for i in 0..<frames.count {
        while !vin.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
        let img = i == 0 ? first : (decode(i) ?? last)     // a damaged frame repeats the previous one
        last = img
        guard let pool = adaptor.pixelBufferPool else { break }
        var pb: CVPixelBuffer? = nil
        CVPixelBufferPoolCreatePixelBuffer(nil, pool, &pb)
        guard let buf = pb else { continue }
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
        CVPixelBufferLockBaseAddress(buf, [])
        if let base = CVPixelBufferGetBaseAddress(buf), let srcp = ctx.data {
            let dbpr = CVPixelBufferGetBytesPerRow(buf), sbpr = ctx.bytesPerRow
            for y in 0..<h { memcpy(base + y * dbpr, srcp + y * sbpr, min(dbpr, sbpr)) }
        }
        CVPixelBufferUnlockBaseAddress(buf, [])
        adaptor.append(buf, withPresentationTime: CMTime(value: CMTimeValue(Double(i) / fps * Double(timescale)), timescale: timescale))
    }
    vin.markAsFinished()
    if let ain = ain, let fmt = afmt, let a = streams.first(where: { $0.type == "auds" }) {
        let bpf = a.channels * a.bits / 8
        var pos = 0      // in sample frames
        for (off, len) in sound {
            let nf = len / bpf
            guard nf > 0 else { continue }
            while !ain.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
            var block: CMBlockBuffer? = nil
            guard CMBlockBufferCreateWithMemoryBlock(allocator: nil, memoryBlock: nil, blockLength: nf * bpf, blockAllocator: nil,
                    customBlockSource: nil, offsetToData: 0, dataLength: nf * bpf, flags: 0, blockBufferOut: &block) == noErr, let bb = block else { continue }
            data.withUnsafeBytes { raw in _ = CMBlockBufferReplaceDataBytes(with: raw.baseAddress! + off, blockBuffer: bb, offsetIntoDestination: 0, dataLength: nf * bpf) }
            var sb: CMSampleBuffer? = nil
            CMAudioSampleBufferCreateReadyWithPacketDescriptions(allocator: nil, dataBuffer: bb, formatDescription: fmt, sampleCount: nf,
                presentationTimeStamp: CMTime(value: CMTimeValue(pos), timescale: CMTimeScale(a.rate)), packetDescriptions: nil, sampleBufferOut: &sb)
            if let s = sb { ain.append(s) }
            pos += nf
        }
        ain.markAsFinished()
    }
    let sem = DispatchSemaphore(value: 0)
    writer.finishWriting { sem.signal() }
    sem.wait()
    guard writer.status == .completed else {
        try? FileManager.default.removeItem(at: dst)
        throw writer.error ?? PlayableError(description: "writing failed")
    }
}

// MARK: - The optional ffmpeg add-on (plugins/videoprev.py installs it; only when the user presses Install)

let ffmpegPath: String? = {
    let support = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/VisView/tools/ffmpeg").path
    let env = ProcessInfo.processInfo.environment["FG_FFMPEG"]   // tests: a stand-in ffmpeg, or "none"
    if env == "none" { return nil }
    return [env, support, "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"].compactMap { $0 }.first { FileManager.default.isExecutableFile(atPath: $0) }
}()

/// For the scanner: convert a video macOS can't open to a temporary small MP4 with ffmpeg and read that
/// (date, size, duration, frames for faces and the thumbnail). The temporary file is deleted straight away.
func readVideoWithFFmpeg(url: URL, maxPixel: Int) -> VideoInfo? {
    guard let ff = ffmpegPath else { return nil }
    let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("fg-\(UUID().uuidString).mp4")
    defer { try? FileManager.default.removeItem(at: tmp) }
    let p = Process()
    p.executableURL = URL(fileURLWithPath: ff)
    p.arguments = ["-nostdin", "-y", "-loglevel", "error", "-i", url.path, "-map", "0:v:0", "-an", "-c:v", "libx264",
                   "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p", "-vf", "scale='min(\(maxPixel),iw)':-2", tmp.path]
    p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return nil }
    p.waitUntilExit()
    guard p.terminationStatus == 0, var v = try? readVideo(url: tmp, maxPixel: maxPixel) else { return nil }
    v.meta.taken = nil; v.meta.takenSrc = nil     // the temporary file's own date isn't the video's
    return v
}
