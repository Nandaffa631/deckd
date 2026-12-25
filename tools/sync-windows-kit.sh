#!/usr/bin/env bash
# Copy the current programs, icons and Windows scripts into an assembled kit
# folder (the one that holds python\ and config.yaml).
#
#   tools/sync-windows-kit.sh <kit-folder>
#
# config.yaml and python/ are never touched, and nothing is deleted.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
KIT=${1:?usage: $0 <kit-folder>}
mkdir -p "$KIT/icons/glyphs"

for f in deck.py deck_gui.py obs_client.py deck_assets.py deck_proto.py deck_oled.py \
         HANDOFF-WINDOWS-TEST.md; do
  cp "$ROOT/$f" "$KIT/$f"
done
cp "$ROOT"/icons/*.png "$ROOT"/icons/*.svg "$KIT/icons/"
cp "$ROOT"/icons/glyphs/*.svg "$KIT/icons/glyphs/"

# Windows script hosts and the smoke test expect CRLF.
for f in "$ROOT"/windows-kit/*; do
  [ -f "$f" ] || continue
  name=$(basename "$f")
  case $name in
    *.bat|*.vbs|*.ps1|*.txt) sed 's/\r$//; s/$/\r/' "$f" > "$KIT/$name" ;;
    *) cp "$f" "$KIT/$name" ;;
  esac
done
echo "synced to $KIT"
