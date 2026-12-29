#!/bin/sh
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# Build the int8 engine (position-independent Thumb, soft float, no relocations, no writable data).
# Usage: build.sh OUT_DIR [bench|hybrid]   writes qnn.bin and qnn.elf
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$1; shift
src="$here/qnn.c $here/qnn_pw2.S $here/qnn_dw4.S"
[ "${1:-}" = bench ] && src="$here/qnn_bench.c $src"
tmp=$(mktemp -d)
flags="-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -O2 -std=gnu11 -Wall -Wextra -Werror \
  -ffreestanding -fno-builtin -fPIE -fno-common -fno-jump-tables -ffunction-sections \
  -fno-tree-loop-distribute-patterns -nostdlib -nostartfiles -static -Wl,--no-dynamic-linker -Wl,-e,0 -I$here"
if [ "${QNN_EXPAND_PAIR:-0}" = 1 ]; then flags="$flags -DQNN_EXPAND_PAIR"; fi
if [ "${QNN_FIRST_PAIR:-0}" = 1 ]; then flags="$flags -DQNN_FIRST_PAIR"; fi
if [ "${QNN_UNROLL:-0}" = 1 ]; then flags="$flags -DQNN_UNROLL"; fi
if [ "${1:-}" = hybrid ]; then
    # Exercise the same integer kernels as the optional single-bird worker.
    WL_QNN_PROFILE=pipe
    flags="$flags -DBIRD_HYBRID"
fi
. "$here/profile.sh"
arm-none-eabi-gcc $flags -Wl,-T,"$here/qnn.ld" -o "$tmp/m.elf" $src -lgcc
if arm-none-eabi-readelf -r "$tmp/m.elf" | grep -q 'R_ARM'; then echo "relocations present" >&2; exit 1; fi
if arm-none-eabi-readelf -S "$tmp/m.elf" | grep -E '\.got|\.plt|\.dynamic'; then echo "GOT/PLT present" >&2; exit 1; fi
size=$(arm-none-eabi-size -A "$tmp/m.elf" | awk '$1==".data"{print $2}')
if [ -n "$size" ] && [ "$size" != "0" ]; then echo "writable data present ($size bytes)" >&2; exit 1; fi
arm-none-eabi-objcopy -O binary -j .text "$tmp/m.elf" "$tmp/m.bin"
# Position independence: linked at another origin, the payload must be byte-identical.
sed 's/^  \. = 0;/  . = 0x10000;/' "$here/qnn.ld" > "$tmp/shift.ld"
arm-none-eabi-gcc $flags -Wl,-T,"$tmp/shift.ld" -o "$tmp/s.elf" $src -lgcc
arm-none-eabi-objcopy -O binary -j .text "$tmp/s.elf" "$tmp/s.bin"
cmp -s "$tmp/m.bin" "$tmp/s.bin" || { echo "payload is not position independent" >&2; exit 1; }
mkdir -p "$out"
cp "$tmp/m.bin" "$out/qnn.bin"
cp "$tmp/m.elf" "$out/qnn.elf"
rm -rf "$tmp"
