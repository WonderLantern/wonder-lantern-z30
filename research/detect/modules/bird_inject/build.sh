#!/bin/sh
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# Build standalone bird USB image-injection benchmark module (PIC Thumb, no relocations).
# Usage: build.sh OUT.bin [extra cflags]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$1; shift
src="$here/bird_inject.c $here/../face_v2_builtin/bird_fuse.c $here/../qnn/qnn.c $here/../qnn/qnn_pw2.S $here/../qnn/qnn_dw4.S"
tmp=$(mktemp -d)
flags="-mthumb -mcpu=cortex-a7 -mrestrict-it -mfloat-abi=soft -O2 -std=gnu11 -Wall -Wextra -Werror \
  -DBIRD_INJECT -DBIRD_EVERY_DEFAULT=1 -DBIRD_SURE_DEFAULT=1 $* \
  -ffreestanding -fno-builtin -fPIE -fno-common -fno-jump-tables -ffunction-sections -fno-tree-loop-distribute-patterns \
  -nostdlib -nostartfiles -static -Wl,--no-dynamic-linker -I$here"
. "$here/../qnn/profile.sh"
arm-none-eabi-gcc $flags -Wl,-T,"$here/module.ld" -o "$tmp/m.elf" $src -lgcc
if arm-none-eabi-readelf -r "$tmp/m.elf" | grep -q 'R_ARM'; then echo "relocations present" >&2; exit 1; fi
if arm-none-eabi-readelf -S "$tmp/m.elf" | grep -E '\.got|\.plt|\.dynamic'; then echo "GOT/PLT present" >&2; exit 1; fi
arm-none-eabi-objcopy -O binary -j .text "$tmp/m.elf" "$tmp/m.bin"
sed 's/^  \. = 0;/  . = 0x10000;/' "$here/module.ld" > "$tmp/shift.ld"
arm-none-eabi-gcc $flags -Wl,-T,"$tmp/shift.ld" -o "$tmp/s.elf" $src -lgcc
arm-none-eabi-objcopy -O binary -j .text "$tmp/s.elf" "$tmp/s.bin"
cmp -s "$tmp/m.bin" "$tmp/s.bin" || { echo "payload is not position independent" >&2; exit 1; }
cp "$tmp/m.bin" "$out"
rm -rf "$tmp"
