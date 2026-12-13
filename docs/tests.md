---
title: Automated tests
summary: tests/run_tests.py scans a copy of the small sample folder, drives the server's API and opens every page in WebKit, so a change that breaks a feature shows up in about two minutes; mac/build_app.sh --install only installs a build that passes. What it checks, what it never touches, and how to add a check.
keywords: tests, test suite, run_tests, sample, regression, check, api, backup, duplicates, edits, delete, budgets
---

# Automated tests (7 Dec 2026)

## Running
`python3 tests/run_tests.py` from `App Files/` (about two minutes). `--quick` skips the static checks; `--keep` keeps the
temporary folder; `--app` tests the installed app's copy of the server and scanner (and that it matches `App Files`). It exits 1 and lists each failure if anything broke; the logs (scan, server) are then kept too.

## What it never touches
- It copies `tests/sample/` (16 small JPEGs: 12 single-face photos of two people, 2 without faces, 1 exact copy, 1 Google-style `-edited` copy) to a
  new temporary folder and uses a new temporary index there (`FG_LIBRARY`, `FG_STORE`, `FG_BACKUP_MIRROR=0`, a free port).
- Your library, your index and the running app (port 8766) are never used. The only files it moves, renames, edits
  or deletes are in that temporary copy, and it empties its own Recently deleted at the end, so the Mac's Trash keeps nothing.

## What it checks
- **Static**: every Python file compiles; every JS file parses (macOS's own JavaScriptCore, no install needed); `mac/build_app.sh` copies
  every module `server.py` imports (a missing one breaks the installed app); `tools/check_budgets.py` passes.
- **Scan**: `bin/facegroups all` finishes on the sample (faces, places, things, nudity check, duplicates).
- **API**: stats and counts, photos list, thumbnails, people, rename, photos of a person, favourite, album, hide and
  show, duplicates (the copy is found, one keeper), nudity check (nothing hidden), Quick name and its refresh, edit save and revert
  (→ Recently deleted), rename, move, delete, restore, delete permanently, Back up now, restore a backup, a second backup
  place (copy written, listed, turned off), search suggestions (a typo in a name; person + thing with the right count),
  the health panel, and the notice when a new import copies an old photo (a copy is added and scanned).
- **Pages**: `tests/pagecheck.swift` (compiled on the fly) opens 30 pages, the viewer, its Info panel and the editor
  in WebKit off screen, the engine the Mac app uses. A page fails on any script error, unhandled promise,
  `console.error`, "Could not load this page", or an empty page. Checked: a deliberately broken page and a script error both fail.
- **Formats and places**: a generated folder (PSD, TIFF, EXR, TGA, BMP, SVG; a Motion-JPEG AVI built by the test; an MP4
  named `.wmv`; an unreadable `.mkv`) is scanned. Checks: every file is read, playable copies are served, the add-on is
  asked for, and with a stand-in ffmpeg (`FG_FFMPEG`) the unreadable video is analysed. A photo 10 minutes after a GPS
  photo gets an estimated place and is found by searching the country; one a month away doesn't.
- **New photos while open**: a folder with one photo is scanned and served. A scan is asked for the way the Mac app's
  folder watcher does (`queue`), a photo lands during it and another request comes in: it must be queued, and after both
  scans `/api/status?since=` counts both photos. A scan asked for from a button during a scan is still refused, not queued.
- **Rebuild**: the index is deleted and the sample rescanned; restoring the backup brings names and favourites back.

## Before every install
`mac/build_app.sh --install` tests the app it just built (`FG_TEST_APP` points `--app` at it) and installs only if every
check passes; otherwise the installed app is left alone and the log is saved to `dist/last-test-failure.log`.
`--install --no-tests` skips this (emergencies only). Then `tests/speed.py --app` checks the speed budgets on a copy of
the real index (docs/reliability.md). The result (passed / failed, counts) is written to
`~/Library/Application Support/VisView/last-test.json` for the health panel.

## Adding a check
Add a few lines to `api_checks()` in `tests/run_tests.py`: call `a.get(path)` / `a.post(path, body)` and
`check("what should be true", condition, detail)`. Use only photos from the temporary copy (`lib`). New features
should get a check when they are added, so later changes can't silently break them. A new page: add its route to
`pages` in `page_checks()`.
