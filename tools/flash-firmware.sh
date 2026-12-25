#!/usr/bin/env bash
# Flash the Nano from Linux: back up what is on it, write, verify, restore the
# backup if that fails. deckd.service is stopped meanwhile and started again.
#
#   tools/flash-firmware.sh [hex] [port] [backup-dir]
#
# hex defaults to firmware/deckd_nano.hex. Restore a backup by passing it as hex.
# Env: ARDUINO15=<dir> where the Arduino IDE keeps packages; FORCE=1 (see below).
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
HEX=${1:-$ROOT/firmware/deckd_nano.hex}; PORT=${2:-}
BACK=${3:-$HOME/deckd-firmware-backup}; UNIT=deckd.service
[ -s "$HEX" ] || { echo "no such hex: $HEX" >&2; exit 2; }
if [ -z "$PORT" ]; then
  shopt -s nullglob; P=(/dev/serial/by-id/*1a86* /dev/ttyUSB*); shopt -u nullglob
  [ ${#P[@]} -gt 0 ] || { echo "Nano not found (no /dev/ttyUSB*)" >&2; exit 3; }
  PORT=${P[0]}
fi
[ -r "$PORT" ] && [ -w "$PORT" ] || { echo "no permission on $PORT (dialout group?)" >&2; exit 3; }
A15=${ARDUINO15:-$HOME/.arduino15}
D=$(ls -d "$A15"/packages/arduino/tools/avrdude/*/ 2>/dev/null | sort -V | tail -1 || true)
if [ -n "$D" ]; then
  AVRDUDE=("$D/bin/avrdude" -C "$D/etc/avrdude.conf")
elif command -v avrdude >/dev/null; then
  AVRDUDE=(avrdude)
else
  echo "avrdude not found; install the AVR core in the Arduino IDE" >&2; exit 3
fi
AVRDUDE+=(-p atmega328p -c arduino -P "$PORT" -D)

was=0; systemctl --user is-active --quiet "$UNIT" && was=1
finish() { rc=$?; [ $was = 1 ] && { systemctl --user start "$UNIT" && echo "$UNIT restarted"; }; exit $rc; }
trap finish EXIT; trap 'exit 130' INT TERM
# Older deckd versions started apps inside the service's cgroup, where stopping
# the service kills them. Refuse while any are there, unless FORCE=1.
if [ $was = 1 ]; then
  CG=/sys/fs/cgroup$(systemctl --user show -p ControlGroup --value "$UNIT")
  MAIN=$(systemctl --user show -p MainPID --value "$UNIT")
  KIDS=$(find "$CG" -name cgroup.procs -exec cat {} + 2>/dev/null | grep -vx "$MAIN" || true)
  if [ -n "$KIDS" ] && [ "${FORCE:-0}" != 1 ]; then
    echo "these programs run inside $UNIT and would be stopped with it:" >&2
    ps -o pid=,comm= -p "$(echo $KIDS | tr ' ' ',')" >&2 || true
    echo "close them, or rerun with FORCE=1" >&2; exit 8
  fi
  systemctl --user stop "$UNIT"
fi
sleep 1
if command -v fuser >/dev/null && fuser -s "$PORT" 2>/dev/null; then
  echo "$PORT is still in use by another program" >&2; exit 4
fi

# 115200 = "ATmega328P" bootloader, 57600 = "Old Bootloader".
BAUD=
for try in 1 2; do for b in 115200 57600; do
  echo "probing bootloader at $b (attempt $try)"
  if timeout 25 "${AVRDUDE[@]}" -b $b -q -q; then BAUD=$b; break 2; fi
done; done
[ -n "$BAUD" ] || { echo "bootloader did not answer; nothing was written" >&2; exit 5; }

mkdir -p "$BACK"; OLD=$BACK/nano-flash-$(date +%Y%m%d-%H%M%S).hex
timeout 120 "${AVRDUDE[@]}" -b "$BAUD" -q -U "flash:r:$OLD:i"
[ "$(wc -c < "$OLD")" -gt 1000 ] || { echo "backup looks empty; nothing was written" >&2; exit 6; }
echo "backup: $OLD"

# -U flash:w verifies after writing.
if ! timeout 180 "${AVRDUDE[@]}" -b "$BAUD" -q -U "flash:w:$HEX:i"; then
  echo "upload/verify FAILED; restoring the backup" >&2
  timeout 180 "${AVRDUDE[@]}" -b "$BAUD" -q -U "flash:w:$OLD:i" || echo "restore failed too: rerun with $OLD" >&2
  exit 7
fi
echo "flashed and verified: $HEX"
