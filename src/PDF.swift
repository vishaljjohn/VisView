// pdf <out.pdf> <title> <list.txt> : a printable album — a title page, then one photo per page (A4, photos fitted, caption under each).
// list.txt: one line per photo, "absolute path<TAB>caption".
import Foundation
import CoreGraphics
import CoreText
import ImageIO

func runPDF(out: URL, title: String, list: URL) throws {
    let lines = (try String(contentsOf: list, encoding: .utf8)).split(separator: "\n").map { $0.split(separator: "\t", maxSplits: 1).map(String.init) }
    var box = CGRect(x: 0, y: 0, width: 595, height: 842)
    guard let ctx = CGContext(out as CFURL, mediaBox: &box, [kCGPDFContextTitle as String: title] as CFDictionary) else { throw DBError(description: "cannot write PDF") }
    func text(_ s: String, size: CGFloat, y: CGFloat, bold: Bool = false, gray: CGFloat = 0.1) {
        let font = CTFontCreateWithName((bold ? "Helvetica-Bold" : "Helvetica") as CFString, size, nil)
        let attr = NSAttributedString(string: s, attributes: [kCTFontAttributeName as NSAttributedString.Key: font,
                                                             kCTForegroundColorAttributeName as NSAttributedString.Key: CGColor(gray: gray, alpha: 1)])
        let line = CTLineCreateWithAttributedString(attr)
        let w = CTLineGetTypographicBounds(line, nil, nil, nil)
        ctx.textPosition = CGPoint(x: (box.width - CGFloat(w)) / 2, y: y)
        CTLineDraw(line, ctx)
    }
    // title page
    ctx.beginPDFPage(nil)
    text(title, size: 30, y: 470, bold: true)
    text("\(lines.count) photo\(lines.count == 1 ? "" : "s")", size: 14, y: 430, gray: 0.4)
    ctx.endPDFPage()
    var done = 0
    for l in lines where !l.isEmpty {
        guard let (raw, _) = loadImage(url: URL(fileURLWithPath: l[0]), maxPixel: 2200) else { continue }
        // a JPEG-backed image is stored compressed in the PDF (a raw bitmap would be ~10x bigger)
        var img = raw
        if let d = jpegData(raw, quality: 0.85), let src = CGImageSourceCreateWithData(d as CFData, nil),
           let j = CGImageSourceCreateImageAtIndex(src, 0, nil) { img = j }
        ctx.beginPDFPage(nil)
        let area = CGRect(x: 36, y: 70, width: box.width - 72, height: box.height - 106)
        let s = min(area.width / CGFloat(img.width), area.height / CGFloat(img.height))
        let w = CGFloat(img.width) * s, h = CGFloat(img.height) * s
        ctx.interpolationQuality = .high
        ctx.draw(img, in: CGRect(x: area.midX - w / 2, y: area.midY - h / 2, width: w, height: h))
        if l.count > 1 { text(l[1], size: 10, y: 40, gray: 0.45) }
        ctx.endPDFPage()
        done += 1
        if done % 10 == 0 { print("progress \(done) \(lines.count)") }
    }
    ctx.closePDF()
    print("done \(done)")
}
