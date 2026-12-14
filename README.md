# VisView

**An instant, private Google Photos for any folder of photos — on your own computer.** VisView finds the people
(faces), places, dates, things and text in every photo and video in a folder, and lets you browse, search, name,
organise and edit them. It runs entirely on your computer and works offline. **Your photos are never changed, moved or
renamed** unless you ask (delete, move, rename, save an edit): the index, thumbnails and your names live in the app's
own folder.

- **macOS** (the full app): a native Mac app using Apple's on-device face recognition, image understanding and maps.
- **Windows and Linux**: the same app in your browser, with open face recognition models (OpenCV YuNet + SFace).
  Open models do search by description (in 50+ languages), text in photos and select subject there; AI editing is Mac-only (`docs/cross-platform.md`).

![VisView's timeline: photos grouped by month and day, with the sidebar of collections](docs/screenshot.jpg)

MIT licence. Inspired by [Immich](https://github.com/immich-app/immich) (not a fork: no Immich code is included) and
Google Photos. Third-party code, models and data, and their licences: `CREDITS.md`.

## How it compares

| | VisView | Immich | Google Photos | Apple Photos |
|---|---|---|---|---|
| Setup | Open the app, pick a folder | A server: Docker, Linux recommended, 6 GB+ RAM | Account; upload everything | Import into its library |
| Your photos | Stay in your folders, never changed | Uploaded into its storage (or a read-only external library) | On Google's servers | Copied into its library (by default) |
| Works offline, maps included | Yes, with a built-in offline world map | Map needs its online tile server | No | Mostly; maps need internet |
| Google Takeout dates, places, people | Read directly | Via a separate tool (immich-go) | n/a | No |
| Faces | Apple's own on the Mac; asks *Is this them?* about unsure ones | Yes | Yes | Yes |
| Editing | Full editor, cut-out, AI edits on the Mac | Crop and rotate | Full editor and AI | Full editor |
| Mac, Windows, Linux | All three | Any (as a server) | Web/phone | Mac only |

**Where others are better:** Immich and Google Photos have several users, web access from anywhere and their own phone
apps (VisView borrows Immich's app for backup); VisView is one person's library on one computer, which must be on.
Ideas taken from Immich, Google Photos, Facet and others are listed in `docs/ideas-from-open-source.md` and `CREDITS.md`.

## Install

**Download**: the Mac app and a Windows/Linux zip are on the [Releases page](https://github.com/vishaljjohn/VisView/releases/latest), with steps.

**Mac, from source** (macOS 14 or later, Apple silicon or Intel). Needs Apple's free Command Line Tools (`xcode-select --install`).

```
bash mac/make_signing_identity.sh   # once: a local code-signing certificate, so macOS remembers folder permissions
bash mac/build_app.sh --install     # builds, runs the tests, installs VisView.app next to this folder
```

Open **VisView.app** and choose your photos folder (File › Choose Photos Folder… switches any time), or double-click `run.command`.

**Windows / Linux** (Python 3.9 or newer), in the unzipped folder:

```
python -m pip install -r requirements.txt
python visview.py              # Windows: or double-click VisView.bat · Linux: ./visview.sh
```

It asks for your photos folder once and opens in your browser. For faces, press **Install** in Settings › People (39 MB).
Optional: `ffmpeg` on the PATH plays every video format; `pip install rawpy` reads camera raw files.

**Phones**: Settings › iPhone. Mac: import by cable. *Add a phone*, then either back up from its web page (no app) or
**use the free Immich phone app**: automatic background backup, and your whole library on the phone (timeline, map,
albums, people, search), even away from home via Tailscale. No duplicates. **Family sharing**: album ⋯ › *Share with
family…*: a view-only link for home Wi-Fi or, per link, anywhere (https via Tailscale Funnel); optional password and expiry.

## The Mac app

- Put it in a folder of photos, or keep it in Applications and choose a folder; each copy remembers its folder.
- Every time it opens, it looks for new or changed photos, and it watches the folder while open.
- **Back and forward** like a browser: the ‹ › buttons, ⌘[ ⌘], a two-finger swipe, or the mouse's side buttons.
- **Quitting doesn't stop a scan**: it carries on in the background and the app picks it up when reopened.
- Where the index lives: in the folder registered for that photos folder, else an existing `_FaceGroups` folder inside it,
  otherwise `~/Library/Application Support/VisView/Libraries/`. Settings shows it. Log: `~/Library/Logs/VisView.log`.
- `mac/build_app.sh` makes `dist/VisView.app`; `--install` also copies it next to this folder if the tests pass.

## Using the app

It looks and works like Google Photos. Press **?** anywhere for the keyboard shortcuts, or **⌘K** to jump anywhere by typing.

### Browsing

- **Photos**: everything, newest first, grouped by month and day (with the place), with **Memories** at the top.
  Use the year list on the right to jump. Hover a photo and tick it to select (shift-click for a range, or tick a day's header).
- **Google's edits**: when a Takeout has both `IMG_1.jpg` and `IMG_1-edited.jpg`, only the edited one is listed (as in Google
  Photos); both files stay on the drive, and Duplicates never offers to remove either.
- **Bursts stack** (on Photos and on each person's page): similar shots taken within a few seconds show as the best one with a **❐ count**; click the count to see
  them all. Turn it off in ⚙ › Appearance.
- **Explore, Places, Videos, Favorites, Folders** (the drive's own folders). The Places map has *Dots* / *Heat* and filters:
  person, year, favourites, videos.
- **Documents, Screenshots & recordings, Recently added** in the sidebar (as in Google Photos). Screenshots are found by
  Apple's image labels, screenshot-style PNGs and file names; screen recordings by name (Screen Recording…, RPReplay…).
- **Archive**: select photos › *Archive*, or ⋯ › *Archive* / **Shift+A** in the viewer. Archived photos leave the Photos
  timeline but stay in albums, search, people, places and folders; files stay put. Kept in backups (`plugins/collections.py`).
- **Timeline scrubber** (right edge of Photos, Videos, Favorites, Screenshots, albums and each person's page, like Google Photos): years spaced by how many photos they hold,
  a marker that follows your scrolling, and while you hover or drag, the month and a small preview of its photos.
  Let go (or click) to jump there.
- **Videos play while you scroll** (⚙ › *Play videos while scrolling*; off when macOS's *Reduce motion* is on).
- **⌘K command palette**: type a page, a person (`@sam`), an album (`/trip`), a place, or `>` for actions (appearance,
  backup, bigger/smaller thumbnails). Anything else becomes a search.

### Search and questions

- **Search** (top, or press **/**): people, places, dates ("june 2019", "last summer", "Christmas"), folders, file names,
  Google Photos descriptions, **things in the photo** (dog, beach, cake, receipt, passport, …), **words written in it**,
  kinds (videos, selfies, panoramas, camera names) and colours ("red car", "black and white"). Every word must match.
  Synonyms and typos are handled ("puppy" → dog, "pasport" → passport); the results page shows how each word was read
  and **how many photos matched**. Suggestions forgive typos in names ("smah" → *Did you mean* Sam) and offer a
  person and a thing together ("sam beach" → *Sam Lee + beach · 7 photos*).
- **Search by description** (turn on in Settings): "dog on a beach", "birthday cake" even when nothing is labelled;
  `beach + sunset - people` combines; Strict / Balanced / Loose. **In other languages** too ("perro en la playa"):
  translated on the Mac (macOS 26+), or a multilingual model on Windows/Linux (Settings › Smart features).
- **Search with a photo**: drop or paste one anywhere to find look-alikes *and* who is in it. In the viewer, press **S**
  (or ⋮ › *Search this area*) and drag a box around something to find other photos with it.
- **Ask questions** in the search box, answered from your library on your Mac: "how many photos of Sam in 2024",
  "when did I last see Alex", "when was I in Peru", "where was I in July 2023", "who do I take the most photos with",
  "what did I do on New Year's Eve 2022", "how many countries have I been to".
- Filter chips (Photos, Videos, Favorites, With/No people, Year, Person) combine with the words; 🎤 searches by voice.

### Viewer and faces

- ← → browse, **I** info, **E** edit photo, **⇧E** name faces, **F** favorite, **Z** or double-click to zoom, **S** search an area,
  Space plays/pauses videos, Esc closes. ⋮ has *Slideshow*, *Add to album*, *More like this*, *More from this day / place*,
  *Hide*, *Trim video*, *Spatial photo*, *Ages in this photo*. Right-click the photo for the same menu.
- **Live Photos** play on hover and loop; click **LIVE** (or **L**) to keep them moving while you browse, click again for stills.
- **Fix a face**: in Info or ⇧E, each face has **✎** (rename the person, or pick the right one: named people first, or type a
  new name) and **✕** (*Not …*, or *Not a face* when unnamed; with Undo). *Add face* › drag a box to add one that was missed.
- **Is this them?** (☺ badge): quick yes/no questions, people you named first, then the biggest groups. Keys **Y N S X**.
  It also asks **"Are these two different people?"** when a group looks like two people mixed together; one answer
  splits it (the new person is ready to name). Checked again after every scan, so new photos are covered too.
- **⚡ Quick name** (sidebar): faces in no group are bundled with look-alikes and shown with who they most likely are
  ("Is this …?" or "Maybe …?"); small groups (≤ 5 faces) are offered for merging, shown next to faces of the person suggested. One click names a whole bundle; keys
  **Y P X S**. Click a face to leave it out. Suggestions refresh a few seconds after your answers and after every regroup. Details: docs/face-matching.md.

### People and pets

- **People** are sorted by how many photos and videos they're in (counts under each name). *Add a name*; typing an existing
  name asks *Same or different person?* and merges them. Google tag names show as suggestions with a ✓ to accept.
- Person page ⋮: *Change cover photo*, *Remove results*, *Same person as…*, *Review suggested faces*, *Manage faces*.
  *Show & hide people* hides people and every photo they're in, everywhere (nothing is deleted; show them again any time).
- **Pets**: dogs and cats found in your photos, grouped per animal; name them, merge, or *Not this pet*.
- **Birthdays** (Memories › Birthdays…): set one to get birthday memories and see ages in each photo.
- **People memory**: every name you give is remembered by face in `~/Library/Application Support/VisView/people-memory.json`
  (with a copy next to the backups). Open another folder, reorganise your photos or reinstall, and groups that clearly match
  a remembered person get the name back by themselves, marked "Named from your people memory · Not them?" (one click undoes
  it for good). Strict on purpose: on a real library no wrong name was given in any test. Settings › People / Automation.
- **Contacts** (Settings › People, Mac app): typing a name suggests people from your Contacts; their birthdays fill in for
  people with the same name. Asks macOS for permission once; the list stays on your Mac (`contacts.json`).

### Organise, delete, hide

- **Albums**: select photos › *Add to album*. An album's **✨ Suggestions** shows photos that look like the ones in it.
  Albums only exist inside the app: files are never moved or copied.
- **Stars and captions**: keys **1–5** in the viewer (0 clears) or the ★ in Info, where you can also add a caption
  (searchable); *Rated* lists them. Optional (Settings › Library): write them, and your date and place fixes, to
  `.xmp` sidecar files that Lightroom, digiKam and Immich read; ratings and captions in existing sidecars are read in.
- **Delete, move, rename**: **⌫** in the viewer or select › *Delete*. Items go to **Recently deleted** and the Mac's Trash,
  with *Undo*; *Delete permanently* always asks first (or empty it after 30 days: Settings › Automation). Removing an edited copy (or *Revert to original*) goes there too. *Move to…* and *Rename…* change the file; faces, albums and favourites follow.
- **Hidden** (🔒): right-click a photo (or several selected) › *Hide*, select › *🔒 Hide*, or ⋮ › *Hide* in the viewer. Hidden
  photos disappear from everything else (search, people, memories, counts, shared links) and the Hidden page needs Touch ID in the Mac app (it locks again as soon as you leave it).
  **Set a PIN** there to make it a locked folder: nothing of those photos is served, in the app or any browser, until the PIN is entered.
  The files stay where they are. **Nudity check**: every scan checks new photos on your Mac (two small open models in `models/` must
  agree); flagged ones are hidden automatically and a popup / Mac notification asks you to review them under Hidden ›
  *Needs review* (blurred until you hover): *Keep hidden* or *Show in library*. Turn it off there. Details: docs/hidden-photos.md.
- **Duplicates** (Clean up › first tab): exact copies (same bytes) and the same photo saved again (e.g. by Google
  Takeout), checked after every scan. Each group marks the copy to keep (an original folder beats a Google album);
  *Remove* sends the others to Recently deleted; also copies saved under the same name whose picture matches. Bursts and *-edited* versions never count. Details: docs/duplicates.md.
- **Clean up**: similar shots (best shot marked: the sharpest, best-looking frame where everyone's face looks good),
  screenshots, documents & receipts, blurry photos. Nothing is removed unless you press the button.

### Edit, AI and export

- **Edit** (**E**): Suggestions (one tap; tap again to undo), Crop, Adjust, Filters, Selective, Portrait, Fix, Markup, AI and Enhance.
  Each suggestion and filter preview shows only its own look on your photo, so picking B&W doesn't change the others.
  Click the photo to see the untouched original, click again to keep editing. *Revert to original* starts over;
  **← Back** (or Esc) leaves, asking only if there are unsaved changes. *Save* keeps the original file; *Save as copy* adds one.
- **AI editing** (optional download, ~10 GB, on your Mac only): describe a change, remove things or people, restore old photos.
  Settings › *Uninstall AI editing* frees the space and keeps every photo and edit. Tested on real photos (FLUX.2 Klein 4B):
  ~3 min a request, two versions to pick from, only the changed part blended back at full resolution. Very good at light
  ("golden hour"), styles, adding or removing things and people, and small changes ("make Sam smile" changes only Sam).
  Big changes ("make it snow") can re-imagine the scene; paint an area to keep a change small.
- **Enhance** (optional download, ~820 MB, runs on your Mac): *Unblur faces* (GFPGAN) and *Add colour* to black-and-white
  photos (DDColor) as editor layers with a strength slider; Fix › *Erase* then uses LaMa for clean fills
  (about 0.6 s a stroke: the model stays loaded while you edit and is closed after 5 idle minutes); *2×/4× bigger*
  (Real-ESRGAN, also in the viewer ⋮ › *Save a bigger copy*) saves an enlarged copy.
- **Video trim** (⋮ › *Trim video…*): lossless, saved as a new file next to your edits.
- **Export / Share**: select photos (or an album's ⋮) › **Save copies to…** any folder, or **Share…** to Messages, Mail,
  AirDrop, as originals or JPEG. Also a web page or a PDF. ⚙ › *Back up my edits* zips every edit.

### Memories and timelines

- **Memories**: On this day, trips, "last time you saw…", people through the years, themes, Then & Now; open one for a slideshow.
  ✕ on a memory removes it, or every memory of that person; Settings › Memories lists them to bring back.
- **Life timeline** (each year: counts, months, people, places), **Face wall** and **Who's with whom** (People page).

### Mac app

- **Mac app**: drop a folder on the Dock icon, File › Open Recent, optional menu-bar icon,
  a daily "On this day" notification, drag photos out to Finder/Mail, Share / Quick Look.
- **New photos show up by themselves**: the app watches the folder and scans 5 s after files stop arriving (every minute
  during a long import; a change during a scan queues one more). At the top of Photos or Recently added the grid refreshes;
  elsewhere a "12 new photos added · View" note appears. Unplug and replug the drive and it watches again and catches up.
  Turn it off in Settings › Automation (or View › Watch for New Photos).
### Settings, storage and the map

- **Settings** (sidebar, or ⚙ › Settings), with **Automation**: pick up new photos, scan on open, open at login, menu bar,
  daily notification, names from the people memory. Look & feel is kept app-wide (`ui-prefs.json`).
- **Appearance**: Light / Dark / Match the system (the default), accent colour, photo size (**⌘+ / ⌘−** or pinch), burst stacking.
- **Storage** (Settings › Map & storage): what takes space, *Clear* for caches (made again when needed), and *Optimize
  storage*; the databases are compacted by themselves after a scan when more than a quarter of them is empty space.
- **⚙ menu**: *Scan for new photos*, **Rescan everything** (names, confirmed faces and answers are kept), *Regroup faces*.
- Favorites, albums, names, hidden photos and answers are stored only in `data/index.sqlite`; nothing is written to your photos.
- **Backups** (Settings › Backups): your names, answers, fixed faces, albums, favourites and hidden photos are
  backed up after every scan and every 20 minutes when something changed (last 15 kept, plus 5 in `.photoviewer/backups`
  in the photos folder). *Back up now*, *Restore…* (makes a backup first). Restores even into a rebuilt index. docs/backups.md.
  The library is never cleared because a drive is unplugged or a folder can't be read. Optional second copy on another
  drive or iCloud Drive.
- **Health** (Settings): photos drive connected and free space, last scan, last backup, last test run.
  Unplugging the drive mid-scan stops the scan cleanly; online-only iCloud/OneDrive files aren't downloaded by the scan.
  docs/reliability.md.
- **Duplicate imports**: after a scan, "N new photos are copies of ones you already have · Review" (and a Mac notification).
- The app runs on port **8766** (8765 is left free for Anki's AnkiConnect). If another program has it, VisView takes the next
  free port by itself and keeps using it; choose one in Settings › Advanced (🔒 asks for the Mac's password). Without the app: `FACEGROUPS_PORT`.
- **Places map**: Map, Satellite, Terrain and an Offline map that is built in (countries and 1,250 cities, works with no
  internet). Every area you look at is kept for offline use (up to 800 MB, oldest dropped first); *Save this area for
  offline* keeps a whole area at closer zooms. A place's pop-up opens it in Apple Maps (satellite) or Google Street View.
- **Quick name**: ⌕ on a face (or Z) shows the whole photo, zoomed to the face, to see who it is.
- **Edit date & time / Edit location** (✎ in Info, ⋯ menu, or selected photos; several dates shift together): place search
  or a click on the map. Index only (files untouched), kept through rescans and backups, *Undo* in Info. docs/settings-and-memory.md.

## Where things come from

- **Faces**: Apple's Vision framework (the same face recognition the Photos app uses), on photos and on frames
  sampled every few seconds from videos.
- **Formats**: every image type macOS decodes (RAW, PSD, JPEG XL, AVIF, EXR…; SVG and a few more through Quick Look).
  Old video formats (AVI, WMV, 3GP, VOB, WebM, MKV…) play from copies the app makes with Apple's frameworks. Formats
  macOS can't decode need the optional ffmpeg add-on (Settings › Health, downloaded only on Install). See
  `docs/formats-and-places.md`.
- **Grouping faces**: similar face prints are linked and spread into groups (names you set and faces you confirm never
  move). Like Google Photos and Apple Photos, one person can appear only once in the same photo or video frame. Faces at
  the edge of the frame get a soft blurred fill in their thumbnail (`bin/facegroups refacethumbs` remakes old ones).
  **Same clothes, same moment** (as Apple Photos does): a blurry, small or turned-away face that matched no one joins a
  person when, within 3 hours, that person's photos show a similar face *and* the same clothes, and that person is also the
  closest match for the face overall (OSNet clothing print, `src/BodyModel.swift`, 453 more faces placed here).
  Six face models were compared on a real library (AdaFace, ArcFace, InsightFace, FaceNet); Apple's stays the default and
  AdaFace is an optional extra: see `docs/face-matching.md`.
- **Dates**: camera EXIF date › Google Takeout JSON (`photoTakenTime`) › video metadata › date in the file name › file date.
- **Places**: GPS from the photo/video › Google Takeout JSON (`geoData`), with names looked up through Apple Maps
  (one lookup per ~1 km area, cached; needs internet once). Photos without GPS borrow the place of your photos taken
  within about an hour (marked *estimated*; files are never changed).
- **Things and text**: Apple's Vision classifier (about 1,300 kinds of things) and text recognition (`content` step); on
  Windows/Linux, PaddleOCR (PP-OCRv5) reads the text.
- **Colours**: worked out from the thumbnails (`colors` step, about 10 s for 20,000 photos): the share of the picture in
  each of 12 colours, with the middle counting double; skin tones are kept out of red and orange.
- **People names**: your names, plus suggestions from the `people` tags in the Google Takeout JSON.

## Files

| Path | What |
|---|---|
| `run.command` | start everything (in the browser, without the Mac app) |
| `mac/` | the Mac app: `PhotoViewerApp.swift` (window, menus, folder picker), `build_app.sh`, `make_icon.py` (the icon) |
| `dist/` | the built app |
| `server.py` | the local web app (Python 3 that ships with macOS) |
| `scanner/`, `visview.py` | the Windows/Linux scanner and launcher (docs/cross-platform.md) |
| `models/` | Core ML models bundled with the Mac app (clothing print, nudity check; see `CREDITS.md`) |
| `bin/facegroups` | scanner (built from `src/*.swift` automatically) |
| `data/index.sqlite` | the index: files, faces, people, places, your names and answers |
| `data/thumbs.sqlite` | small preview images for browsing |
| `data/previews/` | full-size previews made on demand (safe to delete) |
| `data/scan.log` | scan log |
| `export/*.json` | **JSON export**, rewritten after every scan: `people.json` (each person and their files), `albums.json`, `favorites.json`, `places.json`, `photos.json` (every file with date, place, GPS, camera, people, Google tags), `timeline.json` |
| `settings.json` | grouping strictness (created when you change it) |
| `backups/` | backups of your names, answers, albums… (gzipped JSON) |
| `tests/` | `run_tests.py`: checks every feature and page on a copy of `tests/sample/` (runs before every install; docs/tests.md) |

Command line (from this folder):

```
bin/facegroups all        # scan new/changed files, places, regroup
bin/facegroups all --all  # re-analyse EVERY file (same as "Rescan everything"; names/answers kept)
bin/facegroups scan       # only scan  (--only "Trips/2024"  --limit 100  --all)
bin/facegroups cluster    # only regroup faces (--threshold 0.80)
bin/facegroups content    # only recognise things & read text in new files (--all to redo every file, --limit N)
bin/facegroups colors     # only work out the main colours of new photos (--all to redo every file)
bin/facegroups features   # only make the image fingerprints for "More like this" (--all to redo every file)
bin/facegroups dupes      # only look for duplicates
python3 server.py         # only open the app
python3 tests/run_tests.py   # check that everything still works (about 2 minutes; never touches your photos)
python3 server.py --export   # only rewrite export/*.json
```

To start over, quit and delete the `data` folder (this forgets your names too). Your photos are unaffected either way.

**Moving or renaming photos is fine**: on the next scan, a file that disappeared and a new file with the same size and date
are recognised as the same photo, so its faces, names, things/text, favorites and albums move with it and nothing is
re-analysed. Files that are really gone are dropped from the index (with everything attached to them).

**Use it on any folder**: copy the whole `_FaceGroups` folder into any folder of photos and double-click `run.command`;
it indexes everything next to it and below. A first-run screen shows the scan's progress and photos appear as they are analysed.
Everything works offline (the map library and an offline world map are bundled; map tiles you have looked at are kept for offline use; only new map areas and the one-time place-name lookup use the internet). The offline map's countries and cities are from [Natural Earth](https://www.naturalearthdata.com/) (public domain); map tiles: © OpenStreetMap contributors, Esri World Imagery, OpenTopoMap.

Design notes: grouping uses nearest-neighbour label propagation over 128-number face prints. Very blurry faces (tiny faces in old low-resolution videos) only join a person when they closely match one of that person's clear faces, so they can't pile up into a mixed "blurry stranger" group; the rest wait under *Unnamed faces*. On every regroup, a face only keeps its previous person if it closely resembles another face of that person, and a person's average face only pulls in faces that also resemble one of their clear faces; this stops look-alike "generic" groups (e.g. different middle-aged men with glasses) from growing. Groups that re-form keep their old id, so covers, hidden people and answers stay attached. Faces you confirmed
are fixed, rejections are never undone, and groups keep their name by majority vote of previous owners. Ideas borrowed
from other projects: `CREDITS.md`.
