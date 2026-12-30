# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check a GR1 marker timeline without treating address readback as DMA completion."""
import argparse
from collections import Counter
import json
from pathlib import Path


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def analyze(data):
    rows = data['rows']
    region = data.get('region', 1)
    bit = 1 << region
    sweep = data.get('sweep', False)
    base = data['base']
    records = data['records']
    tasks = [row for row in rows if row['kind'] != 'irq']
    check(len(tasks)==256 and len(records)==128, 'incomplete task capture')
    check(all(a['tick'] < b['tick'] for a,b in zip(tasks,tasks[1:])), 'unordered task records')
    pairs = list(zip(tasks[::2], tasks[1::2]))
    initial = tasks[0]['gr1_mask']
    check(initial in (1,32), 'unexpected initial mask')
    changes = []
    addresses = set()
    recovered = []
    lost = None
    rectangle = data.get("protection") == "rectangle"
    side_by_side = 0
    # Region 5 has the higher index. Count both horizontal orders separately.
    af_left = af_right = 0
    intervals = []
    suppressed = []
    for i, (entry, exit_) in enumerate(pairs):
        check((entry['kind'],exit_['kind']) == ('entry','exit'), 'task boundary')
        check(entry['gate']==exit_['gate']==1, 'unbalanced update gate')
        before, old, index, gate, result, inside, after, mask = records[i]
        check(before == entry['gr1_mask'], 'mask changed inside stock task')
        check((before & ~bit) in (1,32) and (before & ~bit)==(exit_['gr1_mask'] & ~bit),
              f'foreign region changed at {i}')
        if rectangle and 4<=i<112:
            # Word 2 stores the cached origin for rectangular tests only.
            x,y = index & 65535, index >> 16
            check(x<=672 and y<=438, 'unexpected AF origin')
            shared_rows = y < 80 and y+42 > 64
            protected = x < 400 and x+48 > 320 and y < 88 and y+42 > 56
            check((result==0xAF)==protected, f'geometry decision at {i}')
            if not protected and shared_rows:
                side_by_side += 1
                if x+48 <= 328:
                    af_left += 1
                elif x >= 392:
                    af_right += 1
            if protected:
                if not intervals or intervals[-1][1]!=i:
                    intervals.append([i,i+1])
                else:
                    intervals[-1][1]=i+1
        if result == 0xAF:
            check(not (exit_['gr1_mask'] & bit) and 4<=i<112, 'overlay in exclusion band')
            suppressed.append(i)
            continue
        if 4<=i<112 and lost is None:
            if i>4 and i-1 not in suppressed:
                check(old==(records[i-1][6] or records[i-1][1]), f'alpha mismatch at {i}')
                if not before & bit:
                    if mask & bit:
                        recovered.append(i)
                    else:
                        lost = i
            if lost is None:
                phase = (i & 16) if i<80 else (i & 1)
                target = base + (0xC000+(i%32)*1024 if sweep else (0xBC00 if phase else 0xB800))
                check((after or old)==target, f'wrong marker page at {i}')
                addresses.add(target)
        check(bool(exit_['gr1_mask'] & bit)==(4<=i<112 and lost is None), f'mask at {i}')
        if mask:
            check(gate==0 and result==0 and inside==after, 'readback across gate')
            check(mask==exit_['gr1_mask'], f'wrong published mask at {i}')
            changes.append(i)
    for key in ('gr1_color','color5','alpha5','gr1_canvas','priority','gr1_format'):
        check(len({row[key] for row in tasks})==1, f'changed stock field {key}')
    stop = lost if lost is not None else 112
    check(data['state'][0]==2 and bool(changes) and changes[0]==4 and
          (changes[-1]==(stop-1 if lost else stop) or 111 in suppressed),
          'unexpected stop')
    if sweep:
        check(all(data['ready'][(addr-base-0xC000)//1024]==1 for addr in addresses),
              'unpublished page')
        if not suppressed:
            check(data['ready']==[1]*32, 'incomplete atlas')
    retries = data.get('recovery')
    if retries:
        check(0<=retries[1]<=retries[0], 'invalid fast recovery counts')
    for start, end in intervals:
        if end<112:
            check(pairs[end][1]['gr1_mask'] & bit, 'marker not restored after overlap')
    return dict(region=region, protected_intervals=intervals, side_by_side=side_by_side,
                af_left_right=[af_left, af_right] if rectangle else None, retained=data.get('retained'), overlap=data.get('overlap'),
                suppressed_samples=len(suppressed), fast_checks_and_remerges=retries, sweep=sweep, status=Counter(r['gr1_status'] for r in tasks),
                pages=len(addresses), submissions=sum(i<112 for i in changes),
                remerged_at=recovered, lost_at=lost,
                switches=sum(i<112 for i in changes)-1, final_mask=tasks[-1]['gr1_mask'],
                marker_ticks=pairs[stop][1]['tick']-pairs[4][1]['tick'],
                task_stride=8 if sweep else 1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs',nargs='+',type=Path)
    for path in parser.parse_args().logs:
        print(path.name, json.dumps(analyze(json.loads(path.read_text(encoding='utf8')))))
