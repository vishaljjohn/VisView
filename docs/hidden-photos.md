---
title: Hidden photos and the nudity check
summary: How hiding works (right-click, selection, viewer menu), and how the automatic nudity check picks photos to hide for review: two open models on the grid thumbnails, thresholds and how they were chosen on contact sheets.
keywords: hidden, hide, private, locked folder, pin, nudity, nsfw, sensitive, review, marqo, adamcodd, threshold, notification
---

# Hidden photos and the nudity check (7 Dec 2026)

## Hiding
- Right-click a photo (or several selected) › *Hide*; selection bar › *🔒 Hide*; viewer ⋮ or right-click › *Hide*.
- `private_files` (paths) feeds the `edit_hidden` view, so hidden photos drop out of every list, search and count.
  A Live Photo's clip and an original replaced by its edit go along. Files are never moved. Hidden page: Touch ID in the Mac app; it locks again as soon as you leave it (and after 2 min in the background).
- **Locked folder** (`plugins/locked.py`, after Immich's): *Set a PIN…* on the Hidden page (4–12 digits, PBKDF2-hashed in
  `locked.json` in the store). Then the server itself refuses a hidden photo's thumbnail, preview, original, edit source,
  faces and details (404), the Hidden list and the review strip, until the PIN is entered: an HttpOnly cookie that lasts
  5 minutes after the last request. Five wrong PINs wait 30 s. Forgot it? Delete `locked.json` (the photos are untouched).

## Nudity check
- Scanner pass `facegroups sensitive` (src/Sensitive.swift), last step of `all`, so every scan of any library checks new
  photos; `--all` redoes everything. Reads only the grid thumbnails (thumbs.sqlite). ~30 photos/s; 20,900 photos ≈ 11 min once.
- Model 1, every photo: Marqo/nsfw-image-detection-384 (Apache-2.0, timm ViT-tiny, Core ML fp16, 11 MB, `models/nsfw.mlpackage`).
  Long thumbnails go in as up to 3 square crops; the highest score counts. Output `file_sensitive.score`.
- Model 2, only photos with score ≥ 0.5 (~3%): AdamCodd/vit-base-nsfw-detector (Apache-2.0, ViT-base 384, 8-bit weights,
  83 MB, `models/nsfw2.mlpackage`), whole thumbnail squashed to 384². Output `score2`.
- plugins/sensitive.py, after every scan: `score ≥ 0.6 AND score2 ≥ 0.97` → hidden + `sensitive_review` row (state hidden).
  The app polls `/api/sensitive/pending`, shows a popup and a Mac notification (`notify:` message), then marks them seen.
  Answers: keep (state kept) or show (state ok, unhidden, never auto-hidden again). Toggle on the Hidden page.
- Apple's SensitiveContentAnalysis was tried first: it needs a provisioned entitlement (ad-hoc signed tools are killed)
  and the user's Sensitive Content Warning setting, so it can't be used here.

## How the thresholds were chosen (contact sheets, 20,924-photo library)
- Model 1 alone, ≥ 0.85: 148 photos, almost all wrong (face masks, feet, tattoos, skin close-ups, sleepy selfies);
  max score 0.96. Core ML matched PyTorch to ±0.01, so it's the model, not the conversion.
- Falconsai/nsfw_image_detection also flagged most of those (1.00 on many); AdamCodd was pickier.
- Both: score ≥ 0.6 and score2 ≥ 0.97 → 12 photos; the top ones are underwear / bra selfies, the rest swimwear and
  bed selfies. No explicit nudity in this library; both models are trained on it and score it near 1.0.
- Conversion scripts were run once from a scratch venv (timm, transformers, coremltools 9).
