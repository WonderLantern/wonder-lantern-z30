"""Exercise the Photo LUT card scheduler, worker and pre-JPEG handoff in Unicorn.

Usage: PYTHONPATH=src python tools/verify_photo_lut_prefetch.py <card-kit-dir>
Build the kit with tools/build_card.py and stock C 1.20 firmware before running.
"""
import struct
import sys
from pathlib import Path

from verify_photo_lut import ROOT, Harness
from z30_extensions import card
from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import parallel, photo_lut as pl
from z30_extensions.host import photo_lut as host
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
    UC_ARM_REG_R1,
)


def main(kit):
    stock = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    resident = card.load_resident(kit / 'EG209020.BIN', kit / 'EG209020.json')
    plan, report = build(stock, preset=['photo-lut'], card=True, tail_base=card.LINK_BASE,
                         resident=resident.symbols, resident_id=resident.identity, ready_banner=False)
    image = bytearray(resident.image)
    for edit in plan.edits:
        image[edit.offset:edit.offset + len(edit.replacement)] = edit.replacement
    # Non-identity full-resolution table. Every YUV input maps to the same
    # bytes, which makes both a missed LUT and a wrong plane result visible.
    payload = bytes((82, 112, 144, 0)) * (host.YF4_PAYLOAD_BYTES // 4)
    h = Harness(stock, bytes(image), report, payload, (card.LINK_BASE, bytes(plan.tail)))
    u = h.u
    tick = int(h.plut['prefetch_tick'], 16)
    task = int(h.plut['prefetch_task'], 16)
    preview = int(h.plut['preview'], 16)
    assert (tick & ~1) in [int(value, 16) for value in report['features']['imu_hook']['every_tick']]

    def put(address, value):
        u.mem_write(address, struct.pack('<I', value))

    def word(address):
        return struct.unpack('<I', u.mem_read(address, 4))[0]

    def state(offset):
        return word(h.state_addr + offset)

    def set_state(offset, value):
        put(h.state_addr + offset, value)

    def call(address, args=()):
        u.reg_write(UC_ARM_REG_CPSR, 0x13)
        return h.ctx.call(address, args)

    events = []

    def os_hook(uc, address, size, _):
        r0 = uc.reg_read(UC_ARM_REG_R0)
        r1 = uc.reg_read(UC_ARM_REG_R1)
        events.append(address)
        if address == parallel.EVENT_CREATE:
            assert r0 == task + 32
            put(r0, 17)
        elif address == parallel.TASK_BUILD:
            assert r0 == task and r1 & 1
            put(task, 21)
            os_hook.entry = r1
        elif address == parallel.EVENT_POST:
            assert (r0, r1) == (task, 1)
        elif address == parallel.DISPATCH:
            # Run the task's real event callback as a tail call for this mock.
            assert r0 == task
            uc.reg_write(UC_ARM_REG_R0, 1)
            uc.reg_write(UC_ARM_REG_PC, word(task + 44))
            return
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    for address in (parallel.EVENT_CREATE, parallel.TASK_BUILD, parallel.TASK_START, parallel.EVENT_POST, parallel.DISPATCH):
        u.hook_add(UC_HOOK_CODE, os_hook, begin=address, end=address)

    # The slot list is already cached when the selection is confirmed. The
    # i-menu view supplies the cached slot names and preview headers.
    cache = int(h.plut['cache_addr'], 16)
    put(cache, 0x401)
    for slot in (1, 2, 3, 4):
        put(cache + 4 + (slot - 1) * pl.CACHE_ENTRY_BYTES, 1)
    slot_2 = cache + 4 + pl.CACHE_ENTRY_BYTES
    put(slot_2, 3)  # available with a cached MIPU block
    put(slot_2 + 44, 0x11223344)
    u.mem_write(pl.VG_VIEW_KIND, bytes([pl.IMENU_VIEW]))

    def on_property(uc, address, _size, _data):
        uc.reg_write(UC_ARM_REG_R0, int(address == pl.PROP_GET))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    for address in (pl.PROP_GET, pl.PROP_SET):
        u.hook_add(UC_HOOK_CODE, on_property, begin=address, end=address)

    def select(slot):
        h.set_slot(slot)
        assert call(preview, (h.state_addr, slot, 1)) == 1

    def encode():
        args = (16, 8, 16, 16, 1, pl.KIND_JPEG, pl.SITE_MAIN)
        return h.run_encode(*args, bytes([64]) * 128, bytes([128]) * 128)

    select(1)
    select(2)
    assert state(pl.ST_PREFETCH_SLOT) == 2 and h.fs_reads == 0
    call(tick)
    assert events == [parallel.EVENT_CREATE, parallel.TASK_BUILD, parallel.TASK_START, parallel.EVENT_POST]
    assert h.fs_reads == 0
    call(os_hook.entry)
    assert state(pl.ST_LOADED_SLOT) == 2 and state(pl.ST_BUSY) == 0
    assert h.fs_opens == ['A:\\Z30\\LUT\\LUT02.YF4'] and not h.fd_pos
    assert h.fs_reads == 257 and h.pool_sizes == [host.YF4_PAYLOAD_BYTES]
    mipu_buf = int(h.plut['mipu_buf'], 16)
    assert word(mipu_buf) == pl.MIPU_MAGIC and word(mipu_buf + 8) == 0x11223344
    assert word(int(h.plut['popup_state'], 16)) == 0
    reads = h.fs_reads
    actual = encode()
    assert actual == (bytes([82]) * 128, bytes([112, 144]) * 64), actual[0][:8]
    assert h.fs_reads == reads and state(pl.ST_CODE) == pl.R_OK
    call(tick)
    assert events.count(parallel.EVENT_POST) == 1
    print('[PASS] Latest confirmed slot loads in worker; first JPEG is bit-exact with zero SD reads')

    select(3)
    call(tick)

    def switch_during_read(size):
        if size == pl.LOAD_CHUNK:
            assert state(pl.ST_LOADED_SLOT) == 0 and state(pl.ST_BUSY) == pl.BUSY_PREFETCH
            h.set_slot(4)
            set_state(pl.ST_PREFETCH_SLOT, 4)
        return False

    h.before_read = switch_during_read
    call(os_hook.entry)
    assert h.fs_reads == reads + 2 and not h.fd_pos and state(pl.ST_LOADED_SLOT) == 0
    assert state(pl.ST_BUSY) == 0
    h.before_read = None
    call(tick)
    call(os_hook.entry)
    assert state(pl.ST_LOADED_SLOT) == 4 and state(pl.ST_BUSY) == 0
    print('[PASS] A superseded load stops after its current chunk and cannot publish a partial table')

    # Join a background owner in the capture task, then let the existing
    # synchronous path load the file if that owner could not finish.
    select(1)
    h.before_read = lambda size: size == pl.LOAD_CHUNK
    call(tick)
    call(os_hook.entry)
    assert not h.fd_pos and state(pl.ST_LOADED_SLOT) == 0 and state(pl.ST_BUSY) == 0
    h.before_read = None
    set_state(pl.ST_BUSY, pl.BUSY_PREFETCH)
    waits = []

    def release_failed_load():
        waits.append(state(pl.ST_BUSY))
        if len(waits) == 1:
            set_state(pl.ST_BUSY, 0)

    h.on_sleep = release_failed_load
    reads = h.fs_reads
    assert encode() == actual and h.fs_reads == reads + 257
    assert waits[0] == pl.BUSY_PREFETCH and state(pl.ST_BUSY) == 0
    print('[PASS] Immediate capture waits for the worker and preserves 3D processing after a failed preload')

    select(3)
    frees_before_teardown = h.pool_frees
    assert h.pool_held
    set_state(pl.ST_BUSY, pl.BUSY_PREFETCH)

    def finish_cancel():
        assert state(pl.ST_PREFETCH_SLOT) == 0
        assert h.pool_frees == frees_before_teardown
        set_state(pl.ST_BUSY, 0)

    h.on_sleep = finish_cancel
    h.run_teardown(0x10)
    assert h.pool_frees == frees_before_teardown + 1 and state(pl.ST_TABLE) == 0
    h.on_sleep = None
    # Teardown can arrive before POOL_ALLOC's wrapper is published.
    select(1)
    set_state(pl.ST_BUSY, pl.BUSY_PREFETCH)
    set_state(pl.ST_PREFETCH_POOL, 0x11)

    def finish_allocation_cancel():
        assert state(pl.ST_PREFETCH_SLOT) == 0 and h.pool_frees == frees_before_teardown + 1
        set_state(pl.ST_PREFETCH_POOL, 0)
        set_state(pl.ST_BUSY, 0)

    h.on_sleep = finish_allocation_cancel
    h.run_teardown(0x10)
    assert state(pl.ST_PREFETCH_POOL) == 0 and h.pool_frees == frees_before_teardown + 1
    h.on_sleep = None
    put(slot_2 + 40, pl.MIPU_FLAG_DIRECT_ISP)
    select(2)
    assert word(mipu_buf + 4) & pl.MIPU_FLAG_DIRECT_ISP
    assert state(pl.ST_PREFETCH_SLOT) == 0
    call(tick)
    assert state(pl.ST_PREFETCH_TRIED) != 2
    print('[PASS] Pool teardown cancels before freeing; ISP does not queue a 3D preload')

    select(3)
    reads = h.fs_reads
    posts = events.count(parallel.EVENT_POST)
    u.mem_write(pl.VG_UI_PHASE, b'\0')
    call(tick)
    assert events.count(parallel.EVENT_POST) == posts
    call(os_hook.entry)
    assert h.fs_reads == reads and not h.pool_held
    u.mem_write(pl.VG_UI_PHASE, b'\1')
    h.fs_bad_size = True
    call(tick)
    call(os_hook.entry)
    assert h.fs_reads == reads and not h.pool_held and not h.fd_pos
    h.fs_bad_size = False
    print('[PASS] Standby and unsupported file lengths never read a table or reserve a pool')

    select(1)
    h.pool_limit = 16 * 1024 ** 2 + pl.LOAD_CHUNK
    call(tick)
    call(os_hook.entry)
    assert not h.pool_held and not h.fd_pos and state(pl.ST_LOADED_SLOT) == 0
    assert encode() == actual and state(pl.ST_SHIFT) == 1
    print('[PASS] Memory pressure leaves the existing capture-time table fallback in charge')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
