# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""SD-card feature patches: a small resident firmware plus Z30/WL.PATCH.

Camera facts this relies on (docs/card-loader-probe.md, measured on a Z30):
- only EG 0x10000000..0x106FFFFF is a DRAM copy; it is written through its
  identity RAM alias at 0xCC400000 (no DACR change);
- the rest of the EG, the tail included, cannot be written;
- main RAM 0xC1800000..0xC79FFFFF (scatter data, bss, heap) is cacheable RAM.

So the feature tail goes to RAM. It is assembled at LINK_BASE; every address
dependence is found by assembling at two more bases and comparing. There are
two kinds: a 32-bit word (ABS32) and the high half of a Thumb MOVT. The loader
places the tail on a 64 KiB boundary, so MOVW halves never change.

The resident firmware carries what boot reads before any loader can run (the
CJK fonts with the common character sets) and the loader. Without a card it
behaves as stock apart from those fonts. Its report lists what the loader
supports (`capabilities`), and card patches are built against the resident
that is on the camera, so newer tools keep serving an older resident as long
as the patch needs nothing it lacks.

File format 2: a header, then sections (type, flags, length, payload). The
TAIL section comes first so the loader can read it straight onto its 64 KiB
boundary. A section the loader does not know is skipped unless its flags mark
it REQUIRED, in which case the whole patch is refused.
"""
import binascii
import hashlib
import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .build import build, resolve_presets
from .features.card import debug_ptp, loader as card_loader, firmware_banner
from .features.menu import cjk_fonts, languages as prune_langs
from .plan import Plan
from .platform.z30_120 import BASE, SCATTER

MAGIC = b'WLCP'
FORMAT = card_loader.FORMAT
LINK_BASE = 0x20000000
CHECK_BASES = (0x31230000, 0x42460000)   # 64 KiB aligned, differing in both MOVT nibbles
ALIGN = 0x10000
DRAM_END = card_loader.CODE_HI            # EG below this is a writable DRAM copy
DRAM_ALIAS = card_loader.ALIAS            # add to a code address to get its RAM alias
RAM_LO, RAM_HI = card_loader.RAM_LO, card_loader.RAM_HI
ABS32, MOVT = 0, 1
HEADER = struct.Struct('<4sIIIII')        # magic, format, resident id, link base, body bytes, body crc32
SECTION = struct.Struct('<HHI')           # type, flags, payload bytes
TAIL, RELOCS, EDITS, INIT = card_loader.SECTIONS
META = 5
META_MAGIC = b'WLMD'
META_VERSION = 1
META_STRUCT = struct.Struct('<4sHHHBB I 24s32s24s')   # 96 bytes (word aligned)
REQUIRED = 1

# Readable at the start of the resident tail (right after the stock image), so a
# hex dump identifies the original loader. Keep the historical MIT bytes:
# changing them changes the resident ID. See LICENSE and NOTICE for current terms.
BANNER = (f'Wonder Lantern Z30 - resident card loader v{card_loader.VERSION}\n'.encode('ascii') +
          b'Copyright (c) 2026 CaCl2 (GitHub: RealCaCl2)\n'
          b'MIT License\0')


@dataclass
class CardEdit:
    address: int            # runtime address: EG code below DRAM_END, or main RAM
    expected: bytes
    replacement: bytes      # linked at LINK_BASE
    relocs: list            # (offset, kind) inside replacement
    name: str = ''


@dataclass
class ModMeta:
    mod_id: str
    version: int = 0x0100   # (major << 8) | minor
    min_core_api: int = 1
    priority: int = 50
    flags: int = 0
    required_caps: int = 0
    name: str = ''
    author: str = ''


def _pad_cstr(text, width):
    raw = (text or '').encode('utf-8')
    if len(raw) >= width:
        raw = raw[:width - 1]
    return raw + bytes(width - len(raw))


def _unpad_cstr(raw):
    return raw.split(b'\0', 1)[0].decode('utf-8', 'replace')


def pack_meta(meta):
    """Pack a ModMeta into the 96-byte SECTION_META payload (matches sdk/include/wl_types.h)."""
    return META_STRUCT.pack(
        META_MAGIC, META_VERSION, meta.version & 0xFFFF, meta.min_core_api & 0xFFFF,
        meta.priority & 0xFF, meta.flags & 0xFF, meta.required_caps & 0xFFFFFFFF,
        _pad_cstr(meta.mod_id, 24), _pad_cstr(meta.name, 32), _pad_cstr(meta.author, 24),
    )


def parse_meta(payload):
    """Decode a 96-byte SECTION_META payload into a ModMeta."""
    if len(payload) != META_STRUCT.size:
        raise ValueError(f'Bad SECTION_META size: {len(payload)} (expected {META_STRUCT.size})')
    magic, ver, mod_ver, min_api, prio, flags, req_caps, mod_id, name, author = META_STRUCT.unpack(payload)
    if magic != META_MAGIC or ver != META_VERSION:
        raise ValueError('Bad SECTION_META header')
    return ModMeta(
        mod_id=_unpad_cstr(mod_id), version=mod_ver, min_core_api=min_api,
        priority=prio, flags=flags, required_caps=req_caps,
        name=_unpad_cstr(name), author=_unpad_cstr(author),
    )


@dataclass
class CardPatch:
    resident_id: int
    tail: bytes
    relocs: list            # (offset, kind) inside tail
    edits: list = field(default_factory=list)
    init: list = field(default_factory=list)     # tail offsets of load-time functions
    link_base: int = LINK_BASE
    extra: list = field(default_factory=list)    # (type, flags, payload) sections loaders may not know
    meta: ModMeta = None                         # optional SECTION_META (type 5, flags 0)


@dataclass
class Resident:
    identity: int
    image: bytes
    symbols: dict
    capabilities: dict
    report: dict = field(default_factory=dict)


def runtime_address(offset, size):
    """Where the loader writes an edit recorded at decoded-EG offset `offset`."""
    address = BASE + offset
    source, destination, length, _ = SCATTER
    if source <= address and address + size <= source + length:
        return destination + address - source
    if BASE <= address and address + size <= DRAM_END:
        return address
    raise ValueError(f'Edit at {address:#x} lies in EG memory the camera cannot write')


def _movt_imm(h1, h2):
    return ((h1 & 15) << 12) | (((h1 >> 10) & 1) << 11) | (((h2 >> 12) & 7) << 8) | (h2 & 255)


def _set_movt_imm(h1, h2, imm):
    h1 = (h1 & ~0x040F) | ((imm >> 12) & 15) | (((imm >> 11) & 1) << 10)
    h2 = (h2 & ~0x70FF) | (((imm >> 8) & 7) << 12) | (imm & 255)
    return h1, h2


def relocate(data, relocs, delta):
    """Apply relocations for a move by `delta` (a multiple of ALIGN)."""
    if delta % ALIGN:
        raise ValueError('Relocation delta must be a multiple of 64 KiB')
    out = bytearray(data)
    for offset, kind in relocs:
        if kind == ABS32:
            word, = struct.unpack_from('<I', out, offset)
            struct.pack_into('<I', out, offset, (word + delta) & 0xFFFFFFFF)
        elif kind == MOVT:
            h1, h2 = struct.unpack_from('<HH', out, offset)
            struct.pack_into('<HH', out, offset, *_set_movt_imm(h1, h2, (_movt_imm(h1, h2) + (delta >> 16)) & 0xFFFF))
        else:
            raise ValueError('Unknown relocation kind')
    return bytes(out)


def _is_movt(h1):
    return h1 & 0xFBF0 == 0xF2C0


def find_relocs(a, b, delta, where='tail'):
    """Relocations explaining every difference between two links `delta` apart."""
    if len(a) != len(b):
        raise ValueError(f'{where}: size differs between links')
    relocs, i = [], 0
    while i < len(a):
        if a[i] == b[i]:
            i += 1
            continue
        for k in (i & ~1, (i & ~1) - 2):
            if k < 0 or k + 4 > len(a) or a[k:i] != b[k:i]:
                continue
            if relocate(a[k:k + 4], [(0, ABS32)], delta) == b[k:k + 4]:
                relocs.append((k, ABS32))
                break
            h1, h2 = struct.unpack_from('<HH', a, k)
            if _is_movt(h1) and relocate(a[k:k + 4], [(0, MOVT)], delta) == b[k:k + 4]:
                relocs.append((k, MOVT))
                break
        else:
            raise ValueError(f'{where}+{i:#x}: address dependence is neither ABS32 nor MOVT')
        i = k + 4
    return relocs


# --- resident firmware -------------------------------------------------------

def _resident_plan(source, identity, *, prune_languages=True, resident_assets=None):
    plan = Plan(source)
    if prune_languages:
        prune_langs.add(plan)
    banner = plan.alloc(BANNER)
    functions = {}
    cjk_fonts.add(plan, functions, common=True)
    font_info = plan.features['cjk_fonts']
    sym_entries = [
        ('cjk_font_table', functions['cjk_font_table'], 100),
        ('cjk_font_sizes', int(font_info['size_table'], 16), 100),
        ('cjk_unified_font', int(font_info['unified_font'], 16), font_info['unified_size']),
        ('banner', banner, len(BANNER)),
    ]
    asset_addrs = {}
    for name, payload in sorted((resident_assets or {}).items()):
        addr = plan.alloc(payload)
        sym_entries.append((name, addr, len(payload)))
        asset_addrs[name] = addr
    symbol_table = plan.alloc(card_loader.pack_symbol_table(sym_entries))
    loader_f = card_loader.add(plan, identity, cjk_font_table=functions['cjk_font_table'],
                               symbol_table=symbol_table, debug_cell=debug_ptp.DEBUG_STATE_CELL)
    debug_ptp.add(plan, load_file_fn=loader_f['load_file'])
    firmware_banner.add(plan)
    symbols = dict(
        cjk_font_table=functions['cjk_font_table'],
        banner=banner,
        symbol_table=symbol_table,
        loader_info=int(plan.features['card_loader']['info'], 16),
        debug_state_cell=debug_ptp.DEBUG_STATE_CELL,
        **asset_addrs,
    )
    return plan, symbols


def _capabilities():
    from .platform.fonts import CJK_FONTS, extra_glyphs
    return dict(
        format=FORMAT, loader_version=card_loader.VERSION, host_firmware='C 1.20',
        sections=list(card_loader.SECTIONS),
        init_abi=card_loader.INIT_ABI, info_fields=list(card_loader.INFO_FIELDS),
        universal_patch=True, unified_cjk=True,
        safe_mode_skip=card_loader.SKIP_PATH[:-1].decode(),
        dev_gate=debug_ptp.DEV_PATH[:-1].decode(),
        debug_opcodes=dict(
            read_mem=hex(debug_ptp.OP_READMEM), begin=hex(debug_ptp.OP_BEGIN),
            chunk=hex(debug_ptp.OP_CHUNK), commit=hex(debug_ptp.OP_COMMIT),
            abort=hex(debug_ptp.OP_ABORT), read=hex(debug_ptp.OP_READ),
            poke=hex(debug_ptp.OP_POKE), load_patch=hex(debug_ptp.OP_LOADPAT),
        ),
        kept_languages=list(prune_langs.KEPT_LANG_IDS),
        code=[hex(card_loader.CODE_LO), hex(card_loader.CODE_HI)],
        ram=[hex(RAM_LO), hex(RAM_HI)],
        glyphs={str(font): ''.join(sorted(extra_glyphs(font))) for font in CJK_FONTS},
    )


def build_resident(source, *, prune_languages=True, resident_assets=None):
    """Stock plus everything boot needs before a card can be read, and the loader.

    The resident id is the CRC32 of the resident edits and tail built with id 0;
    the loader then carries it and refuses card patches made for anything else
    (unless the patch has resident_id == 0 for universal v2.4+ compatibility).
    """
    plan, symbols = _resident_plan(source, 0, prune_languages=prune_languages, resident_assets=resident_assets)
    identity = binascii.crc32(
        bytes(plan.tail)
        + b''.join(struct.pack('<I', p['start']) + bytes(p['buf']) for p in plan.pools)
        + b''.join(struct.pack('<I', e.offset) + e.replacement for e in plan.edits))
    plan, symbols = _resident_plan(source, identity, prune_languages=prune_languages, resident_assets=resident_assets)
    image, report = plan.finish()
    capabilities = _capabilities()
    report.update(card_resident=True, resident_id=hex(identity), banner=BANNER[:-1].decode(),
                  resident_symbols={k: hex(v) for k, v in symbols.items()},
                  capabilities=capabilities)
    return Resident(identity, image, symbols, capabilities, report)


def load_resident(image_path, report_path):
    """The resident EG that is on the camera, from its build output."""
    report = json.loads(Path(report_path).read_text(encoding='utf-8'))
    if not report.get('card_resident'):
        raise ValueError(f'{report_path} is not a resident EG report')
    capabilities = report.get('capabilities')
    if not capabilities or capabilities.get('format') != FORMAT:
        raise ValueError('The resident EG on the camera has an older card loader: build a new resident EG '
                         '(without --patch-only) and flash it')
    image = Path(image_path).read_bytes()
    if hashlib.sha256(image).hexdigest() != report['sha256']:
        raise ValueError(f'{image_path} does not match {report_path}')
    symbols = {k: int(v, 16) for k, v in report['resident_symbols'].items()}
    return Resident(int(report['resident_id'], 16), image, symbols, capabilities, report)


def _check_capabilities(plan, resident):
    caps = resident.capabilities
    if plan.init_functions and INIT not in caps['sections']:
        raise ValueError('The patch has load-time functions; the resident loader cannot run them')
    lo, hi = (int(v, 16) for v in caps['ram'])
    for address, expected, _, name in plan.ram_edits:
        if not (lo <= address and address + len(expected) <= hi):
            raise ValueError(f'{name}: {address:#x} is outside the RAM the resident loader writes')
    from .platform.fonts import CJK_FONTS, coverage
    for font in CJK_FONTS:
        have = coverage(font, False) | set(map(ord, caps['glyphs'].get(str(font), '')))
        missing = ''.join(sorted(c for c in cjk_fonts.label_chars(font) if ord(c) not in have))
        if missing:
            raise ValueError(f'Labels need characters the resident fonts lack ({missing}): '
                             'build a new resident EG and flash it')


# --- card patch ---------------------------------------------------------------

def build_card(source, preset, resident, menu_tab=False, build_tag='dev', ready_banner=True, banner_debug=False,
               ptp_xfer=False, universal=False, core_api=False, slow_preview=False, oversampled_1080p=False,
               shot_timing=False, burst_sound=None):
    """Link the preset at LINK_BASE, derive relocations, check them at a third base."""
    links = {}
    for base in (LINK_BASE,) + CHECK_BASES:
        plan, report = build(source, preset, card=True, tail_base=base, resident=resident.symbols,
                             menu_tab=menu_tab, build_tag=build_tag, resident_id=resident.identity,
                             ready_banner=ready_banner, banner_debug=banner_debug, ptp_xfer=ptp_xfer,
                             core_api=core_api, slow_preview=slow_preview, oversampled_1080p=oversampled_1080p,
                             shot_timing=shot_timing, burst_sound=burst_sound)
        links[base] = plan
    first, second, third = (links[b] for b in (LINK_BASE,) + CHECK_BASES)
    patch, summary = link_plans(first, second, third, resident, universal)
    audio = report['features'].get('high_speed_burst', {}).get('sound')
    if audio:
        summary['burst_sound'] = {key: audio[key] for key in ('cue', 'default_enabled', 'block_frames')}
    report.update(card=summary)
    return patch, report


# All known return-into-patch hook windows have been moved to call-free windows.
# Do not add to this set: fix the hook instead.
KNOWN_RETURN_INTO_PATCH = frozenset()


def thumb_calls(code):
    """(offset, size) of each BL/BLX in Thumb CODE, walking from its first byte."""
    calls, i = [], 0
    while i + 2 <= len(code):
        hw = int.from_bytes(code[i:i + 2], 'little')
        if hw >> 11 in (0x1D, 0x1E, 0x1F):
            if i + 4 <= len(code) and hw >> 11 == 0x1E:
                if int.from_bytes(code[i + 2:i + 4], 'little') & 0xC000 == 0xC000:
                    calls.append((i, 4))
            i += 4
        else:
            if hw & 0xFF87 == 0x4780:
                calls.append((i, 2))
            i += 2
    return calls


def _check_return_into_patch(edits):
    """Refuse code hooks whose window holds a call returning inside it.

    The card loader writes code while tasks run. A task that is inside a call made from
    the window when the jump is written returns into the middle of the new bytes (the jump
    literal) and runs data as code: 2026-12-13, the ready banner's old window at 0x103BC4D0
    (bl IMAGE; add sp; pop {pc}) left the graphics dispatcher looping, so the live view
    crawled and no key, not even the power switch, worked until the battery came out."""
    for edit in edits:
        if not card_loader.CODE_LO <= edit.address < card_loader.CODE_HI:
            continue
        # A call may stay inside only when the code it returns to does not change.
        inside = [edit.address + i for i, n in thumb_calls(edit.expected)
                  if edit.replacement[i + n:] != edit.expected[i + n:]]
        if inside and edit.address not in KNOWN_RETURN_INTO_PATCH:
            raise ValueError(f'{edit.name}: the hook window at {edit.address:#x} holds a call at '
                             f'{inside[0]:#x} that returns inside it (live-patch race); hook a call-free window')


def link_plans(first, second, third, resident, universal=False, name='tail'):
    """Card Plans linked at LINK_BASE and both CHECK_BASES -> (CardPatch, summary).

    Derives tail and edit relocations from the first two links and checks that they
    reproduce the third. Edits must expect the resident's bytes, except that a patch
    may take over the resident loader trigger (IMU_SITE) and the resident PTP lookup
    (debug_ptp.LOOKUP): those edits expect what the resident EG holds there."""
    _check_capabilities(first, resident)
    delta = CHECK_BASES[0] - LINK_BASE
    moved = CHECK_BASES[1] - LINK_BASE
    tail_relocs = find_relocs(first.tail, second.tail, delta, name)
    edits = []
    for edit, other in zip(first.edits, second.edits):
        if (other.offset, other.expected, other.name) != (edit.offset, edit.expected, edit.name):
            raise ValueError('Edits differ between links')
        relocs = find_relocs(edit.replacement, other.replacement, delta, edit.name)
        start, expected = edit.offset, edit.expected
        if resident.image[start:start + len(expected)] != expected:
            # The resident loader trigger (IMU_SITE) and resident PTP lookup
            # (debug_ptp.LOOKUP) may be taken over by card/research patches.
            takeover = (
                (start == card_loader.IMU_SITE - BASE and len(expected) == len(card_loader.IMU_STOCK))
                or (start == debug_ptp.LOOKUP - BASE and len(expected) == len(debug_ptp.LOOKUP_PROLOGUE))
            )
            if not takeover:
                raise ValueError(f'{edit.name}: the resident firmware changed these bytes')
            expected = resident.image[start:start + len(expected)]
        edits.append(CardEdit(runtime_address(edit.offset, len(expected)), expected,
                              edit.replacement, relocs, edit.name))
    if len(first.edits) != len(second.edits) or len(first.ram_edits) != len(second.ram_edits):
        raise ValueError('Edits differ between links')
    for (address, expected, replacement, what), other in zip(first.ram_edits, second.ram_edits):
        if other[:2] != (address, expected) or other[3] != what:
            raise ValueError('RAM edits differ between links')
        edits.append(CardEdit(address, expected, replacement,
                              find_relocs(replacement, other[2], delta, what), what))
    init = []
    for a, b, c in zip(first.init_functions, second.init_functions, third.init_functions):
        offset = (a & ~1) - LINK_BASE
        if (b & ~1) - CHECK_BASES[0] != offset or (c & ~1) - CHECK_BASES[1] != offset:
            raise ValueError('Load-time functions differ between links')
        if offset % 2 or not 0 <= offset < len(first.tail):
            raise ValueError('Load-time function outside the tail')
        init.append(offset)
    # The relocations must reproduce an independent link exactly.
    if relocate(first.tail, tail_relocs, moved) != bytes(third.tail):
        raise ValueError('Tail relocations do not reproduce the third link')
    third_edits = [e.replacement for e in third.edits] + [r[2] for r in third.ram_edits]
    for edit, other in zip(edits, third_edits):
        if relocate(edit.replacement, edit.relocs, moved) != other:
            raise ValueError(f'{edit.name}: relocations do not reproduce the third link')
    _check_overlaps(edits)
    _check_return_into_patch(edits)
    patch = CardPatch(0 if universal else resident.identity, bytes(first.tail), tail_relocs, edits, init)
    return patch, dict(tail_bytes=len(patch.tail), tail_relocs=len(tail_relocs),
                       edits=len(edits), ram_edits=len(first.ram_edits), init_functions=len(init),
                       edit_relocs=sum(len(e.relocs) for e in edits), universal=bool(universal))


def link_standalone(source, resident, add_features, name='patch', init_count=None):
    """A WL.PATCH from ADD_FEATURES(plan) alone (research and debug patches): link it at the
    three bases and run link_plans. INIT_COUNT: the number of load-time functions it must have.
    Returns (CardPatch, features of the first link)."""
    from .plan import Plan
    plans = []
    for base in (LINK_BASE,) + CHECK_BASES:
        plan = Plan(source, tail_base=base, card=True)
        add_features(plan)
        plans.append(plan)
    patch, _ = link_plans(*plans, resident, name=name)
    if init_count is not None and len(patch.init) != init_count:
        raise ValueError(f'{name}: expected {init_count} load-time function(s), got {len(patch.init)}')
    return patch, plans[0].features


def _check_overlaps(edits):
    end = 0
    for edit in sorted(edits, key=lambda e: e.address):
        if edit.address < end:
            raise ValueError(f'{edit.name}: overlaps another edit')
        end = edit.address + len(edit.expected)


def _words(values):
    return b''.join(struct.pack('<I', v) for v in values)


def _reloc_words(relocs):
    return _words((kind << 28) | offset for offset, kind in relocs)


def _section(kind, payload, flags=REQUIRED):
    if len(payload) % 4:
        raise ValueError('Section payloads are word aligned')
    return SECTION.pack(kind, flags, len(payload)) + payload


def pack(patch):
    if len(patch.tail) % 4:
        raise ValueError('Tail must be word aligned')
    edits = bytearray(struct.pack('<I', len(patch.edits)))
    for edit in patch.edits:
        size = len(edit.expected)
        edits += struct.pack('<IHH', edit.address, size, len(edit.relocs))
        edits += edit.expected + edit.replacement + bytes((-2 * size) % 4)
        edits += _reloc_words(edit.relocs)
    body = _section(TAIL, patch.tail) + _section(RELOCS, _reloc_words(patch.relocs)) + _section(EDITS, bytes(edits))
    if patch.init:
        body += _section(INIT, _words(patch.init))
    if patch.meta is not None:
        body += _section(META, pack_meta(patch.meta), flags=0)
    for kind, flags, payload in patch.extra:
        body += _section(kind, payload, flags)
    return HEADER.pack(MAGIC, FORMAT, patch.resident_id, patch.link_base, len(body), binascii.crc32(body)) + body


def _relocs(data, offset, count, limit):
    relocs = []
    for i in range(count):
        word, = struct.unpack_from('<I', data, offset + 4 * i)
        reloc = (word & 0x0FFFFFFF, word >> 28)
        if reloc[1] not in (ABS32, MOVT) or reloc[0] % 2 or reloc[0] + 4 > limit:
            raise ValueError('Bad relocation')
        relocs.append(reloc)
    return relocs, offset + 4 * count


def _edits(payload, base):
    count, = struct.unpack_from('<I', payload, 0)
    at, edits = 4, []
    for _ in range(count):
        address, length, nrel = struct.unpack_from('<IHH', payload, at)
        at += 8
        expected = payload[at:at + length]
        replacement = payload[at + length:at + 2 * length]
        at += 2 * length + (-2 * length) % 4
        relocs, at = _relocs(payload, at, nrel, length)
        if not length or len(replacement) != length or at > len(payload):
            raise ValueError('Bad edit record')
        edits.append(CardEdit(address, bytes(expected), bytes(replacement), relocs))
    if at != len(payload):
        raise ValueError('Trailing edit data')
    return edits


def parse(blob, known=card_loader.SECTIONS + (META,)):
    """Read a patch the way a loader that knows `known` section types would."""
    if len(blob) < HEADER.size:
        raise ValueError('Truncated card patch')
    magic, fmt, ident, link, size, crc = HEADER.unpack_from(blob)
    if magic != MAGIC or fmt != FORMAT:
        raise ValueError('Not a card patch of this format')
    body = blob[HEADER.size:]
    if len(body) != size or binascii.crc32(body) != crc:
        raise ValueError('Card patch damaged')
    at, sections = 0, []
    while at < len(body):
        if at + SECTION.size > len(body):
            raise ValueError('Truncated section')
        kind, flags, length = SECTION.unpack_from(body, at)
        payload = body[at + SECTION.size:at + SECTION.size + length]
        if length % 4 or len(payload) != length:
            raise ValueError('Bad section length')
        sections.append((kind, flags, payload))
        at += SECTION.size + length
    if not sections or sections[0][0] != TAIL:
        raise ValueError('The tail section must come first')
    patch = CardPatch(ident, bytes(sections[0][2]), [], link_base=link)
    for kind, flags, payload in sections[1:]:
        if kind == RELOCS and kind in known:
            patch.relocs, _ = _relocs(payload, 0, len(payload) // 4, len(patch.tail))
        elif kind == EDITS and kind in known:
            patch.edits = _edits(payload, 0)
        elif kind == INIT and kind in known:
            patch.init = list(struct.unpack(f'<{len(payload) // 4}I', payload))
            if any(o % 2 or o >= len(patch.tail) for o in patch.init):
                raise ValueError('Bad load-time function offset')
        elif kind == META and kind in known:
            patch.meta = parse_meta(payload)
        elif kind == TAIL or flags & REQUIRED:
            raise ValueError(f'Section {kind} needs a newer resident loader')
        else:
            patch.extra.append((kind, flags, bytes(payload)))
    return patch


LINK_MAGIC = struct.pack('<2I', 0x4B4C4C57, 0x31304953)   # wl_link_desc_t magic0/magic1 ("WLLKSI01")
SITE_STRUCT = struct.Struct('<IIBBHIHH32s')                # wl_site_t (52 bytes)
IMPORT_STRUCT = struct.Struct('<IIi')                      # wl_import_t (12 bytes)
SITE_KINDS = {1: 'jump', 2: 'ptr32'}


@dataclass
class ModSite:
    name: str               # exported hook site ("wl.stock")
    kind: str               # 'jump' / 'ptr32'
    length: int             # bytes replaced
    target: int             # tail offset of the function / object the site points at (Thumb bit kept)
    offset: int = 0         # tail offset of its wl_site_t


@dataclass
class ModImport:
    name: str
    addend: int
    offset: int = 0         # tail offset of its wl_import_t (value is its first word)


def mod_links(patch):
    """The named hook sites and imports of a C mod (Core API v5), from its tail:
    ([ModSite], [ModImport]). Empty for mods without them and for WL.PATCH."""
    tail, base = patch.tail, patch.link_base
    at = tail.find(LINK_MAGIC)
    if at < 0 or at % 4:
        return [], []

    def offset(pointer, size=1):
        off = pointer - base
        if not 0 <= off <= len(tail) - size:
            raise ValueError(f'Mod link table points outside the tail ({pointer:#x})')
        return off

    def name_at(pointer):
        off = offset(pointer)
        end = tail.find(b'\0', off)
        if end < 0 or end - off > 63:
            raise ValueError(f'Mod link name at {pointer:#x} is not a C string')
        return tail[off:end].decode('ascii')

    sites_lo, sites_hi, imports_lo, imports_hi = struct.unpack_from('<4I', tail, at + 8)
    sites, imports = [], []
    for pointer in range(sites_lo, sites_hi, SITE_STRUCT.size):
        name, target, kind, length, *_ = SITE_STRUCT.unpack_from(tail, offset(pointer, SITE_STRUCT.size))
        if kind not in SITE_KINDS:
            raise ValueError(f'Mod site {name_at(name)!r} has an unknown kind {kind}')
        sites.append(ModSite(name_at(name), SITE_KINDS[kind], length, target - base, pointer - base))
    for pointer in range(imports_lo, imports_hi, IMPORT_STRUCT.size):
        _, name, addend = IMPORT_STRUCT.unpack_from(tail, offset(pointer, IMPORT_STRUCT.size))
        imports.append(ModImport(name_at(name), addend, pointer - base))
    return sites, imports


def link_problems(patch, exports):
    """What keeps a mod's names from resolving against EXPORTS (name -> (address, stock bytes),
    e.g. CameraProfile.export or a Core report's 'stock'): [] when the Core can link it."""
    sites, imports = mod_links(patch)
    problems = []
    for imp in imports:
        if imp.name not in exports:
            problems.append(f'needs {imp.name!r}, which this body does not export')
    for site in sites:
        if site.name not in exports:
            problems.append(f'hooks {site.name!r}, which this body does not export')
            continue
        address, stock_length = exports[site.name][0], exports[site.name][1]
        if not 0 < site.length <= min(stock_length, 16):
            problems.append(f'replaces {site.length} bytes of {site.name!r}, which exports {stock_length}')
        elif site.kind == 'ptr32' and site.length != 4:
            problems.append(f'{site.name!r}: a ptr32 site replaces 4 bytes')
        elif site.kind == 'jump':
            need = 8 if address % 4 == 0 else 10
            if address % 2 or site.length < need or (site.length - need) % 2:
                problems.append(f'{site.name!r}: a jump at {address:#x} needs {need} (+2n) bytes, not {site.length}')
    return problems


def site_edits(patch, profile, base=None):
    """The CardEdits a mod's sites make on PROFILE's body once its tail sits at BASE
    (default: its link base), as the SDK entry stub writes them. Raises ValueError when
    a name does not resolve."""
    from .assembly import jump
    problems = link_problems(patch, {name: (address, len(stock)) for name, (address, stock) in
                                     ((n, profile.export(n)) for n in profile.exports)})
    if problems:
        raise ValueError('; '.join(problems))
    base = patch.link_base if base is None else base
    edits = []
    for site in mod_links(patch)[0]:
        address, stock = profile.export(site.name)
        target = base + site.target
        replacement = (jump(address, target & ~1, site.length) if site.kind == 'jump'
                       else struct.pack('<I', target))
        edits.append(CardEdit(address, stock[:site.length], replacement, [], name=site.name))
    return edits


def target_address(address, size):
    """Where the loader writes `size` bytes for runtime `address`, or None."""
    if card_loader.CODE_LO <= address and address + size <= card_loader.CODE_HI:
        return address + DRAM_ALIAS
    if RAM_LO <= address and address + size <= RAM_HI:
        return address
    return None


def load(patch, memory, base, resident_id, call=None):
    """Reference loader: what the camera does, on a byte memory.

    memory.read(address, size) / memory.write(address, data) see runtime
    addresses; code edits go through the DRAM alias like on the camera.
    Nothing is written unless every check passes. `call(address)` runs a
    load-time function and returns its result.
    """
    if patch.resident_id not in (0, resident_id):
        raise ValueError('Card patch was built for another resident firmware')
    if base % ALIGN:
        raise ValueError('Tail base must be 64 KiB aligned')
    delta = base - patch.link_base
    writes = []
    for edit in patch.edits:
        target = target_address(edit.address, len(edit.expected))
        if target is None:
            raise ValueError(f'{edit.address:#x}: not memory the loader writes')
        if memory.read(target, len(edit.expected)) != edit.expected:
            raise ValueError(f'{edit.address:#x}: memory differs from what the patch expects')
        writes.append((target, relocate(edit.replacement, edit.relocs, delta)))
    memory.write(base, relocate(patch.tail, patch.relocs, delta))
    for target, data in writes:
        memory.write(target, data)
    results = [call(base + offset) for offset in patch.init] if call else []
    return results


# --- kit on disk ----------------------------------------------------------------

RESIDENT_NAME, REPORT_NAME, PATCH_PATH = 'EG209020.BIN', 'EG209020.json', Path('Z30') / 'WL.PATCH'
PAT_PATH = Path('Z30') / 'WL.PAT'
LOADER_INFO_PATH = Path('Z30') / 'WL-LOADER.JSON'
LOG_PATH = Path('Z30') / 'WL.LOG'
LUT_DIR = Path('Z30') / 'LUT'
NP3_DIR = Path('Z30') / 'NP3'
FAT_FILESYSTEMS = frozenset({'FAT', 'FAT12', 'FAT16', 'FAT32', 'VFAT', 'MSDOS'})


def _existing_ancestor(path):
    p = Path(path).resolve()
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def volume_filesystem(path):
    """Normalized uppercase filesystem name for PATH (e.g. 'FAT32', 'EXFAT', 'NTFS'), or ''."""
    import subprocess
    import sys
    try:
        target = _existing_ancestor(path)
    except OSError:
        return ''
    if sys.platform == 'win32':
        import ctypes
        k32 = ctypes.windll.kernel32
        root_buf = ctypes.create_unicode_buffer(261)
        if k32.GetVolumePathNameW(str(target), root_buf, len(root_buf)):
            root = root_buf.value
        else:
            root = target.anchor
        if not root:
            return ''
        fs_buf = ctypes.create_unicode_buffer(64)
        if k32.GetVolumeInformationW(root, None, 0, None, None, None, fs_buf, len(fs_buf)):
            return fs_buf.value.strip().upper()
        return ''
    if sys.platform == 'darwin':
        try:
            out = subprocess.run(['/sbin/mount'], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return ''
        target_str = str(target)
        best_len, best_fs = -1, ''
        for line in out.splitlines():
            # Format: <dev> on <mountpoint> (<fstype>, ...)
            if ' on ' not in line or ' (' not in line:
                continue
            rest = line.split(' on ', 1)[1]
            mp, _, tail = rest.rpartition(' (')
            fstype = tail.split(',', 1)[0].rstrip(')').strip().upper()
            if (target_str == mp or target_str.startswith(mp.rstrip('/') + '/')) and len(mp) > best_len:
                best_len, best_fs = len(mp), fstype
        return best_fs
    try:
        mounts = Path('/proc/mounts').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    target_str = str(target)
    best_len, best_fs = -1, ''
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mp = parts[1].replace('\\040', ' ')
        fstype = parts[2].strip().upper()
        if (target_str == mp or target_str.startswith(mp.rstrip('/') + '/')) and len(mp) > best_len:
            best_len, best_fs = len(mp), fstype
    return best_fs


def is_fat_filesystem(path):
    """True when PATH lives on a FAT/FAT32 volume where 8.3 short names may not match WL~1.PAT."""
    return volume_filesystem(path) in FAT_FILESYSTEMS


def needs_fat32_pat(folder, fat32_compat=None):
    """Whether Z30/WL.PAT should be written alongside Z30/WL.PATCH in FOLDER.

    On FAT32 volumes, Windows may assign a hash-based 8.3 short name (e.g. WL2E3A~1.PAT)
    to WL.PATCH that the camera's FAT32 driver cannot find via WL~1.PAT (issue #78).
    Also returns True if Z30/WL.PAT already exists so updates never leave a stale copy.
    """
    if fat32_compat is not None:
        return bool(fat32_compat)
    return is_fat_filesystem(folder) or (Path(folder) / PAT_PATH).is_file()


def _log_fields(line):
    return dict(token.split('=', 1) for token in line.split() if '=' in token)


def parse_loader_log(text):
    """Parse the resident loader's line of Z30/WL.LOG (the first line; Core's lines follow it)."""
    lines = [line for line in (text or '').splitlines() if line.strip()]
    fields = _log_fields(lines[0]) if lines and not lines[0].startswith(('CORE', 'MOD ')) else {}
    if 'S' not in fields:
        return None
    out = dict(status_code=int(fields['S'], 16), raw=fields)
    if 'V' in fields:
        code = int(fields['V'], 16)
        out['version_code'] = code
        out['format'] = (code >> 8) & 0xFF
        out['loader_version'] = f'{(code >> 8) & 0xFF}.{code & 0xFF}'
    if 'R' in fields:
        out['resident_id'] = int(fields['R'], 16)
    return out


CORE_STATUS_BITS = {1: 'crash-loop guard skipped every mod (.BOOTING was left from the last boot)',
                    2: 'sealed'}


def parse_wl_log(text):
    """Parse all of Z30/WL.LOG: the loader's line, then Core's CORE line and one MOD line per
    MODS.LST entry (core_rt.c core_write_log). Returns dict(loader, core, mods); core is None
    when Core wrote nothing (no mods listed, or the WL.PATCH has no Core)."""
    out = dict(loader=parse_loader_log(text), core=None, mods=[])
    if out['loader']:
        out['loader']['status'] = card_loader.RESULTS.get(out['loader']['status_code'], 'unknown')
    for line in (text or '').splitlines():
        if line.startswith('CORE'):
            f = {k: int(v, 16) for k, v in _log_fields(line).items()}
            out['core'] = dict(api_version=f.get('A'), loaded=f.get('N'), listed=f.get('L'), status=f.get('X', 0),
                               flags=[text for bit, text in CORE_STATUS_BITS.items() if f.get('X', 0) & bit])
        elif line.startswith('MOD '):
            parts = line.split()
            f = {k: int(v, 16) for k, v in _log_fields(line).items()}
            code = f.get('S')
            out['mods'].append(dict(file=parts[1] if len(parts) > 1 and '=' not in parts[1] else '',
                                    status_code=code, status=card_loader.RESULTS.get(code, 'unknown'),
                                    loaded=code == 1, base=f.get('B'), tail_size=f.get('T'),
                                    edits=f.get('E'), detail=f.get('F')))
    return out


def loader_info_payload(resident, build_tag=None):
    """JSON payload stored in Z30/WL-LOADER.JSON on the card to record the flashed loader version."""
    return dict(
        format=FORMAT,
        loader_version=card_loader.VERSION,
        version_code=f'{card_loader.VERSION_CODE:04X}',
        resident_id=f'{resident.identity:#010x}',
        build_tag=build_tag or default_build_tag(),
    )


def inspect_lut_slots(card_root):
    """Return status of Z30/LUT/LUT01..16.YF4 (falling back to legacy LUT1..9.YF4) on CARD_ROOT."""
    from .host.photo_lut import (
        DLTP_FILE_BYTES,
        DLTP_RGB65_FILE_BYTES,
        DLTP_VERSION,
        LUT_SLOTS,
        MIPU_BLOCK_OFFSET,
        MIPU_FLAG_DIRECT_ISP,
        MIPU_MAGIC,
        RGB65_FILE_BYTES,
        YF4_HEADER_BYTES,
        YF4_MAGIC,
    )
    root = Path(card_root)
    slots = []
    for idx in range(1, LUT_SLOTS + 1):
        names = lut_candidates(idx)
        rel = LUT_DIR / next((name for name in names if (root / LUT_DIR / name).is_file()), names[0])
        path = root / rel
        info = dict(slot=idx, rel=rel.as_posix(), exists=False, bytes=0, title='', isp_only=False)
        if path.is_file():
            try:
                size = path.stat().st_size
                info['exists'] = True
                info['bytes'] = size
                with path.open('rb') as f:
                    hdr = f.read(MIPU_BLOCK_OFFSET + 8)
                if len(hdr) >= 80 and struct.unpack_from('<I', hdr, 0)[0] == YF4_MAGIC:
                    info['title'] = hdr[48:80].split(b'\0', 1)[0].decode('ascii', 'replace').strip()
                    is_direct = (
                        size in (YF4_HEADER_BYTES, RGB65_FILE_BYTES)
                        and len(hdr) >= MIPU_BLOCK_OFFSET + 8
                        and struct.unpack_from('<I', hdr, MIPU_BLOCK_OFFSET)[0] == MIPU_MAGIC
                        and bool(struct.unpack_from('<I', hdr, MIPU_BLOCK_OFFSET + 4)[0] & MIPU_FLAG_DIRECT_ISP)
                    )
                    info['isp_only'] = is_direct
                    # The camera loads DLTP tables only (#82); older 64 MiB / NU20 / DLT8 / DLTC
                    # files need converting (tools/make_yf4.py takes them as input).
                    info['valid'] = (size in (DLTP_FILE_BYTES, DLTP_RGB65_FILE_BYTES)
                                     and struct.unpack_from('<I', hdr, 4)[0] == DLTP_VERSION) or is_direct
                else:
                    info['valid'] = False
            except OSError:
                info['valid'] = False
        slots.append(info)
    return slots


def np3_slot_filename(slot):
    """Canonical .YF4 filename for a 1-based Cloud Color NP3 slot (B01.YF4 .. B16.YF4)."""
    return f'B{int(slot):02d}.YF4'


def lut_candidates(slot):
    """The LUT filenames of a 1-based slot, canonical first: LUT01.YF4, then LUT1.YF4 for 1..9."""
    from .host.photo_lut import legacy_slot_filename, slot_filename
    slot = int(slot)
    legacy = legacy_slot_filename(slot)
    return (slot_filename(slot), legacy) if legacy else (slot_filename(slot),)


def np3_candidates(slot):
    """The Cloud Color NP3 filenames of a 1-based slot, canonical first: B01.YF4, then
    B1.YF4 / C1.YF4 for 1..9."""
    slot = int(slot)
    if 1 <= slot <= 9:
        return np3_slot_filename(slot), f'B{slot}.YF4', f'C{slot}.YF4'
    return (np3_slot_filename(slot),)


class MoveStuck(Exception):
    """An interrupted swap can't be repaired automatically; str() is the temporary file's path."""


MOVE_TMP_NAME = re.compile(r'WLMV(\d{2})(\d{2})\.TMP', re.IGNORECASE)   # WLMVssdd.TMP: swap SRC->DST


def _slot_file(root, candidates, slot):
    """The file a 1-based slot holds, by candidates order, or None when empty. Raises
    ValueError when both the canonical and a legacy name are on the card."""
    present = [name for name in candidates(slot) if (root / name).is_file()]
    if len(present) > 1:
        raise ValueError(f'slot {slot} has 2 files')
    return present[0] if present else None


def _recover_stale_swap(root, candidates):
    """Finish or undo a swap a crashed move left behind, so the next move starts clean.

    The temporary name records the swap it belonged to; how far it got shows in the slots.
    SRC empty: undo (step 2 never ran, the temporary goes back to SRC). SRC filled and DST
    empty: finish (step 2 ran, step 3 did not — just run it); a failed finish leaves the
    temporary in place, so the next move retries. Both filled cannot be repaired here:
    MoveStuck.
    """
    for path in list(root.iterdir()):
        match = MOVE_TMP_NAME.fullmatch(path.name)
        if not match:
            continue
        src, dst = int(match.group(1)), int(match.group(2))
        if not 1 <= src <= 16 or not 1 <= dst <= 16:
            continue
        src_name = _slot_file(root, candidates, src)
        dst_name = _slot_file(root, candidates, dst)
        if src_name is None:
            path.rename(root / candidates(src)[0])               # undo: temporary back to SRC
            continue
        if dst_name is not None:
            raise MoveStuck(str(path))                           # both slots filled: stop
        path.rename(root / candidates(dst)[0])                   # finish: run step 3


def move_slot_file(directory, candidates, src, dst) -> bool:
    """Rename slot SRC's file to DST under DIRECTORY — a move when DST is free, a swap through
    one temporary name when occupied. Returns True for a swap. Raises ValueError when the move
    can't be done as asked (nothing touched), OSError when a rename failed and the card was put
    back as it was, MoveStuck when even that rollback failed."""
    root = Path(directory)
    _recover_stale_swap(root, candidates)
    src, dst = int(src), int(dst)
    src_name = _slot_file(root, candidates, src)
    dst_name = _slot_file(root, candidates, dst)
    if src_name is None:
        raise ValueError(f'slot {src} is empty')
    tmp = root / f'WLMV{src:02d}{dst:02d}.TMP'
    src_path, dst_path = root / candidates(src)[0], root / candidates(dst)[0]
    if dst_name is None:
        (root / src_name).rename(tmp)
        try:
            tmp.rename(dst_path)
        except OSError:
            tmp.rename(src_path)                     # put it back; the next move re-covers a relapse
            raise
        return False
    (root / src_name).rename(tmp)                    # 1. SRC -> temporary
    try:
        (root / dst_name).rename(src_path)           # 2. DST's file -> SRC
    except OSError:
        tmp.rename(src_path)
        raise
    try:
        tmp.rename(dst_path)                         # 3. temporary -> DST
    except OSError:
        try:
            src_path.rename(dst_path)                # undo step 2
            tmp.rename(src_path)                     # undo step 1
        except OSError:
            raise MoveStuck(str(tmp)) from None
        raise
    return True


def inspect_np3_slots(card_root):
    """Return status of Z30/NP3/B01..16.YF4 (falling back to legacy B1..9.YF4 / C1..9.YF4) on CARD_ROOT."""
    from .host.cloud_np3 import compiler as np3_compiler
    root = Path(card_root)
    slots = []
    for idx in range(1, 17):
        names = np3_candidates(idx)
        rel = NP3_DIR / next((name for name in names if (root / NP3_DIR / name).is_file()), names[0])
        path = root / rel
        info = dict(slot=idx, rel=rel.as_posix(), exists=False, bytes=0, title='', valid=False, isp_only=False)
        if path.is_file():
            try:
                size = path.stat().st_size
                info['exists'] = True
                info['bytes'] = size
                with path.open('rb') as f:
                    hdr = f.read(np3_compiler.RGB65_FILE_BYTES)
                is_direct = False
                if len(hdr) >= np3_compiler.MIPU_BLOCK_OFFSET + 8:
                    magic = struct.unpack_from('<I', hdr, 0)[0]
                    if magic == np3_compiler.YF4_MAGIC and len(hdr) >= 80:
                        info['title'] = hdr[48:80].split(b'\0', 1)[0].decode('ascii', 'replace').strip()
                    mp_magic = struct.unpack_from('<I', hdr, np3_compiler.MIPU_BLOCK_OFFSET)[0]
                    mp_flags = struct.unpack_from('<I', hdr, np3_compiler.MIPU_BLOCK_OFFSET + 4)[0]
                    has_base_hdr = (
                        magic == np3_compiler.YF4_MAGIC
                        and mp_magic == np3_compiler.MIPU_MAGIC
                        and bool(mp_flags & np3_compiler.MIPU_FLAG_VALID)
                        and bool(mp_flags & np3_compiler.MIPU_FLAG_DIRECT_ISP)
                    )
                    if has_base_hdr:
                        if mp_flags & np3_compiler.MIPU_FLAG_RGB65:
                            is_direct = (
                                size == np3_compiler.RGB65_FILE_BYTES
                                and len(hdr) >= np3_compiler.YF4_HEADER_BYTES + np3_compiler.RGB65_BLOCK_BYTES
                                and struct.unpack_from('<I', hdr, np3_compiler.YF4_HEADER_BYTES)[0] == np3_compiler.RGB65_MAGIC
                                and bool(struct.unpack_from('<I', hdr, np3_compiler.YF4_HEADER_BYTES + 4)[0]
                                         & np3_compiler.RGB65_FLAG_VALID)
                            )
                            # Current compilers hash MP01 + HS01 + RG01, excluding sector padding.
                            # Older files without an embedded digest still get structural checks.
                            if is_direct and any(hdr[16:48]):
                                end = np3_compiler.HSL_BLOCK_OFFSET + np3_compiler.HSL_BLOCK_BYTES
                                rg = np3_compiler.YF4_HEADER_BYTES
                                blocks = hdr[np3_compiler.MIPU_BLOCK_OFFSET:end] + hdr[rg:rg + np3_compiler.RGB65_BLOCK_BYTES]
                                is_direct = hashlib.sha256(blocks).digest() == hdr[16:48]
                        else:
                            is_direct = size in (np3_compiler.YF4_HEADER_BYTES, np3_compiler.RGB65_FILE_BYTES)
                info['isp_only'] = is_direct
                info['valid'] = is_direct
            except OSError:
                info['valid'] = False
        slots.append(info)
    return slots


def inspect_card_loader(card_root, expected_resident=None, include_luts=True):
    """Inspect a card/folder for loader version info, WL.PATCH, WL.CFG and LUT slots.

    Checks Z30/WL.LOG (written by the camera itself), Z30/WL-LOADER.JSON (written by
    the patcher when installing the loader), and EG209020.json (if present on the card).
    When EXPECTED_RESIDENT is given, verifies whether the card's loader matches it.
    """
    from .host.config import CFG_REL_PATH
    root = Path(card_root)
    card_version = None
    card_version_code = None
    card_format = None
    card_resident_id = None
    source = 'none'
    last_load_status = None

    log_file = root / LOG_PATH
    legacy_log = False
    if log_file.is_file():
        try:
            parsed = parse_loader_log(log_file.read_text(encoding='ascii', errors='replace'))
        except OSError:
            parsed = None
        if parsed:
            last_load_status = parsed['status_code']
            if 'loader_version' in parsed:
                card_version = parsed['loader_version']
                card_version_code = parsed['version_code']
                card_format = parsed['format']
                source = 'WL.LOG'
            if 'resident_id' in parsed:
                card_resident_id = parsed['resident_id']
                source = 'WL.LOG'
            if 'loader_version' not in parsed and 'resident_id' not in parsed:
                legacy_log = True

    info_file = root / LOADER_INFO_PATH
    if card_resident_id is None and info_file.is_file():
        try:
            data = json.loads(info_file.read_text(encoding='utf-8'))
            rid = data.get('resident_id')
            if rid is not None:
                card_resident_id = int(rid, 16) if isinstance(rid, str) else int(rid)
                card_version = card_version or data.get('loader_version')
                card_format = card_format or data.get('format')
                vc = data.get('version_code')
                if card_version_code is None and isinstance(vc, str):
                    card_version_code = int(vc, 16)
                source = 'WL-LOADER.JSON'
        except (OSError, ValueError, TypeError):
            pass

    meta_file = root / REPORT_NAME
    if card_resident_id is None and meta_file.is_file():
        try:
            data = json.loads(meta_file.read_text(encoding='utf-8'))
            if data.get('card_resident') and data.get('resident_id'):
                card_resident_id = int(data['resident_id'], 16)
                caps = data.get('capabilities') or {}
                card_version = card_version or caps.get('loader_version')
                card_format = card_format or caps.get('format')
                source = REPORT_NAME
        except (OSError, ValueError, TypeError):
            pass

    if source == 'none' and legacy_log:
        source = 'WL.LOG (legacy)'

    expected_id = expected_resident.identity if expected_resident is not None else None
    version_mismatch = (
        (card_format is not None and card_format != FORMAT)
        or (card_version_code is not None and card_version_code != card_loader.VERSION_CODE)
    )
    if expected_id is not None:
        if card_resident_id is not None:
            if card_resident_id == expected_id and not version_mismatch:
                status = 'match'
            else:
                status = 'mismatch'
        elif version_mismatch or legacy_log:
            status = 'mismatch'
        else:
            status = 'unknown'
    else:
        if version_mismatch or (legacy_log and card_resident_id is None):
            status = 'mismatch'
        elif (card_version_code == card_loader.VERSION_CODE
              and (card_format is None or card_format == FORMAT)
              and card_resident_id is not None):
            status = 'match'
        elif card_resident_id is not None or card_version is not None:
            status = 'present'
        else:
            status = 'unknown'

    patch_file = root / PATCH_PATH
    pat_file = root / PAT_PATH
    cfg_file = root / CFG_REL_PATH
    eg_file = root / RESIDENT_NAME
    filesystem = volume_filesystem(root)
    is_fat32 = filesystem in FAT_FILESYSTEMS
    has_patch_file = patch_file.is_file()
    has_pat = pat_file.is_file()
    if has_patch_file and has_pat:
        try:
            same = (patch_file.stat().st_size == pat_file.stat().st_size
                    and patch_file.read_bytes() == pat_file.read_bytes())
        except OSError:
            same = False
        fat32_pat_sync = 'ok' if same else 'mismatch'
    elif is_fat32 and has_patch_file and not has_pat:
        fat32_pat_sync = 'missing'
    else:
        fat32_pat_sync = 'ok'
    active_patch = patch_file if has_patch_file else (pat_file if has_pat else None)
    return dict(
        status=status,
        source=source,
        card_version=card_version,
        card_resident_id=f'{card_resident_id:#010x}' if card_resident_id is not None else None,
        expected_version=card_loader.VERSION,
        expected_resident_id=f'{expected_id:#010x}' if expected_id is not None else None,
        last_load_status=last_load_status,
        last_load_status_text=card_loader.RESULTS.get(last_load_status) if last_load_status is not None else None,
        has_resident_eg=eg_file.is_file(),
        has_patch=has_patch_file or has_pat,
        has_pat=has_pat,
        patch_bytes=active_patch.stat().st_size if active_patch is not None else 0,
        filesystem=filesystem,
        is_fat32=is_fat32,
        fat32_pat_sync=fat32_pat_sync,
        has_cfg=cfg_file.is_file(),
        lut_slots=inspect_lut_slots(root) if include_luts else [],
    )


# Written into the packaged program by tools/build_gui_exe.py (the release tag or commit).
VERSION_FILE = 'build_version.txt'


def source_version():
    """The short git commit of this checkout, '+' when tracked files have changes; None without git."""
    import subprocess
    root = Path(__file__).resolve().parents[2]

    def git(*args):
        try:
            return subprocess.run(['git', *args], cwd=root, capture_output=True, text=True,
                                  check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    commit = git('rev-parse', '--short=7', 'HEAD')
    if commit and git('status', '--porcelain', '--untracked-files=no'):
        commit += '+'
    return commit


def packaged_version():
    """The version tools/build_gui_exe.py stamped into the packaged program, or None."""
    from importlib.resources import files
    try:
        return files('z30_extensions').joinpath(VERSION_FILE).read_text(encoding='utf-8').strip() or None
    except OSError:
        return None


def default_build_tag():
    """MM-DD of the build and the program's version, shown on the status page.

    From source the version is the git commit (source_version); the packaged
    program has no checkout and shows the version stamped in at packaging
    (a release tag such as v0.5.0), or 'app' when none was."""
    import datetime
    import sys
    version = packaged_version() if getattr(sys, 'frozen', False) else source_version()
    return f'{datetime.date.today():%m-%d} {version or "app"}'


def kit_outputs(folder, patch_only=False, loader_only=False, mods=(), fat32_compat=None):
    """Files a kit writes. MODS: ModFile list (mod_set) whose Z30/MODS files come with WL.PATCH."""
    folder = Path(folder)
    resident = [folder / RESIDENT_NAME, folder / REPORT_NAME]
    patch = [folder / PATCH_PATH]
    if not loader_only and needs_fat32_pat(folder, fat32_compat):
        patch.append(folder / PAT_PATH)
    if mods and not loader_only:
        from . import mod_set
        patch += [folder / path for path in mod_set.files(mods)]
    return patch if patch_only else resident if loader_only else resident + patch


def _burst_pcm(source_path, preset, menu_tab, ready_banner, requested):
    """Read the local cue once so all three links see identical bytes."""
    if menu_tab and ready_banner and {'shutter-sound', 'high-speed-burst'} <= set(resolve_presets(preset)[1]):
        from .features.sound.burst import Z8_FILE, read_z8_wav
        if requested is not None:
            return read_z8_wav(requested)
        path = Path(source_path).with_name(Z8_FILE)
        if path.is_file():
            return read_z8_wav(path)
    elif requested is not None:
        raise ValueError('Z8 C needs high-speed-burst and shutter-sound with the menu tab and ready banner')
    return None


def write_kit(source_path, presets, folder, patch_only=False, menu_tab=False, build_tag=None,
              ready_banner=True, banner_debug=False, loader_only=False, rebuild_resident=False,
              ptp_xfer=False, overwrite=False, core_api=False, mods=(), fat32_compat=None, burst_sound_path=None):
    """Write FOLDER/EG209020.BIN + .json + Z30/WL-LOADER.JSON (resident loader EG) and FOLDER/Z30/WL.PATCH.

    With patch_only only WL.PATCH is written, built for the resident EG already in
    FOLDER (the one flashed on the camera); with loader_only only the resident EG,
    its report and Z30/WL-LOADER.JSON (presets is ignored). With patch_only and
    rebuild_resident, a FOLDER without the resident EG gets a card file for the
    resident EG this program builds (in memory, never written): the resident EG is
    built deterministically from the stock firmware, so that is the one flashed from
    this program. Never overwrites a file unless overwrite=True.

    On FAT/FAT32 volumes (or when Z30/WL.PAT already exists), also writes/syncs
    Z30/WL.PAT with identical bytes so the camera's 8.3 FAT32 driver always loads
    the latest patch (issue #78).

    MODS (Phase 5): mod specs for mod_set.load (catalog names, .c or .PAT files, or
    ModFile objects); they need and imply core_api. Their .PAT files and MODS.LST go to
    FOLDER/Z30/MODS after every mod passed mod_set.check against this WL.PATCH."""
    from . import mod_set
    from .container import CONTAINER_SHA256, extract_eg
    folder = Path(folder)
    eg, meta, patch_path = folder / RESIDENT_NAME, folder / REPORT_NAME, folder / PATCH_PATH
    pat_path = folder / PAT_PATH
    loader_info_path = folder / LOADER_INFO_PATH
    if patch_only and loader_only:
        raise ValueError('patch_only and loader_only exclude each other')
    if loader_only and burst_sound_path is not None:
        raise ValueError('Burst sound belongs to the card patch, not the resident loader')
    if not loader_only:
        from .features.photo.face_v2 import check_presets
        check_presets(presets)
    write_pat = False if loader_only else needs_fat32_pat(folder, fat32_compat)
    mods = [] if loader_only else [m if isinstance(m, mod_set.ModFile) else mod_set.load(m) for m in mods]
    core_api = bool(core_api or mods)
    if not overwrite:
        existing = [str(path) for path in kit_outputs(folder, patch_only, loader_only, mods, fat32_compat=write_pat)
                    if path.exists()]
        if existing:
            raise ValueError(f'Refusing to overwrite: {", ".join(existing)}')
    stock = extract_eg(Path(source_path).read_bytes())
    from .platform import profile as camera_profile
    profile = camera_profile.get()
    problems = profile.verify(stock)
    if problems:
        raise ValueError(f'{profile.model} {profile.firmware} profile: ' + '; '.join(problems))
    resident_from = 'built'
    if patch_only:
        present = [path.exists() for path in (eg, meta)]
        if all(present):
            resident, resident_from = load_resident(eg, meta), 'folder'
        elif rebuild_resident and not any(present):
            resident, resident_from = build_resident(stock), 'program'
        elif rebuild_resident:
            raise ValueError(f'{folder} has only one of {RESIDENT_NAME} and {REPORT_NAME}')
        else:
            raise ValueError(f'Updating only the card file needs the flashed {RESIDENT_NAME} '
                             f'and {REPORT_NAME} in {folder}')
    else:
        resident = build_resident(stock)
    tag = build_tag or default_build_tag()
    blob = card_report = None
    if not loader_only:
        presets = [presets] if isinstance(presets, str) else list(presets)
        preset = presets[0] if len(presets) == 1 else presets
        pcm = _burst_pcm(source_path, preset, menu_tab, ready_banner, burst_sound_path)
        patch, card_report = build_card(stock, preset, resident, menu_tab=menu_tab,
                                        build_tag=tag, burst_sound=pcm,
                                        ready_banner=ready_banner, banner_debug=banner_debug,
                                        ptp_xfer=ptp_xfer, core_api=core_api)
        blob = pack(patch)
        if mods:
            mod_set.check(mods, card_report['features'].get('core_api'), patch.edits)
    restore = _restore_check(stock, resident, None if loader_only else patch, mods, resident_from == 'built')
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    text_mode = 'w' if overwrite else 'x'
    bin_mode = 'wb' if overwrite else 'xb'
    if not patch_only:
        report = resident.report
        report['container_sha256'] = CONTAINER_SHA256
        if card_report:
            report['card_patch'] = dict(presets=presets, menu_tab=menu_tab, **card_report['card'])
            core = card_report['features'].get('core_api')
            if core:    # what mods can rely on (tools/build_mod.py --check --kit)
                report['card_patch']['core_api'] = dict(api_version=core['api_version'], flags=core['flags'],
                                                        max_mods=core['max_mods'], stock=core.get('stock', {}))
        with meta.open(text_mode, encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
        with eg.open(bin_mode) as f:
            f.write(resident.image)
        loader_info_path.parent.mkdir(parents=True, exist_ok=True)
        loader_info_path.write_text(json.dumps(loader_info_payload(resident, tag), indent=2, ensure_ascii=False) + '\n',
                                    encoding='utf-8', newline='\n')
        written += [eg, meta, loader_info_path]
    if blob is not None:
        patch_path.parent.mkdir(parents=True, exist_ok=True)
        with patch_path.open(bin_mode) as f:
            f.write(blob)
        written.append(patch_path)
        if write_pat:
            with pat_path.open(bin_mode) as f:
                f.write(blob)
            written.append(pat_path)
        for relative, data in (mod_set.files(mods) if mods else {}).items():
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open(bin_mode) as f:
                f.write(data)
            written.append(path)
    return dict(resident=resident, resident_from=resident_from, resident_sha256=hashlib.sha256(resident.image).hexdigest(),
                patch_bytes=None if blob is None else len(blob),
                fat32_compat=bool(blob is not None and write_pat),
                filesystem=volume_filesystem(folder),
                card=card_report and card_report['card'],
                enabled=card_report.get('enabled_features', []) if card_report else [], written=written,
                core_api=bool(card_report and 'core_api' in card_report['features']),
                mods=[m.describe() for m in mods], restore=restore, profile=profile.key)


def _restore_check(stock, resident, patch, mods, check_resident):
    """Reverse-restore check (restore_check) of what a kit writes; raises before anything is written."""
    from . import restore_check
    results = [restore_check.check_resident(stock, resident.image, resident.report)] if check_resident else []
    if patch is not None:
        named = [('WL.PATCH', patch)] + [(m.name, parse(m.blob)) for m in mods]
        results += restore_check.check_card(resident.image, named, resident.identity)
    problems = [p for r in results for p in r.problems]
    if problems:
        raise ValueError('Reverse-restore check failed: ' + '; '.join(problems[:8]))
    return [r.describe() for r in results]
