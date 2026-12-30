#!/usr/bin/env bash
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30

set -euo pipefail

if [[ $# != 1 ]]; then
    echo "usage: $0 NEW_RUNTIME_DIRECTORY" >&2
    exit 2
fi
revision=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
mkdir -- "$1"
cd -- "$1"
git init -q source
(
    cd source
    git remote add origin https://github.com/dkaraush/tinyasr.git
    git sparse-checkout set --no-cone '/Cargo.toml' '/LICENSE' '/README.md' '/include/' '/src/' \
        '/models/zh.tzf.gz' '/models/silero_vad.onnx.gz'
    git fetch -q --depth=1 --filter=blob:none origin "$revision"
    git checkout -q --detach "$revision"
    cargo rustc --offline --release --lib --features c-api --crate-type cdylib
)
cp source/target/release/libtinyasr.so .
for model in zh.tzf silero_vad.onnx; do
    gzip -cd "source/models/$model.gz" > "$model"
done
