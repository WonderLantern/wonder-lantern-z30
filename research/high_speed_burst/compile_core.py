# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compile only the pinned C sources, without invoking any script from the kit."""

import argparse
import hashlib
import json
import subprocess
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT_SHA = '5a365fcb9f19669f0b23d4d7359b3d2cc107b2cb84685a202bc609238829204b'
HEADERS = ('jpeg_fifo.h', 'stream/controller.h', 'phase_witness.h', 'preview/bridge.h', 'preview/frame.h')
PROFILES = {'C20': (7348, 96, 0x26122921), 'C30': (4898, 46, 0x26122936)}
FLAGS = (
    '-mcpu=cortex-a7 -mthumb -mfloat-abi=soft -Os -fpie -ffreestanding -fno-builtin '
    '-fno-unwind-tables -fno-asynchronous-unwind-tables -nostdlib -Wall -Wextra -Werror'
).split()


def check(ok, what):
    if not ok:
        raise ValueError(what)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_kit(path):
    with path.open('rb') as f:
        check(digest(f.read()) == KIT_SHA, 'Expected the exact Z30_C20_C30_DevKit_v89.zip')
        f.seek(0)
        with zipfile.ZipFile(f) as z:
            return {
                p: z.read(p)
                for p in ('src/patch.c', *('src/' + h for h in HEADERS), 'bin/WL.PATCH', 'evidence/C3B015.BIN')
            }


def replace(text, old, new):
    check(text.count(old) == 1, 'Source anchor mismatch: ' + old[:60])
    return text.replace(old, new)


def adapt(text, name, *, dual=False):
    _, limit, build = PROFILES[name]
    text = replace(text, '0x2612287eu', f'{build:#x}u')
    text = replace(text, '#define DEFAULT_MAX_FRAMES BURST_LIMIT', f'#define SHOT_LIMIT {limit}u')
    text = replace(text, 'static int burst_allocate(', '#include "policy.h"\n\nstatic int burst_allocate(')
    text = replace(
        text,
        's->max_frames && s->max_frames < BURST_LIMIT ? s->max_frames : BURST_LIMIT',
        'limited_frames(s->max_frames)',
    )
    text = replace(text, 'if (arg1) s->max_frames = arg1;', 'if (arg1) s->max_frames = limited_frames(arg1);')
    # The v89 assembly logs IRQ rings only with session!=0 or physical SW bits.
    # A PTP capture has no half-press. Start its trace only once we own the
    # ticket and RAW allocation. The next arm resets session in menu_action.
    text = replace(
        text,
        '    frame_state(s, TWOF_ALLOCATED, 0u);',
        """    frame_state(s, TWOF_ALLOCATED, 0u);
    if (s->shutter_mode == 1u && !s->session) STORE(s->session, 1u);""",
    )
    # Never take the mid-handoff shortcut with a reserved YC slot or a pending file.
    i = text.index(
        '            if (!LOAD(s->returned) && LOAD(s->off_done) && *ADDR_EVF_Q0) {',
        text.index('        if (take_m) {'),
    )
    j = text.index('            if (LOAD(s->view_busy)', i)
    k = text.index('            int mok = run_mipu_job', j)
    text = (
        text[:i]
        + text[j:k]
        + """            if (LOAD(s->pipe_abort)) break;
            if (!LOAD(s->returned) && LOAD(s->off_done) && *ADDR_EVF_Q0) {
                spin_lock(&s->ctl_lock);
                defer_unsubmitted(&s->ctl, &cm);
                unlock(&s->ctl_lock);
                continue;
            }
"""
        + text[k:]
    )
    # Do not free the IPU input on timeout, even during a concurrent handoff.
    text = replace(
        text,
        '    view_disarm(s);\n    for (unsigned i',
        """    view_disarm(s);
    if (LOAD(s->unsafe_engine)) return;
    for (unsigned i""",
    )
    if name == 'C30' or dual:
        # ARM checks a full batch of filenames. A second scan at SAVED
        # kept the worker busy and advanced the hint twice for each press.
        i = text.index('    if (!LOAD(s->pre_batch_ok)) {', text.index('else if (s->status == ST_SAVED) set_phase'))
        j = text.index('    STORE(s->wake, 0u);', i)
        check(text[i:j].count('find_free_batch_slot_from(') == 1, 'Unexpected post-save scan')
        text = text[:i] + text[j:]
        # Invalidate an unused reservation from a previously cancelled ARM.
        text = replace(
            text,
            '                unsigned pbi = 0u;',
            '                STORE(s->pre_batch_ok, 0u);\n                unsigned pbi = 0u;',
        )
        # C3B009: holding H+ across the handoff started another OEM exposure
        # with 19 unprocessed frames. H+ now requires the linked drive guard.
        # S drives just one stock capture without that guard. Check
        # again at ALLOC so a dial/menu change after ARM can't bypass this.
        # ALLOC preceded the physical full-press event by 14.685 ms. Accept
        # half-press here. burst_stream still checks full press per frame.
        text = replace(
            text,
            '    U ticket = 1u;\n    if (!__atomic_compare_exchange_n(&s->ticket, &ticket, 2u,',
            """    U drive = word(0xc2525574u, 0);
    if (drive && !(drive == 1u && word(0xc2525578u, 0) == 2u)) return;
    if (word(0xc2525dbcu, 0) != 1u) return;
    if (!s->shutter_mode && !(word(SW, 0) & 0x80000000u)) return;
    U ticket = 1u;
    if (!__atomic_compare_exchange_n(&s->ticket, &ticket, 2u,""",
        )
        # Latch the optional USB control run at ARM, before handing out any
        # commands. Never change scheduling policy while a job is in flight.
        text = replace(
            text,
            '        memset(&s->ctl, 0, sizeof(s->ctl));',
            """        memset(&s->ctl, 0, sizeof(s->ctl));
        s->ctl.serial_tail = (LOAD(s->test_flags) >> 11) & 1u;""",
        )
        # One SD owner, after a successful close. cross[3] was unused in v89.
        # Count every JPEG, including those beyond the 26 detailed records.
        text = replace(
            text,
            '    ++s->log.frames_done;',
            """    ++s->log.frames_done;
    U *totals = s->log.cross[3];
    totals[0] += o_t;
    totals[1] += w_t;
    totals[2] += c_t;
    totals[3] = 2u - s->ctl.serial_tail;""",
        )
        # Skip two small foreground progress files in fast mode. Error
        # snapshots, EVF handoff and the final CRC record remain enabled.
        text = replace(text, 'if ((i==0u || i==7u)', 'if (s->ctl.serial_tail && (i==0u || i==7u)')
        text = replace(text, 'f->ring_occ=1u;', 'f->ring_occ=i+1u-LOAD(s->ctl.j);')
        # Replace the two manual EVF debug overrides with an automatic,
        # batch-scoped rebuild. Keep the fixed v89 state and code addresses.
        for cmd in (6, 10):
            i = text.index(f'    if (cmd == {cmd}u) {{', text.index('U usb_cmd('))
            j = text.index(f'    if (cmd == {cmd + 1}u) {{', i)
            text = text[:i] + text[j:]
        update = '__attribute__((used,noinline)) U hook_evf_update('
        text = replace(text, update, '#include "finder.h"\n' + update)
        text = replace(
            text,
            '    U ret=EVF_UPDATE(ctx_idx,evf_state);',
            """    if (observe && LOAD(s->evf_reinit_frames)==LV_REQUEST) lv_update(s,evf_state);
    U ret=EVF_UPDATE(ctx_idx,evf_state);""",
        )
        text = replace(
            text,
            '    STORE(s->evf_reinit_frames,0u);\n    U *bridge=',
            '    lv_finish(s);\n    STORE(s->evf_reinit_frames,0u);\n    U *bridge=',
        )
        text = replace(
            text,
            '        s->early_evf=s->evf_valid=',
            """        s->hook_d_rebuilt=s->hook_d_recfg_done=s->hook_d_recfg_ret=s->hook_d_recfg_wait=s->evf_peak=0u;
        s->early_evf=s->evf_valid=""",
        )
    if dual:
        from dual_core import upgrade

        return upgrade(text, name)
    return text


def prepare(kit, folder, name, *, dual=False):
    folder.mkdir(parents=True, exist_ok=True)
    for h in HEADERS:
        dest = folder / h
        dest.parent.mkdir(exist_ok=True)
        text = kit['src/' + h].decode().replace('\r\n', '\n')
        if name in PROFILES and h == 'stream/controller.h':
            text = replace(text, '#define Q20 7348u', f'#define Q20 {PROFILES[name][0]}u')
        if (dual or name in ('C30', 'model')) and h == 'stream/controller.h':
            # Reuse a reserved control word. Keep both the JPEG slot lease
            # and can_finish_yc() in force when one more Q1 job is issued.
            text = replace(text, 'tail_dst, moves;', 'tail_dst, serial_tail;')
            text = replace(
                text,
                's->mode!=SUSTAIN || s->m-s->j<TAIL_SLOTS',
                's->mode!=SUSTAIN || !s->serial_tail || s->m==s->j',
            )
        if name in PROFILES and h == 'preview/bridge.h':
            if dual:
                from dual_core import preview

                text = preview(text)
            text = replace(
                text,
                '    U done = LOAD(s->ipu_done);',
                '    U done = LOAD(s->ipu_done);\n    if (!done) preview_unconfirmed(s);',
            )
        dest.write_text(text, encoding='utf-8', newline='\n')
    if name in PROFILES:
        code = adapt(kit['src/patch.c'].decode().replace('\r\n', '\n'), name, dual=dual)
        (folder / 'patch.c').write_text(code, encoding='utf-8', newline='\n')


def compile_arm(folder, name):
    folder = folder.resolve()
    is_model = name == 'model'
    src = HERE / 'replay.c' if is_model else folder / 'patch.c'
    entry = 'replay' if is_model else 'observer_action'

    def tool(command, *args):
        return subprocess.check_output(['arm-none-eabi-' + command, *args], cwd=folder, text=True)

    tool(
        'gcc',
        *FLAGS,
        '-I',
        folder,
        '-I',
        HERE,
        '-Wl,--emit-relocs,-e,' + entry,
        '-T',
        HERE / 'core.ld',
        src,
        '-o',
        'core.elf',
    )
    rel = tool('readelf', '-rW', 'core.elf')
    kinds = sorted({word for word in rel.split() if word.startswith('R_ARM_')})
    check(
        set(kinds) <= {'R_ARM_THM_CALL', 'R_ARM_THM_JUMP24', 'R_ARM_REL32', 'R_ARM_THM_JUMP19'},
        f'Check unexpected relocations: {kinds}',
    )
    tool('objcopy', '-O', 'binary', 'core.elf', 'core.code')
    symbols = {}
    for line in tool('nm', '-n', 'core.elf').splitlines():
        # GNU ld may insert unnamed local Thumb branch veneers.
        fields = line.split()
        if len(fields) == 2 and fields[1] == 't':
            continue
        a, kind, symbol = fields
        check(is_model or kind in 'tTrR', 'Core must have no mutable static data: ' + line)
        symbols[symbol] = int(a, 16)
    code = (folder / 'core.code').read_bytes()
    info = dict(
        compiler=tool('gcc', '-dumpfullversion').strip(),
        sha256=digest(code),
        size=len(code),
        kinds=kinds,
        symbols=symbols,
    )
    (folder / 'link.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    print(name, info['size'], info['sha256'], kinds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('zip', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    kit = read_kit(args.zip)
    for name in ('model', *PROFILES):
        folder = args.out / name
        prepare(kit, folder, name)
        compile_arm(folder, name)


if __name__ == '__main__':
    main()
