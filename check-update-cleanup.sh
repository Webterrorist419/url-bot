#!/usr/bin/env bash
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$(dirname "$0")"
source <(sed -n '/^cleanup() {/,/^}/p; /^finish_deploy() {/,/^}/p' install.sh)
APP_DIR=$tmp/url
SOURCE_DIR=$tmp/source
BOT_MODE=python
PYTHON=python3
TEMP_DIRS=()
mkdir -p "$APP_DIR/freevpn" "$SOURCE_DIR/freevpn"
touch "$APP_DIR/freevpn/manual.py"
for f in stale.py modified.py;do echo original > "$SOURCE_DIR/freevpn/$f";cp "$SOURCE_DIR/freevpn/$f" "$APP_DIR/freevpn/";done
finish_deploy
echo edit >>"$APP_DIR/freevpn/modified.py"
rm "$SOURCE_DIR"/freevpn/*.py
finish_deploy
test ! -f "$APP_DIR/freevpn/stale.py"
test -f "$APP_DIR/freevpn/manual.py"
test -f "$APP_DIR/freevpn/modified.py"
echo "URL bot OK"
