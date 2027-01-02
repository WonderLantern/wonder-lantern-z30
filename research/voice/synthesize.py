# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30

"""Generate local 16 kHz Mandarin utterances with a separate set of VITS voices for each split."""

import argparse
import csv
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
import random
import shutil
import wave

import numpy as np

from .data import COMMANDS, OTHER, PROMPTS, RATE, clips


@lru_cache(maxsize=1)
def synthesizer(root):
    import sherpa_onnx as s

    vits = s.OfflineTtsVitsModelConfig(
        model=str(root / 'vits-zh-hf-fanchen-C.onnx'),
        lexicon=str(root / 'lexicon.txt'),
        tokens=str(root / 'tokens.txt'),
    )
    model = s.OfflineTtsModelConfig(vits=vits, num_threads=1)
    config = s.OfflineTtsConfig(model=model)
    if not config.validate():
        raise ValueError('expected the extracted vits-zh-hf-fanchen-C model directory')
    tts = s.OfflineTts(config)
    if tts.sample_rate != RATE or tts.num_speakers < 120:
        raise ValueError('expected a 16 kHz model with at least 120 speakers')
    return tts


def render(args):
    root, output, sid = args
    tts = synthesizer(root)
    rng = random.Random(173 + sid)
    split = 'train' if sid < 64 else ('dev' if sid < 80 else 'test')
    negatives = OTHER + (PROMPTS['unseen'] if split == 'test' else [])
    lines = [(phrase, speed) for speed in (0.91, 1, 1.12, 1.25) for phrase in COMMANDS]
    controls = PROMPTS['challenge'] if sid >= 96 else rng.sample(negatives, 24)
    lines.extend((phrase, rng.uniform(0.92, 1.24)) for phrase in controls)
    rows = []
    for i, (text, speed) in enumerate(lines):
        audio = tts.generate(text, sid=sid, speed=speed)
        x = np.asarray(audio.samples, dtype=np.float32)
        peak = np.max(np.abs(x), initial=0)
        if not np.isfinite(peak) or peak <= 0:
            raise ValueError(f'empty synthesis for voice {sid}, prompt {i}')
        pcm = np.pad(x * (22000 / peak), (RATE // 10, RATE // 5)).astype('<i2')
        if len(pcm) > 4 * RATE:
            continue
        name = f's{sid:03d}-{i:02d}.wav'
        with wave.open(str(output / name), 'wb') as f:
            f.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
            f.writeframes(pcm.tobytes())
        rows.append((name, text, f'VITS {sid:03d}', split))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', type=Path)
    parser.add_argument('output', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--windows', type=Path, help='include an existing synthesize.ps1 corpus')
    mode.add_argument('--challenge', action='store_true', help='test only, with different voices and negative phrases')
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 16:
        parser.error('expected 1 to 16 workers')
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    if args.windows:
        for clip in clips(args.windows):
            name = 'windows-' + clip.path.name
            shutil.copyfile(clip.path, args.output / name)
            rows.append((name, clip.text, clip.speaker, clip.split))
    speakers = range(96, 120) if args.challenge else range(96)
    with ProcessPoolExecutor(args.jobs) as pool:
        for i, group in enumerate(pool.map(render, ((args.model, args.output, v) for v in speakers))):
            rows.extend(group)
            if i % 8 == 7:
                print(i + 1, 'voices,', len(rows), 'clips', flush=True)
    with (args.output / 'clips.csv').open('x', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('file', 'text', 'speaker', 'split'))
        writer.writerows(rows)


if __name__ == '__main__':
    main()
