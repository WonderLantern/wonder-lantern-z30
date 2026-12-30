# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Mandarin command recognition. The input is a complete WAV utterance or a synthetic corpus."""

import argparse
from contextlib import nullcontext
from dataclasses import asdict
import json
from pathlib import Path
import wave

import numpy as np

from research.voice.data import LABELS, clips, read_pcm
from research.voice.recognize import Recognizer
from research.voice.tinyasr import TinyASR


def add_noise(pcm, db, seed):
    rng = np.random.default_rng(seed)
    voice = pcm.astype(np.float64)
    rms = np.sqrt(np.mean(voice**2))
    noise = rng.normal(size=len(pcm))
    noise *= rms / (10 ** (db / 20) * np.sqrt(np.mean(noise**2)))
    return np.clip(voice + noise, -32768, 32767).astype(np.int16)


def summarize(rows, engine):
    totals = {}
    for label in LABELS:
        group = [r for r in rows if r['expected'] == label]
        totals[label] = {key: sum(r[engine] == key for r in group) for key in LABELS}
    return totals


def evaluate(model, baseline, corpus, split, snr, save):
    results = []
    selected = [r for r in clips(corpus) if r.split == split]
    if {r.label for r in selected} != {0, 1, 2}:
        raise ValueError('each split needs both commands and negative examples')
    for index, r in enumerate(selected):
        pcm = read_pcm(r.path)
        if snr is not None:
            pcm = add_noise(pcm, snr, 173 + index)
        result = model.decide(pcm, baseline)
        results.append(dict(file=r.path.name, phrase=r.text, expected=LABELS[r.label], **asdict(result)))
    engines = ('small', 'asr', 'candidate', 'consensus') if baseline else ('small',)
    report = dict(
        split=split,
        clips=len(results),
        snr_db=snr,
        speakers=sorted({r.speaker for r in selected}),
        matrices={k: summarize(results, k) for k in engines},
    )
    if save:
        save.mkdir(parents=True, exist_ok=False)
        with (save / 'decisions.jsonl').open('x', encoding='utf-8') as f:
            for row in results:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
        (save / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--tinyasr', type=Path, help='directory containing libtinyasr.so, zh.tzf and silero_vad.onnx')
    cmd = parser.add_subparsers(dest='action', required=True)
    wav = cmd.add_parser('wav')
    wav.add_argument('path', type=Path)
    wav.add_argument('--replay', action='store_true', help='simulate the decision on the ARM JPEG queue')
    bench = cmd.add_parser('evaluate')
    bench.add_argument('corpus', type=Path)
    bench.add_argument('--split', choices=['dev', 'test'], default='test')
    bench.add_argument('--snr', type=int, choices=range(-10, 61), metavar='DB')
    bench.add_argument('--save', type=Path)
    args = parser.parse_args()
    try:
        model = Recognizer(args.model)
        with TinyASR(args.tinyasr) if args.tinyasr else nullcontext() as baseline:
            if args.action == 'wav':
                pcm = read_pcm(args.path)
                result = model.decide(pcm, baseline)
                output = asdict(result)
                if args.replay:
                    if not baseline:
                        parser.error('--replay requires --tinyasr')
                    from tools.verify_voice_arm import replay_wav

                    output['simulated_queue'] = replay_wav(model, pcm, result)
            else:
                if args.save and args.save.exists():
                    raise ValueError('choose a new directory for results')
                output = evaluate(model, baseline, args.corpus, args.split, args.snr, args.save)
    except (OSError, ValueError, KeyError, EOFError, wave.Error) as e:
        parser.error(str(e) or 'incomplete input')
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    main()
