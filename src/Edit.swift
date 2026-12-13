// Helpers for the photo editor (web/editor.js). The photos themselves are only ever read.
//   editsource <src> <dst.jpg> <maxPixel>       orientation-correct sRGB JPEG (quality 0.95) to edit from
//   savemeta <orig> <edited.jpg> <out.jpg>      copy the original's date/place/camera details into the edited JPEG (no re-compression)
//   masks <src> <outdir> <maxPixel>             subject.png (all foreground objects), person.png (people) as grey masks
//   horizon <src>                                prints the tilt of the horizon in degrees (0 if none found)
//   trash <path>                                 move a file to the Trash (it can be put back); prints where it went
import Foundation
import CoreImage
import ImageIO
import Vision
import UniformTypeIdentifiers

/// draw into an sRGB bitmap so the browser, the editor and the saved file all agree on colours
func toSRGB(_ img: CGImage) -> CGImage {
    if let cs = img.colorSpace, cs.name == CGColorSpace.sRGB, img.bitsPerComponent == 8 { return img }
    guard let ctx = CGContext(data: nil, width: img.width, height: img.height, bitsPerComponent: 8, bytesPerRow: 0,
                              space: sRGB, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return img }
    ctx.interpolationQuality = .high
    ctx.draw(img, in: CGRect(x: 0, y: 0, width: img.width, height: img.height))
    return ctx.makeImage() ?? img
}

func runEditSource(src: URL, dst: URL, maxPixel: Int) throws {
    var img: CGImage? = loadImage(url: src, maxPixel: maxPixel)?.0
    if img == nil { img = try? readVideo(url: src, maxPixel: maxPixel, posterOnly: true).frames.first?.1 }
    guard let i = img, let d = jpegData(toSRGB(i), quality: 0.95) else { exit(2) }
    try d.write(to: dst)
}

func runSaveMeta(orig: URL, edited: URL, out: URL) throws {
    guard let es = CGImageSourceCreateWithURL(edited as CFURL, nil) else { exit(2) }
    let type = CGImageSourceGetType(es) ?? (UTType.jpeg.identifier as CFString)
    let tmp = out.deletingLastPathComponent().appendingPathComponent("." + out.lastPathComponent + ".part")
    guard let dst = CGImageDestinationCreateWithURL(tmp as CFURL, type, 1, nil) else { exit(2) }
    let meta: CGMutableImageMetadata
    if let os = CGImageSourceCreateWithURL(orig as CFURL, nil), let m = CGImageSourceCopyMetadataAtIndex(os, 0, nil),
       let mm = CGImageMetadataCreateMutableCopy(m) {
        meta = mm
    } else {
        meta = CGImageMetadataCreateMutable()
    }
    // the pixels are already upright and in sRGB: drop rotation, size and colour-profile tags that described the original
    for path in ["tiff:Orientation", "exif:PixelXDimension", "exif:PixelYDimension", "tiff:ImageWidth", "tiff:ImageLength",
                 "exif:ColorSpace", "photoshop:ICCProfile"] {
        CGImageMetadataRemoveTagWithPath(meta, nil, path as CFString)
    }
    CGImageMetadataSetValueWithPath(meta, nil, "tiff:Orientation" as CFString, 1 as CFNumber)
    CGImageMetadataSetValueWithPath(meta, nil, "tiff:Software" as CFString, "VisView" as CFString)
    CGImageMetadataSetValueWithPath(meta, nil, "xmp:CreatorTool" as CFString, "VisView" as CFString)
    let opts: [CFString: Any] = [kCGImageDestinationMetadata: meta, kCGImageDestinationMergeMetadata: false]
    var err: Unmanaged<CFError>?
    if !CGImageDestinationCopyImageSource(dst, es, opts as CFDictionary, &err) {
        // fall back to re-encoding at high quality, with the same metadata
        guard let img = CGImageSourceCreateImageAtIndex(es, 0, nil),
              let d2 = CGImageDestinationCreateWithURL(tmp as CFURL, type, 1, nil) else { exit(2) }
        CGImageDestinationAddImageAndMetadata(d2, img, meta, [kCGImageDestinationLossyCompressionQuality: 0.95] as CFDictionary)
        guard CGImageDestinationFinalize(d2) else { exit(2) }
    }
    if FileManager.default.fileExists(atPath: out.path) { _ = try FileManager.default.replaceItemAt(out, withItemAt: tmp) }
    else { try FileManager.default.moveItem(at: tmp, to: out) }
}

/// write a one-channel mask (0…1 floats in a pixel buffer, or a CVPixelBuffer) as a PNG
func writeMaskPNG(_ ci: CIImage, width: Int, height: Int, to url: URL) {
    let sx = CGFloat(width) / ci.extent.width, sy = CGFloat(height) / ci.extent.height
    let scaledMask = ci.transformed(by: CGAffineTransform(scaleX: sx, y: sy))
    let grey = CGColorSpaceCreateDeviceGray()
    guard let cg = ciContext.createCGImage(scaledMask, from: CGRect(x: 0, y: 0, width: width, height: height), format: .L8, colorSpace: grey),
          let dst = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil) else { return }
    CGImageDestinationAddImage(dst, cg, nil)
    CGImageDestinationFinalize(dst)
}

func runMasks(src: URL, outDir: URL, maxPixel: Int) throws {
    guard let (img, _) = loadImage(url: src, maxPixel: maxPixel) else { exit(2) }
    try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
    let w = img.width, h = img.height
    var info: [String: Any] = ["width": w, "height": h]
    // everything that stands out (people, pets, objects): Vision's foreground "subject lift"
    let fg = VNGenerateForegroundInstanceMaskRequest()
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    var ranAny = false   // if Vision failed outright (transient error) nothing is cached, so the next request retries
    if (try? handler.perform([fg])) != nil { ranAny = true }
    if ranAny, let r = fg.results?.first, !r.allInstances.isEmpty {
        if let buf = try? r.generateScaledMaskForImage(forInstances: r.allInstances, from: handler) {
            writeMaskPNG(CIImage(cvPixelBuffer: buf), width: w, height: h, to: outDir.appendingPathComponent("subject.png"))
            info["subject"] = true
            info["instances"] = r.allInstances.count
        }
    }
    // people only, with fine hair edges
    let ps = VNGeneratePersonSegmentationRequest()
    ps.qualityLevel = .accurate
    ps.outputPixelFormat = kCVPixelFormatType_OneComponent8
    let psOK = (try? handler.perform([ps])) != nil
    if psOK { ranAny = true }
    if psOK, let r = ps.results?.first {
        let ci = CIImage(cvPixelBuffer: r.pixelBuffer)
        // an empty person mask is no use: check there is something in it
        let avg = CIFilter(name: "CIAreaAverage", parameters: [kCIInputImageKey: ci, kCIInputExtentKey: CIVector(cgRect: ci.extent)])?.outputImage
        var px = [UInt8](repeating: 0, count: 4)
        if let a = avg { ciContext.render(a, toBitmap: &px, rowBytes: 4, bounds: CGRect(x: 0, y: 0, width: 1, height: 1), format: .RGBA8, colorSpace: nil) }
        if px[0] > 2 {
            writeMaskPNG(ci, width: w, height: h, to: outDir.appendingPathComponent("person.png"))
            info["person"] = true
        }
    }
    let d = try JSONSerialization.data(withJSONObject: info)
    if ranAny { try d.write(to: outDir.appendingPathComponent("info.json")) }
    print(String(data: d, encoding: .utf8) ?? "{}")
}

func runHorizon(src: URL) {
    guard let (img, _) = loadImage(url: src, maxPixel: 1200) else { print("0"); return }
    let r = VNDetectHorizonRequest()
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    guard (try? handler.perform([r])) != nil, let o = r.results?.first else { print("0"); return }
    print(String(format: "%.3f", Double(o.angle) * 180 / .pi))
}

func runTrash(path: URL) {
    var res: NSURL?
    do { try FileManager.default.trashItem(at: path, resultingItemURL: &res); print(res?.path ?? "ok") }
    catch { print("error: \(error.localizedDescription)"); exit(1) }
}
