#!/bin/bash
# VisView — double-click to open your photo library in the browser (without the Mac app).
# It scans for new/changed photos in the background, groups faces, and opens the app in your browser.
cd "$(dirname "$0")" || exit 1
APP="$(pwd)"
mkdir -p data
# When these files are kept away from the photos (e.g. on the Desktop), library.txt says which photos folder they belong to.
if [ "$(basename "$APP")" != "_FaceGroups" ] && [ -s library.txt ]; then
  export FG_LIBRARY="$(cat library.txt)" FG_STORE="$APP"
  if [ ! -d "$FG_LIBRARY" ]; then echo "The photos folder isn't available (is the drive plugged in?): $FG_LIBRARY"; echo "Press Return to close."; read -r; exit 1; fi
fi

# Rebuild the scanner if it is missing or the source is newer (needs Xcode command line tools, which this Mac has).
if [ ! -x bin/facegroups ] || [ -n "$(find src -newer bin/facegroups -name '*.swift' 2>/dev/null)" ]; then
  echo "Building the scanner…"
  mkdir -p bin
  # (judge by swiftc's exit status: its warnings quote source lines, which can contain the word "error")
  if ! swiftc -O -swift-version 5 -o bin/facegroups src/*.swift >data/build.log 2>&1; then
    grep -E "error:" data/build.log; echo "Build failed (details in _FaceGroups/data/build.log). Press Return to close."; read -r; exit 1
  fi
fi

# Start the scan (only new or changed files are analysed) unless one is already running.
if pgrep -f "$APP/bin/facegroups" >/dev/null || pgrep -f "bin/facegroups all" >/dev/null; then
  echo "A scan is already running."
else
  echo "Scanning for new photos in the background (log: _FaceGroups/data/scan.log)…"
  ( "$APP/bin/facegroups" all >> data/scan.log 2>&1 ; /usr/bin/python3 server.py --export >> data/scan.log 2>&1 ) &
fi

echo "Opening FaceGroups in your browser. Keep this window open while you use it; close it to stop the app."
exec /usr/bin/python3 server.py
