---
title: Ideas taken from other open-source photo apps
summary: Features borrowed from Immich, Ente, gallery, rclip, Memoria and orchard-photos, which were adopted or rejected, and how each one lands in this app.
keywords: ideas, research, open source, immich, ente, features, comparison, search, memories
---

# Ideas taken from other open-source photo apps (researched 6 Dec 2026)

Projects read (READMEs and source): Immich, Ente (Rust memories engine, similar-images service),
open-noodle/gallery (Immich fork), rclip, Memoria, orchard-photos.

## Adopted
| Idea | From | How it lands here |
|---|---|---|
| Search by description, fully on this Mac | orchard, rclip, Memoria, Immich | Apple's MobileCLIP-S2 as Core ML (Neural Engine), run by the Swift scanner; downloaded only when you press "Turn on" |
| Search with a photo (drop/paste), and "Find similar" on any photo | orchard, Memoria, rclip | same embeddings; drop a file on the search bar or window |
| Crop to search (search by part of a photo) | Memoria | drag a box on the photo in the viewer, then "Search this area" |
| Combine searches: `beach + sunset - people`, `2:dog` | rclip | parsed in the search box |
| Strict / Balanced / Loose results, sort by best match / newest / oldest | Memoria, gallery | toggle in the results header |
| Search history (recent + pinned) | Memoria | under the search box |
| Smart albums: an album suggests photos that look like it | Memoria | "Suggestions" row at the end of an album |
| Filter chips that narrow each other, with counts; `@person`, `/album`, `>command` and ⌘K | gallery | search bar |
| Years / Months / Days grid zoom | gallery, Immich | pinch or ⌘+/⌘- |
| Map with filters (people, dates, favourites) and heat layer | gallery, orchard | Places page |
| Clutter finder with per-kind strictness (screenshots, receipts, memes, documents, blurry) | gallery auto-classification | Clean up page; hide, never delete |
| Duplicate keeper: biggest file, then most details | Immich | Duplicates page marks the suggested keeper |
| Stacks: bursts collapse to the best shot with a count badge | Immich, gallery | grid |
| Pets as "people" (cats and dogs) | gallery pet detection | Apple Vision animal detector |
| Memories: On this day, trips away from home, people spotlights ("last time you saw them"), themes (sunsets, beach, food, snow, fireworks…), Then & Now, Year in a flash | Ente memories engine | Memories row on Photos; 10 photos each, at least 10 min apart, no near-duplicates, faces preferred |
| Person's age in each photo once a birthday is set; birthday memories | Immich, gallery | person page and info panel |
| Spatial photo (subject floats over a moving background) | gallery Spatial Scene | viewer button; uses the subject mask the editor already makes |
| Lossless video trim, saved as a new file | gallery | AVFoundation pass-through export into "Edited Photos from App" |
| Hidden / private photos behind Touch ID | Immich locked folder | Mac app only |
| Edit date & time (shift several), edit location with a map | Google Photos, Immich | index only, survives rescans (13 Dec 2026) |

## Not adopted (and why)
- Multi-user, sharing spaces, S3, mobile backup (Immich/gallery/Ente): this app is a single-user, offline viewer.
- Encryption/cloud sync (Ente): photos never leave the Mac by design.
- Merging metadata into a kept duplicate (Immich): the app never changes your files.

## Status (6 Dec 2026)
Every "Adopted" row above is built. Duplicate keeper lives on the Duplicates page; everything else is in the main app.
Extra ideas built on top: Ask questions (answered from the index, no chatbot), Hidden photos, album Suggestions,
map filters, ⌘K palette, best-shot choice that also uses Vision's face capture quality (Lightroom-style "everyone looks good").

## Code and models reused
- No source files were copied from the projects above: ideas, rules and UI patterns were re-written for this app
  (Ente's memory rules re-implemented in `plugins/memories.py`).
- Models used as downloaded, only when you turn the feature on: Apple **MobileCLIP-S2** (search by description; Apple's
  model licence, see its model card) and Black Forest Labs **FLUX.2 Klein 4B** via **mflux** (AI editing; mflux is MIT,
  check the FLUX.2 Klein model card for the model's licence before sharing the app with others).
- **Enhance**: TencentARC **GFPGAN** v1.4 (Apache-2.0), xinntao **Real-ESRGAN** x4plus (BSD-3-Clause), piddnad **DDColor**
  Tiny (Apache-2.0) and advimman **LaMa** (Apache-2.0), Core ML conversions from huggingface.co/mlboydaisuke, downloaded
  only on *Install Enhance* (`plugins/enhance.py`, `src/Enhance.swift`).
- **Clothing print**: KaiyangZhou **OSNet-AIN x1.0** (deep-person-reid, MIT; MSMT17 weights), converted to Core ML and
  shipped in `models/` (4.6 MB). Used for "same clothes in the same moment" when grouping faces (`src/BodyModel.swift`).
- **AdaFace** IR-101 (code MIT, WebFace12M weights non-commercial): optional, off by default; see `docs/face-matching.md`.
- If code from an AGPL project (e.g. Immich) is copied in later, this app's source must be shared under the AGPL too.
