# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline microphone bench. Reads synthetic or local files only."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import asdict
import json
from math import ceil
from pathlib import Path
from random import Random
import wave

from research.precapture.impact import QUIET_ROOM, Settings, compare
from research.precapture.virtual_mic import CONTROLS, SCENES, TARGETS, Format, Packet, Scene, packets, render
from tools.audio_trigger_lab import BLOCK_MS, DEFAULT_RULE, pcm_blocks, read_levels


LOCAL_NOISE = ('button', 'switch')
MARKER_DELAYS = (5, 20, 40)


def percentile(values, percent):
    return sorted(values)[ceil(len(values) * percent / 100) - 1] if values else None


def evaluate(job):
    scene, fmt, lag, cfg, folder = job
    pcm = render(scene, fmt)
    levels = [] if folder else None
    stream = list(packets(pcm, fmt, seed=scene.seed, lag_ms=lag, jitter_ms=min(lag, 3)))
    result = compare(stream, fmt, settings=cfg, levels=levels)
    if folder:
        with wave.open(str(folder / f'{scene.name}.wav'), 'wb') as out:
            out.setparams((fmt.channels, 2, fmt.rate, 0, 'NONE', ''))
            out.writeframes(pcm)
        with (folder / f'{scene.name}.csv').open('x', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['tick_ms', 'received_ms', 'level'])
            writer.writerows(levels)
    row = asdict(scene) | asdict(fmt) | dict(lag_ms=lag) | asdict(result)
    for delay in MARKER_DELAYS:
        marker = scene.onset_ms + delay
        row[f'marker_{delay}ms'] = (
            compare(stream, fmt, settings=cfg, inhibit=(marker, marker + 50)).trigger_ms
            if scene.name in LOCAL_NOISE
            else None
        )
    row.update(row.pop('stats'))
    return row


def varied(name, seed, cfg):
    rng = Random(seed)
    rate = rng.choice((8000, 16000, 32000, 44100, 48000, 96000))
    channels = 2 if name in ('right', 'antiphase') else rng.choice((1, 2))
    scene = Scene(
        name,
        seed,
        onset_ms=rng.randint(151, 279),
        duration_ms=430,
        gain=rng.uniform(0.65, 1.35),
        noise=rng.randint(50, 1200),
        decay=rng.uniform(0.75, 1.30),
        pitch=rng.uniform(0.85, 1.15),
        echo_gain=rng.uniform(0, 0.32),
        response=rng.uniform(0.60, 1),
    )
    return scene, Format(rate, channels), rng.randint(1, 5), cfg, None


def scores(rows):
    def hits(items, key):
        return [r for r in items if r[key] is not None and abs(r[key] - r['onset_ms']) <= BLOCK_MS]

    targets = [r for r in rows if r['name'] in TARGETS]
    controls = [r for r in rows if r['name'] in CONTROLS]
    disturbances = [r for r in rows if r['name'] in LOCAL_NOISE]
    negatives = controls + disturbances + [r for r in rows if r['name'] == 'hiss']
    positives = targets + [r for r in rows if r['name'] == 'distant']
    matched = hits(targets, 'trigger_ms')
    delays = [r['decision_ms'] - r['onset_ms'] for r in matched]
    summary = dict(cases=len(rows), targets=len(targets), controls=len(controls))
    for key in ('level_trigger_ms', 'trigger_ms'):
        summary[key] = dict(hits=len(hits(targets, key)), false_positives=sum(r[key] is not None for r in controls))
    summary['all_targets'] = dict(cases=len(positives), hits=len(hits(positives, 'trigger_ms')))
    summary['all_disturbances'] = dict(
        cases=len(negatives), false_positives=sum(r['trigger_ms'] is not None for r in negatives)
    )
    summary['local_noise'] = dict(
        cases=len(disturbances),
        unmarked=sum(r['trigger_ms'] is not None for r in disturbances),
        **{f'marker_{d}ms': sum(r[f'marker_{d}ms'] is not None for r in disturbances) for d in MARKER_DELAYS},
    )
    summary['decision_latency_ms'] = {
        'median': percentile(delays, 50),
        'p95': percentile(delays, 95),
        'max': max(delays, default=None),
    }
    summary['scenes'] = {}
    for name in SCENES:
        group = [r for r in rows if r['name'] == name]
        summary['scenes'][name] = dict(
            cases=len(group),
            triggered=sum(r['trigger_ms'] is not None for r in group),
            on_time=len(hits(group, 'trigger_ms')),
        )
    return summary


def simulate(args, cfg):
    if args.save:
        args.save.mkdir(parents=True, exist_ok=False)
    if args.command == 'demo':
        rows = [evaluate((Scene(name, seed=args.seed), Format(), 2, cfg, args.save)) for name in SCENES]
    else:
        jobs = (varied(name, args.seed + i, cfg) for i in range(args.trials) for name in SCENES)
        if args.jobs == 1:
            rows = list(map(evaluate, jobs))
        else:
            with ProcessPoolExecutor(max_workers=args.jobs) as pool:
                rows = list(pool.map(evaluate, jobs, chunksize=4))
    report = dict(synthetic=True, settings=asdict(cfg), seed=args.seed, **scores(rows))
    if args.save:
        with (args.save / 'results.csv').open('x', newline='', encoding='utf-8') as f:
            out = csv.DictWriter(f, fieldnames=rows[0].keys())
            out.writeheader()
            out.writerows(rows)
        (args.save / 'summary.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report


def replay_wav(path, cfg):
    with wave.open(str(path), 'rb') as wav:
        fmt = Format(wav.getframerate(), wav.getnchannels())
        stream = (Packet(i * fmt.frames, (i + 1) * BLOCK_MS, raw) for i, raw in enumerate(pcm_blocks(wav)))
        return asdict(compare(stream, fmt, settings=cfg))


def inspect_levels(path):
    ages = []
    bad_order = early = late = irregular = 0
    seen = set()
    changes = set()
    previous = last_received = None
    peak = 0
    for tick, received, level in read_levels(path):
        age = received - tick
        ages.append(age)
        peak = max(peak, level)
        early += age < BLOCK_MS
        late += age > DEFAULT_RULE.max_age_ms
        if previous is not None and (tick <= previous or received < last_received):
            bad_order += 1
        irregular += bool(tick % BLOCK_MS)
        seen.add(tick // BLOCK_MS)
        changes.add(level)
        previous, last_received = tick, received
    missing = max(seen, default=-1) + 1 - len(seen)
    ok = len(ages) >= DEFAULT_RULE.quiet_blocks + 3 and not (missing or bad_order or early or late or irregular)
    return dict(
        blocks=len(ages),
        missing=missing,
        out_of_order=bad_order,
        irregular=irregular,
        early=early,
        stale=late,
        age_p95_ms=percentile(ages, 95),
        peak_level=peak,
        flat=len(changes) < 2,
        timing_ok=ok,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('demo', 'bench', 'wav', 'inspect'):
        p = sub.add_parser(name)
        if name in ('demo', 'bench'):
            p.add_argument('--save', type=Path, help='new output directory')
            p.add_argument('--seed', type=int, default=172 if name == 'demo' else 10000)
        else:
            p.add_argument('path', type=Path)
        if name == 'bench':
            p.add_argument('--trials', type=int, default=12)
            p.add_argument('--jobs', type=int, default=1)
        if name != 'inspect':
            p.add_argument('--quiet-room', action='store_true')
    args = parser.parse_args()
    if args.command == 'bench' and (args.trials < 1 or args.jobs < 1):
        parser.error('expected positive trials and jobs')
    cfg = QUIET_ROOM if getattr(args, 'quiet_room', False) else Settings()
    try:
        if args.command == 'inspect':
            result = inspect_levels(args.path)
        elif args.command == 'wav':
            result = replay_wav(args.path, cfg)
        else:
            result = simulate(args, cfg)
    except (OSError, ValueError, EOFError, csv.Error, wave.Error) as exc:
        parser.error(str(exc) or 'invalid audio file')
    print(json.dumps(result, indent=2))
    if result.get('timing_ok') is False:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
