// facefind <image> : find the faces in any photo (e.g. one dropped into the search box) and say who they look like.
// Prints JSON: [{"box":[x,y,w,h], "px":n, "matches":[{"person":id, "sim":s, "n":k}]}], biggest face first.
import Foundation
import Accelerate

func runFaceFind(_ p: Paths, image: URL) throws {
    guard let (img, _) = loadImage(url: image, maxPixel: ANALYSIS_MAX) else { print("[]"); return }
    let found = detectFaces(img, t: 0, wantThumbs: false).filter { !$0.emb.isEmpty }.sorted { $0.px > $1.px }
    if found.isEmpty { print("[]"); return }
    let dim = found[0].emb.count

    // every face that belongs to a person, as one matrix (rows = faces)
    let db = try DB(path: p.db.path)
    var mat = [Float](), owner = [Int]()
    try db.query("SELECT person_id, emb FROM faces WHERE person_id IS NOT NULL AND ignored=0 AND emb IS NOT NULL AND model=?", EMB_MODEL) { r in
        guard let pid = r.intOpt(0), let d = r.blob(1) else { return }
        let e = embFrom(d); if e.count != dim { return }
        mat.append(contentsOf: e); owner.append(pid)
    }
    let n = owner.count
    var out = [[String: Any]]()
    for f in found.prefix(12) {
        var sims = [Float](repeating: 0, count: n)
        if n > 0 {
            mat.withUnsafeBufferPointer { m in f.emb.withUnsafeBufferPointer { q in sims.withUnsafeMutableBufferPointer { s in
                cblas_sgemv(CblasRowMajor, CblasNoTrans, Int32(n), Int32(dim), 1, m.baseAddress, Int32(dim), q.baseAddress, 1, 0, s.baseAddress, 1)
            } } }
        }
        // per person: the mean of their 3 closest faces (one lucky look-alike face is not enough), and how many faces are close
        var best = [Int: [Float]]()
        for i in 0..<n where sims[i] > 0.6 { best[owner[i], default: []].append(sims[i]) }
        var ranked = [(Int, Float, Int)]()
        for (pid, s) in best {
            let top = s.sorted(by: >).prefix(3)
            ranked.append((pid, top.reduce(0, +) / Float(top.count), s.filter { $0 > 0.78 }.count))
        }
        ranked.sort { $0.1 > $1.1 }
        out.append(["box": [f.box.minX, f.box.minY, f.box.width, f.box.height], "px": f.px,
                    "matches": ranked.prefix(5).map { ["person": $0.0, "sim": Double($0.1), "n": $0.2] }])
    }
    let data = try JSONSerialization.data(withJSONObject: out)
    print(String(data: data, encoding: .utf8) ?? "[]")
}
