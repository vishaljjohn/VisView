---
title: Settings, people memory, contacts, offline map, storage, edit date & location
summary: How the Settings tab talks to the Mac app (prefs / pref:key / port messages), where app-wide look & feel is kept, how the people memory names faces across folders and reinstalls (thresholds and how they were chosen), Contacts sync, the offline map and tile cache, hidden memories, storage clean-up and compacting, and the port fallback.
keywords: settings, automation, open at login, menu bar, port, ui-prefs, theme, dark mode, people memory, people-memory.json, names, contacts, birthdays, map, satellite, street view, offline, tiles, storage, vacuum, optimize, memories, hide
---

# Settings, people memory, contacts, offline map and storage (13 Dec 2026)

## Settings tab (web/plugins/settings.js, plugins/settings.py)
- `#/settings` (old `#/about` links redirect). Sections: Library, Appearance, Automation, People, Smart features, Memories,
  Map & storage, Backups, Health, Advanced, Help; `#/settings?s=<section>` jumps to one.
- The Mac app's own options live in its defaults. The page asks with the message `prefs`; the app answers
  `onAppPrefs({watchFolder, scanOnOpen, menuBarMode, memoryNotify, contactsSync, openAtLogin, port, version})`.
  `pref:<key>:<0|1>` changes one (open at login uses SMAppService); `port:<n>` restarts the viewer on that port.
  In a plain browser these switches show but are disabled.
- Look & feel (theme, accent, photo size, bursts, autoplay, map style) is kept by the browser engine per address, so it is
  also saved app-wide in `ui-prefs.json` (Application Support/VisView; the index folder for test servers) and copied back
  where the page has none. Theme defaults to Match the system.
- Library switches live in the index folder's `settings.json` (`similarity`, `memory_autoname`).

## People memory (plugins/peoplememory.py)
- `people-memory.json`: for each name, up to 6 averaged face prints per library (`<library tag>:<person id>`), saved
  every 2 minutes when something changed and after scans, with copies next to the backups.
- After a scan, an unnamed group with at least 2 faces gets a remembered name when its average print matches at 0.93 or
  more *and* beats the next remembered person by 0.04. Chosen on this library: the same person split in halves scored 0.994+,
  the closest different person 0.929; no wrong names at those settings for groups of 1–10 faces.
- Every use is recorded (`memory_named`); "Not them?" removes the name and that group is never named from memory again.
  Off switch: Settings › Automation; "Name matching faces now" applies it even when off.

## Contacts (plugins/contacts.py, web/plugins/contacts.js, Mac app)
- With the switch on, the app reads names, nicknames and birthdays from Contacts (asks macOS once) into `contacts.json`,
  on every start and with "Update now". Typing in any name box suggests them. Full birthdays (with a year) fill in for
  people whose name matches exactly and who have none.

## Map (plugins/maptiles.py, web/app.js placesMap)
- Tiles go through `/tiles/<style>/<z>/<x>/<y>`: OpenStreetMap, Esri World Imagery (+ labels), OpenTopoMap. Each tile
  fetched is kept (trimmed to 600 MB when past 800 MB); after a failed fetch the network is skipped for 30 s.
- "Save this area for offline" fetches at most 1,500 tiles of the visible area (one zoom out to three in), two at a time.
  There is no bulk download of whole regions: the tile services don't allow it.
- The Offline style is drawn from `web/vendor/world.json` (Natural Earth, public domain: 242 countries, 1,251 cities) and
  is also drawn under the tiles when they can't load.

## Memories you don't want (plugins/memories.py)
- ✕ on a memory hides it (`memory_hidden`) or every memory of a person (`memory_hidden_people`); both are backed up.
  On-this-day memories are matched again by year and mostly the same photos, so a hidden one stays hidden as photos arrive.

## Storage (plugins/settings.py)
- `/api/storage` sizes the index, thumbnails, video copies, editor caches, map tiles, backups, AI models and an old index
  copy; caches can be cleared (only inside the app's own folders).
- SQLite leaves empty pages after rows are re-made (half of `thumbs.sqlite` was empty on this library). After a scan,
  a database with more than a quarter and 64 MB empty is compacted (VACUUM) in the background; never during a scan.

## Edit date & location (plugins/filefixes.py, web/plugins/filefixes.js)
- `file_fixes(file_id, path, taken, lat, lon, at, was_…)`: what you set, and what the photo said (for Undo). files get
  `taken_src`/`geo_src` = 'set'. The scanner puts fixes back at the start of its places step (`applyFileFixes`,
  src/Places.swift), so a rescan never undoes them; `after_scan` does too. Backups keep them by path.
- A new location gets its place name from `bin/facegroups places` (run right away when no scan is running).
- Place search (`/api/fix/places?q=`): towns in your photos, named spots, then world cities (biggest first), then
  word matches.

## Port
- The viewer tries its port and the next 19, then any free one. The Mac app saves the port it got and says so once.
