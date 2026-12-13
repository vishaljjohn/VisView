#!/bin/bash
# Builds "VisView.app" into _FaceGroups/dist/ from this folder's sources.
# The app contains everything it needs (scanner, viewer, web pages); it uses the Mac's own Python 3.
#   mac/build_app.sh            build
#   mac/build_app.sh --install  build, run tests/run_tests.py on the new build, install it only if they pass, and put a shortcut on the Desktop
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
NAME="VisView"
APP="dist/$NAME.app"
MIN=14.0
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT

echo "Building the scanner (Apple silicon + Intel)…"
swiftc -O -swift-version 5 -target arm64-apple-macos$MIN -o "$BUILD/fg-arm64" -Xlinker -weak_framework -Xlinker Translation src/*.swift 2>"$BUILD/scan.log" || { grep error: "$BUILD/scan.log"; exit 1; }
swiftc -O -swift-version 5 -target x86_64-apple-macos$MIN -o "$BUILD/fg-x86" -Xlinker -weak_framework -Xlinker Translation src/*.swift 2>>"$BUILD/scan.log" || { grep error: "$BUILD/scan.log"; exit 1; }
lipo -create "$BUILD/fg-arm64" "$BUILD/fg-x86" -output "$BUILD/facegroups"

echo "Building the app…"
swiftc -O -swift-version 5 -target arm64-apple-macos$MIN -o "$BUILD/app-arm64" mac/*.swift 2>"$BUILD/app.log" || { grep error: "$BUILD/app.log"; exit 1; }
swiftc -O -swift-version 5 -target x86_64-apple-macos$MIN -o "$BUILD/app-x86" mac/*.swift 2>>"$BUILD/app.log" || { grep error: "$BUILD/app.log"; exit 1; }
lipo -create "$BUILD/app-arm64" "$BUILD/app-x86" -output "$BUILD/VisView"

echo "Making the icon…"
python3 mac/make_icon.py "$BUILD/AppIcon.iconset"
iconutil -c icns "$BUILD/AppIcon.iconset" -o "$BUILD/AppIcon.icns"

echo "Putting it together…"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/bin"
cp "$BUILD/VisView" "$APP/Contents/MacOS/VisView"
cp "$BUILD/facegroups" "$APP/Contents/Resources/bin/facegroups"
cp "$BUILD/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
cp server.py smart.py filemgr.py cleanup.py exporter.py insights.py backup.py osutil.py "$APP/Contents/Resources/"   # the server and its modules
rsync -a --exclude '__pycache__' --exclude '.DS_Store' plugins "$APP/Contents/Resources/"
rsync -a --exclude '__pycache__' --exclude '.DS_Store' ai "$APP/Contents/Resources/"          # AI editing installer + worker (the model itself is downloaded on request)
[ -d models ] && rsync -a --exclude '.DS_Store' --exclude '*.mlmodelc' models "$APP/Contents/Resources/"   # optional bundled models (clothing print, nudity check; CREDITS.md)
rsync -a --exclude '__pycache__' --exclude '.DS_Store' scanner "$APP/Contents/Resources/"   # the cross-platform scanner (used only if the Mac one is missing)
rsync -a --exclude '.DS_Store' web/ "$APP/Contents/Resources/web/"
VERSION="1.0.$(date +%Y%m%d%H%M)"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleIdentifier</key><string>local.visview</string>
  <key>CFBundleExecutable</key><string>VisView</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>$MIN</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.photography</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>CFBundleDocumentTypes</key><array><dict>
    <key>CFBundleTypeName</key><string>Folder</string>
    <key>CFBundleTypeRole</key><string>Viewer</string>
    <key>LSHandlerRank</key><string>Alternate</string>
    <key>LSItemContentTypes</key><array><string>public.folder</string></array>
  </dict></array>
  <key>NSHumanReadableCopyright</key><string>Runs entirely on this Mac. Your photos are only read, never changed.</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSRemovableVolumesUsageDescription</key><string>To show the photos on this drive.</string>
  <key>NSNetworkVolumesUsageDescription</key><string>To show the photos in this network folder.</string>
  <key>NSDesktopFolderUsageDescription</key><string>To show the photos in this folder.</string>
  <key>NSDocumentsFolderUsageDescription</key><string>To show the photos in this folder.</string>
  <key>NSDownloadsFolderUsageDescription</key><string>To show the photos in this folder.</string>
  <key>NSLocationUsageDescription</key><string>Place names for photo locations are looked up with Apple Maps.</string>
  <key>NSCameraUsageDescription</key><string>To import photos and videos from an iPhone or camera connected by cable, when you turn that on in Settings.</string>
  <key>NSPhotoLibraryUsageDescription</key><string>To import photos and videos from an iPhone connected by cable, when you turn that on in Settings.</string>
  <key>NSContactsUsageDescription</key><string>To suggest names from your contacts when you name people in your photos. Only names, nicknames and birthdays are read, and they stay on this Mac.</string>
</dict>
</plist>
PLIST
# sign with the app's own identity (mac/make_signing_identity.sh, made once, kept in the login keychain): the same
# signature every build, so macOS remembers the permissions you grant (drive access) instead of asking after each rebuild.
# No developer account needed. Falls back to a throwaway signature if the identity can't be made.
bash mac/make_signing_identity.sh >/dev/null 2>&1 || true
SIGN_ID=$(security find-certificate -c "VisView signing" -Z 2>/dev/null | awk '/SHA-1 hash:/ {print $3; exit}')
if [ -n "$SIGN_ID" ] && codesign --force --deep --timestamp=none --sign "$SIGN_ID" "$APP" >/dev/null 2>&1; then
    echo "Signed with: VisView signing"
else
    codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
    echo "Signed with a throwaway signature (macOS may ask for drive access again)"
fi
echo "Built: $ROOT/$APP ($VERSION)"

if [ "${1:-}" = "--install" ]; then
  # never replace a working app with a broken one: test the app just built first (--install --no-tests skips this)
  # the result goes where the app's Library & help page (health panel) can show it
  record() {   # record ok|failed "summary"
    mkdir -p "$HOME/Library/Application Support/$NAME"
    python3 -c 'import json,sys,time; json.dump({"at": time.time(), "ok": sys.argv[1] == "ok", "summary": sys.argv[2], "version": sys.argv[3]}, open(sys.argv[4], "w"))' \
      "$1" "$2" "$VERSION" "$HOME/Library/Application Support/$NAME/last-test.json" || true
  }
  if [ "${2:-}" != "--no-tests" ]; then
    echo "Testing the new build (tests/run_tests.py, about 2 minutes)…"
    if ! FG_TEST_APP="$ROOT/$APP/Contents/Resources" python3 tests/run_tests.py --app > "$BUILD/tests.log" 2>&1; then
      grep -E "FAIL|checks," "$BUILD/tests.log" | tail -20
      cp "$BUILD/tests.log" "$ROOT/dist/last-test-failure.log"
      record failed "$(grep 'checks,' "$BUILD/tests.log" | tail -1)"
      echo "Not installed: tests failed (full log: dist/last-test-failure.log). The app you have is unchanged."
      exit 1
    fi
    grep "checks," "$BUILD/tests.log"
    # and not slower on the real library (skipped when the photos drive isn't plugged in)
    if ! FG_TEST_APP="$ROOT/$APP/Contents/Resources" python3 tests/speed.py --app > "$BUILD/speed.log" 2>&1; then
      grep -E "FAIL|budget" "$BUILD/speed.log" | tail -20
      cp "$BUILD/speed.log" "$ROOT/dist/last-test-failure.log"
      record failed "slower than the speed budgets"
      echo "Not installed: slower than the speed budgets (log: dist/last-test-failure.log). The app you have is unchanged."
      exit 1
    fi
    tail -1 "$BUILD/speed.log"
    record ok "$(grep 'checks,' "$BUILD/tests.log" | tail -1); $(tail -1 "$BUILD/speed.log")"
  fi
  DEST="$(dirname "$ROOT")/$NAME.app"
  if pgrep -qx VisView || pgrep -qx PhotoViewer; then
    echo "Not installed: VisView is open. Quit it (⌘Q) and run this again; the new build is in dist/$NAME.app."
    exit 1
  fi
  rm -rf "${DEST:?}"; cp -R "$APP" "$DEST"
  echo "Installed: $DEST"
  # a shortcut on the Desktop to open it (replaced each time; never touches a real app of the same name)
  LINK="$HOME/Desktop/$NAME.app"
  if [ -L "$LINK" ] || [ ! -e "$LINK" ]; then
    ln -sfn "$DEST" "$LINK" && echo "Desktop shortcut: $LINK"
  fi
fi
