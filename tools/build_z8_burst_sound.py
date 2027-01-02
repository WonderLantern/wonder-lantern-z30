# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a local-only Z30 card patch from a supplied Z8 3.12 Type C clip."""

import argparse
import hashlib
import json
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.sound.burst import PCM_SHA256, FRAMES, clips, read_z8_wav


def source_pcm(path):
    # Only accept the previously identified resource 17. Never use a raw
    # firmware offset without checking the exact sample at that location.
    if path.suffix.lower() == '.wav':
        return read_z8_wav(path)
    with path.open('rb') as image:
        for module in (0, 0x8E0D4):
            image.seek(module + 0x3E79850)
            pcm = image.read(FRAMES * 4)
            if hashlib.sha256(pcm).hexdigest() == PCM_SHA256:
                return pcm
    raise ValueError('Not the identified Z8 3.12 Type C 40 ms sample')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('Z_30_0120.bin'))
    parser.add_argument('--audio', type=Path, required=True, help='40 ms WAV, decoded Z8 body or EG module')
    parser.add_argument('--output', type=Path, required=True, help='New local folder')
    parser.add_argument('--minimal', action='store_true')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Choose a new output folder')
    pcm = source_pcm(args.audio)
    stock = extract_eg(args.source.read_bytes())
    resident = card.build_resident(stock)
    preset = ['shutter-sound', 'high-speed-burst'] if args.minimal else 'full'
    patch, report = card.build_card(stock, preset, resident, menu_tab=True, build_tag='Z8-C PCM 2', burst_sound=pcm)
    blob = card.pack(patch)
    parsed = card.parse(blob)
    restore = card._restore_check(stock, resident, parsed, [], True)
    for data in clips(pcm):
        if parsed.tail.count(data) != 1:
            raise ValueError('Unexpected PCM readback')
    folder = args.output / 'Z30'
    folder.mkdir(parents=True)
    (folder / 'WL.PATCH').write_bytes(blob)
    result = dict(
        resident=hex(resident.identity),
        preset=preset,
        sha256=hashlib.sha256(blob).hexdigest(),
        size=len(blob),
        pcm_sha256=PCM_SHA256,
        restore=restore,
        camera_verified=False,
    )
    (args.output / 'report.json').write_text(json.dumps(dict(result, build=report), indent=2), encoding='utf-8')
    for fps, data in zip((20, 30), clips(pcm)):
        with wave.open(str(args.output / f'C{fps}-preview.wav'), 'wb') as audio:
            audio.setparams((2, 2, 48000, 0, 'NONE', 'NONE'))
            audio.writeframes(data.ljust(48000 // fps * 4, b'\0') * fps)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
