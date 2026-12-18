#!/usr/bin/env bash
# Install deckd as a systemd --user service and add a desktop entry.
set -euo pipefail

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  "") ;;
  *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT/.venv/bin/python"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/deckd.service"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP="$APP_DIR/deckd.desktop"
ICON="$ROOT/icons/deckd.png"

if [ ! -x "$PY" ]; then
  echo "missing $PY; create the venv first (see README)" >&2
  exit 1
fi
if [ ! -f "$ROOT/deck.py" ] || [ ! -f "$ROOT/deck_gui.py" ]; then
  echo "deck.py or deck_gui.py is missing from $ROOT" >&2
  exit 1
fi
if [ ! -f "$ICON" ]; then
  echo "missing $ICON" >&2
  exit 1
fi
if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemctl not found; this installer needs systemd --user" >&2
  exit 1
fi

unit="$(cat <<EOF
[Unit]
Description=deckd stream deck daemon
After=graphical-session.target

[Service]
Type=simple
WorkingDirectory=$ROOT
Environment=PYTHONUNBUFFERED=1
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=DISPLAY=:0
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=$PY $ROOT/deck.py
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
EOF
)"

desktop="$(cat <<EOF
[Desktop Entry]
Type=Application
Name=deckd
Comment=Stream deck app manager
Exec=$PY $ROOT/deck_gui.py
Path=$ROOT
Icon=$ICON
Terminal=false
Categories=Utility;
StartupNotify=true
EOF
)"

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
  echo "dry run: no files will be written and the service will not be enabled"
  echo
  echo "would write $UNIT:"
  printf '%s\n' "$unit"
  echo
  echo "would write $DESKTOP:"
  printf '%s\n' "$desktop"
  echo
  run mkdir -p "$UNIT_DIR" "$APP_DIR"
  run systemctl --user daemon-reload
  run systemctl --user enable deckd.service
  echo
  echo "dry run complete; start the service later with: systemctl --user start deckd.service"
  exit 0
fi

mkdir -p "$UNIT_DIR" "$APP_DIR"
printf '%s\n' "$unit" > "$UNIT"
printf '%s\n' "$desktop" > "$DESKTOP"
systemctl --user daemon-reload
systemctl --user enable deckd.service

echo "installed $UNIT"
echo "installed $DESKTOP"
echo "enabled at login; it was not started"
echo "start now:  systemctl --user start deckd.service"
echo "logs:       journalctl --user -u deckd -f"
