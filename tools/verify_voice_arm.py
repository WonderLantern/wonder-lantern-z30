# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30

"""Check ARM scores against NumPy and optionally replay real TinyASR decisions in the JPEG queue."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path

from research.voice.arm_lab import NO_EDGE, ArmVoice, compile_voice
from research.voice.data import LABELS, clips, features, read_pcm
from research.voice.network import classify, scores
from research.voice.recognize import Recognizer
from research.voice.tinyasr import TinyASR


def check_scores(model, compiled, examples):
    arm = ArmVoice(compiled, model.margin)
    for clip in examples:
        pcm = read_pcm(clip.path)
        x = features(pcm)
        expected = (0, (0, 0, 0))
        if x.any():
            logits = scores(x[None], model.layers)
            expected = (int(classify(logits, model.margin)[0]), tuple(map(int, logits[0])))
        got = arm.predict(pcm)
        if got != expected:
            raise AssertionError(f'{clip.path.name}: expected {expected}, got {got}')


@contextmanager
def queue_fixture():
    from tests import test_precapture_queue as q

    if getattr(q.QueueTests, '__unittest_skip__', False):
        raise ValueError(q.QueueTests.__unittest_skip_why__)
    fx = q.QueueTests('test_one')
    try:
        q.QueueTests.setUpClass()
        fx.setUp()
        yield q, fx
    finally:
        fx.doCleanups()
        q.QueueTests.doClassCleanups()


def replay_wav(model, pcm, result):
    compiled = compile_voice(model.layers)
    with queue_fixture() as (q, fx):
        arm = ArmVoice(compiled, model.margin, fx, q.Q, q.EPOCH)
        ready = 5000
        times = {16: -301, 32: -300, 48: -10}
        for ident, tick in times.items():
            fx.frame(ident, ready + tick)
        edge = arm.replay(pcm, LABELS.index(result.asr), ready)
        fx.assertEqual(edge, NO_EDGE if result.consensus == 'ignore' else q.OK)
        if edge == NO_EDGE:
            fx.edge(ready + 1, 0)
        if result.consensus == 'shoot':
            times[64] = 60
            fx.frame(64, ready + 60)
        fx.seal(len(times), now=ready + 100)
        fx.assertEqual(fx.drain(now=ready + 101), q.DONE)
        saved = sorted(times[k] for k in fx.saved)
        fx.assertEqual(saved, [-300, -10, 60] if result.consensus == 'shoot' else [])
        return dict(edge=edge == q.OK, kept_ms=saved, discarded_ms=sorted(times[k] for k in fx.rollback))


def check_queue(model, compiled, examples, runtime):
    cases = {}
    with TinyASR(runtime) as baseline:
        for r in examples:
            if r.split != 'dev' or r.label in cases:
                continue
            pcm = read_pcm(r.path)
            result = model.decide(pcm, baseline)
            if result.consensus == LABELS[r.label] and result.asr == result.consensus:
                cases[r.label] = (pcm, LABELS.index(result.asr), r.path.name)
            if len(cases) == 3:
                break
    if len(cases) != 3:
        raise AssertionError('expected a confirmed development example per label')
    shoot, yes, _ = cases[1]
    cancel, no, _ = cases[2]
    other, ignore, _ = cases[0]
    ready = 5000
    with queue_fixture() as (q, fx):
        arm = ArmVoice(compiled, model.margin, fx, q.Q, q.EPOCH)
        fx.frame(16, ready - 301)
        first = fx.frame(32, ready - 300)
        last = fx.frame(48, ready - 10)
        for opts in (
            dict(epoch=q.EPOCH + 1),
            dict(armed=0),
            dict(armed=2),
            dict(age=46),
            dict(age=-1),
            dict(start=ready - 10),
        ):
            fx.assertEqual(arm.replay(shoot, yes, ready, **opts), NO_EDGE, opts)
        for pcm, peer in ((other, ignore), (shoot, ignore), (shoot, no), (cancel, yes), (shoot, 3)):
            fx.assertEqual(arm.replay(pcm, peer, ready), NO_EDGE)
        fx.assertEqual(arm.replay(shoot, yes, ready, age=45), q.OK)
        fx.assertEqual(arm.replay(shoot, yes, ready), q.BUSY)
        post = fx.frame(64, ready + 60)
        fx.seal(4, now=ready + 100)
        fx.assertEqual(fx.drain(now=ready + 101), q.DONE)
        fx.assertEqual(fx.saved, {32: first, 48: last, 64: post})
        fx.assertEqual(fx.rollback, [16])
        fx.reset_machine()
        arm = ArmVoice(compiled, model.margin, fx, q.Q, q.EPOCH)
        fx.frame(16, ready - 120)
        fx.assertEqual(arm.replay(cancel, no, ready), q.OK)
        fx.assertEqual(arm.replay(shoot, yes, ready + 5), q.BUSY)
        fx.seal(1, now=ready + 100)
        fx.assertEqual(fx.drain(now=ready + 101), q.DONE)
        fx.assertEqual(fx.saved, {})
        fx.assertEqual(fx.rollback, [16])
        fx.reset_machine()
        arm = ArmVoice(compiled, model.margin, fx, q.Q, q.EPOCH)
        before = fx.frame(16, ready - 120)
        fx.edge(ready - 1)
        fx.assertEqual(arm.replay(cancel, no, ready), q.BUSY)
        after = fx.frame(32, ready + 60)
        fx.seal(2, now=ready + 100)
        fx.assertEqual(fx.drain(now=ready + 101), q.DONE)
        fx.assertEqual(fx.saved, {16: before, 32: after})
    return {LABELS[i]: v[2] for i, v in cases.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--corpus', type=Path, required=True)
    parser.add_argument('--gcc', action='store_true')
    parser.add_argument('--tinyasr', type=Path, help='also run the C 1.20 queue fixture using this TinyASR runtime')
    args = parser.parse_args()
    model = Recognizer(args.model)
    compiled = compile_voice(model.layers, args.gcc)
    data = clips(args.corpus)
    test = [c for c in data if c.split == 'test']
    if {r.label for r in test} != {0, 1, 2}:
        parser.error('expected both commands and negative examples in the test split')
    check_scores(model, compiled, test)
    result = dict(compiler=compiled[2], text_bytes=len(compiled[0]), scores_matched=len(test))
    if args.tinyasr:
        result['queue_examples'] = check_queue(model, compiled, data, args.tinyasr)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
