# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Observe stock C1.20 display state during assisted QEMU startup. No GR1 writes."""
import argparse
import json
from pathlib import Path
import sys
import time


def snapshot(remote, label):
    def read(addr, size=4):
        return int.from_bytes(remote.memory(addr, size), 'little')

    def register(addr):
        try:
            return hex(read(addr))
        except ValueError as error:
            return str(error)

    ctx = read(0xC180818C)
    return dict(stage=label, clock=read(0xC18EB098), phase=read(0xC181F6FC, 1),
                display_context=hex(ctx), driver=remote.memory(ctx, 20).hex() if ctx else None,
                event_callbacks=[hex(read(0xC1807EC0 + i*4)) for i in range(3)],
                workspace=hex(read(0xC18081A4)), channels=list(remote.memory(0xC1D611C8,3)),
                output=read(0xC1808170, 1), cap=read(0xC18A6811, 1), lv=read(0xC18A6813, 1),
                view=read(0xC18292AC, 1), state=read(0xC1D611CA, 1),
                pool=read(0xC1D616A1, 1), pools=list(remote.memory(0xC1D6169F,6)),
                slots=[hex(read(0xC1D5725C + i*4)) for i in range(3)],
                gr1_descriptors=dict(pending=read(0xC1D572C4), submitted=read(0xC1D572D8),
                                     current=read(0xC1D572E4), submitted_flag=read(0xC1D572FC),
                                     current_flag=read(0xC1D57308)),
                request=read(0xC1D613D4, 1), applied=read(0xC1D613D5, 1),
                order=list(remote.memory(0xC1D613C4, 4)),
                registers={hex(a): register(a) for a in (
                    0x20144110, 0x20145210, 0x20145214, 0x20145480, 0x20146110,
                    0x20146440, 0x201464C0, 0x20147110, 0x20147200,
                    0x20147440, 0x201474C0, 0x201475C0)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qemu_root', type=Path)
    parser.add_argument('--movie', action='store_true')
    parser.add_argument('--irq', action='store_true', help='trace three LCD interrupt intervals')
    args = parser.parse_args()
    if args.movie and args.irq:
        parser.error('Use --irq in the live-view UI run, separately from --movie')
    sys.path.insert(0, str(args.qemu_root.resolve() / 'tools'))
    from display_session import Session
    from liveview_session import (DEVICE_ENV, start, refresh, load_movie_selector_fixture,
                                  run_movie_reevaluation, start_capture_fixture, run_capture_stop_action)

    out = Path('output', 'gr1-observe-' + str(time.time_ns())).resolve()
    if args.movie:
        from movie_start import DEVICE_ENV
    session = Session(str(out), device_env=DEVICE_ENV, fresh=True)
    print(out, flush=True)
    try:
        with (out / 'samples.jsonl').open('w') as log:
            def sample(stage):
                row = snapshot(session.remote, stage)
                print(json.dumps(row), file=log, flush=True)
                print(stage, row['clock'], row['state'], row['order'], row['lv'], flush=True)

            if args.movie:
                session.run_to(0x100531bc, 120)
                load_movie_selector_fixture(session)
                session.run_for(2)
                start_capture_fixture(session)
                sample('start-lv')
                run_movie_reevaluation(session)
                sample('movie-selector-fixture')
                run_capture_stop_action(session)
                session.run_for(2)
                sample('end-lv')
            else:
                start(session)
                sample('live')
                refresh(session)
                session.run_for(1)
                sample('refresh')
                if args.irq:
                    # Stop at the acknowledgement, after reading the cause.
                    # The worker may process a previous message on the other CPU.
                    def capture(remote, regs):
                        if int(regs['r15'], 16) == 0x102808AC:
                            return dict(message=remote.memory(int(regs['r0'], 16)+16, 8).hex())
                        return {}

                    for _ in range(3):
                        session.run_to(0x10288096)
                        cause = int(session.remote.registers()['r1'], 16)
                        session.run_to(0x10288092, observe=(0x1029F164, 0x1029F108, 0x10282A78,
                                       0x102808AC, 0x10283DE4, 0x1027F9FA, 0x1028855C, 0x102898A2),
                                       capture=capture)
                        observed = session.audit[-1]['observations']
                        interval = dict(cause=hex(cause), events=[
                            (i['pc'], i['registers']['r14'], i['registers']['r1'], i.get('message'))
                            for i in observed])
                        with (out / 'irq.jsonl').open('a') as events:
                            print(json.dumps(interval), file=events)
                        print(hex(cause), [i['pc'] for i in observed], flush=True)
                        session.write_audit()
                for stage, fn, argv in [('menu', 0x102355EE, [0xC182E688, 1]),
                                        ('enter', 0x103CE96E, [0x27E]),
                                        ('back', 0x103CE96E, [0x255])]:
                    session.input(fn, argv)
                    session.run_for(1)
                    sample(stage)
    finally:
        session.close()


if __name__ == '__main__':
    main()
