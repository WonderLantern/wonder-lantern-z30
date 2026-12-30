# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""AF shadow log (docs/af-shadow-log.md): run modules/af_shadow_log after three stock AF functions.

Research, card builds only (tools/build_af_shadow_log.py). Each site's first 12 bytes hold no call;
they move into a stub that runs the stock code to its end, logs, and returns what it returned.
"""
import subprocess
import tempfile
from pathlib import Path

from ...assembly import assemble, constant as c, invoke as n, jump

SELECT, SELECT_STOCK = 0x101AC8F6, bytes.fromhex('2de9f04f' '0d46' '7b49' '0446' '8068')
SELECT_GLOBAL = 0xC1885208                     # what its ldr r1, [pc, #0x1ec] loads
DECIDE, DECIDE_STOCK = 0x101B0E32, bytes.fromhex('2de9f047' 'd8b0' '1546' '0f46' '0446')
TRACK, TRACK_STOCK = 0x100AC81C, bytes.fromhex('a0f11003' 'cde90010' '1a1f' '1431')
MATCHER, TRACK_CALL, TRACK_INIT = 0x1019A3E2, bytes.fromhex('3038' 'edf0dafd'), 0xC18DCCD8
STATE_BYTES = 64


def compile_code(root):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'log.bin'
        subprocess.run(['sh', (Path(root) / 'modules' / 'af_shadow_log' / 'build.sh').as_posix(), out.as_posix()], check=True)
        code = out.read_bytes()
    return code + bytes(-len(code) % 4)


def add(plan, code):
    if not plan.card:
        raise ValueError('The AF shadow log exists only as an SD card build')
    if (plan.image.words(SELECT + 10 + 0x1EC, 1) != (SELECT_GLOBAL,)
            or plan.image.read(TRACK + 12, 6) != TRACK_CALL):
        raise ValueError('Unexpected stock AF code')
    plan.alloc(bytes(-plan.address % 8))
    payload = plan.alloc(code)
    state = plan.alloc(bytes(STATE_BYTES))
    # With the jump confirm (photo/af_jump_confirm.py) in the build, its state is logged too.
    confirm = getattr(plan, 'jumpcf_get', None)
    note = f"{n(confirm)} {c('r1', state)} str r0, [r1, #56];" if confirm else ''
    # r0 what stock returned: kept in r4, passed as the last argument.
    log = lambda kind, a: f"mov r4, r0; mov r3, r0; {a} movs r0, #{kind}; {c('r1', state)} {n(payload)} mov r0, r4;"
    codes = dict(
        select=f'''push {{r4, r5, r6, lr}}; bl stock; {log(1, 'movs r2, #0;')} pop {{r4, r5, r6, pc}};
            stock: push.w {{r4, r5, r6, r7, r8, sb, sl, fp, lr}}; mov r5, r1; {c('r1', SELECT_GLOBAL)}
            mov r4, r0; ldr r0, [r0, #8]; {c('r12', (SELECT + 12) | 1)} bx r12;''',
        decide=f'''push {{r4, r5, r6, lr}}; mov r6, r2; bl stock; mov r5, r0; {note} mov r0, r5; {log(2, 'mov r2, r6;')} pop {{r4, r5, r6, pc}};
            stock: push.w {{r4, r5, r6, r7, r8, sb, sl, lr}}; sub sp, #0x160; mov r5, r2; mov r7, r1; mov r4, r0;
            {c('r12', (DECIDE + 12) | 1)} bx r12;''',
        # As features/photo/track_recover.py: r6 is saved by the step and not yet in use.
        track=f'''sub.w r3, r0, #0x10; strd r1, r0, [sp]; subs r2, r3, #4; adds r1, #0x14; subs r0, #0x30;
            {c('r6', TRACK_INIT)} ldrb r6, [r6]; {n(MATCHER)}
            mov r3, r0; mov r2, r6; movs r0, #3; {c('r1', state)} {n(payload)}
            {c('r12', (TRACK + 18) | 1)} bx r12;''',
        load=f"push {{r4, lr}}; movs r0, #0; {c('r1', state)} {n(payload)} movs r0, #1; pop {{r4, pc}};")
    f = {name: plan.alloc(bytes(128)) for name in codes}
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], 128))
    for name, site, stock in (('select', SELECT, SELECT_STOCK), ('decide', DECIDE, DECIDE_STOCK), ('track', TRACK, TRACK_STOCK)):
        plan.edit(site, jump(site, f[name], 12), f'AF shadow log: {name}', stock)
    plan.on_load(f['load'])
    plan.features['af_shadow_log'] = dict(state=state, payload=hex(payload), payload_bytes=len(code),
                                          functions={k: hex(v) for k, v in f.items()}, camera_verified=False)
