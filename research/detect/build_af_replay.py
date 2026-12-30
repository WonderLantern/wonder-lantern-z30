# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a remote-capable AF benchmark for offline validation. Never uploads to a camera."""

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(HERE / 'bird')]


def build_face(out_dir):
    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.photo import face_v2
    from z30_extensions.features.research import dsp_inject, dsp_log

    eg = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    resident = card.build_resident(eg)
    code = dsp_inject.blob(
        '-DFUSE',
        '-DFUSE_ADD',
        '-DCHOOSE',
        '-DEYE',
        '-DDSP_REMOTE',
        '-DFUSE_EYE_MAX=1',
        '-DFUSE_EVERY_DEFAULT=4',
    )
    data = tuple(path.read_bytes() for path in face_v2.DEFAULT_MODELS)
    patch, _ = card.link_standalone(
        eg,
        resident,
        lambda p: dsp_log.add(p, code, 'face_inject', store=True, data=data, remote=True),
        'face-inject',
        init_count=4,
    )
    print(card._restore_check(eg, resident, patch, (), True))
    target = out_dir / 'Z30' / 'WL.PATCH'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(card.pack(patch))
    return target


def main():
    if not __debug__:
        raise RuntimeError('Dispatch validation requires assertions enabled')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('subject', choices=('face', 'bird'))
    parser.add_argument('--profile', choices=('legacy', 'unroll', 'packed', 'pipe'), default='pipe')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    os.environ['WL_QNN_PROFILE'] = args.profile
    output = args.output or ROOT / 'build' / f'af-replay-{args.subject}-{args.profile}'
    if args.subject == 'bird':
        os.environ['WL_BIRD_320'] = 'flow'
        from inject_bird import build_patch

        target = build_patch(output)
    else:
        target = build_face(output)
    from verify_remote_inject import verify

    verify(target.read_bytes())
    print('Checked remote dispatch:', target)


if __name__ == '__main__':
    main()
