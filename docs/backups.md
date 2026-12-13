---
title: Backups of your app data
summary: What is backed up (names, answers, fixed faces, albums, favourites, hidden photos, edits…), when, where the copies live (index folder and the photos folder), and how restore matches faces by path and box so it works after a rebuilt index.
keywords: backup, restore, names, answers, albums, favourites, hidden, mirror, photoviewer, snapshot, rebuild
---

# Backups of your app data (7 Dec 2026)

## What and when
- `backup.py` saves everything you did in the app: names and cover choices, faces you fixed, confirmed or rejected,
  "different people" answers, hidden people, favourites, albums, hidden photos, edits, birthdays, pet names, Clean up
  choices and nudity-check answers. Photos and what a scan can redo (thumbnails, face prints, search data) are not in it.
- A backup is gzipped JSON, about 0.5 MB for this library, written in about 0.3 s.
- Automatic: when the server starts, after every scan and every 20 minutes. Nothing is written if nothing changed.

## Where
- `<index folder>/backups/` (newest 15) and `<photos folder>/.photoviewer/backups/` (newest 5). The second copy
  travels with the photos, so a fresh index (another Mac, a new drive) can get its names back.
- Optional **second copy** on another drive or iCloud Drive (Backups › Second copy › Add…; the menu lists iCloud Drive and
  connected drives other than the photos drive, or *Other folder…*): `<place>/Photo Viewer backups/<photos folder>-<id>/`
  (newest 15). The choice is in `<index folder>/backup_extra.txt`. While that drive is unplugged it is skipped (nothing is
  ever written under an absent `/Volumes/…` path) and the panel and the health panel say so. `POST /api/backup/extra {path}`.
- Settings › Backups: last backup, *Back up now*, *Show in Finder*, the list (with where each copy is) and *Restore…*.

## Restore
- Faces are matched by file path, video time and face box, not by internal ids, so a restore works after
  *Rescan everything* or after deleting `data/` and scanning again (tests/run_tests.py checks this).
- A group gets the name most of its restored faces had; each current group is claimed once.
- A "before restore" backup is made first, so a restore can be undone by restoring that one.
- Test servers set `FG_BACKUP_MIRROR=0` so they never write into a photos folder.
