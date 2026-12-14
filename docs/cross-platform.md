---
title: Windows and Linux (the Python scanner), and iPhone import
summary: How VisView runs on Windows and Linux — the Python scanner that writes the same index as the Mac scanner, the OpenCV YuNet/SFace face models and how their scores were mapped onto Apple's scale, offline place names, what is Mac-only, the launcher and CI — and how photos come in from an iPhone by cable (Mac app, ImageCaptureCore) or Wi-Fi phone backup (any system); search by description, subject cut-out and auto-straighten off the Mac.
keywords: windows, linux, funnel, family links away, immich app, tailscale, immich timeline, background backup, sync stream, clip, multilingual, translation, ocr, paddleocr, family sharing, shared link, browse library, locked folder, onnx, search by description, isnet, u2net, cut-out, select subject, horizon, auto-straighten, geonames, towns, phone backup, immich, cross-platform, python scanner, scanner/facegroups.py, opencv, yunet, sface, face models, calibration, visview.py, requirements, recycle bin, trash, iphone, import, usb, cable, imagecapturecore, wifi upload, qr code, ledger, ci, github actions
---

# Windows and Linux, and iPhone import (13 Dec 2026)

## How it fits together
- The server, the web app and every plugin are plain Python and JavaScript and run anywhere. Only the scanner was Mac-only
  (`bin/facegroups`, Swift with Apple Vision). `scanner/facegroups.py` is a second scanner with the same commands and the
  same index format, so nothing else needs to know which one ran.
- `server.py` picks: the Mac build when `bin/facegroups` exists on a Mac, else the Python scanner (`FG_SCANNER=python`
  forces it on a Mac, for testing). Everything calls the scanner through `BINCMD` (a command list), plugins through
  `CTX["bincmd"]`; `CTX["native"]` says which one it is.
- `osutil.py` holds what differs by system: the app's own folder (`~/Library/Application Support/VisView`,
  `%APPDATA%\VisView`, `~/.local/share/visview`), showing a file in Finder / Explorer / the Linux file manager, opening a
  file, and dates before 1970 (Windows refuses negative timestamps).

## The Python scanner (scanner/)
| file | what |
|---|---|
| `facegroups.py` | the commands: `all`, `scan`, `places`, `cluster`, `colors`, `features`, `dupes`, `quicknames`, `preview`, `editsource`, `savemeta`, `trash`, `addface`, `similar`, `playable`, `trim`, `pdf`, `init` |
| `scan.py` | the same rules as `src/Scan.swift`: moved/renamed files keep their faces, an unreadable or unplugged folder never empties the index, online-only (OneDrive/iCloud) placeholders are left alone, re-analysed files keep your names |
| `media.py` | Pillow (+ pillow-heif for iPhone HEIC, optional rawpy for camera raw), EXIF date/GPS/camera, Google Takeout sidecars, dates in file names, videos through OpenCV (its wheels include FFmpeg) and the MP4/MOV date and location |
| `faces.py` | YuNet finds faces, SFace makes face prints; face thumbnails like the Mac's |
| `cluster.py` | a port of `src/Cluster.swift` and `QuickName.swift` (core faces, label propagation, sticky names, attaching, one person per frame, review questions, automatic merges, Google tag suggestions, Quick name) |
| `places.py` | estimated places and your fixes as on the Mac; names offline from GeoNames (`web/vendor/towns.tsv.gz`, 227,000 places with 500+ people, built by `tools/make_towns.py`): the nearest town within 15 km — or a town ten times bigger within 6 km, so a photo in Passy is "Paris" — with its region and country; beyond 15 km, the country from Natural Earth (`web/vendor/world.json`) and the nearest large city within 60 km |
| `extras.py` | colours, "More like this" fingerprints, duplicates, the Recycle Bin / freedesktop Trash, ffmpeg playable copies and lossless trims, PDFs |

## Face prints: making SFace speak Apple's scale
- SFace similarities sit lower (same person: median 0.47, strangers' worst 0.1 % at 0.40) than Apple's (0.84 and 0.77).
  Every threshold in the app was tuned on Apple's scale, so each stored print gets one extra fixed number:
  `v' = [√a·v, √(1−a)]`, so `v'·w' = a·s + (1−a)`. The order of matches is unchanged; only the scale moves.
- `a = 0.37` was chosen on 537 faces of 58 named people: at the default grouping setting (0.80) wrong matches are as rare
  as with Apple's prints (0.012 % vs 0.010 %); SFace finds fewer of the true matches (56 % vs 76 %), so more faces wait in
  Quick name. People memory (0.93) seldom fires with SFace, which errs on the safe side.
- Prints are stored with model `sface-v1`; the Mac's are `vn-faceprint`. A library scanned on one system and opened on
  the other regroups its faces after a full rescan (names on confirmed faces are kept, as with any rescan).
- The two models (about 39 MB) are downloaded only when you press Install in Settings › People
  (`plugins/facemodels.py`, checked by SHA-256, kept in the app's own folder). Without them photos are indexed without faces.

## Smart features off the Mac (13 Dec 2026)
All run with OpenCV's DNN module (no extra packages), and their models download only when you press Install.
- **Search by description** (`scanner/clip.py`; Settings › Smart features, about 607 MB). This is OpenAI CLIP ViT-B/32 (MIT), the
  Transformers.js ONNX export of `openai/clip-vit-base-patch32` (`huggingface.co/Xenova/clip-vit-base-patch32`, MIT), checked by
  SHA-256. (Until 13 Dec 2026 it was Immich's export, which states no licence of its own; the two agree to 0.95–0.99 and score in
  the same ranges, but their vectors differ, so the new model name re-indexes.) It has the same `clip index|serve`
  commands and JSON-lines protocol as the Mac's `src/Clip.swift`, so `smart.py` drives both. The tokenizer is a port of
  OpenAI's `simple_tokenizer.py` (checked against CLIP's own ids). The model's name is kept in `clip_model`, and vectors
  are redone if it changes. This model scores in a narrow band: a photo that has the thing ≈0.26–0.31, one that doesn't ≤0.245. So it
  has its own cut-offs (`CUTS_PY` in smart.py). Indexing runs at ≈35 photos/s on an M-series CPU.
- **Select subject / people** in the editor (`extras.masks`; about 355 MB). This uses ISNet general-use (Apache-2.0) for the subject
  and U²-Net human segmentation (Apache-2.0) for people, the ONNX copies rembg publishes (`plugins/facemodels.py`, pack
  `cutout`). It writes the same `subject.png`, `person.png` and `info.json` as Vision. Each takes ≈0.7 s and ≈0.3 s.
- **Auto straighten** (`extras.horizon`): the long straight lines (Canny + Hough) must agree. Same sign as Vision.
  It was tuned on 64 photos against Vision to make no wrong correction: it levels horizons, buildings and tables and leaves
  snapshots without such lines alone. Vision's learned detector also catches those. GeoCalib-style models would need
  PyTorch, which is too heavy for this app.
- **Text in photos** (`scanner/ocr.py`; about 21 MB): PaddleOCR PP-OCRv5 mobile detection + recognition (Apache-2.0, the
  official ONNX exports; the pre- and post-processing follows PaddleOCR and RapidOCR, as Immich does). Photos are read at
  1600 px; text with confidence under 0.85 or shorter than 2 characters is dropped. About 0.12 s per photo with text.
  Compared with Apple's on 8 real photos it finds the same text with slightly lower recall.
- **Search in other languages** (`scanner/mclip.py`; about 540 MB): sentence-transformers' clip-ViT-B-32-multilingual-v1
  (Apache-2.0), trained to put a sentence in 50+ languages where CLIP ViT-B/32 puts the English one, so it searches the
  index as it is. Both models embed every query; when they agree (≥0.95: English) CLIP's own is used, otherwise the
  multilingual one. In tests, Spanish/German/French/Japanese queries found 6–8 of English's top 8. On the Mac the query
  is translated to English by Apple's Translation framework (macOS 26+, installed languages only; `toEnglish` in Clip.swift).

## Mac-only
Things in photos (labels), the nudity check, pets, AI editing and the Contacts sync use Apple frameworks or Core ML.
On Windows/Linux the Smart features section says so; the commands answer "not available" and the pages that use them
show nothing rather than failing.

## Running it
- `python -m pip install -r requirements.txt`, then `python visview.py` (or double-click `VisView.bat` / run `visview.sh`).
  It asks for the photos folder once (`--choose` for another) and opens the browser.
- `tests/smoke_python.py` makes a small library of generated pictures and checks the scanner and server end to end; it is
  what `.github/workflows/ci.yml` runs on Windows, Linux and macOS, Python 3.9 (3.10 on Linux) and 3.12.

## iPhone import (plugins/phoneimport.py, mac/PhoneImport.swift)
- **Cable, Mac app.** Settings › iPhone › "Import automatically when an iPhone is connected" (pref `iphoneImport`) or
  "Import from iPhone now". ImageCaptureCore lists the phone's photos and videos once it is unlocked and trusted; the
  app asks the viewer which are imported already (`POST /api/phone/ledger`, keys `name|size|date`), copies the rest
  one by one into `<library>/<folder>/<year>/`, tells the viewer (`/api/phone/imported`, every 50 files) and a scan
  follows. Nothing on the phone is changed. A notification says how many came in.
- **Phone backup over Wi-Fi, anywhere**, modelled on Immich's mobile backup but with no account, server or phone app.
  - *Add a phone* gives it a private key and link (`/u/<key>`, a QR code to scan; Share › Add to Home Screen). A second,
    small web server on the home network answers only those links, while backup is on (remembered; it starts with the
    app). It uses the same port as last time when that is free (8770 first), so saved links keep working.
  - The page sends the picked files' name, size and date first (`/check`); ones VisView has are skipped before any upload.
    "Has" means this phone sent them before, or a photo of that name and size is anywhere in the library. So "select all"
    each time works like Immich's "back up new photos".
  - The rest are uploaded one by one with retries (2, 6, 15 s), with a live count, MB/s, time left and "try the failed ones
    again". Every file is also hashed (SHA-256) and compared with earlier imports AND with the library's files of the same
    size, so bytes VisView has under any name or folder are never stored twice.
  - Optional album: photos land in it, made if it doesn't exist (`album_items` by path).
  - Settings lists each phone (count, size, last backup) with Show code and Remove. Removing a phone stops its link at once.
  - Plain HTTP on your own network; the keys keep others out.
  - Unlike Immich's app, a web page can't run in the background or delete from the phone. When everything picked is in VisView,
    the page says so, so you can free space yourself.
- The import folder ("iPhone" unless changed) is inside the photos folder, so imported photos are ordinary files there.
  The ledger is `phone-import.json` in the library's store.
- **The Immich phone app** (`plugins/immichapi.py`, same listener): automatic background backup, at home or anywhere
  with Tailscale (the phone and this computer signed in to one Tailscale account; Settings › iPhone › *Immich app* shows
  the `*.ts.net` address, detected with `tailscale status --json`). Server URL, any email, the phone's app password.
  VisView answers what the v3.x app calls, written from Immich's OpenAPI description (v3.4.2) and checked field by field
  against it: `/.well-known/immich`, `server/*`, `auth/login` (token, also as the `immich_access_token` cookie), `users/me`,
  `sync/stream` + `sync/ack`, `POST /assets` (multipart, streamed to disk) and asset thumbnail/original. The app counts a
  photo as backed up when the server's synced list has one of its user's with the same SHA-1, so each upload is kept in
  `immich.sqlite` with its SHA-1 and sent back as `AssetV2`; acknowledgements are kept per login, so each is sent once.
  Files go through `store_upload` like every phone upload (no second copies). Each phone is its own Immich user; removing
  it signs the app out. A Live Photo's video half is stored hidden and linked, as Immich does.
  The app also gets the **whole library** (`plugins/immichlib.py`): every photo with its date, place and camera, albums,
  named people and their faces, so its timeline, map, albums and people pages work; its search uses VisView's own
  (`search/smart`, `search/metadata`). Per phone a mirror of what was sent (digest + change number) turns each sync into
  only the changes, deletions included (moving a photo to Hidden removes it from the phone). Never sent: Hidden,
  deleted, replaced originals. The app matches backups by SHA-1, which a background pass works out once per file
  (`sha1` table), so photos already in VisView show as backed up. 100,000 photos: about 3 s for the first sync.
- **Browse and share over Wi-Fi** (`plugins/sharing.py`, on the same listener). A phone's page links to `/u/<key>/lib`: the
  timeline, newest first, by month, with a year picker. Album ⋯ › *Share with family…* makes `/s/<token>` (optional
  password: PBKDF2, a cookie for 30 days; optional expiry; downloads on/off), listed in Settings › iPhone with Stop sharing.
  Thumbnails, previews and originals are relayed from the app's own server, so HEIC is converted and the locked folder is
  respected; Hidden, archived (library view) and deleted photos are never reachable, and a link only reaches its album.
  **Away from home** (`plugins/publiclinks.py`): per link, *away from home too* gives it
  `https://<computer>.<tailnet>.ts.net/s/<key>` via Tailscale Funnel (`tailscale funnel --bg --set-path /s/ …`, only
  that path). Requests Funnel passes on (header `Tailscale-Funnel-Request`, or a forwarded non-private address) may
  reach only `/s/…` links marked for it: phone pages and the Immich API answer 404. Password cookies get `Secure`;
  wrong passwords: 5 per link then a minute's pause, 30 in 10 minutes across links; `Referrer-Policy: no-referrer`.
  The first time, Tailscale shows a page for the account owner to allow Funnel and https; Settings links to it.
