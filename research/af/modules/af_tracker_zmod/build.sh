#!/bin/sh
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# The product AF-C tracker (modules/af_tracker) as a research SD module with a live-view
# recording (-DZMOD, af_tracker_zmod.inc). Usage: build.sh OUT.bin [extra cflags]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$1; shift
exec sh "$here/../../../../modules/af_tracker/build.sh" "$out" -DZMOD "$@"
