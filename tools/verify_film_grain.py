# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Execute the film grain gate, hook and C payload under Unicorn.

Enters at the stock JPEG encode gateway 0x10096EE6 of the built image, as a
capture-context caller would, and compares the luma plane byte for byte with
z30_extensions.host.film_grain.grain_plane. The chroma plane must not change.

Boundaries replaced by the fixture: the extension menu state getter, the two
stock cache services (recorded, not modelled), and the CP15 reads the payload
makes (SCTLR, TTBCR, ATS1CPW/PAR), which Unicorn has no MMU for. The PAR model
is identity mapped with chosen attributes; real camera page tables, the real
encoder and the capture task are not involved, so this does not prove which
frames the camera sends through the gate, nor its timing.

Write to NEF: runs the stock crd XMP writer 0x101B862E (synthetic context, as
tools/verify_aspect_xmp_crop.py) and checks the Lightroom grain elements against
the stock text: present exactly when style and the row are on, inside the crd:
block, never overflowing; with aspect-profiles in the build, before its crs: crop.
Lightroom import is not executed.
"""
import argparse
import json
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

Y_BASE, C_BASE = 0x70000000, 0x74000000
FAKE_PAR = Y_BASE + 0x1F00000     # inside the mapped luma area, past any test frame
FAKE_PIPE = FAKE_PAR + 0x100
# pipe_stage stand-in: the whole plane in PIPE_ROWS-row strips on the plane itself, last to
# first, alternately as caller (who 0) and worker (who 1).
FAKE_PIPE_SRC = ('push {r4-r11,lr};sub sp,#92;mov r4,r0;mov r5,r1;mov r6,r2;movs r0,#0;str r0,[sp,#84];str r0,[sp,#88];'
                 'ldrh r7,[r6,#12];add r8,r7,#7;lsrs r8,r8,#3;'
                 'fs_lp:subs r8,#1;blt fs_out;lsls r9,r8,#3;add r10,r9,#8;cmp r10,r7;it hi;movhi r10,r7;'
                 'sub r10,r10,r9;ldrh r0,[r6,#2];str r0,[sp,#8];ldr r1,[r6,#20];mla r1,r9,r0,r1;str r1,[sp,#0];'
                 'ldrb r11,[r6];str r11,[sp,#28];mov r2,r9;cmp r11,#2;it eq;lsreq r2,r2,#1;'
                 'ldrh r0,[r6,#4];str r0,[sp,#12];ldr r1,[r6,#24];mla r1,r2,r0,r1;str r1,[sp,#4];'
                 'str r9,[sp,#16];str r10,[sp,#20];ldrh r0,[r6,#10];str r0,[sp,#24];'
                 'mov r0,r5;mov r1,sp;and r2,r8,#1;blx r4;b fs_lp;'
                 'fs_out:movs r0,#0;add sp,#92;pop {r4-r11,pc};')
DESCRIPTOR, ARGS, CTX, INFO, FAKE_STATE = 0x50000000, 0x50000100, 0x50000200, 0x50010000, 0x50020000
MS_CLOCK = 0xC18EB098
CLOCK = 0x0012D687
FLUSH, CLEAN = 0x10204B7C, 0x10204B0C
KIND_OFFSET = 0x228
# PAR attribute bits (short-descriptor format): inner [6:4], outer [3:2].
UNCACHED, CACHED, DEVICE = 0x000, 0x05 << 4 | 1 << 2, 0x03 << 4
BACKGROUND_C = 0x83


def background_y(stride, height):
    """Diagonal ramp through every luma value plus flat black and white bands (saturation)."""
    ramp = bytes(range(256)) * (stride // 256 + 2)
    rows = []
    for row in range(height):
        if row % 97 < 6:
            rows.append(bytes((0 if row % 2 else 255,)) * stride)
        else:
            rows.append(ramp[(row * 3) % 256:(row * 3) % 256 + stride])
    return b''.join(rows)


class Frame:
    def __init__(self, stock, image, report):
        from native_runtime import Context
        from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
        from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1
        from z30_extensions.features.photo import date_stamp
        self.date_stamp = date_stamp
        self.report = report
        self.grain = report['features']['film_grain']
        self.control = report['features']['film_grain_control']
        self.stamp = report['features'].get('date_stamp_control')
        self.context = Context(stock, image)
        self.u = u = self.context.u
        u.mem_map(Y_BASE, 0x2000000)
        u.mem_map(C_BASE, 0x2000000)
        get = int(report['features']['menu_framework']['functions']['get'], 16)
        self.state = FAKE_STATE
        self.cache, self.writes = [], []
        self.watch_writes = True
        self.par_attributes = UNCACHED
        self.par_override = {}
        self.ats = None
        self.payload = int(self.grain['payload'], 16) & ~1
        self.payload_end = self.payload + self.grain['payload_bytes']
        self.counted = None

        def leave(value):
            u.reg_write(UC_ARM_REG_R0, value)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def get_state(unicorn, address, size, data):
            leave(self.state)

        def maintain(unicorn, address, size, data):
            self.cache.append((address, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1), len(self.writes)))
            leave(0)

        def write(unicorn, access, address, size, value, data):
            if self.watch_writes:
                self.writes.append((address, size))

        u.hook_add(UC_HOOK_CODE, get_state, begin=get & ~1, end=get & ~1)
        for address in {FLUSH, CLEAN, date_stamp.CACHE_CLEAN_INVALIDATE, date_stamp.CACHE_CLEAN}:
            u.hook_add(UC_HOOK_CODE, maintain, begin=address, end=address)
        u.hook_add(UC_HOOK_MEM_WRITE, write, begin=Y_BASE, end=C_BASE + 0x2000000)
        self._coprocessor_hooks()

    def _coprocessor_hooks(self):
        """Emulate the payload's MRC/MCR p15 instructions (Unicorn runs without an MMU)."""
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0
        u = self.u
        sites = {}
        code = bytes(u.mem_read(self.payload, self.payload_end - self.payload))
        for offset in range(0, len(code) - 3, 2):
            first, second = struct.unpack_from('<2H', code, offset)
            if first & 0xFF10 == 0xEE10 and (second >> 8) & 15 == 15 and second & 0x10:
                sites[self.payload + offset] = (first & 0xFFFF, second)
            elif first & 0xFF10 == 0xEE00 and (second >> 8) & 15 == 15 and second & 0x10:
                sites[self.payload + offset] = (first & 0xFFFF, second)
        if not sites:
            raise AssertionError('no CP15 accesses found in the payload')

        def emulate(unicorn, address, size, data):
            first, second = sites[address]
            load = bool(first & 0x10)
            crn, opc1 = first & 15, (first >> 5) & 7
            rt, crm, opc2 = second >> 12, second & 15, (second >> 5) & 7
            key = (opc1, crn, crm, opc2)
            if load:
                if key == (0, 1, 0, 0):
                    value = 0x00C5187D          # SCTLR: MMU on
                elif key == (0, 2, 0, 2):
                    value = 0                   # TTBCR: short descriptors
                elif key == (0, 7, 4, 0):
                    va = self.ats
                    value = self.par_override.get(va, (va & 0xFFFFF000) | self.par_attributes)
                else:
                    raise AssertionError(f'unexpected CP15 read {key} at {address:#x}')
                u.reg_write(UC_ARM_REG_R0 + rt, value)
            else:
                if key != (0, 7, 8, 1):
                    raise AssertionError(f'unexpected CP15 write {key} at {address:#x}')
                self.ats = u.reg_read(UC_ARM_REG_R0 + rt)
            u.reg_write(UC_ARM_REG_PC, (address + 4) | 1)

        for address in sites:
            u.hook_add(UC_HOOK_CODE, emulate, begin=address, end=address)
        self.cp15_sites = len(sites)

    def setup(self, width, height, stride, style, strength_code, kind, image_format=1, stamp_mode=0):
        u = self.u
        self.width, self.height, self.stride = width, height, stride
        self.y_before = background_y(stride, height)
        u.mem_write(Y_BASE, self.y_before)
        u.mem_write(C_BASE, bytes((BACKGROUND_C,)) * (stride * height))
        descriptor = bytearray(0x20)
        descriptor[0] = image_format
        struct.pack_into('<3H', descriptor, 2, stride, stride, stride)
        struct.pack_into('<2H', descriptor, 0xA, width, height)
        struct.pack_into('<2I', descriptor, 0x14, Y_BASE, C_BASE)
        u.mem_write(DESCRIPTOR, bytes(descriptor))
        u.mem_write(ARGS, struct.pack('<I', DESCRIPTOR))
        u.mem_write(CTX + 0x30C, bytes(4))
        u.mem_write(CTX + 0x310, bytes(4))
        u.mem_write(CTX + 0x320, bytes(4))
        u.mem_write(CTX + self.date_stamp.INFO_FIELD, struct.pack('<I', INFO))
        u.mem_write(INFO + KIND_OFFSET, bytes((kind,)))
        u.mem_write(INFO + self.date_stamp.DATE_OFFSET, struct.pack('<H5B', 2026, 11, 25, 21, 30, 0))
        base = FAKE_STATE + self.control['state_offset']
        u.mem_write(base, bytes(64))
        u.mem_write(base, struct.pack('<I', style))
        u.mem_write(base + 8, struct.pack('<I', strength_code))
        if self.stamp:
            u.mem_write(FAKE_STATE + self.stamp['state_offset'], struct.pack('<I', stamp_mode))
            u.mem_write(FAKE_STATE + self.stamp['color_offset'], struct.pack('<I', 0))
        u.mem_write(MS_CLOCK, struct.pack('<I', CLOCK))
        self.par_attributes, self.par_override = UNCACHED, {}

    def state_words(self):
        return struct.unpack('<16I', bytes(self.u.mem_read(FAKE_STATE + self.control['state_offset'], 64)))

    def state_text(self):
        raw = bytes(self.u.mem_read(FAKE_STATE + self.control['state_offset'] + 40, 24))
        return raw.split(b'\0')[0].decode('ascii')

    def run(self, site, count_instructions=False):
        from native_runtime import STACK
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R4, UC_ARM_REG_R5,
                                       UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10,
                                       UC_ARM_REG_R11, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_CPSR)
        u = self.u
        lr = site + 5
        saved = {UC_ARM_REG_R7: 0x77770007, UC_ARM_REG_R8: 0x77770008, UC_ARM_REG_R9: 0x77770009,
                 UC_ARM_REG_R10: 0x7777000A, UC_ARM_REG_R11: 0x7777000B, UC_ARM_REG_R4: CTX}
        for register, value in saved.items():
            u.reg_write(register, value)
        top = STACK + 0xF0000
        u.reg_write(UC_ARM_REG_SP, top)
        u.reg_write(UC_ARM_REG_R0, ARGS)
        u.reg_write(UC_ARM_REG_LR, lr)
        self.cache.clear()
        self.writes.clear()
        handle = None
        self.counted = 0
        if count_instructions:
            def count(unicorn, address, size, data):
                self.counted += 1
            handle = u.hook_add(UC_HOOK_CODE, count, begin=self.payload, end=self.payload_end)
        resume = self.date_stamp.RESUME
        masked = u.reg_read(UC_ARM_REG_CPSR) & 0x80
        start = time.time()
        u.emu_start(self.date_stamp.ENCODE_GATEWAY | 1, resume, timeout=0, count=2_000_000_000)
        self.seconds = time.time() - start
        if handle is not None:
            u.hook_del(handle)
        assert u.reg_read(UC_ARM_REG_PC) == resume
        # The displaced stock entry ran once with the caller's state.
        assert u.reg_read(UC_ARM_REG_SP) == top - 24
        assert u.reg_read(UC_ARM_REG_R0) == ARGS and u.reg_read(UC_ARM_REG_R5) == ARGS
        assert u.reg_read(UC_ARM_REG_R6) == 1 and u.reg_read(UC_ARM_REG_R1) == 0
        for register, value in saved.items():
            assert u.reg_read(register) == value
        frame = struct.unpack('<6I', bytes(u.mem_read(top - 24, 24)))
        assert frame == (CTX, frame[1], frame[2], 0x77770007, 0x77770008, lr), frame
        assert u.reg_read(UC_ARM_REG_CPSR) & 0x80 == masked, 'interrupt mask changed'

    def use_par_for(self, pipe=False):
        """Rebuild the grain hook with a par_for stand-in at FAKE_PAR that runs the chunks last to
        first, alternately as the caller (who 0) and the worker (who 1). Returns the old hook bytes."""
        from z30_extensions.assembly import assemble
        from z30_extensions.features.photo import film_grain
        fake = ('push {r4-r9,lr};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;'
                'add r8,r6,r7;subs r8,#1;udiv r8,r8,r7;'
                'fp_lp:subs r8,#1;blt fp_out;mul r1,r8,r7;add r2,r1,r7;cmp r2,r6;it hi;movhi r2,r6;'
                'and r3,r8,#1;mov r0,r5;blx r4;b fp_lp;fp_out:movs r0,#0;pop {r4-r9,pc};')
        self.u.mem_write(FAKE_PAR, assemble(fake, FAKE_PAR, 0x100))
        addr = int(self.grain['hook'], 16) & ~1
        old = bytes(self.u.mem_read(addr, film_grain.HOOK_BYTES))
        get = int(self.report['features']['menu_framework']['functions']['get'], 16)
        self.u.mem_write(FAKE_PIPE, assemble(FAKE_PIPE_SRC, FAKE_PIPE, 0x100))
        hook = film_grain._hook(get, self.control['state_offset'], int(self.grain['data'], 16), self.payload, FAKE_PAR,
                                FAKE_PIPE if pipe else 0)
        self.u.mem_write(addr, assemble(hook, addr, film_grain.HOOK_BYTES))
        return old

    def restore_hook(self, old):
        self.u.mem_write(int(self.grain['hook'], 16) & ~1, old)

    def luma(self):
        return bytes(self.u.mem_read(Y_BASE, self.stride * self.height))

    def chroma_untouched(self):
        return bytes(self.u.mem_read(C_BASE, self.stride * self.height)) == bytes((BACKGROUND_C,)) * (
            self.stride * self.height)

    def expected(self, style, strength_code, preview, calls=1):
        from z30_extensions.host import film_grain as host
        strength = host.STRENGTH_ORDER[strength_code]
        seed = (CLOCK ^ Y_BASE ^ ((calls * host.SEED_ROW) & host.M32)) | 1
        return host.grain_plane(self.y_before, self.stride, self.width, self.height, style, strength, preview, seed)


SITE_MAIN, SITE_SECOND, PREVIEW_A, PREVIEW_B, PREVIEW_C = (0x100A6198, 0x100A6304, 0x100A6540, 0x100A66AE,
                                                           0x100A684A)


def check_cache_order(frame):
    """Cacheable plane: per row, flush before its first write and clean after its last."""
    rows = {}
    for address, base, length, index in frame.cache:
        row = (base - Y_BASE) // frame.stride
        rows.setdefault(row, []).append((address, base, length, index))
    assert len(rows) == frame.height
    writes_by_row = {}
    for i, (address, _) in enumerate(frame.writes):
        writes_by_row.setdefault((address - Y_BASE) // frame.stride, []).append(i)
    for row, calls in rows.items():
        assert [c[0] for c in calls] == [FLUSH, CLEAN], (row, calls)
        assert calls[0][1] == calls[1][1] == Y_BASE + row * frame.stride
        assert calls[0][2] == calls[1][2] == 4 * (frame.width // 4) <= 0x45000
        indexes = writes_by_row.get(row, [])
        assert indexes and calls[0][3] <= indexes[0] and calls[1][3] > indexes[-1], row


def check_pixels(frame):
    from z30_extensions.host import film_grain as host
    cases = []
    sizes = ((1620, 1080, 1632), (640, 424, 640), (160, 120, 160), (1032, 600, 1040), (1280, 520, 1280))
    combos = [(host.STYLE_FUJI400, 0), (host.STYLE_HP5, 3), (host.STYLE_FUJI400, 5), (host.STYLE_HP5, 1),
              (host.STYLE_FUJI400, 2)]
    for (width, height, stride), (style, code) in zip(sizes, combos):
        for site, kind, preview in ((SITE_MAIN, 3, False), (PREVIEW_A, 3, True)):
            frame.setup(width, height, stride, style, code, kind)
            frame.run(site, count_instructions=(width == 640 and not preview))
            got, want = frame.luma(), frame.expected(style, code, preview)
            assert got == want, (width, height, style, code, preview,
                                 next(i for i, (a, b) in enumerate(zip(got, want)) if a != b))
            assert got != frame.y_before and frame.chroma_untouched()
            assert not frame.cache, 'uncached plane needs no maintenance'
            words = frame.state_words()
            if not preview:
                assert words[3] == 1 and words[5] == 1 and frame.state_text().endswith(' ms n #1'), frame.state_text()
                assert words[8] == width | height << 16 and words[9] == site + 5
            else:
                assert words[3] == 0 and frame.state_text() == '', 'previews do not overwrite the readout'
            case = dict(width=width, height=height, stride=stride, style=host.STYLES[style],
                        strength=host.STRENGTH_ORDER[code], preview=preview)
            if frame.counted:
                case['payload_instructions'] = frame.counted
                case['instructions_per_pixel'] = round(frame.counted / (width * height), 2)
            cases.append(case)
    # Cacheable memory: same pixels, and each row is maintained around its writes.
    frame.setup(640, 424, 640, host.STYLE_HP5, 4, 3)
    frame.par_attributes = CACHED
    frame.run(SITE_MAIN)
    assert frame.luma() == frame.expected(host.STYLE_HP5, 4, False)
    check_cache_order(frame)
    assert frame.state_text().endswith(' ms c #1'), frame.state_text()
    cases.append(dict(cacheable_plane_row_maintenance=True, rows=frame.height))
    # Recording kinds: RAW+JPEG grains main, distinct +0x310 NEF full preview, and previews;
    # RAW only grains NEF full preview and previews B/C.
    for site, kind, preview, second_p in (
        (SITE_MAIN, 0, False, 0),
        (SITE_SECOND, 1, False, 0),
        (SITE_SECOND, 0, False, 0x60001000),
        (PREVIEW_A, 0, True, 0),
        (PREVIEW_B, 0, True, 0),
        (PREVIEW_C, 0, True, 0),
        (PREVIEW_B, 1, True, 0),
        (PREVIEW_C, 1, True, 0),
    ):
        frame.setup(1032, 600, 1040, host.STYLE_FUJI400, 0, kind)
        if second_p:
            frame.u.mem_write(CTX + 0x310, struct.pack('<I', second_p))
        frame.run(site)
        assert frame.luma() == frame.expected(host.STYLE_FUJI400, 0, preview), (site, kind)
        cases.append(dict(site=hex(site), kind=kind, grain=True))
    # par_for: rows in 32-row chunks, last to first, alternately as caller and worker -> same pixels.
    hook = frame.use_par_for()
    for width, height, stride, cached in ((1032, 600, 1040, False), (640, 424, 640, True)):
        frame.setup(width, height, stride, host.STYLE_HP5, 2, 3)
        frame.par_attributes = CACHED if cached else UNCACHED
        frame.run(SITE_MAIN)
        assert frame.luma() == frame.expected(host.STYLE_HP5, 2, False), ('par_for', width, height)
        if cached:
            check_cache_order(frame)
        cases.append(dict(par_for_chunks=True, width=width, height=height, cached=cached))
    frame.restore_hook(hook)
    # Fused pipeline: the grain as a strip stage (rows given by their image numbers) -> same pixels.
    hook = frame.use_par_for(pipe=True)
    for width, height, stride in ((1032, 600, 1040), (640, 421, 640)):
        frame.setup(width, height, stride, host.STYLE_HP5, 2, 3)
        frame.par_attributes = UNCACHED
        frame.run(SITE_MAIN)
        assert frame.luma() == frame.expected(host.STYLE_HP5, 2, False), ('pipeline', width, height)
        cases.append(dict(pipeline_strips=True, width=width, height=height))
    frame.restore_hook(hook)
    return cases


def check_passthrough(frame):
    from z30_extensions.host import film_grain as host
    from unicorn.arm_const import UC_ARM_REG_CPSR
    cases = []
    good = (640, 424, 640)

    def untouched(name, site=SITE_MAIN, style=host.STYLE_FUJI400, kind=3, before=None, image_format=1,
                  code=None, size=good):
        frame.state = FAKE_STATE
        frame.setup(*size, style, 0, kind, image_format)
        if before:
            before()
        frame.run(site)
        assert not frame.writes and not frame.cache, name
        assert frame.luma() == frame.y_before and frame.chroma_untouched(), name
        if code is not None:
            words = frame.state_words()
            assert words[3] == code and frame.state_text() == f'skip {code}', (name, words[3], frame.state_text())
        cases.append(dict(passthrough=name, **({'result': code} if code is not None else {})))

    untouched('style OFF', style=host.STYLE_OFF)
    untouched('unknown saved style', style=3)
    untouched('RAW only, main-image call', kind=1)
    untouched('kind 2', kind=2)
    untouched('JPEG only, NEF preview call', site=SITE_SECOND, kind=3)
    untouched('RAW+JPEG, NEF preview call (shared +0x310=0)', site=SITE_SECOND, kind=0)
    def same_plane():
        frame.u.mem_write(CTX + 0x30C, struct.pack('<I', 0x60000000))
        frame.u.mem_write(CTX + 0x310, struct.pack('<I', 0x60000000))
    untouched('RAW+JPEG, NEF preview call (+0x310 == +0x30C)', site=SITE_SECOND, kind=0, before=same_plane)
    untouched('RAW only, preview A', site=PREVIEW_A, kind=1)
    for site, done_off in ((PREVIEW_B, 0x14), (PREVIEW_C, 0x18)):
        def mark_done(off=done_off):
            out = CTX + 0x400
            frame.u.mem_write(CTX + 0x320, struct.pack('<I', out))
            frame.u.mem_write(out + off, struct.pack('<I', 1))
        untouched(f'RAW+JPEG, preview {site:#x} second pass', site=site, kind=0, before=mark_done)
    for caller in (0x1009F11E, 0x1009F25A, 0x1009F83A, 0x100A0BE6):
        untouched(f'other encode caller {caller:#x}', site=caller)

    def clear_state():
        frame.state = 0
    untouched('framework not initialised', before=clear_state)
    frame.state = FAKE_STATE

    def clear_info():
        frame.u.mem_write(CTX + frame.date_stamp.INFO_FIELD, bytes(4))
    untouched('capture info missing', before=clear_info)

    def clear_descriptor():
        frame.u.mem_write(ARGS, bytes(4))
    untouched('descriptor missing', before=clear_descriptor, code=3)
    untouched('unsupported format', image_format=3, code=3)

    def misalign():
        frame.u.mem_write(DESCRIPTOR + 0x14, struct.pack('<I', Y_BASE + 2))
    untouched('misaligned luma base', before=misalign, code=3)

    def overlap():
        frame.u.mem_write(DESCRIPTOR + 0x18, struct.pack('<I', Y_BASE + 640 * 100))
    untouched('luma runs into chroma', before=overlap, code=3)

    def narrow_stride():
        frame.u.mem_write(DESCRIPTOR + 2, struct.pack('<H', 600))
    untouched('stride below width', before=narrow_stride, code=3)

    def fault():
        frame.par_override = {Y_BASE + 0x10000: 1}
    untouched('a page faults', before=fault, code=5)

    def moved():
        frame.par_override = {Y_BASE + 0x20000: (Y_BASE + 0x30000) & 0xFFFFF000}
    untouched('CPU address differs from the physical address', before=moved, code=5)

    def device():
        frame.par_attributes = DEVICE
    untouched('device memory', before=device, code=6)

    def user_mode():
        cpsr = frame.u.reg_read(UC_ARM_REG_CPSR)
        frame.u.reg_write(UC_ARM_REG_CPSR, (cpsr & ~31) | 0x10)
    try:
        untouched('user mode', before=user_mode, code=4)
    finally:
        cpsr = frame.u.reg_read(UC_ARM_REG_CPSR)
        frame.u.reg_write(UC_ARM_REG_CPSR, (cpsr & ~31) | 0x13)
    return cases


def check_with_stamp(frame):
    """Both features: grain first, then the date blended on top."""
    from z30_extensions.host import date_stamp as stamp_host, film_grain as host
    if not frame.stamp:
        return []
    width, height, stride = 1280, 720, 1296
    frame.setup(width, height, stride, host.STYLE_FUJI400, 0, 3, stamp_mode=stamp_host.MODE_DATE)
    frame.run(SITE_MAIN)
    y_plane = bytearray(frame.expected(host.STYLE_FUJI400, 0, False))
    c_plane = bytearray(bytes((BACKGROUND_C,)) * (stride * height))
    assert stamp_host.stamp_frame(y_plane, c_plane, width, height, stride, stride, 1,
                                  (2026, 11, 25, 21, 30, 0), stamp_host.MODE_DATE, 0, 0)
    assert frame.luma() == bytes(y_plane)
    assert bytes(frame.u.mem_read(C_BASE, stride * height)) == bytes(c_plane)
    return [dict(grain_then_date_stamp=True)]


def check_full_frame(frame):
    from z30_extensions.host import film_grain as host
    frame.watch_writes = False
    frame.setup(5568, 3712, 5568, host.STYLE_FUJI400, 0, 3)
    frame.run(SITE_MAIN)
    seconds = frame.seconds
    assert frame.luma() == frame.expected(host.STYLE_FUJI400, 0, False)
    frame.watch_writes = True
    return [dict(full_frame=[5568, 3712], unicorn_seconds=round(seconds, 1))]


def check_menu(stock, image, report):
    """FILM page under the settings fixture: save, fresh-boot restore and picker callbacks."""
    from verify_sound_settings import Fixture
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0
    from z30_extensions.features.photo.film_grain_ui import MAGIC
    from z30_extensions.host.config import CFG_CAMERA_PATH, unpack_config
    report = dict(report, features=dict(report['features'], shutter_sound=report['features']['menu_framework']))
    control = report['features']['film_grain_control']
    offset, strength, nef = control['state_offset'], control['strength_offset'], control['nef_offset']
    functions = {key: int(value, 16) for key, value in control['functions'].items()}
    path = 'A:\\' + control['settings_file']
    cases = []
    record = lambda enabled, selected: struct.pack('<4I', MAGIC, enabled, selected,
                                                   ~(MAGIC ^ enabled ^ selected) & 0xFFFFFFFF)
    for style, code, write in ((1, 0, 0), (2, 5, 1), (0, 3, 1), (1, 4, 1), (2, 2, 0)):
        files = {}
        first = Fixture(stock, image, report, files, properties={})
        first.set(offset, style)
        first.set(strength, code)
        first.set(nef, write)
        assert first.call(functions['grain_save']) == 1
        assert unpack_config(files[CFG_CAMERA_PATH])[MAGIC] == (code | write << 8, style, 0, 0)
        second = Fixture(stock, image, report, files, properties={})
        assert (second.word(offset), second.word(strength), second.word(nef)) == (style, code, write)
        assert not second.opened
        cases.append(dict(fresh_boot_restores=dict(style=style, strength_code=code, write_to_nef=write)))
    # A record saved before the row existed (no bit 8) restores with Write to NEF off.
    fixture = Fixture(stock, image, report, {path: record(4, 2)}, properties={})
    assert (fixture.word(offset), fixture.word(strength), fixture.word(nef)) == (2, 4, 0)
    cases.append(dict(record_without_nef_bit_restores_off=True))
    valid = record(1, 2)
    for payload in (b'', valid[:8], valid + b'X', valid[:-1] + b'\0', record(6, 1), record(0, 3),
                    record(0x106, 1), record(0x200, 1), record(0x301, 1)):
        fixture = Fixture(stock, image, report, {path: payload}, properties={})
        assert fixture.word(offset) == 0 and fixture.word(strength) == 0 and fixture.word(nef) == 0
        assert not fixture.opened
    cases.append(dict(invalid_records_stay_off=9))
    fixture = Fixture(stock, image, report, {}, properties={})
    navigation = []

    def boundary(u, address, size, name):
        if name == 'picker_show':
            descriptor = u.reg_read(UC_ARM_REG_R0)
            navigation.append(int.from_bytes(u.mem_read(descriptor + 12, 4), 'little'))
        else:
            navigation.append(name)
        fixture.ret(0)
    for name in ('picker_show', 'show_error'):
        address = fixture.f[name] & ~1
        fixture.u.hook_add(UC_HOOK_CODE, boundary, name, begin=address, end=address)
    page = fixture.state + control['page_offset']
    for row, field, expected in ((0, offset, 1), (0, offset, 2), (0, offset, 0), (1, strength, 1),
                                 (1, strength, 2), (1, strength, 3), (1, strength, 4), (1, strength, 5),
                                 (1, strength, 0), (2, nef, 1), (2, nef, 0), (2, nef, 1)):
        navigation.clear()
        fixture.u.mem_write(page + 22, struct.pack('<2H', row, 0))
        fixture.call(functions['grain_action'], (page,))
        callback = functions['grain_pick_' + ('style', 'strength', 'nef')[row]]
        assert navigation == [callback]
        choice = (expected + 2) % 6 if row == 1 else expected
        assert fixture.call(callback, (choice, page)) == 1
        assert fixture.word(field) == expected
        fixture.set(field, 0xFFFFFFFF)
        fixture.call(functions['grain_restore'])
        assert fixture.word(field) == expected
    cases.append(dict(pickers_save_and_restore=True))
    before = (fixture.word(offset), fixture.word(strength), fixture.word(nef))
    navigation.clear()
    fixture.u.mem_write(page + 22, struct.pack('<2H', 3, 0))
    fixture.call(functions['grain_action'], (page,))
    assert (fixture.word(offset), fixture.word(strength), fixture.word(nef)) == before and not navigation
    cases.append(dict(rows_past_the_last_do_nothing=True))
    fixture.short_write = True
    assert fixture.call(functions['grain_pick_style'], (1, page)) == 0
    assert fixture.word(offset) == 1 and fixture.word(52) == 8 and navigation == ['show_error']
    cases.append(dict(save_failure_keeps_choice_and_reports=True))
    return cases


def check_crd(stock, image, report):
    """Write to NEF through the stock crd writer: elements, placement, room and every off case."""
    import xml.dom.minidom
    from native_runtime import Context
    from verify_aspect_xmp_crop import run
    from verify_sound_settings import Fixture
    from z30_extensions.features.photo.film_grain import CRD_ROOM, lightroom_grain
    from z30_extensions.host import film_grain as host
    report = dict(report, features=dict(report['features'], shutter_sound=report['features']['menu_framework']))
    control = report['features']['film_grain_control']
    crd = report['features']['film_grain']['nef_crd']
    aspect = report['features'].get('aspect_profiles')
    offset, strength, nef = control['state_offset'], control['strength_offset'], control['nef_offset']
    written, skipped, left = (crd['record'][k] for k in ('written', 'skipped', 'bytes_left'))
    closer = '</rdf:Description>'
    base, base_len, _, overflow = run(Context(stock, stock))
    assert overflow == 0 and base.endswith(closer)
    properties = {0x501: 2, 0x188c: 0}
    fixture = Fixture(stock, image, report, {}, properties=properties)
    if aspect:
        aspect_state = fixture.call(int(aspect['functions']['aspect_get'], 16))
        fixture.u.mem_write(aspect_state, struct.pack('<I', 0))
    host_strength = list(host.STRENGTH_ORDER)
    cases = []

    def setting(style, code, write):
        fixture.set(offset, style); fixture.set(strength, code); fixture.set(nef, write)

    def grain(style, code):
        amount, size, frequency = lightroom_grain(style, host_strength[code])
        return (f'<crd:GrainAmount>{amount}</crd:GrainAmount><crd:GrainSize>{size}</crd:GrainSize>'
                f'<crd:GrainFrequency>{frequency}</crd:GrainFrequency>')

    def parse(text):
        xml.dom.minidom.parseString(
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            + text + '</rdf:RDF></x:xmpmeta>')
    for style, code, write, why in ((0, 0, 1, 'style OFF'), (1, 0, 0, 'row OFF'), (2, 3, 0, 'row OFF'),
                                    (3, 0, 1, 'unknown style'), (1, 6, 1, 'strength code out of range'),
                                    (1, 0, 2, 'row value 2 counts as ON'),):
        setting(style, code, write)
        text = run(fixture)[0]
        if write == 2:
            assert text == base[:-len(closer)] + grain(style, code) + closer, why
        else:
            assert text == base, why
        cases.append(dict(style=style, strength_code=code, row=write, grain=text != base, case=why))
    before = fixture.word(written)
    for style in (host.STYLE_FUJI400, host.STYLE_HP5):
        for code in range(host.STRENGTHS):
            setting(style, code, 1)
            text, length, remaining, overflow = run(fixture)
            assert overflow == 0 and length == len(text)
            assert text == base[:-len(closer)] + grain(style, code) + closer, (style, code, text[-160:])
            parse(text)
            assert fixture.word(left) == 0x7FF - (base_len - len(closer))
            cases.append(dict(style=host.STYLES[style], strength=host_strength[code],
                              lightroom=lightroom_grain(style, host_strength[code]), grain=True))
    assert fixture.word(written) == before + 2 * host.STRENGTHS
    # Room: the elements go in only with CRD_ROOM bytes left before the closer; never overflow.
    setting(1, 3, 1)
    elements = grain(1, 3)
    for spare in (len(closer) + 1, CRD_ROOM - 1, CRD_ROOM):
        skipped_before = fixture.word(skipped)
        text, _, _, overflow = run(fixture, capacity=base_len - len(closer) + spare)
        assert overflow == 0, spare
        fits = spare >= CRD_ROOM
        assert text == (base[:-len(closer)] + elements + closer if fits else base), spare
        assert fixture.word(skipped) == skipped_before + (not fits)
        cases.append(dict(bytes_left_before_closer=spare, grain=fits))
    if aspect:
        crop = aspect['xmp_crop']
        selection = 1
        fixture.u.mem_write(aspect_state, struct.pack('<I', selection))
        text, _, _, overflow = run(fixture)
        assert overflow == 0
        head = base[:-len(closer)] + elements + closer
        assert text.startswith(head) and len(text) == len(head) + crop['text_bytes'], text[-400:]
        assert '<crs:HasCrop>True</crs:HasCrop>' in text[len(head):]
        parse(text)
        cases.append(dict(with_aspect_crop=True, order='crd grain, closer, crs crop'))
        setting(0, 0, 0)
        text = run(fixture)[0]
        assert text.startswith(base) and len(text) == len(base) + crop['text_bytes']
        cases.append(dict(with_aspect_crop=True, grain=False))
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--preset', nargs='+', default=['film-grain'])
    parser.add_argument('--full-frame', action='store_true', help='also grain one 5568x3712 frame (slow)')
    parser.add_argument('--output', type=Path, default=ROOT / 'build/research/film-grain/verify.json')
    args = parser.parse_args()
    from z30_extensions.build import build
    from z30_extensions.container import extract_eg
    stock = extract_eg(args.source.read_bytes())
    image, report = build(stock, args.preset)
    frame = Frame(stock, image, report)
    pixels = check_pixels(frame)
    passthrough = check_passthrough(frame)
    combined = check_with_stamp(frame)
    full = check_full_frame(frame) if args.full_frame else []
    menu = check_menu(stock, image, report)
    crd = check_crd(stock, image, report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(
        image_sha256=report['sha256'], presets=args.preset, payload_sha256=report['features']['film_grain']['payload_sha256'],
        cp15_sites=frame.cp15_sites, pixels=pixels, passthrough=passthrough, combined=combined, full_frame=full, menu=menu, nef_crd=crd,
        scope=__doc__, physical_verified=False), indent=2) + '\n')
    rate = next((c['instructions_per_pixel'] for c in pixels if 'instructions_per_pixel' in c), None)
    print(f'PASS film grain: {len(pixels)} pixel, {len(passthrough)} gate, {len(combined)} combined, '
          f'{len(full)} full-frame, {len(menu)} menu, {len(crd)} NEF crd cases ({args.preset}); '
          f'payload {rate} instructions per pixel')


if __name__ == '__main__':
    main()
