# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Relink an exact v89 shell and verify its ABI. No firmware is bundled here."""

import json
import struct
import sys
from dataclasses import replace
from pathlib import Path

from compile_core import PROFILES, check, digest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from z30_extensions import card
from z30_extensions.features.card import loader
from test_card_loader import Camera, FULL_POOL_SIZE

RESIDENT = 0x6926A9DF
CORE, READY, ACTIVE = 0x4808, 0xF7C0, 0xF7C4
PERIOD_IMM = 0x13376  # 0x1013B60E conditional TG source, second compare in its trampoline
# Original Thumb destinations (odd tail offsets). Order is independent of GCC.
# Worker bridges from c30_r2r3_menu.py, task taps and preview callbacks from make.py.
EXPORTS = {
    0xEA81: 'c30_entry',
    0xC2DF: 'c30_worker',
    0xEAA1: 'jpg_entry',
    0xBB35: 'jpeg_worker',
    0xEB49: 'sd_entry',
    0xBB55: 'sd_worker',
    0xEB27: 'view_entry',
    0xEAC5: 'view_worker',
    0xBB75: 'ipu_scale_cb',
    0xEB69: 'observer_action',
    0x9459: 'observer_record',
    0xA695: 'twof_on_alloc_a',
    0xA589: 'twof_dma_program_trace',
    0xB081: 'twof_on_post_a',
    0xAB01: 'twof_run_burst',
    0xAA19: 'twof_defer_normal_stop',
    0xB5E5: 'hook_mipu',
    0xBA4D: 'hook_evf_update',
    0xAFA9: 'after_tg_off',
    0xB873: 'obs_evf_cfg_enter',
    0xB569: 'obs_oem_result',
    0xB3DD: 'obs_display',
    0xC2DD: 'view_service',
    0xB7E1: 'obs_wait_in',
    0xB801: 'obs_wait_out',
    0xB829: 'obs_resume_in',
    0xB84B: 'obs_resume_out',
    0xB8A5: 'obs_evf_cb',
    0xB94D: 'obs_de2a',
    0xF015: 'usb_cmd',
}


def read_core(folder):
    info = json.loads((folder / 'link.json').read_text(encoding='utf-8'))
    code = (folder / 'core.code').read_bytes()
    check(info['sha256'] == digest(code), 'Inconsistent compiler output')
    return code, info['symbols']


def immediate(data, p, opcode):
    h, l = struct.unpack_from('<HH', data, p)
    check(h & 0xFBF0 == opcode and not l & 0x8000, f'Expected MOVW/MOVT at {p:#x}')
    return card._movt_imm(h, l)


def put_immediate(data, p, imm):
    h, l = struct.unpack_from('<HH', data, p)
    check(0 <= imm < 65536, 'Thumb immediate would overflow')
    struct.pack_into('<HH', data, p, *card._set_movt_imm(h, l, imm))


def destination(data, p, kind):
    if kind == card.ABS32:
        return struct.unpack_from('<I', data, p)[0]
    check(kind == card.MOVT and data[p - 1] & 15 == data[p + 3] & 15, 'Unpaired MOVW/MOVT')
    return immediate(data, p - 4, 0xF240) | (immediate(data, p, 0xF2C0) << 16)


def label_menu(tail, name, limit):
    # Only rewrite existing string storage. Keep the translation pointer tables unchanged.
    def label(old, new, enc='utf-16le', count=1):
        old, new = old.encode(enc), new.encode(enc)
        check(len(new) <= len(old), 'Menu field too long')
        hits = [p for p in range(len(tail)) if not CORE <= p < READY and tail.startswith(old, p)]
        check(len(hits) == count, f'Expected {count} matches for {old!r}')
        for p in hits:
            tail[p : p + len(old)] = new.ljust(len(old), b'\0')

    revision = 'R07' if name == 'C30' else 'R02'
    for enc in ['ascii', 'utf-16le']:
        label('C20 V89 L25', f'{name} {revision} L25', enc)
        label('C20 3s Burst', f'C30 S/H+ {limit}F' if name == 'C30' else f'{name} {limit}F JPEG', enc)
        label('60F', f'{limit}F', enc, count=5)
    for old, new in [
        ('C20 V89 预览', f'{name} {revision} 实验'),
        ('C20 V89 預覽', f'{name} {revision} 實驗'),
        ('开启:3秒60张', f'静音S/H+{limit}' if name == 'C30' else f'开启:最多{limit}张'),
        ('開啟:3秒60張', f'靜音S/H+{limit}' if name == 'C30' else f'開啟:最多{limit}張'),
        ('20fps超时', f'{name[1:]}fps超时'),
        ('20fps超時', f'{name[1:]}fps超時'),
    ]:
        label(old, new)
    for unit in ('帧', '幀'):
        label('60' + unit, str(limit) + unit, count=2)


def relink(blob, name, code, symbols):
    check(digest(blob) == '532cd1e24b9f8e183dbdf0a53f7cc0872889f345139a72aaccb84cbe63e9b375', 'Unexpected v89 shell')
    lines, limit, build = PROFILES[name]
    src = card.parse(blob)
    check(src.link_base == card.LINK_BASE and src.resident_id == RESIDENT and len(src.edits) == 59, 'Wrong ABI')
    check(len(code) <= READY - CORE and len(code) % 4 == 0, 'Core exceeds v89 slot')
    check(code.count(struct.pack('<I', build)) > 0, 'Not the requested compiled variant')
    abi = symbols['observer_sustain_layout']
    check(code[abi : abi + 72] == src.tail[READY - 72 : READY], 'Layout differs from v89')
    check(all(not (CORE <= p < READY) for p, _ in src.relocs), 'Unexpected in-core relocation')
    check(all(not (CORE <= p < READY) for p in src.init), 'Unexpected in-core initializer')
    tail = bytearray(src.tail)
    tail[CORE:READY] = code.ljust(READY - CORE, b'\0')
    calls = {}
    for p, kind in src.relocs:
        old = destination(src.tail, p, kind) - src.link_base
        if CORE <= old < READY:
            check(old in EXPORTS and kind == card.MOVT, f'Unmapped entry {old:#x}')
            func = EXPORTS[old]
            offset = CORE + symbols[func]
            check(CORE <= offset < CORE + len(code) and not offset & 1, 'Invalid entry')
            put_immediate(tail, p - 4, offset | 1)
            calls[p] = func
    check(len(calls) == 63 and set(calls.values()) == set(EXPORTS.values()), 'Incomplete bridge map')
    check(immediate(tail, PERIOD_IMM, 0xF240) == 7348, 'Unexpected TG guard')
    put_immediate(tail, PERIOD_IMM, lines)
    label_menu(tail, name, limit)
    pkg = card.parse(card.pack(replace(src, tail=bytes(tail))))
    check(pkg.edits == src.edits and pkg.relocs == src.relocs and pkg.init == src.init, 'Wrapper moved')
    for base in (src.link_base, *card.CHECK_BASES):
        linked = card.relocate(pkg.tail, pkg.relocs, base - pkg.link_base)
        check(linked[CORE : CORE + len(code)] == code, 'Core changed on relocation')
        for p, func in calls.items():
            target = destination(linked, p, card.MOVT)
            check(target == (base + CORE + symbols[func]) | 1, 'Bad relocated bridge: ' + func)
    return pkg, dict(
        bridge_calls=len(calls),
        destinations=len(EXPORTS),
        bases_checked=3,
        entries={k: hex(CORE + symbols[k] + 1) for k in sorted(EXPORTS.values())},
    )


def load_in_unicorn(resident, pkg):
    check(resident.identity == pkg.resident_id == RESIDENT, 'Wrong resident')
    functions = {k: int(v, 16) for k, v in resident.report['features']['card_loader']['functions'].items()}
    cam = Camera(resident.image, functions, {loader.PATH[:-1].decode(): card.pack(pkg)}, pool_size=FULL_POOL_SIZE)
    for _ in range(loader.START):
        check(cam.tick(), 'Resident loader tick failed')
    state = cam.cell()
    base = state & 0xFFFF0000
    log = cam.files[loader.LOG_PATH[:-1].decode()].decode().strip()
    check(state & loader.DONE and (state & ~loader.DONE) >> 8 & 255 == 1 and 'S=01' in log, log)
    check(cam.read_mem(base + READY, 8) == struct.pack('<II', 1, 0), 'Unexpected init or active state')
    for edit in pkg.edits:
        target = card.target_address(edit.address, len(edit.expected))
        data = card.relocate(edit.replacement, edit.relocs, base - pkg.link_base)
        check(cam.read_mem(target, len(data)) == data, f'Loader edit mismatch: {target:#x}')
    linked = card.relocate(pkg.tail, pkg.relocs, base - pkg.link_base)
    check(cam.read_mem(base + CORE, READY - CORE) == linked[CORE:READY], 'Installed core differs')
    return dict(loader=log, edits_checked=len(pkg.edits), init_count=len(pkg.init))
