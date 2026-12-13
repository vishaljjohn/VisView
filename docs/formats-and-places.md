---
title: Every photo and video format, and estimated places
summary: Which image and video files the app reads, how old formats (AVI, WMV, 3GP, VOB, WebM, MKV…) get playable copies made with Apple's frameworks, the optional ffmpeg add-on for formats macOS can't decode (downloaded only on Install, licence), and how photos without GPS borrow a place from photos taken close in time (marked estimated, files never changed).
keywords: formats, video, avi, wmv, mkv, 3gp, vob, webm, flv, mjpeg, playable, transcode, ffmpeg, add-on, vlc, licence, gpl, image, raw, psd, svg, exr, jxl, quick look, places, estimated, gps, location, geo_src
---

# Every photo and video format, and estimated places (7 Dec 2026)

## Photos: every type macOS can decode
- `src/Media.swift photoExts` asks ImageIO at start-up which types it reads, so new macOS versions add formats automatically.
  That's about 80 types: JPEG, HEIC, PNG, GIF, TIFF, WebP, AVIF, JPEG XL, JPEG 2000, PSD, OpenEXR, HDR, BMP, TGA, ICO,
  PNM, PICT, DICOM, and the camera RAW formats (DNG, CR2/CR3/CRW, NEF, ARW, ORF, RW2, RAF, PEF, SRW, 3FR, IIQ…).
- Anything ImageIO can't open goes through **Quick Look** (`quickLookImage`), the same picture Finder shows: SVG,
  Sigma X3F, Kodak KDC and others. GPU texture files (KTX, ASTC, DDS, PVR) and icons (ICNS) are left out.
- Browsers can only show JPEG, PNG, GIF and WebP directly. Every other type is shown full size from a JPEG preview in
  `data/previews` (`server.py /preview/<id>`). Originals are only read.

## Videos: playable copies (`src/Playable.swift`, `plugins/videoprev.py`)
- MP4, M4V and MOV play directly. Every other video (AVI, WMV, 3GP, VOB, WebM, MKV, FLV, MPG, MTS…) plays from a copy
  in `<index>/data/videoprev/<key>.mp4`. The key is made from path, size and date, so a changed file gets a new copy.
  Copies of videos that leave the library are removed.
- Copies are made in the background after every scan, or when a video is opened. The viewer says "Making a playable
  copy…" and starts playing when it's ready. An MP4 or MOV the browser can't decode gets a copy after its first error.
- How a copy is made, all offline:
  1. Apple's AVFoundation. The wrong extension is corrected (many Google Takeout `.wmv/.webm/.vob/.avi` files are
     really MP4), and mis-tagged VP9 headers are fixed in memory. H.264/HEVC with AAC is copied without re-encoding;
     anything else is encoded to H.264/AAC.
  2. Motion-JPEG AVIs from old digital cameras: the frames are decoded with ImageIO and written as H.264. The camera's
     PCM sound (8–11 kHz) is resampled to 44.1 kHz AAC.
- On the real library: all 39 old-format videos (13 AVI, 13 3GP/3GPP, 7 WMV, 4 WebM, 2 VOB) convert, in 0–2 s each.

## The optional video add-on (ffmpeg)
- For formats macOS can't decode at all (real WMV/VC-1, RealVideo, DivX/Xvid, MKV with VP8 or Theora…). Settings ›
  Health › *Install video add-on* downloads it (about 30 MB) **only when that button is pressed**.
- Source: Martin Riedl's static macOS builds (`ffmpeg.martin-riedl.de`, linked from ffmpeg.org). Before it is used, the
  app checks the download against the published SHA-256, the macOS code signature, and `ffmpeg -version`.
- It's saved to `~/Library/Application Support/VisView/tools/ffmpeg`. A Homebrew ffmpeg
  (`/opt/homebrew/bin`, `/usr/local/bin`) is used if one is already installed.
- With it installed, the scanner also reads videos it had marked "unsupported" (faces, thumbnail, length), through a
  temporary small MP4 that is deleted straight away. Those videos then appear in the grid.
- **Licence**: ffmpeg is LGPL/GPL (these builds include GPL parts such as x264). It runs as a separate program and is
  not linked into or shipped with the app. VLC (libVLC, LGPL) was considered too. It's about 100 MB and needs a native
  wrapper, while ffmpeg is one file and does the same decoding (VLC uses ffmpeg's libavcodec internally).
- Tests use `FG_FFMPEG=<stand-in script>` or `FG_FFMPEG=none`, so nothing is downloaded.

## Estimated places (`src/Places.swift estimatePlaces`)
- As in Google Photos, a photo or video without GPS (a scan, screenshot, a friend's photo, a camera without GPS) borrows
  the position of your own GPS photos taken close in time. It uses the nearest GPS photo within **1 hour**, or GPS photos
  before *and* after within **6 hours** that agree within **10 km**.
- If photos on both sides of a gap of under an hour are more than 25 km apart (a flight), only one within 10 minutes counts.
- A photo is only compared with photos whose time came from the same kind of clock. EXIF and file names give local time;
  Takeout and video metadata give UTC. A time-zone difference could otherwise look like "an hour apart". Photos dated only
  by the file's date never get an estimate.
- Only the index changes: `files.geo_src = 'estimated'`. Files are never written. Estimates are worked out again on every
  places run, so they follow new and deleted photos and never chain from another estimate.
- Shown as "Estimated from photos taken nearby in time" in Info. The Places page counts them, and the map and searches
  ("Peru") include them. On the real library: 1,192 more photos and videos have a place (7,135 → 8,327).
