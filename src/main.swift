// facegroups — command line entry point.
import Foundation
import CoreImage

setvbuf(stdout, nil, _IOLBF, 0)

let exe = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
// Folder layout: FG_LIBRARY = the photos folder to scan, FG_STORE = where the index lives (its data/ folder and settings.json).
// The Mac app (and server.py) set both. Without them: the classic portable layout, binary in <Photos>/_FaceGroups/bin/.
let appDir = exe.deletingLastPathComponent().deletingLastPathComponent()
let envv = ProcessInfo.processInfo.environment
let paths = Paths(photos: envv["FG_LIBRARY"].map { URL(fileURLWithPath: $0, isDirectory: true) } ?? appDir.deletingLastPathComponent(),
                  app: envv["FG_STORE"].map { URL(fileURLWithPath: $0, isDirectory: true) } ?? appDir)

func arg(_ name: String) -> String? {
    let a = CommandLine.arguments
    if let i = a.firstIndex(of: name), i + 1 < a.count { return a[i + 1] }
    return nil
}

let cmd = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "help"
let workers = Int(arg("--workers") ?? "") ?? max(2, min(8, ProcessInfo.processInfo.activeProcessorCount - 2))

do {
    switch cmd {
    case "scan":
        try runScan(paths, workers: workers, limit: Int(arg("--limit") ?? ""), only: arg("--only"), everything: CommandLine.arguments.contains("--all"))
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "cluster":
        try runCluster(paths, threshold: Float(arg("--threshold") ?? ""))
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "content":
        try runContent(paths, workers: workers, limit: Int(arg("--limit") ?? ""), everything: CommandLine.arguments.contains("--all"))
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "init":   // create an empty index (used by the app on first launch in a new folder)
        let (db, _) = try openDBs(paths)
        try db.exec(CONTENT_SCHEMA); try db.exec(COLOR_SCHEMA); try db.exec(FEATURE_SCHEMA)
    case "words":
        try runWords(paths, Array(CommandLine.arguments.dropFirst(2)))
    case "things":
        guard CommandLine.arguments.count > 2 else { exit(2) }
        debugContent(CommandLine.arguments[2])
    case "places":
        try runPlaces(paths)
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "features":
        try runFeatures(paths, everything: CommandLine.arguments.contains("--all"))
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "similar":
        guard CommandLine.arguments.count > 2, let fid = Int(CommandLine.arguments[2]) else { exit(2) }
        try runSimilar(paths, fileId: fid, count: Int(CommandLine.arguments.count > 3 ? CommandLine.arguments[3] : "300") ?? 300)
    case "colors":
        try runColors(paths, everything: CommandLine.arguments.contains("--all"))
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "all":
        try runScan(paths, workers: workers, limit: Int(arg("--limit") ?? ""), only: arg("--only"), everything: CommandLine.arguments.contains("--all"))
        try runPlaces(paths)
        try runCluster(paths, threshold: Float(arg("--threshold") ?? ""))
        try runContent(paths, workers: workers, limit: nil)
        try runColors(paths)
        try runFeatures(paths)
        try runSensitive(paths)   // nudity check (src/Sensitive.swift); the app hides what it flags
        try runDupes(paths)       // exact and re-saved duplicates (src/Dupes.swift), for Clean up
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "preview":
        // preview <src> <dst.jpg> <maxPixel> : orientation-correct JPEG of any photo or video (poster frame)
        let a = CommandLine.arguments
        guard a.count > 3 else { exit(2) }
        let src = URL(fileURLWithPath: a[2]), dst = URL(fileURLWithPath: a[3]), mx = Int(a.count > 4 ? a[4] : "2048") ?? 2048
        var img: CGImage? = loadImage(url: src, maxPixel: mx)?.0
        if img == nil { img = try? readVideo(url: src, maxPixel: mx, posterOnly: true).frames.first?.1 }
        guard let i = img, let d = jpegData(i, quality: 0.85) else { exit(2) }
        try d.write(to: dst)
    case "playable":
        // playable <src> <dst.mp4> : a copy the browser can play (exit 3: macOS can't decode it; try ffmpeg)
        let a = CommandLine.arguments
        guard a.count > 3 else { exit(2) }
        do { try runPlayable(src: URL(fileURLWithPath: a[2]), dst: URL(fileURLWithPath: a[3])) }
        catch let e as PlayableError { log("playable: \(e.description)"); exit(e.unsupported ? 3 : 1) }
        catch { log("playable: \(error)"); exit(1) }
    case "testface":
        // testface <image> <outdir> : write aligned face crops (debugging)
        let a = CommandLine.arguments
        guard let (img, _) = loadImage(url: URL(fileURLWithPath: a[2]), maxPixel: ANALYSIS_MAX) else { exit(2) }
        let fs = detectFaces(img, t: 0)
        for (i, f) in fs.enumerated() {
            print(i, f.box, "px", f.px, "q", f.quality ?? -1, "roll", f.roll ?? 0)
            try f.thumb?.write(to: URL(fileURLWithPath: a[3]).appendingPathComponent("face\(i).jpg"))
        }
    case "enhance":   // enhance faces|colorize|erase|upscale ...  (see src/Enhance.swift), or: enhance serve
        let a = Array(CommandLine.arguments.dropFirst(2))
        if a.first == "serve" { runEnhanceServe() } else { try runEnhanceCommand(a) }
    case "bodyprints":
        try runBodyPrints(paths, limit: CommandLine.arguments.count > 2 ? Int(CommandLine.arguments[2]) : nil)
    case "quicknames":   // re-run only the quick-naming suggestions (--eval: accuracy by score)
        let (db, _) = try openDBs(paths); try runQuickNames(db, ClusterParams(), eval: CommandLine.arguments.contains("--eval"))
    case "dupes":   // re-run only the duplicate check
        try runDupes(paths)
    case "sensitive":   // re-run only the nudity check (--all: every photo again)
        try runSensitive(paths, everything: CommandLine.arguments.contains("--all"))
    case "splits":   // re-run only the mixed-group check
        let (db, _) = try openDBs(paths); try findSplits(db, ClusterParams())
    case "faceprints2":
        try runFace2(paths)
    case "refacethumbs":
        try runRefaceThumbs(paths, limit: CommandLine.arguments.count > 2 ? Int(CommandLine.arguments[2]) : nil)
    case "addface":
        // addface <fileId> <x> <y> <w> <h> : add a face the detector missed (box normalized, top-left origin); prints the new face id
        let a = CommandLine.arguments
        guard a.count >= 7, let fid = Int(a[2]), let x = Double(a[3]), let y = Double(a[4]), let w = Double(a[5]), let h = Double(a[6]) else { exit(2) }
        let id = try addManualFace(paths, fileId: fid, box: CGRect(x: x, y: y, width: w, height: h))
        print(id)
    case "editsource":
        let a = CommandLine.arguments
        guard a.count >= 4 else { exit(2) }
        try runEditSource(src: URL(fileURLWithPath: a[2]), dst: URL(fileURLWithPath: a[3]), maxPixel: Int(a.count > 4 ? a[4] : "4096") ?? 4096)
    case "savemeta":
        let a = CommandLine.arguments
        guard a.count >= 5 else { exit(2) }
        try runSaveMeta(orig: URL(fileURLWithPath: a[2]), edited: URL(fileURLWithPath: a[3]), out: URL(fileURLWithPath: a[4]))
    case "masks":
        let a = CommandLine.arguments
        guard a.count >= 4 else { exit(2) }
        try runMasks(src: URL(fileURLWithPath: a[2]), outDir: URL(fileURLWithPath: a[3]), maxPixel: Int(a.count > 4 ? a[4] : "1600") ?? 1600)
    case "horizon":
        guard CommandLine.arguments.count > 2 else { exit(2) }
        runHorizon(src: URL(fileURLWithPath: CommandLine.arguments[2]))
    case "pdf":
        let a = CommandLine.arguments
        guard a.count >= 5 else { exit(2) }
        try runPDF(out: URL(fileURLWithPath: a[2]), title: a[3], list: URL(fileURLWithPath: a[4]))
    case "facefind":
        guard CommandLine.arguments.count > 2 else { exit(2) }
        try runFaceFind(paths, image: URL(fileURLWithPath: CommandLine.arguments[2]))
    case "trim":   // facegroups trim <src> <dst> <startSec> <endSec>  (lossless, no re-encode)
        let a = CommandLine.arguments
        guard a.count >= 6, let s = Double(a[4]), let e = Double(a[5]) else { print("usage: trim <src> <dst> <startSec> <endSec>"); exit(2) }
        try runTrim(src: URL(fileURLWithPath: a[2]), dst: URL(fileURLWithPath: a[3]), start: s, end: e)
    case "trash":
        guard CommandLine.arguments.count > 2 else { exit(2) }
        runTrash(path: URL(fileURLWithPath: CommandLine.arguments[2]))
    case "quality":
        try runQuality(paths, everything: CommandLine.arguments.contains("--all"))
        let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
    case "moments":
        try runMoments(paths)
    case "clip":
        let sub = CommandLine.arguments.count > 2 ? CommandLine.arguments[2] : ""
        guard let m = arg("--models") else { log("clip needs --models <dir>"); exit(2) }
        let mdir = URL(fileURLWithPath: m, isDirectory: true)
        switch sub {
        case "index":
            try runClipIndex(paths, models: mdir, everything: CommandLine.arguments.contains("--all"))
            let prog = Progress(paths.progress); prog.phase = "Done"; prog.write(force: true, finished: true)
        case "serve":   // on its own thread: Apple's Translation (other-language searches) needs the main thread free
            Thread {
                do { try runClipServe(paths, models: mdir) } catch { log("\(error)"); exit(1) }
                exit(0)
            }.start()
            dispatchMain()
        case "text":
            guard let t = CommandLine.arguments.last, CommandLine.arguments.count > 4 else { exit(2) }
            try runClipText(models: mdir, text: t)
        default: log("usage: facegroups clip index|serve|text --models DIR"); exit(2)
        }
    case "pets":
        try runPets(paths, models: arg("--models").map { URL(fileURLWithPath: $0, isDirectory: true) }, everything: CommandLine.arguments.contains("--all"), threshold: Float(arg("--threshold") ?? ""))
    case "eval":
        try runEval(paths)
    default:
        print("""
        usage: facegroups <command>
          all       scan new/changed files, look up places, then group faces (what run.command does)
          scan      only analyse new/changed photos & videos   [--all] [--limit N] [--only "Folder/sub"] [--workers N]
                    --all re-analyses every file (names, confirmed faces and answers are kept)
          cluster   only regroup faces into people              [--threshold 0.xx]
          places    only look up place names for GPS positions
          features  only make the image fingerprints used by "More like this"
          colors    only find the main colours of each photo (from the thumbnails)
          clip      search by description: clip index|serve|text --models DIR
          content   only recognise things and read text in photos (for search)   [--all] [--limit N]
        """)
    }
} catch {
    log("ERROR: \(error)")
    exit(1)
}
