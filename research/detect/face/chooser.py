# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Does a second look (refine.py) choose better among the boxes the camera already has?

  python research/detect/face/chooser.py RUN CHECK.pt [CHECK.pt ...] [--checks 4 8 24] [--test]
  python research/detect/face/chooser.py RUN CHECK.qat.pt --write [--checks 5 --below 30]      runs/RUN/chooser.bin, for the camera

Places are fusion.py's: stock list, hardware candidates and our detector RUN, from the camera's recordings of
two picture sets. The places stock does not have are ranked by fusion.py's score, the first CHECKS of a frame are
cut out and looked at again, and a second logistic regression joins that score, the check's and the size; places
that are not looked at are not added, but for those larger than --below. Everything is fitted on the first set, in five parts for its own numbers.
Stock's faces always stay. With --test the finished rule, threshold included, goes over the second set, which
must not be used to choose anything.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

import fuse
import fusion as fu
import inject_test as it
import refine as rf
import screen_test as st

HERE = Path(__file__).resolve().parent
SETS = (('inject1', 'raw1.npz'), ('inject2', 'fuse2.npz'))
EXTRA = 10, 25                                          # false alarms more than stock's


class Places:
    def __init__(self, name, record, run):
        folder, out = HERE / 'data' / name, HERE / 'data' / 'results' / record
        self.rows, self.truths, self.stock, _ = fu.gather(folder, out, run)
        raw = np.load(out)['raw']
        results = [[it.parse(r.tobytes()) for r in f] for f in raw]
        images = it.prepare(np.load(folder / 'pictures.npy', mmap_mode='r'), json.loads((folder / 'truth.json').read_text()), results)[0]
        self.frames = np.stack(images)
        self.which = np.repeat(np.arange(len(self.rows)), [len(r) for r in self.rows])
        self.at = np.array([[r[fu.CX] / 16, r[fu.CY] / 16, r[fu.SIZE] / 16] for f in self.rows for r in f])
        self.listed = np.array([r[fu.STOCK] > 0 for f in self.rows for r in f])
        self.base = st.tally(self.stock, self.truths)[0]
        self.false = st.numbers(self.base, -np.inf)[0]

    def first(self, weights):
        return np.array([fu.score(r, weights) / 256 for f in self.rows for r in f])

    def kinds(self, order):
        """1 face, 0 not, -1 unsure for every place, the best by ORDER taken first."""
        out = np.full(len(order), -1)
        for n in range(len(self.truths)):
            i = np.flatnonzero(self.which == n)
            i = i[np.argsort(-order[i], kind='stable')]
            if len(i):
                out[i] = [k for _, k in st.judge([(*self.at[j], order[j]) for j in i], self.truths[n], 1.0)[0]]
        return out

    def tally(self, scores):
        """Per frame (false alarms' scores, found faces' scores, face sizes); stock's are above 1000. Thresholds go on top:
        places are matched best first, so a threshold takes nothing from the ones above it."""
        out = [[] for _ in self.truths]
        for n, at, listed, s in zip(self.which, self.at, self.listed, scores):
            if listed or s > -90:
                out[n].append((*at, s + 2000 * listed))
        return [(np.array([s for s, k in o if k == 0]), found, sides)
                for o, found, sides in (st.judge(d, t, 1.0) for d, t in zip(out, self.truths))]

    def looked(self, scores, checks, below):
        """The CHECKS best places of each frame that stock does not have and that are smaller than BELOW pixels."""
        s, out = np.where(self.listed, -np.inf, scores), np.zeros(len(scores), bool)
        for n in range(len(self.truths)):
            i = np.flatnonzero((self.which == n) & ~self.listed & (self.at[:, 2] < below))
            out[i[np.argsort(-s[i], kind='stable')[:checks]]] = True
        return out

    @torch.no_grad()
    def check(self, path, device):
        model, context, _ = rf.load_refine(path, device)
        boxes = np.c_[self.at[:, :2] - self.at[:, 2:] / 2, self.at[:, :2] + self.at[:, 2:] / 2]
        logit, _ = rf.second_look(model, context, torch.from_numpy(self.frames).to(device).float(), torch.from_numpy(self.which).to(device),
                                  torch.from_numpy(boxes).to(device).float())
        return logit.cpu().numpy().astype(float)


def counted(rows, level):
    """(false alarms, found) of every frame."""
    return np.array([(np.sum(f > level), np.sum(np.asarray(g) > level)) for f, g, _ in rows])


def line(name, now, base):
    """NOW, BASE: (rows, threshold)."""
    f, got, of, parts = st.numbers(*now)
    a, b, faces = counted(*now), counted(*base), np.array([len(r[2]) for r in now[0]])
    k = np.random.default_rng(0).integers(0, len(faces), (1000, len(faces)))
    gain = (a[k, 1].sum(1) - b[k, 1].sum(1)) / faces[k].sum(1)
    print(f'{name:56} {f:3} false  {got / of:.1%}  ' + '/'.join(f'{a / max(b, 1):.0%}' for a, b in parts)
          + '   {:+.1%} to {:+.1%}'.format(*np.percentile(gain, (2.5, 97.5))), flush=True)


def write(run, check, looks, below, sets, fold, above=None):
    """The rule in the camera's whole numbers (fusion.py), fitted on the first set; how it does on both."""
    model, context, _ = rf.load_refine(check, 'cuda' if torch.cuda.is_available() else 'cpu')
    fused = fu.unpack((fu.RUNS / run / 'fusion.bin').read_bytes())
    chooser = dict(looks=looks, below=round(below * 16), context=round(context * 4096))

    def looked(s, weights_of):
        firsts = [[fu.score(r, weights_of(n)) for r in rows] for n, rows in enumerate(s.rows)]
        asked = [fu.due(rows, f, chooser) for rows, f in zip(s.rows, firsts)]
        cuts = [fu.cut(s.frames[n], *s.rows[n][i][:3], chooser['context']) for n, a in enumerate(asked) for i in a]
        got = iter(fu.look(cuts, model))
        return firsts, [{i: next(got) for i in a} for a in asked]

    def table(s, firsts, answers):
        kind = s.kinds(np.array([f / 256 for v in firsts for f in v]) + 1000 * s.listed)
        at = np.cumsum([0] + [len(r) for r in s.rows])
        rows = [(n, i, firsts[n][i], v, fu.log2(s.rows[n][i][fu.SIZE]), kind[at[n] + i]) for n, a in enumerate(answers) for i, v in a.items()]
        return np.array([r for r in rows if r[5] >= 0])

    def rule(t):
        f = fuse.fit(t[:, 2:5] / 256, t[:, 5].astype(float))
        zero = f(np.zeros((1, 3)))[0]
        return np.round(np.array([*(f(np.eye(3)) - zero), zero]) * 4096).astype(int).tolist()

    def flat(s, firsts, answers, weights_of):
        return np.array([v / 256 for n, r in enumerate(s.rows) for v in fu.second(r, firsts[n], answers[n], dict(chooser, weights=weights_of(n)))])
    one = sets[0]
    parts = [fu.fit(one.rows, one.truths, np.flatnonzero(fold != k)) for k in range(5)]
    firsts, answers = looked(one, lambda n: parts[fold[n]])
    t = table(one, firsts, answers)
    rules = [rule(t[fold[t[:, 0]] != k]) for k in range(5)]
    rows = one.tally(flat(one, firsts, answers, lambda n: rules[fold[n]]))
    level = st.level_for(rows, one.false + fu.EXTRA)
    line(f'{SETS[0][0]} in whole numbers, above {level:.2f}', (rows, level), (one.base, -np.inf))
    firsts, answers = looked(one, lambda n: fused['weights'])
    chooser.update(threshold=round((above or level) * 256), weights=rule(table(one, firsts, answers)))
    for name, s in zip(SETS[1:], sets[1:]):
        firsts, answers = looked(s, lambda n: fused['weights'])
        line(f'{name[0]} in whole numbers', (s.tally(flat(s, firsts, answers, lambda n: chooser['weights'])), chooser['threshold'] / 256), (s.base, -np.inf))
    path = fu.RUNS / run / 'chooser.bin'
    path.write_bytes(fu.pack_chooser(**chooser, network=Path(str(check).replace('.qat.pt', '.qnn')).read_bytes()))
    print(f'{path}: {path.stat().st_size} bytes, {chooser}')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('run')
    p.add_argument('check', type=Path, nargs='*')
    p.add_argument('--checks', type=int, nargs='+', default=[4, 8, 24])
    p.add_argument('--below', type=float, nargs='+', default=[999], help='larger places keep the first score')
    p.add_argument('--above', type=float, help='with --write: this threshold instead of the one from the first set')
    p.add_argument('--write', action='store_true', help='make the first CHECK with the first --checks and --below ready for the camera')
    p.add_argument('--test', action='store_true')
    a = p.parse_args()
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    sets = [Places(*s, a.run) for s in SETS[:1 + (a.test or a.write)]]
    fold = np.random.default_rng(0).permutation(len(sets[0].rows)) % 5

    if a.write:
        return write(a.run, a.check[0], a.checks[0], a.below[0], sets, fold, a.above)

    def first_scores():
        """fusion.py's scores: of the first set in five parts, of the second from the whole first."""
        one, own = sets[0], np.zeros(len(sets[0].at))
        for k in range(5):
            s = one.first(fu.fit(one.rows, one.truths, np.flatnonzero(fold != k)))
            own[fold[one.which] == k] = s[fold[one.which] == k]
        return [own] + [s.first(fu.fit(one.rows, one.truths)) for s in sets[1:]]
    firsts = first_scores()

    def judge(name, scores):
        """The threshold comes from the first set; with --test the second one's numbers follow."""
        rows = [s.tally(v) for s, v in zip(sets, scores)]
        for extra in EXTRA:
            level = st.level_for(rows[0], sets[0].false + extra)
            for number, r in enumerate(rows):
                reference.setdefault((number, extra), (r, level))
                line(f'{SETS[number][0]} {name}, above {level:.2f}', (r, level), reference[number, extra])
    reference = {}
    for number, s in enumerate(sets):
        line(f'{SETS[number][0]} stock', (s.base, -np.inf), (s.base, -np.inf))
    print('gains are against fusion alone')
    judge('fusion alone', firsts)
    kind = sets[0].kinds(firsts[0] + 1000 * sets[0].listed)
    for path in a.check:
        second = [s.check(path, device) for s in sets]
        x = [np.c_[f, c, np.log(s.at[:, 2])] for s, f, c in zip(sets, firsts, second)]
        for checks, below in ((c, b) for c in a.checks for b in a.below):
            looked = [s.looked(f, checks, below) for s, f in zip(sets, firsts)]
            use, part = looked[0] & (kind >= 0), fold[sets[0].which]
            scores = [np.where(s.at[:, 2] < below, -99.0, f) for s, f in zip(sets, firsts)]
            for k in range(5):
                rule = fuse.fit(x[0][use & (part != k)], kind[use & (part != k)].astype(float))
                m = looked[0] & (part == k)
                scores[0][m] = rule(x[0][m])
            rule = fuse.fit(x[0][use], kind[use].astype(float))
            for n in range(1, len(sets)):
                scores[n][looked[n]] = rule(x[n][looked[n]])
            judge(f'{path.parent.name}/{path.stem} {checks} looks < {below:g}', scores)


if __name__ == '__main__':
    main()
