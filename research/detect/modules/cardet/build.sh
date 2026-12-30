#!/bin/sh
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# Build the car detector kernel (position-independent Thumb, no relocations).
# Usage: build.sh OUT_DIR [neon|card] [extra cflags]
#   writes OUT_DIR/cardet.bin (flat payload, functions at their ELF addresses) and cardet.elf
#   card: the NEON kernel plus cardet_card.c, card_start at offset 0 (WL.PATCH research build)
#   card-scalar: the same without NEON/VFP (soft float, no VFP instruction at all)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$1; shift
src="$here/cardet.c"
fpu="-mfloat-abi=soft"
case "${1:-}" in
  card-scalar)
    shift
    src="$here/cardet_card.c $src";;
  neon|card)
    [ "$1" = card ] && src="$here/cardet_card.c $src"
    shift
    src="$src $here/cardet_neon.c"
    fpu="-mfloat-abi=softfp -mfpu=neon-vfpv4 -DCARDET_NEON";;
esac
tmp=$(mktemp -d)
flags="-mthumb -mcpu=cortex-a7 -mrestrict-it $fpu -O2 -std=c11 -Wall -Wextra -Werror $* \
  -ffreestanding -fno-builtin -fPIE -fno-common -fno-jump-tables -ffunction-sections \
  -fno-tree-loop-distribute-patterns -nostdlib -nostartfiles -static -Wl,--no-dynamic-linker -I$here"
arm-none-eabi-gcc $flags -Wl,-T,"$here/cardet.ld" -o "$tmp/m.elf" $src -lgcc
if arm-none-eabi-readelf -r "$tmp/m.elf" | grep -q 'R_ARM'; then echo "relocations present" >&2; exit 1; fi
if arm-none-eabi-readelf -S "$tmp/m.elf" | grep -E '\.got|\.plt|\.dynamic'; then echo "GOT/PLT present" >&2; exit 1; fi
arm-none-eabi-objcopy -O binary -j .text "$tmp/m.elf" "$tmp/m.bin"
# Position independence: linked at another origin, the payload must be byte-identical.
sed 's/^  \. = 0;/  . = 0x10000;/' "$here/cardet.ld" > "$tmp/shift.ld"
arm-none-eabi-gcc $flags -Wl,-T,"$tmp/shift.ld" -o "$tmp/s.elf" $src -lgcc
arm-none-eabi-objcopy -O binary -j .text "$tmp/s.elf" "$tmp/s.bin"
cmp -s "$tmp/m.bin" "$tmp/s.bin" || { echo "payload is not position independent" >&2; exit 1; }
mkdir -p "$out"
cp "$tmp/m.bin" "$out/cardet.bin"
cp "$tmp/m.elf" "$out/cardet.elf"
rm -rf "$tmp"
