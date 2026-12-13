---
title: Speed, new folders, unplugged drives and cloud folders
summary: The speed budgets checked before every install (tests/speed.py), what happens on a brand-new folder, when the drive is unplugged mid-scan, with iCloud Drive / OneDrive online-only files and network drives, how the index finds itself after the app folder moves, and the health panel on Settings.
keywords: speed, budgets, performance, speed.py, fresh folder, first run, unplugged, disconnected, drive, icloud, onedrive, dataless, online-only, network, health, scan report, moved, stores.json
---

# Speed, new folders, unplugged drives and cloud folders (7 Dec 2026)

## Speed budgets (`tests/speed.py`)
- Copies the real index to a temporary folder (SQLite backup, `cp -c` clone for thumbnails) and starts a server on it,
  so the running app and the real index are never touched. Skips if the photos drive isn't plugged in.
- Times the main API calls (median of several runs) and the "ready" time of the main pages in WebKit
  (`tests/pagecheck.swift`: no fetch in flight, every visible picture loaded) against budgets in the file
  (API 150–600 ms, pages 1.2–1.5 s, startup 4 s). Measured on 20,900 files: pages 200–300 ms, thumbnails < 2 ms.
- `mac/build_app.sh --install` runs it after the tests and refuses to install a slower build.
- Fixed while measuring: `/api/smart/status` counted model folder sizes on every call (1.5 s → 0.02 s; cached in
  `.size.json`, recounted in the background hourly); `/api/stats` is cached 60 s on big libraries and cleared after scans.

## A brand-new folder
- The index goes to `~/Library/Application Support/VisView/Libraries/<name>-<id>`, never into the photos
  folder (so a folder on iCloud Drive never holds a live database that sync could corrupt).
- Photos show while the scan runs (first ones in about 1.5 s); the top bar shows "Analysing photos & videos 172 / 1,500 · 1 min left".
- Memory cards don't need names: the spotlight card says "A familiar face through the years" until someone is named.

## Drive unplugged (or folder moved) mid-scan
- At the start of a scan: a missing library folder, unreadable folders, or more than half the files gone remove nothing
  from the index (src/Scan.swift).
- During a scan: a file that fails because it no longer exists is not recorded at all; if the whole library folder is
  gone the scan stops ("stopped; the rest is analysed next time"). Tested: 1,500 files, folder moved after 6 s →
  745 analysed, 0 marked broken; the next scan analysed the other 755.
- Files marked "error" are tried again on every scan (most errors are a drive or cloud hiccup; a broken file fails fast).

## iCloud Drive, OneDrive, Dropbox, Google Drive
- Online-only files are placeholders (`SF_DATALESS`); reading one downloads it. The scanner checks the flag with `lstat`
  (no download) and leaves online-only files alone until they are downloaded; ones already analysed keep their
  thumbnail, faces and names. The count is in the scan report and the health panel.
- Opening such a photo full size downloads it (macOS does that), like opening it in Finder.

## Network drives
- Same rules as an unplugged drive. Health checks run in a thread and give up after 2 s, so a dead mount can't freeze the page.

## When the app folder moves
`server.py _locate()` looks for the index in: FG_STORE → `stores.json` → `_moved_store` (the app's own folder, or `App Files`
next to the .app, accepted only if its `library.txt` names this photos folder; then `stores.json` is rewritten) →
`<photos>/_FaceGroups` → a new index in Application Support.

## Scan report and health panel
- Every scan writes `data/scan_report.json`: finished, files, analysed, online-only, stopped, errors.
- Settings › Health (plugins/health.py, web/plugins/health.js): photos drive connected and free space, last scan
  (and online-only / stopped / errors), last backup and the second copy, last test run (`last-test.json` in Application
  Support, written by `build_app.sh --install`), index size. Green / amber / red dots.
