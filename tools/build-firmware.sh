#!/usr/bin/env bash
# Build the Nano firmware without arduino-cli (the Arduino IDE works too).
#
#   tools/build-firmware.sh                  writes firmware/deckd_nano.hex
#   tools/build-firmware.sh SKETCH.ino DIR   builds any sketch into DIR
#
# Needs the "Arduino AVR Boards" core as installed by the IDE; same compiler
# flags and link order as its platform.txt (LTO, gc-sections).
# Env: ARDUINO15=<dir>  where the IDE keeps packages (default ~/.arduino15)
#      LTO=0            easier to read listings
#      EXTRA="..."      extra compiler flags
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)

if [ $# -eq 0 ]; then
  SKETCH=$ROOT/firmware/deckd_nano/deckd_nano.ino
  OUT=$(mktemp -d); trap 'rm -rf "$OUT"' EXIT
  PUBLISH=$ROOT/firmware/deckd_nano.hex
elif [ $# -eq 2 ]; then
  SKETCH=$(readlink -f "$1"); mkdir -p "$2"; OUT=$(readlink -f "$2"); PUBLISH=
else
  echo "usage: $0 [sketch.ino outdir]" >&2; exit 2
fi

A15=${ARDUINO15:-}
for d in "$HOME/.arduino15" "$HOME/Library/Arduino15" "${LOCALAPPDATA:-/nonexistent}/Arduino15"; do
  [ -z "$A15" ] && [ -d "$d/packages/arduino" ] && A15=$d
done
PKG=${A15:-/nonexistent}/packages/arduino
TC=$(ls -d "$PKG"/tools/avr-gcc/*/bin 2>/dev/null | sort -V | tail -1 || true)
AVR=$(ls -d "$PKG"/hardware/avr/* 2>/dev/null | sort -V | tail -1 || true)
[ -n "$TC" ] && [ -n "$AVR" ] || { echo "Arduino AVR core not found; install it in the IDE or set ARDUINO15" >&2; exit 3; }
CORE=$AVR/cores/arduino
VARIANT=$AVR/variants/eightanaloginputs
NAME=$(basename "$SKETCH" .ino)
OBJ=$OUT/obj; rm -rf "$OBJ"; mkdir -p "$OBJ/core"

if [ "${LTO:-1}" = 1 ]; then L="-flto"; CL="-flto -fno-fat-lto-objects"; LD="-flto -fuse-linker-plugin"; else L=; CL=; LD=; fi
DEF="-mmcu=atmega328p -DF_CPU=16000000L -DARDUINO=10607 -DARDUINO_AVR_NANO -DARDUINO_ARCH_AVR ${EXTRA:-}"
CXX="-c -g -Os -std=gnu++11 -fpermissive -fno-exceptions -ffunction-sections -fdata-sections -fno-threadsafe-statics -Wno-error=narrowing $L"
CC="-c -g -Os -w -std=gnu11 -ffunction-sections -fdata-sections $CL"
AS="-c -g -x assembler-with-cpp $L"
INC=(-I"$CORE" -I"$VARIANT" -I"$(dirname "$SKETCH")")

pids=()
for f in "$CORE"/*.c "$CORE"/*.cpp "$CORE"/*.S; do
  o=$OBJ/core/$(basename "$f").o
  case $f in
    *.cpp) "$TC/avr-g++" $CXX -w $DEF "${INC[@]}" "$f" -o "$o" & ;;
    *.c) "$TC/avr-gcc" $CC $DEF "${INC[@]}" "$f" -o "$o" & ;;
    *.S) "$TC/avr-gcc" $AS $DEF "${INC[@]}" "$f" -o "$o" & ;;
  esac
  pids+=($!)
done
"$TC/avr-g++" $CXX -Wall -Wextra $DEF "${INC[@]}" -x c++ -include Arduino.h "$SKETCH" -o "$OBJ/sketch.o" &
pids+=($!)
for p in "${pids[@]}"; do wait "$p"; done

"$TC/avr-gcc-ar" rcs "$OBJ/core.a" "$OBJ"/core/*.o
"$TC/avr-gcc" -w -Os -g $LD -Wl,--gc-sections -mmcu=atmega328p -o "$OUT/$NAME.elf" "$OBJ/sketch.o" "$OBJ/core.a" -L"$OBJ" -lm
"$TC/avr-objcopy" -O ihex -R .eeprom "$OUT/$NAME.elf" "$OUT/$NAME.hex"
"$TC/avr-nm" -S --size-sort -C "$OUT/$NAME.elf" > "$OUT/$NAME.sym"
"$TC/avr-size" -A "$OUT/$NAME.elf" | awk '
  $1==".text"{t=$2} $1==".data"{d=$2} $1==".bss"{b=$2} $1==".noinit"{n=$2}
  END{f=t+d; r=d+b+n
      printf "flash: %d / 30720 bytes (%.1f%%)\n", f, 100*f/30720
      printf "sram (static): %d / 2048 bytes (%.1f%%), %d left for the stack\n", r, 100*r/2048, 2048-r
      if (f>30720 || r>2048) exit 1}'
if [ -n "$PUBLISH" ]; then
  cp "$OUT/$NAME.hex" "$PUBLISH"
  echo "hex: $PUBLISH"
else
  echo "hex: $OUT/$NAME.hex"
fi
