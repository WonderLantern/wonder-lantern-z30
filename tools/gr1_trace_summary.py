# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Validate bounded gr1_timing traces. Do not infer DMA completion from queue depth."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median


def check(ok, why):
    if not ok:
        raise ValueError(why)


def summarize(rows):
    check(rows and len(rows) % 3 == 0, 'incomplete sample')
    check(all(a['tick'] < b['tick'] for a,b in zip(rows, rows[1:])), 'ambiguous timestamps')
    groups = list(zip(rows[::3], rows[1::3], rows[2::3]))
    events, submits, returns = Counter(), Counter(), Counter()
    delays, durations = [], []
    changes = 0
    for i, (irq, entry, exit_) in enumerate(groups):
        check([r['kind'] for r in (irq, entry, exit_)] == ['irq','entry','exit'],
              f'unpaired interrupt at {i}')
        event = entry['event']
        check(event == exit_['event'] == {'0x10000':2, '0x110000':6}.get(irq['status']),
              f'unexpected IRQ/event at {i}')
        events[event] += 1
        delays.append(entry['tick']-irq['tick'])
        durations.append(exit_['tick']-entry['tick'])
        pending = entry['gr0_next']
        submitted = entry['gr0_submitted']
        if pending:
            submits[event] += 1
            check(exit_['gr0_submitted'] == pending and not exit_['gr0_next'],
                  f'GR0 submission mismatch at {i}')
            if i+1 < len(groups):
                check(groups[i+1][1]['gr0_submitted'] == pending, 'lost submission')
            if 'gr0_color' in entry:
                for field in ('gr0_color','gr0_alpha0'):
                    check(entry[field] != exit_[field], f'unchanged {field}')
                    if i+1 < len(groups):
                        check(all(r[field] == exit_[field] for r in groups[i+1][1:]),
                              f'address changed again at {i+1}')
                changes += 1
        if submitted:
            check(exit_['gr0_current'] == submitted != entry['gr0_current'],
                  f'GR0 promotion mismatch at {i}')
            if exit_['gr0_queue'] == entry['gr0_queue']+1:
                returns[event] += 1
    def bounds(values):
        return [min(values), median(values), max(values)]
    samples = [r for r in rows if r['kind'] != 'irq']
    keys = ('gate','gr1_queue','gr1_current','gr1_next','gr1_submitted','gr1_upper',
            'gr1_registered','gr1_mask','gr1_status','gr1_format','gr1_canvas',
            'priority','size5','position5','stride5','alpha_stride5')
    return dict(events=events, gr0_submissions=submits, gr0_promotions_with_queue_increment=returns,
                gr0_address_pair_changes=changes, irq_to_task_ticks=bounds(delays),
                task_ticks=bounds(durations),
                observed={k:sorted({hex(r[k]) for r in samples}) for k in keys if k in samples[0]})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', type=Path, nargs='+')
    for path in parser.parse_args().paths:
        print(path.name, json.dumps(summarize(json.loads(path.read_text(encoding='utf8')))))
