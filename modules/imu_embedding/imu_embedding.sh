#!/bin/sh
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# Build the imu-embedding payload from modules/imu_embedding/imu_embedding.c.
# Position-independent Thumb, no relocations, same checks and linker script as
# modules/gyro_evr/build.sh (headers and module.ld come from modules/gyro_evr).
# Usage: imu_embedding.sh OUT.bin [cflags]   (also writes OUT.bin.sym: the frame hook's offset)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
evr=$(cd "$here/../gyro_evr" && pwd)
out=$1; shift
tmp=$(mktemp -d)
flags="-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror $* \
  -ffreestanding -fno-builtin -fPIE -fno-common -fno-jump-tables -ffunction-sections \
  -nostdlib -nostartfiles -static -Wl,--no-dynamic-linker -I$evr"
arm-none-eabi-gcc $flags -Wl,-T,"$evr/module.ld" -o "$tmp/m.elf" "$here/imu_embedding.c" -lgcc
if arm-none-eabi-readelf -r "$tmp/m.elf" | grep -q 'R_ARM'; then echo "relocations present" >&2; exit 1; fi
if arm-none-eabi-readelf -S "$tmp/m.elf" | grep -E '\.got|\.plt|\.dynamic'; then echo "GOT/PLT present" >&2; exit 1; fi
arm-none-eabi-objcopy -O binary -j .text "$tmp/m.elf" "$tmp/m.bin"
# The entry must stay gyro_evr.c's module_init at offset 0 (.text.entry).
entry=$(arm-none-eabi-nm "$tmp/m.elf" | awk '$3 == "module_init" { print $1 }')
[ "$entry" = "00000000" ] || { echo "module_init is not at offset 0 ($entry)" >&2; exit 1; }
# Position independence: linked at another origin, the payload must be byte-identical.
sed 's/^  \. = 0;/  . = 0x10000;/' "$evr/module.ld" > "$tmp/shift.ld"
arm-none-eabi-gcc $flags -Wl,-T,"$tmp/shift.ld" -o "$tmp/s.elf" "$here/imu_embedding.c" -lgcc
arm-none-eabi-objcopy -O binary -j .text "$tmp/s.elf" "$tmp/s.bin"
cmp -s "$tmp/m.bin" "$tmp/s.bin" || { echo "payload is not position independent" >&2; exit 1; }
# The frame hook's entry (imu_embedding.py's stub calls block + this): OUT.sym
hook=$(arm-none-eabi-nm "$tmp/m.elf" | awk '$3 == "imu_frame_hook" { print $1 }')
[ -n "$hook" ] || { echo "imu_frame_hook missing" >&2; exit 1; }
cp "$tmp/m.bin" "$out"
echo "imu_frame_hook $hook" > "$out.sym"
rm -rf "$tmp"
