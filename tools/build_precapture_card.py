# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a Z30 C 1.20 card WL.PATCH with the opt-in pre-capture.

Built through the normal card pipeline (build.py build(precapture_jpeg=...), card.write_kit)
with the 8th menu tab and, by default, every full feature. The extension menu gets the row
Photo > Pre-capture (OFF / 3 frames / 5 frames), saved in Z30/WL.CFG. While it is on, an
event trace is kept, saved as A:\\WL_PRE.TRC after a press, and readable over USB by
tools/precapture_trace.py with the read-only PTP operation 0x9FF1 (every other opcode goes on
to the resident EG's own hook, so z30_ptp_xfer.py push/pull keep working).
See docs/jpeg-precapture-queue.md.

RESIDENT_DIR holds the flashed resident EG209020.BIN + .json (any device kit folder);
they are copied into OUTDIR, as card.write_kit --patch-only expects.

  python tools/build_precapture_card.py --source Z_30_0120.bin --resident-dir build/kit-type-a-refresh --output build/kit-pre-jpeg16
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

# Queue control block, 8-byte draw state, media word (+16392), then the
# measure-mode trace at +16400: 16-byte header + 1024 entries of 32 bytes.
TRACE_OFFSET, TRACE_BYTES = 16400, 16 + 1024 * 32
STATE_SIZE = TRACE_OFFSET + TRACE_BYTES


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--build-tag', default='pre-jpeg18')
    p.add_argument('--preset', nargs='+', default=['full'])
    a = p.parse_args()
    from z30_extensions import card
    from build_card import print_kit
    from build_cmos_window_card import resident_ptp_hook
    from z30_extensions.features.research.ptp_read import add as add_ptp_read
    from precapture_queue_lab import add_hooks, compile_queue
    if a.output.exists():
        p.error('Choose a new output folder')
    compiled = compile_queue()
    a.output.mkdir(parents=True)
    for name in (card.RESIDENT_NAME, card.REPORT_NAME):
        shutil.copyfile(a.resident_dir / name, a.output / name)
    resident = card.load_resident(a.output / card.RESIDENT_NAME, a.output / card.REPORT_NAME)
    fallback = resident_ptp_hook(resident)

    def install(plan):
        state = plan.alloc(bytes(STATE_SIZE))
        functions = add_hooks(plan, compiled, state)
        plan.features['jpeg_controller'] = dict(state=state, media=state + 16392, functions=functions,
                                                trace=state + TRACE_OFFSET, trace_bytes=TRACE_BYTES)
        add_ptp_read(plan, fallback=fallback)

    stock_build, seen = card.build, {}

    def build(*args, **kwargs):
        plan, report = stock_build(*args, precapture_jpeg=install, **kwargs)
        seen[kwargs.get('tail_base')] = plan.features
        return plan, report

    card.build = build
    kit = card.write_kit(a.source, a.preset, a.output, patch_only=True, menu_tab=True,
                         build_tag=a.build_tag)
    features = seen[card.LINK_BASE]
    info = dict(camera_verified=False, revision=compiled['revision'], link_base=hex(card.LINK_BASE),
                ptp_fallback=hex(fallback),
                **{k: v for k, v in features.items() if k.startswith(('jpeg_', 'precapture_'))})
    (a.output / 'pre-jpeg-report.json').write_text(json.dumps(info, indent=2, default=str) + '\n',
                                                   encoding='utf-8')
    print_kit(kit, a.preset)


if __name__ == '__main__':
    main()
