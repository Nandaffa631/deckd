#!/usr/bin/env bash
# Remove the deckd systemd --user service and desktop entry.
set -euo pipefail

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  "") ;;
  *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/deckd.service"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP="$APP_DIR/deckd.desktop"

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

if [ "$DRY_RUN" -eq 1 ]; then
  echo "dry run: no files will be removed and the service will not be stopped"
  echo
  run systemctl --user disable --now deckd.service
  run rm -f "$UNIT" "$DESKTOP"
  run systemctl --user daemon-reload
  run systemctl --user reset-failed deckd.service
  echo
  echo "dry run complete; repository files remain unchanged"
  exit 0
fi

systemctl --user disable --now deckd.service >/dev/null 2>&1 || true
rm -f "$UNIT" "$DESKTOP"
systemctl --user daemon-reload
systemctl --user reset-failed deckd.service >/dev/null 2>&1 || true

echo "removed $UNIT"
echo "removed $DESKTOP"
echo "repository files and icons were not touched"
