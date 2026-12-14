---
title: Duplicate finder
summary: How exact copies and re-saved copies (Google Takeout re-encodes) are found after every scan, the rules that keep bursts and -edited versions out, which copy is suggested as the keeper, and how the thresholds were checked.
keywords: duplicates, dupes, exact copy, sha256, takeout, re-saved, same shot, same name, phone backup, keeper, burst, edited, clean up, recently deleted, auto empty
---

# Duplicate finder (7 Dec 2026)

## How copies are found (src/Dupes.swift, after every scan)
- **Exact copies**: files with the same size are hashed (SHA-256, one file at a time for the slow USB drive). Hashes are
  kept in `file_hash`, so only new or changed files are read again.
- **Re-saved copies** (Takeout re-encodes, so bytes differ): taken within 1 s, same shape, and a near-identical 16×16
  grey thumbnail (mean difference ≤ 3 of 255; videos ≤ 4 and length within 0.3 s).
- Never a duplicate: an *-edited* version and its original; the app's own edits; bursts. In one folder two files only
  count when their names match after removing "(1)" and the name has 3+ digits (`IMG_0478` / `IMG_0478(1)`).
  Different folders may match by picture alone.

## Same shot, saved again under the same name (cleanup.py `_same_shots`, Dec 2026)
- Copies the scan's finder misses (another time zone, a crop, an edit that changed the colours): same name after
  removing "(1)", "(0)" and "_Original", same moment (to 2 s, or whole quarter hours apart), photos only, and the same
  picture: the 16x16 grey thumbnails with brightness and contrast evened out differ by ≤ 9. Google's export gives
  *different* photos one name and time, and the frames of a burst a second apart look alike, so the picture check is
  required and generic names (lp_image, image000000, Attachment-1, Asset0013, "PNG image") never count.
- Checked on a real 21k library by eye: true copies measured 3–7.4; the next frame of a burst 12+; different photos 30+.
  14 groups: 11 "another copy" (extras ticked) and 3 "Different versions" (another shape: nothing ticked).
- Phone backups (Immich app and the Wi-Fi page) use the same rule before storing a photo, reading it with Pillow or
  the Mac's `sips`: a photo you already have as another file isn't stored again. A photo read from disk vs its own
  thumbnail measured 3–14, so the odd copy still gets stored (and shows up here); a different photo is never skipped.
- Settings › Automation › *Find copies saved under the same name* turns the Clean up part off.

## Keeper and removal
- Suggested keeper: an original folder beats a Google Photos album, which beats Takeout's "Photos from YYYY"; then more
  pixels, a bigger file, a shorter path.
- Clean up › Duplicates: *Remove N* / *Remove all selected copies* send copies to Recently deleted (and the Trash);
  *Keep all* dismisses the group. Only the user removes anything.
- Recently deleted keeps items until you empty it, or, with Settings › Automation › *Empty Recently deleted after 30
  days* on (off by default; asks first), deletes for good what has waited 30 days (checked hourly, filemgr.auto_empty).
  Items already emptied from the Mac's Trash in Finder are cleared too (macOS won't let apps list the Trash).

## New imports that are copies
- After every scan `server.py note_new_dupes()` counts the files the scan **added** (ids above the last one seen, so a
  rescan or moved files never count; SQLite reuses the top id after the newest file is deleted, so the
  paths of the newest 200 ids are kept and a known id with a new path counts as new) that are in a duplicate group with an older file (several new copies of one
  picture: all but one). The page shows "N new photos are copies of ones you already have · Review" once
  (`/api/status` → `dupe_notice`, remembered in `data/dupe_notice.json`); the Mac app also posts a notification when its
  window isn't showing. The first run on a folder only records where the library stands.

## Checked
- The first version flagged 448 groups, nearly all bursts; the same-folder name rule brought it to 16, all real on a
  contact sheet. tests/run_tests.py checks that a copied file is found.
