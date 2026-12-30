# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""DLTP: the camera's 64 MiB .YF4 (#82), host round trip and the camera loader in Unicorn."""
import struct
import unittest
from unittest.mock import patch

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.host import photo_lut as host

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None
import ctypes

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_PROT_ALL
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                                   UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)
except ImportError:  # pragma: no cover
    Uc = None

CODE = 0x30000000
DATA = 0x31000000          # state, mipu buffer, pool wrapper
STATE = DATA
MIPU = DATA + 0x1000
WRAPPER = DATA + 0x2000
STACK = 0x32000000         # caller stack top; the worker's is WSTACK
WSTACK = STACK - 0x8000
DONE = 0x33000000          # caller returns here, the worker to WDONE
WDONE = DONE + 0x100
FLAG = DATA + 0x3000       # fake par_for: the worker finished
DLT8 = CODE + 0x4000       # the decoder blob (outside the core on the camera)
PAR_FOR = CODE + 0x6000    # fake par_for
FW = 0x10000000            # stock functions: every halfword 'bx lr', side effects in a hook
FW_BYTES = 0x400000
POOL = pl.POOL_DRAM_LO
POOL_IDX = 0x10
FD = 3
READ_MS = 3                # fake ms clock advance per FS_READ
SLOT = 5


def _table():
    """A deterministic non-linear 64 MiB table with a handful of distinct row deltas."""
    y = np.arange(256, dtype=np.int32)
    cr, cb = np.meshgrid(np.arange(256, dtype=np.int32), np.arange(256, dtype=np.int32), indexing='ij')
    oy = np.clip((y[None, None, :] * 9) // 8 - 12 + (cr[..., None] - 128) // 8, 0, 255)
    ocb = np.clip(cb[..., None] + (y[None, None, :] >> 6) - 2, 0, 255)
    ocr = np.clip(cr[..., None] - (y[None, None, :] >> 5) + (cb[..., None] & 3), 0, 255)
    return (oy | (ocb << 8) | (ocr << 16)).astype('<u4').tobytes()


def _copy_table():
    """A 64 MiB table with many repeated 16-word groups: rows in fours (DLTC op 1) and planes
    in pairs (op 2), with some literal groups left."""
    y = np.arange(256, dtype=np.int32)
    cr, cb = np.meshgrid(np.arange(256, dtype=np.int32), np.arange(256, dtype=np.int32), indexing='ij')
    oy = np.clip((y[None, None, :] * 9) // 8 - 12 + (cr[..., None] >> 2) - 32, 0, 255)
    ocb = np.clip((cb[..., None] >> 2) * 4 + (y[None, None, :] >> 6), 0, 255)
    ocr = np.clip((cr[..., None] >> 1) * 2 - (y[None, None, :] >> 5) + ((cb[..., None] >> 3) & 1), 0, 255)
    return (oy | (ocb << 8) | (ocr << 16)).astype('<u4').tobytes()


def _header(hdr_len, version, payload_bytes):
    hdr = bytearray(hdr_len)
    struct.pack_into('<4I', hdr, 0, host.YF4_MAGIC, version, hdr_len, payload_bytes)
    return bytes(hdr)


@unittest.skipUnless(np is not None, 'needs numpy')
class DltpHostTest(unittest.TestCase):
    def test_default_skips_offset_search(self):
        table = _copy_table()
        with patch.object(np, 'lexsort', side_effect=AssertionError('unexpected offset search')):
            blob, stats = host.compress_yf4_payload_to_dltp(table, with_stats=True)
        self.assertGreater(stats['copy_above'], 0)
        self.assertEqual(stats['copy_offset'], 0)
        legacy, stats = host.compress_yf4_payload_to_dltc(table, True, True)
        self.assertGreater(stats['copy_offset'], 0)
        self.assertEqual(host.expand_dltc_payload(legacy, [0])[0], table[:4 * 256 * 1024])
        bad = bytearray(blob)
        pad = struct.unpack_from('<I', bad, 2048)[0] & 511
        for op in (1, 2, 3):
            struct.pack_into('<I', bad, host.DLTC_BLOCK_BYTES + pad + 4, op << 30)
            with self.assertRaises(ValueError):
                host.expand_dltp_payload(bad)

    def test_round_trip_and_sizes(self):
        for table in (_table(), _copy_table()):
            blob, stats = host.compress_yf4_payload_to_dltp(table, with_stats=True)
            self.assertEqual(len(blob), host.DLTP_PAYLOAD_BYTES)
            self.assertEqual(stats['copy_offset'], 0)
            self.assertEqual(host.expand_dltp_payload(blob), table)
        sizes = {host.YF4_FILE_BYTES, host.YF4_RGB65_FILE_BYTES, host.NU20_FILE_BYTES, host.NU20_RGB65_FILE_BYTES,
                 host.DLT8_FILE_BYTES, host.DLT8_RGB65_FILE_BYTES, host.DLTC_FILE_BYTES, host.DLTC_RGB65_FILE_BYTES,
                 host.DLTP_FILE_BYTES, host.DLTP_RGB65_FILE_BYTES, host.YF4_HEADER_BYTES, host.RGB65_FILE_BYTES}
        self.assertEqual(len(sizes), 12)

    def test_permutation(self):
        table = _table()
        perm = host.dltp_permute(table)
        w = np.frombuffer(perm, '<u4')[:70000]
        t = np.frombuffer(table, '<u4')[:70000]
        self.assertTrue(np.all(w & 0xFF == t & 0xFF))
        self.assertTrue(np.all((w >> 8) & 0xFF == 0))
        self.assertTrue(np.all((w >> 16) & 0xFF == 255 - ((t >> 8) & 0xFF)))
        self.assertTrue(np.all(w >> 24 == 255 - ((t >> 16) & 0xFF)))
        self.assertEqual(host.dltp_unpermute(perm), table)

    def test_q16_layout(self):
        pool = np.frombuffer(host.q16_layout(host.dltp_permute(_table())), '<u4')
        src = np.frombuffer(host.dltp_permute(_table()), '<u4').reshape(256, 256, 256)
        for cr, cb, y in ((0, 0, 0), (0, 7, 255), (0, 8, 0), (127, 255, 255), (128, 0, 0), (255, 255, 255), (200, 99, 3)):
            word = (cr ^ 128) * (host.Q16_PLANE_STRIDE // 4) + cb * 256 + cb // 8 + y
            self.assertEqual(pool[word], src[cr, cb, y], (cr, cb, y))

    def test_plane_sum_catches_a_flipped_word(self):
        blob = bytearray(host.compress_yf4_payload_to_dltp(_copy_table()))
        pad = struct.unpack_from('<I', blob, 2048)[0] & 511      # zeros in front of batch 0's stream
        blob[host.DLTC_BLOCK_BYTES + pad + 100] ^= 1
        with self.assertRaises(ValueError):
            host.expand_dltp_payload(bytes(blob))

    def test_too_many_deltas_is_refused(self):
        rng = np.random.default_rng(1)
        table = rng.integers(0, 1 << 24, size=host.YF4_ENTRIES, dtype=np.uint32).astype('<u4').tobytes()
        with self.assertRaises(ValueError):
            host.compress_yf4_payload_to_dltp(table)

    def test_files_convert_to_dltp(self):
        """A 64 MiB, a DLTC and a DLTP file all become the same DLTP file (header kept)."""
        import tempfile
        from pathlib import Path
        table = _copy_table()
        hdr = bytearray(_header(host.RGB65_FILE_BYTES, 1, host.YF4_PAYLOAD_BYTES))
        hdr[48:52] = b'Test'
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'v1.YF4').write_bytes(bytes(hdr) + table)
            v4 = bytearray(hdr)
            struct.pack_into('<II', v4, 4, host.DLTC_VERSION, host.RGB65_FILE_BYTES)
            (tmp / 'v4.YF4').write_bytes(bytes(v4) + host.compress_yf4_payload_to_dltc(table))
            outs = []
            for name in ('v1', 'v4'):
                info = host.build_dltp_from_yf4(tmp / f'{name}.YF4', tmp / f'{name}-5.YF4')
                self.assertEqual(info['bytes'], host.DLTP_RGB65_FILE_BYTES)
                outs.append((tmp / f'{name}-5.YF4').read_bytes())
            host.build_dltp_from_yf4(tmp / 'v1-5.YF4', tmp / 'again.YF4')
            outs.append((tmp / 'again.YF4').read_bytes())
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(outs[0], outs[2])
        self.assertEqual(struct.unpack_from('<4I', outs[0]), (host.YF4_MAGIC, host.DLTP_VERSION,
                                                                host.RGB65_FILE_BYTES, host.DLTP_PAYLOAD_BYTES))
        self.assertEqual(outs[0][48:52], b'Test')


def _image():
    stubs = ('plut_open_slot:movs r0,#3;bx lr;'
             'plut_draw_popup:bx lr;'
             'plut_check_pages:movs r0,#2;bx lr;')
    core = assemble('b.w plut_ensure_loaded;' + pl._pool_and_load_asm(MIPU, PAR_FOR, DLT8) + stubs, CODE, 0x3000)
    blob = assemble(pl._dlt8_asm(), DLT8, pl.DLT8_CODE_BYTES)
    # fake par_for(fn, arg, count, step): the test starts the worker at its entry (a hook), the
    # caller runs chunk [0, FLAG+8) (who 0) unless FLAG+4 says not, then waits for the worker's FLAG.
    # Like par_for, without a worker the caller runs the whole range [0, 2) once.
    par = assemble('push {r4,r5,lr};mov r4,r0;mov r5,r1;'
                   f'movw r0,#{FLAG & 0xFFFF};movt r0,#{FLAG >> 16};ldr r2,[r0,#8];ldr r0,[r0,#4];cmp r0,#0;bne pf_wait;'
                   'mov r0,r5;movs r1,#0;movs r3,#0;blx r4;'
                   f'pf_wait:movw r0,#{FLAG & 0xFFFF};movt r0,#{FLAG >> 16};ldr r0,[r0];cmp r0,#0;beq pf_wait;'
                   'movs r0,#0;pop {r4,r5,pc};', PAR_FOR, 0x100)
    return core, blob, par


class _Cpu:
    """One core: a Unicorn instance over the shared memory, run in slices."""
    def __init__(self, regions, stubs):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, buf in regions:
            self.u.mem_map_ptr(base, ctypes.sizeof(buf), UC_PROT_ALL, ctypes.addressof(buf))
        self.stubs = stubs
        for addr in stubs:
            self.u.hook_add(UC_HOOK_CODE, self._stub, begin=addr, end=addr)
        self.pc = None

    def reg(self, r):
        return self.u.reg_read(r)

    def _stub(self, u, addr, size, _):
        rc, yield_ = self.stubs[addr](self)
        if rc is not None:
            u.reg_write(UC_ARM_REG_R0, rc)
        if yield_:   # return to the caller now and end the slice: the other core runs
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR) & ~1)
            u.emu_stop()

    def start(self, pc, regs):
        for r, v in regs.items():
            self.u.reg_write(r, v)
        self.pc = pc | 1

    def run(self, until, count):
        self.u.emu_start(self.pc, until, count=count)
        pc = self.reg(UC_ARM_REG_PC)
        self.pc = pc | 1   # all Thumb (CPSR.T is not reliable after emu_stop in a hook)
        return pc == until


@unittest.skipUnless(Uc and np is not None, 'needs unicorn and numpy')
class DltpLoaderTest(unittest.TestCase):
    """plut_ensure_loaded on a fake card and pool, with the decoder on a second (emulated) core:
    the DLTP file must expand to the Q16 layout whatever the interleaving."""

    @classmethod
    def setUpClass(cls):
        cls.table = _table()
        cls.copies = _copy_table()
        cls.dltp = {'literal': host.compress_yf4_payload_to_dltp(cls.table),
                    'copies': host.compress_yf4_payload_to_dltp(cls.copies)}
        cls.pools = {id(cls.table): host.q16_layout(host.dltp_permute(cls.table)),
                     id(cls.copies): host.q16_layout(host.dltp_permute(cls.copies))}
        cls.code = _image()

    def setUp(self):
        sizes = ((CODE, 0x10000), (DATA, 0x10000), (STACK - 0x10000, 0x10000), (DONE, 0x1000),
                 (FW, FW_BYTES), (pl.MS_CLOCK & ~0xFFF, 0x1000), (POOL, (pl.D2_POOL_BYTES + 0xFFFF) & ~0xFFFF))
        self.mem = [(base, (ctypes.c_ubyte * size)()) for base, size in sizes]
        self.file, self.pos, self.reads, self.sleeps = b'', 0, [], 0
        self.mode = 'worker'
        stubs = {
            pl.FS_SEEK & ~1: self._seek, pl.FS_READ & ~1: self._read, pl.FS_CLOSE & ~1: lambda c: (0, False),
            pl.CACHE_CLEAN_INVALIDATE & ~1: lambda c: (0, False), pl.RTOS_SLEEP & ~1: self._sleep,
            pl.POOL_INACTIVE & ~1: lambda c: (0 if c.reg(UC_ARM_REG_R0) == POOL_IDX else 1, False),
            pl.POOL_AVAIL & ~1: lambda c: (1, False), pl.POOL_ALLOC & ~1: self._alloc,
            pl.POOL_FREE & ~1: lambda c: (0, False),
            PAR_FOR: self._par_for,
        }
        self.cpu = _Cpu(self.mem, stubs)
        self.worker = _Cpu(self.mem, stubs)
        self.u = self.cpu.u
        core, blob, par = self.code
        self.u.mem_write(CODE, core)
        self.u.mem_write(DLT8, blob)
        self.u.mem_write(PAR_FOR, par)
        self.u.mem_write(FW, bytes.fromhex('7047') * (FW_BYTES // 2))
        self.alloc_bytes = None

    def _seek(self, cpu):
        off, whence, out = cpu.reg(UC_ARM_REG_R1), cpu.reg(UC_ARM_REG_R2), cpu.reg(UC_ARM_REG_R3)
        self.pos = len(self.file) if whence == 2 else off
        self.u.mem_write(out, struct.pack('<I', self.pos))
        return 0, False

    def _read(self, cpu):
        self.readers.append('caller' if cpu is self.cpu else 'worker')
        buf, size, out = cpu.reg(UC_ARM_REG_R1), cpu.reg(UC_ARM_REG_R2), cpu.reg(UC_ARM_REG_R3)
        chunk = self.file[self.pos:self.pos + size]
        self.u.mem_write(buf, chunk)
        self.u.mem_write(out, struct.pack('<I', len(chunk)))
        self.pos += len(chunk)
        self.reads.append(size)
        clock = struct.unpack('<I', self.u.mem_read(pl.MS_CLOCK, 4))[0]
        self.u.mem_write(pl.MS_CLOCK, struct.pack('<I', clock + READ_MS))
        return 0, True

    def _sleep(self, cpu):
        if cpu is self.worker:
            self.sleeps += 1
        else:
            self.caller_sleeps += 1
            if self.mode == 'late worker' and self.caller_sleeps == pl.DLT8_READER_WAIT + 5:
                self._start_worker()
        return 0, True

    def _start_worker(self):
        fn, arg = self.pending
        self.worker.start(fn, {UC_ARM_REG_R0: arg, UC_ARM_REG_R1: 1, UC_ARM_REG_R2: 2, UC_ARM_REG_R3: 1,
                               UC_ARM_REG_SP: WSTACK, UC_ARM_REG_LR: WDONE | 1})
        self.worker_on = True

    def _alloc(self, cpu):
        size = cpu.reg(UC_ARM_REG_R2)
        self.alloc_bytes = size
        self.u.mem_write(WRAPPER, struct.pack('<4I', 0, WRAPPER + 8, POOL, size))
        return WRAPPER, False

    def _par_for(self, cpu):
        """Entry of the fake par_for: start the worker on fn(arg, 1, 2, who 1) now, later
        ('late worker': after the caller's DLT8_READER_WAIT + 5th sleep) or never ('no worker')."""
        self.pending = cpu.reg(UC_ARM_REG_R0), cpu.reg(UC_ARM_REG_R1)
        alone = self.mode == 'no worker'
        self.u.mem_write(FLAG, struct.pack('<III', 0, self.mode == 'worker only', 2 if alone else 1))
        if alone:
            self.u.mem_write(FLAG, struct.pack('<I', 1))
        elif self.mode != 'late worker':
            self._start_worker()
        return None, False

    def word(self, off):
        return struct.unpack('<I', self.u.mem_read(STATE + off, 4))[0]

    def load(self, data, mode='worker', slices=(20_000, 20_000), seed=None):
        """Run plut_ensure_loaded, alternating the caller and the worker in slices of up to
        SLICES instructions (random lengths up to those with SEED)."""
        import random
        rng = random.Random(seed)
        size = (lambda n: rng.randint(1, n)) if seed is not None else (lambda n: n)
        self.file, self.reads, self.sleeps, self.mode, self.worker_on = data, [], 0, mode, False
        self.readers, self.caller_sleeps = [], 0
        self.cpu.start(CODE, {UC_ARM_REG_R0: STATE, UC_ARM_REG_R1: SLOT, UC_ARM_REG_SP: STACK,
                              UC_ARM_REG_LR: DONE | 1})
        for _ in range(10_000_000):
            if self.cpu.run(DONE, size(slices[0])):
                break
            if self.worker_on and self.worker.run(WDONE, size(slices[1])):
                self.worker_on = False
                self.u.mem_write(FLAG, struct.pack('<I', 1))
        else:
            self.fail('load did not finish')
        self.assertFalse(self.worker_on)
        self.assertEqual(self.cpu.reg(UC_ARM_REG_SP), STACK)
        return self.cpu.reg(UC_ARM_REG_R0)

    def assert_table(self, table=None):
        """The pool holds the Q16 layout of the table (the free words are not checked)."""
        table = table or self.table
        want = np.frombuffer(self.pools[id(table)], '<u4')
        got = np.frombuffer(bytes(self.u.mem_read(POOL, pl.D2_PAYLOAD_BYTES)), '<u4')
        used = np.ones(len(want), bool)
        plane = pl.D2_PLANE_STRIDE // 4
        for g in range(32):
            used[g * 2049 + 2048::plane] = False
        bad = np.nonzero((got != want) & used)[0]
        if len(bad):
            w = int(bad[0])
            self.fail(f'word {w} (slot {w // plane}) differs: {got[w]:#x} != {want[w]:#x}')

    def file_(self, which, hdr_len=host.RGB65_FILE_BYTES, blob=None, version=host.DLTP_VERSION):
        return _header(hdr_len, version, host.DLTP_PAYLOAD_BYTES) + (blob or self.dltp[which])

    def dltp_reads(self, which):
        sizes = [w & ~511 for w in struct.unpack_from('<64I', self.dltp[which], 2048)]
        return [512, 512, host.DLTC_BLOCK_BYTES] + sizes

    def test_two_cores(self):
        # Some batches carry most of a sector of zeros in front: their streams end at the top of
        # the region, which the last plane's output reaches to 4 B.
        pads = [w & 511 for which in self.dltp for w in struct.unpack_from('<64I', self.dltp[which], 2048)]
        self.assertGreater(max(pads), 128)
        for which, table in (('copies', self.copies), ('literal', self.table)):
            with self.subTest(which=which):
                self.setUp()
                self.assertEqual(self.load(self.file_(which)), 1, hex(self.word(pl.ST_LD_DEC)))
                self.assertEqual(self.alloc_bytes, pl.D2_POOL_BYTES)
                self.assertEqual(self.word(pl.ST_LOADED_SLOT), SLOT)
                self.assertEqual(self.word(pl.ST_SHIFT), 0)
                kind = self.word(pl.ST_LD_KIND)
                self.assertEqual(kind & 0xFF, pl.LD_KIND_DLTP)
                worker_planes = (kind >> 8) & 0xFFF
                self.assertLess(worker_planes, 256)
                self.assertEqual(self.reads, self.dltp_reads(which))
                # The caller reads the header and the block, the worker every batch.
                self.assertEqual(self.readers, ['caller'] * 3 + ['worker'] * pl.DLT8_BATCHES)
                self.assertEqual(self.word(pl.ST_LD_READ), (1 + pl.DLT8_BATCHES) * READ_MS)
                self.assertEqual(self.word(pl.ST_LOAD_MS), (3 + pl.DLT8_BATCHES) * READ_MS)
                # Decode statistics after the block: every batch counted once, the worker's match its planes.
                stats = struct.unpack('<32I', self.u.mem_read(POOL + pl.D2_PAYLOAD_BYTES + pl.DLT8_STATS_OFFSET,
                                                               pl.DLT8_STATS_BYTES))
                batches = [stats[8 * r] for r in range(4)]
                self.assertEqual(sum(batches), pl.DLT8_BATCHES)
                self.assertEqual(4 * (batches[2] + batches[3]), worker_planes)
                self.assertLessEqual(batches[3], pl.DLT8_BATCHES - pl.DLT8_WORKER_MIN_LEFT + 1)
                self.assertGreater(batches[0], 0)     # the caller expanded during the reads
                self.assert_table(table)

    def test_uneven_speeds(self):
        # Both cores expand batches after the last read; whatever their relative speed, a batch's
        # planes must never be expanded by both (in place, later planes overwrite earlier input).
        for slices, seed in (((20_000, 3_000), None), ((3_000, 20_000), None), ((60_000, 7_000), 1),
                             ((7_000, 60_000), 2), ((30_000, 30_000), 3)):
            with self.subTest(slices=slices, seed=seed):
                self.setUp()
                self.assertEqual(self.load(self.file_('copies'), slices=slices, seed=seed), 1,
                                 hex(self.word(pl.ST_LD_DEC)))
                kind = self.word(pl.ST_LD_KIND)
                self.assertEqual(((kind >> 8) & 0xFFF) % pl.DLT8_BATCH, 0)
                self.assert_table(self.copies)

    def test_without_worker(self):
        self.assertEqual(self.load(self.file_('literal', host.YF4_HEADER_BYTES), 'no worker'), 1)
        self.assertEqual((self.word(pl.ST_LD_KIND) >> 8) & 0xFFF, 0)
        self.assertEqual(self.readers, ['caller'] * (2 + pl.DLT8_BATCHES))
        self.assertEqual(self.caller_sleeps, pl.DLT8_BATCHES // 4)   # only the reader's yields
        self.assert_table()
        # Same slot again: already resident, no read.
        self.assertEqual(self.load(self.file_('literal', host.YF4_HEADER_BYTES)), 1)
        self.assertEqual(self.reads, [])

    def test_worker_alone_reads_and_the_caller_expands(self):
        # par_for never runs a chunk on the caller: the worker reads it all and expands all but the
        # last DLT8_WORKER_MIN_LEFT - 1 batches, which the caller's own last call expands.
        self.assertEqual(self.load(self.file_('copies'), 'worker only'), 1)
        self.assertEqual(self.readers, ['caller'] * 3 + ['worker'] * pl.DLT8_BATCHES)
        self.assertEqual((self.word(pl.ST_LD_KIND) >> 8) & 0xFFF,
                         4 * (pl.DLT8_BATCHES - pl.DLT8_WORKER_MIN_LEFT + 1))
        self.assert_table(self.copies)

    def test_caller_reads_when_the_worker_is_late(self):
        # The worker starts only after DLT8_READER_WAIT ms of the caller waiting: by then the
        # caller has claimed the reading; the worker, when it comes, only expands.
        self.assertEqual(self.load(self.file_('copies'), 'late worker'), 1)
        self.assertEqual(self.readers, ['caller'] * (3 + pl.DLT8_BATCHES))
        self.assertGreaterEqual(self.caller_sleeps, pl.DLT8_READER_WAIT)
        self.assert_table(self.copies)

    def test_bad_streams_fail_the_load(self):
        blob = self.dltp['copies']
        words = struct.unpack_from('<64I', blob, 2048)
        start9 = host.DLTC_BLOCK_BYTES + sum(w & ~511 for w in words[:9]) + (words[9] & 511)   # Cr planes 36..39
        cases = {}
        b = bytearray(blob); b[start9 + 40] ^= 0x04; cases['flipped word'] = (b, 36)
        b = bytearray(blob); struct.pack_into('<I', b, start9 + 4, 0xFFFFFFFF); cases['op 3'] = (b, 36)
        b = bytearray(blob); struct.pack_into('<I', b, start9 + 4, 0x80000000); cases['op 2'] = (b, 36)
        b = bytearray(blob); struct.pack_into('<I', b, 2048 + 4 * 9, host.DLTC_MAX_BATCH_BYTES + 512)
        cases['batch too big'] = (b, None)
        for change in (0, words[9] | 1):
            b = bytearray(blob)
            struct.pack_into('<I', b, 2048 + 4 * 9, change)
            cases[f'invalid size {change}'] = (b, None)
        # One extra word in front of the final batch, with every plane and
        # checksum unchanged. Only the final cursor check catches the excess.
        if words[-1] & 511:
            b = bytearray(blob)
            end = host.DLTC_BLOCK_BYTES + sum(w & ~511 for w in words)
            start = end - (words[-1] & ~511) + (words[-1] & 511)
            b[start - 4:end - 4] = b[start:end]
            struct.pack_into('<I', b, 2048 + 4 * 63, words[-1] - 4)
            cases['trailing word'] = (b, 255)
        for name, (data, plane) in cases.items():
            for mode in ('worker', 'no worker'):
                with self.subTest(name=name, mode=mode):
                    self.setUp()
                    self.assertEqual(self.load(self.file_('copies', blob=bytes(data)), mode), pl.R_FS_READ)
                    self.assertEqual(self.word(pl.ST_LOADED_SLOT), 0)
                    err = self.word(pl.ST_LD_DEC)
                    if plane is None:
                        self.assertEqual(err, 0x80000001)       # a failed read
                    else:
                        self.assertEqual(err & ~0x10000, 0x80000000 | 0x8000 | plane)

    def test_other_tables_are_refused(self):
        """Every earlier table format (by size) and a DLTP-sized file of another version: R_FS_SIZE,
        before any pool is taken or anything is read."""
        cases = {
            '64 MiB': _header(host.RGB65_FILE_BYTES, 1, host.YF4_PAYLOAD_BYTES) + self.table,
            'DLTC v4': (_header(host.RGB65_FILE_BYTES, host.DLTC_VERSION, host.DLTC_PAYLOAD_BYTES)
                        + self.dltp['copies'][:host.DLTC_PAYLOAD_BYTES]),
            'DLT8': bytes(host.DLT8_RGB65_FILE_BYTES),
            'NU20': bytes(host.NU20_FILE_BYTES),
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                self.setUp()
                self.assertEqual(self.load(data), pl.R_FS_SIZE)
                self.assertIsNone(self.alloc_bytes)
                self.assertEqual(self.reads, [])
        for name, data in (('version 4', self.file_('copies', version=host.DLTC_VERSION)),
                           ('no magic', bytes(16) + self.file_('copies')[16:])):
            with self.subTest(name=name):
                self.setUp()
                self.assertEqual(self.load(data), pl.R_FS_SIZE)
                self.assertEqual(self.reads, [512])
                self.assertEqual(self.word(pl.ST_LOADED_SLOT), 0)


@unittest.skipUnless(Uc, 'needs unicorn')
class DltpPlaneTest(unittest.TestCase):
    def test_guard_page_and_mask(self):
        from unicorn.arm_const import UC_ARM_REG_R12
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        end = DATA + 0x20000  # unmapped at the very next byte
        for address, size in ((CODE, 4096), (DATA, end - DATA), (POOL, 0x41000),
                              (STACK - 4096, 4096), (DONE, 4096)):
            u.mem_map(address, size)
        source = pl._dlt8_asm().split('plut_dltc_plane:')[1]
        u.mem_write(CODE, assemble(source, CODE, 4096))

        def decode(stream):
            u.mem_write(end - len(stream), stream)
            for reg, value in ((UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, DONE | 1),
                               (UC_ARM_REG_R0, end - len(stream)), (UC_ARM_REG_R1, POOL),
                               (UC_ARM_REG_R2, DATA), (UC_ARM_REG_R3, DATA + 1024),
                               (UC_ARM_REG_R12, end)):
                u.reg_write(reg, value)
            u.emu_start(CODE | 1, DONE, count=500000)
            self.assertEqual(u.reg_read(UC_ARM_REG_PC), DONE)
            return u.reg_read(UC_ARM_REG_R1)

        prefix = bytes(264) + struct.pack('<II', 0, 0x55555555) * 254
        for literals in range(17):
            mask = 0x55555555 & ((1 << (32 - literals * 2)) - 1)
            stream = prefix + struct.pack('<II', 0, mask) + bytes(literals * 16)
            self.assertEqual(decode(stream), end)
            self.assertEqual(decode(stream[:-4]), 0)
        for group in range(16):
            for op in (1, 2, 3):
                self.assertEqual(decode(struct.pack('<II', 0, op << (group * 2)) + bytes(256 * 264 - 8)), 0)


if __name__ == '__main__':
    unittest.main()
