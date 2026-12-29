# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Standalone card build for testing native AF-area integration with USB control."""

import argparse
import sys
import os
import json
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.menu import framework, images
from z30_extensions.features.photo import face_v2
from z30_extensions.features.research import ptp_remote, ptp_ui_frame

DEST = ROOT / 'build/bird-flow-memory'


def add(plan, resident, *, face=False):
    plan.resident = resident.symbols
    remote = ptp_remote.add(plan)
    ptp_ui_frame.add(plan, remote['functions'])
    framework.add(plan, sound=False, facev2=face, birdv1=True, build_tag='AF Combo' if face else 'Bird AF 2')
    face_v2.add(plan, face=face, bird=True)
    images.install(plan)


def build(*, face=False, output=None):
    folder = output or (ROOT / 'build/af-combined' if face else DEST)
    os.environ['WL_BIRD_320'] = 'flow'
    eg = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    resident = card.build_resident(eg)
    patch, features = card.link_standalone(eg, resident, lambda plan: add(plan, resident, face=face), 'bird-flow')
    print(card._restore_check(eg, resident, patch, (), True))
    blob = card.pack(patch)
    dest = folder / 'Z30/WL.PATCH'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(blob)
    (folder / 'link.json').write_text(json.dumps(features, default=str, indent=2))
    print(dest, len(blob), hex(zlib.crc32(blob)), hex(resident.identity), patch.init)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-face', action='store_true', help='Include FaceNetV2 and both AF diagnostics')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    build(face=args.with_face, output=args.output)
