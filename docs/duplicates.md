---
title: Duplicate finder
summary: How exact copies and re-saved copies (Google Takeout re-encodes) are found after every scan, the rules that keep bursts and -edited versions out, which copy is suggested as the keeper, and how the thresholds were checked.
keywords: duplicates, dupes, exact copy, sha256, takeout, re-saved, keeper, burst, edited, clean up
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

## Keeper and removal
- Suggested keeper: an original folder beats a Google Photos album, which beats Takeout's "Photos from YYYY"; then more
  pixels, a bigger file, a shorter path.
- Clean up › Duplicates: *Remove N* / *Remove all selected copies* send copies to Recently deleted (and the Trash);
  *Keep all* dismisses the group. Only the user removes anything.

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
