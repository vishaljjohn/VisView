#!/bin/sh
# VisView for Linux: opens your photo library in the browser.
cd "$(dirname "$0")" || exit 1
exec python3 visview.py "$@"
