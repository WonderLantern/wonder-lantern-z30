# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The speech corpus and integer feature extractor use 16 kHz mono PCM16."""

import csv
import ctypes as c
from dataclasses import dataclass
from functools import lru_cache
import json
from math import cos, tau
from pathlib import Path
import subprocess
import tempfile
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
RATE = 16000
SHAPE = (32, 24)
PROMPTS = json.loads((HERE / 'prompts.json').read_text(encoding='utf-8'))
NEGATIVE_HINTS = [s['hint'] for s in PROMPTS['other'] if isinstance(s, dict)]
OTHER = [s['hint'] if isinstance(s, dict) else s for s in PROMPTS['other']]
LABELS = ('ignore', 'shoot', 'cancel')
COMMANDS = {PROMPTS[key]: i for i, key in enumerate(LABELS) if i}


@dataclass(frozen=True)
class Clip:
    path: Path
    text: str
    speaker: str
    split: str

    @property
    def label(self):
        return COMMANDS.get(self.text, 0)


def clips(root: Path):
    with (root / 'clips.csv').open(encoding='utf-8-sig', newline='') as f:
        rows = []
        for r in csv.DictReader(f):
            if not all((r.get(k) or '').strip() for k in ('file', 'text', 'speaker', 'split')):
                raise ValueError('expected filename, prompt, speaker and split')
            rows.append(Clip(root / r['file'], r['text'].strip(), r['speaker'].strip(), r['split']))
    if not rows or any(
        r.split not in ('train', 'dev', 'test') or r.path.parent != root or r.path.suffix != '.wav' for r in rows
    ):
        raise ValueError('invalid speech corpus')
    if len({r.path.name for r in rows}) != len(rows):
        raise ValueError('expected unique filenames')
    seen = {r.speaker for r in rows if r.split != 'test'}
    if any(r.speaker in seen for r in rows if r.split == 'test'):
        raise ValueError('training and test speakers overlap')
    return rows


def read_pcm(path):
    with wave.open(str(path), 'rb') as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 1, 2):
            raise ValueError('expected 16 kHz mono PCM16 WAV')
        count = wav.getnframes()
        if not 0 < count <= 4 * RATE:
            raise ValueError('expected one utterance, at most four seconds')
        raw = wav.readframes(count)
        if len(raw) != count * 2:
            raise ValueError('truncated WAV')
        return np.frombuffer(raw, dtype='<i2')


def write_tables(folder):
    values = ','.join(str(round(32767 * cos(i * tau / 256))) for i in range(256))
    (folder / 'cosine.h').write_text('static const int16_t cosine[256] = {' + values + '};\n', encoding='ascii')


@lru_cache
def feature_function():
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        write_tables(tmp)
        so = tmp / 'features.so'
        subprocess.run(
            [
                'cc',
                '-std=c11',
                '-Wall',
                '-Wextra',
                '-Werror',
                '-O2',
                '-shared',
                '-fPIC',
                '-I',
                tmp,
                HERE / 'features.c',
                '-o',
                so,
            ],
            check=True,
        )
        func = c.CDLL(str(so)).voice_features
        func.argtypes = [c.c_void_p, c.c_uint32, c.c_void_p]
        func.restype = c.c_int
        return func


def features(pcm):
    if pcm.ndim != 1 or pcm.dtype != np.int16 or len(pcm) > 4 * RATE:
        raise ValueError('expected at most four seconds of mono PCM16')
    pcm = np.ascontiguousarray(pcm)
    out = np.empty(SHAPE, dtype=np.uint8)
    if not feature_function()(pcm.ctypes.data, len(pcm), out.ctypes.data):
        out.fill(0)
    return out
