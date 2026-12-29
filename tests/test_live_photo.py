# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Live Photo (docs/live-photo.md): hooks, LVP file layout and the whole session against a simulated Z30.

The compiled code runs in Unicorn. Firmware calls end in the Camera model below: it keeps the time,
plays the CaptureService closure, the 1080p source's queue updates and the encoder's callbacks, and
records any unsafe order (close before stop, leaving profile 3 with the encoder open, and so on).
"""
import io
import json
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                   UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R8, UC_ARM_REG_R10, UC_ARM_REG_SP)
except ImportError:
    Uc = None

from z30_extensions.features.research import live_photo as lp
from z30_extensions.plan import Plan
from z30_extensions.platform.z30_120 import BASE

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
TAIL, STACK, RETURN, SCRATCH = 0x24000000, 0xC3700000, 0xC3600000, 0xC3500000
POWER_RETURN = RETURN + 8
HEAP, HEAP_BYTES = 0xC8000000, 0x4000000
ID1D, ID2E, ID34 = 0xEDE3B000, 0xF0C63400, 0xDE000000
STREAM_BYTES = 0x1400000
KEYS, EVENT = SCRATCH, SCRATCH + 0x1000
CLOCK, PHASE, PROFILE, POOLS = 0xC18EB098, 0xC18A6811, 0xC2664874, 0xC2664734
HANDLE, KEEP, ENC = 0xC18C7558, 0xC18A683D, 0xC1808868
HALF, FULL = 0x80000000, 0x40000000
PHOTO_ID = 100 << 19 | 123 << 5
ORIGINAL = 'A:\\DCIM\\100NZ_30\\DSC_0123.JPG'
MOTION = 'A:\\DCIM\\100NZ_30\\LVP_0123.JPG'
TEMP = 'A:\\DCIM\\100NZ_30\\LVP_0123.TMP'
OFF, PROBE, LIVE = 0, 1, 2
RESULT = dict(none=0, saved=1, probe=2, no_frames=3, not_ready=4, low_memory=5, enter=6, encoder=7, short=8,
              no_jpeg=9, clip=10, write=11, long=12)
_shared = {}


def shared():
    """Patched image, compiled code, an all-P H.264 stream split into access units, and a photo."""
    if _shared:
        return _shared
    from PIL import Image
    from z30_extensions.container import extract_eg
    if not (shutil.which('ffmpeg') and shutil.which('ffprobe')):
        raise unittest.SkipTest('requires ffmpeg')
    # The code users get; tests/test_capture_features.py checks that it belongs to the source.
    from z30_extensions.features.research.live_photo_payload import PAYLOAD as compiled
    plan = Plan(extract_eg(SOURCE.read_bytes()), tail_base=TAIL)
    lp.add(plan, compiled)
    stream = subprocess.run(
        ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=1632x1088:rate=30', '-frames:v', '150', '-c:v',
         'libx264', '-preset', 'ultrafast', '-qp', '38', '-pix_fmt', 'yuv420p', '-x264-params',
         'keyint=15:min-keyint=15:scenecut=0:bframes=0:aud=1:repeat-headers=1:slices=2', '-f', 'h264', '-'],
        capture_output=True, check=True).stdout
    starts = [m.start() for m in re.finditer(rb'\x00\x00\x00\x01\x09', stream)] + [len(stream)]
    units = [stream[a:b] for a, b in zip(starts, starts[1:])]
    # As on the camera (2026-12-22): SPS and PPS come once, before the first frame only.
    header = re.compile(rb'\x00\x00\x00\x01[\x67\x68].*?(?=\x00\x00\x01|\x00\x00\x00\x01)', re.S)
    headers = b''.join(header.findall(units[0]))
    units[1:] = [header.sub(b'', unit) for unit in units[1:]]
    assert headers.count(b'\x00\x00\x00\x01') == 2 and not any(header.search(unit) for unit in units[1:])
    picture = Image.effect_noise((1200, 800), 60).convert('RGB')
    exif = Image.Exif()
    exif[0x112] = 6
    exif.get_ifd(0x8769)[0x9286] = b'ASCII\0\0\0' + b' ' * 36
    buffer = io.BytesIO()
    picture.save(buffer, 'JPEG', quality=95, exif=exif, xmp=b'<x:xmpmeta>camera</x:xmpmeta>')
    jpeg = buffer.getvalue()
    mpf = b'\xff\xe2' + struct.pack('>H', 10) + b'MPF\0MM\0*'
    _shared.update(plan=plan, units=units, headers=headers, jpeg=jpeg[:2] + mpf + jpeg[2:] + b'\xff\xd8 preview \xff\xd9',
                   pixels=Image.open(io.BytesIO(jpeg)).tobytes(), fields=compiled['fields'],
                   f=plan.features['live_photo'])
    return _shared


class Camera:
    def __init__(self, script=(), **options):
        s = shared()
        self.plan, self.f, self.units = s['plan'], s['f'], s['units']
        self.options = dict(stop_after=40, exit_refusals=0, heap=20 << 20, photo_at=900, shot_ms=600, frames=True,
                            error_at=None, write_limit=None, beat=None, frame=(1632, 1088, 1664), enter_ok=True,
                            photo_id=PHOTO_ID, writer_at=None, power_at=None, rename_ok=True, quality=3, raw_at=None)
        self.options.update(options)
        self.script = sorted(script)
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(0x10000000, 0x3000000)
        u.mem_write(BASE, bytes(self.plan.source))
        for edit in self.plan.edits:
            u.mem_write(BASE + edit.offset, edit.replacement)
        u.mem_map(TAIL, 0x20000)
        u.mem_write(TAIL, bytes(self.plan.tail))
        u.mem_map(0xC1800000, 0x2000000)
        u.mem_map(HEAP, HEAP_BYTES)
        u.mem_map(ID2E & ~0xFFF, STREAM_BYTES)
        self.state = self.f['state']
        self.files = {ORIGINAL: s['jpeg']}
        self.open, self.next_fd = {}, 3
        self.blocks, self.top = {}, HEAP
        self.events, self.unsafe, self.copies = [], [], []
        self.fed = self.done = self.emitted = self.kicked = 0
        self.at = ID2E
        self.encoder = None
        self.stopping = None
        self.unacked = []
        self.beats = 0
        self.frame_at, self.slot, self.exits, self.full_at = 0, 0, 0, None
        self.watch = None
        self.power_checks = []
        self.power_next = self.options['power_at']
        self.power_return = None
        self.put(CLOCK, 1000)
        self.byte(PHASE, 9)
        self.byte(PROFILE, 2)
        self.byte(0xC181F6FC, 1)
        self.put(ENC + 4, EVENT + 0x800)
        self.put(ENC + 8, 0x10101011, 0x10101013)
        self.calls = {
            0x1021994A: self.sleep, 0x10199C40: self.zero, 0x10199CF0: self.copy, 0x10204B0C: self.nothing,
            0x10204B7C: self.nothing, 0x10211F4C: self.heap, 0x10211F5E: self.release, 0x101E2772: self.dma,
            0x10188776: lambda key: self.options['quality'] if key == 0x181A else 0,
            0x101E389C: lambda: KEYS, 0x101993DE: lambda key: 1,
            0x101521A6: self.nothing, 0x10141602: lambda r: int(self.options['enter_ok']), 0x1014166E: self.commit,
            0x101642BC: self.exit, 0x1006E3E8: self.push, 0x10199CDC: self.flag, 0x10199E4E: self.wait,
            0x10199E0A: self.nothing, 0x105159C0: self.nothing, 0x10515A3E: self.nothing,
            0x102BBED8: self.callbacks, 0x102BBEDC: self.enc_open, 0x102BBEE0: self.enc_stop,
            0x102BBEEC: self.kick, 0x102BBEF0: self.submit, 0x102BBEF4: self.ack,
            0x102C89C4: self.file_open, 0x102C8A3A: self.file_read, 0x102C8A6A: self.file_write,
            0x102C8A98: self.file_seek, 0x102C89EE: self.file_close, 0x10338460: self.file_delete,
            0x103384F6: self.file_rename, 0x1006ABA2: lambda mask: 1,
            0x10461E40: self.lookup, 0x104621A2: lambda o: o + 0x6C, 0x10461B20: self.nothing}
        u.hook_add(UC_HOOK_CODE, self.firmware, begin=0x10000000, end=0x13000000 - 1)
        self.stock = set()          # stock addresses that run for real
        if self.power_next is not None:
            self.stock.update(range(lp.POWER_READY, 0x1026F1B6))
            u.hook_add(UC_HOOK_CODE, self.power_poll_result, begin=POWER_RETURN, end=POWER_RETURN)

    # memory
    def put(self, address, *values):
        self.u.mem_write(address, struct.pack(f'<{len(values)}I', *(v & 0xFFFFFFFF for v in values)))

    def byte(self, address, value):
        self.u.mem_write(address, bytes([value]))

    def get(self, address, count=1):
        values = struct.unpack(f'<{count}I', self.u.mem_read(address, 4 * count))
        return values[0] if count == 1 else values

    def field(self, name, count=1):
        return self.get(self.state + self.f['fields'][name], count)

    def set(self, name, value):
        self.put(self.state + self.f['fields'][name], value)

    def text(self, address):
        return bytes(self.u.mem_read(address, 64)).split(b'\0')[0].decode('ascii')

    @property
    def now(self):
        return self.get(CLOCK)

    # execution
    def firmware(self, u, pc, size, _):
        if pc in self.stock:
            return
        handler = self.calls.get(pc)
        if handler is None:
            self.unsafe.append(f'unexpected firmware call {pc:#x}')
            u.emu_stop()
            return
        count = handler.__code__.co_argcount - (1 if hasattr(handler, '__self__') else 0)
        regs = [u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
        result = handler(*regs[:count])
        lr = u.reg_read(UC_ARM_REG_LR)
        if self.events and pc in (0x1021994A, 0x102BBEEC, 0x101E2772) and pc != 0x101E2772:
            # Another task ran meanwhile: enter its call here; it returns to our caller.
            target, *arguments = self.events.pop(0)
            for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), arguments):
                u.reg_write(register, value)
            if target == lp.POWER_READY:
                self.power_return = lr
                u.reg_write(UC_ARM_REG_LR, POWER_RETURN | 1)
            u.reg_write(UC_ARM_REG_PC, target | 1)
            return
        u.reg_write(UC_ARM_REG_R0, (result or 0) & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_PC, lr)

    def power_poll_result(self, u, pc, size, data):
        self.record_power_poll(u.reg_read(UC_ARM_REG_R0))
        u.reg_write(UC_ARM_REG_PC, self.power_return)

    def record_power_poll(self, ready):
        self.power_checks.append((self.now, ready, MOTION in self.files))
        self.power_next = None if ready else self.now - self.full_at + 100

    def call(self, address, *arguments, count=0):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, RETURN | 1)
        for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), arguments):
            u.reg_write(register, value)
        u.emu_start(address | 1, RETURN, count=count)
        if self.unsafe:
            raise AssertionError(self.unsafe)
        assert u.reg_read(UC_ARM_REG_PC) == RETURN, hex(u.reg_read(UC_ARM_REG_PC))
        return u.reg_read(UC_ARM_REG_R0)

    def ticks(self, until):
        while self.now < until:
            self.call(self.f['functions']['lp_tick'], self.state)
            self.advance(10)
            if self.events and self.events[0][0] == lp.POWER_READY:
                _, mode = self.events.pop(0)
                self.record_power_poll(self.call(lp.POWER_READY, mode))

    # time
    def advance(self, ms):
        for _ in range(ms):
            now = self.now + 1
            self.put(CLOCK, now)
            while self.script and self.script[0][0] <= now:
                _, value = self.script.pop(0)
                self.put(KEYS + 4, value)
                if value & FULL and self.full_at is None:
                    self.full_at = now
            if self.full_at is not None:
                since = now - self.full_at
                if since == 60:
                    self.byte(PHASE, 4)
                if since == self.options['shot_ms']:
                    self.byte(PHASE, 9)
                if since == self.options['photo_at'] and self.options['photo_id'] is not None:
                    self.put(EVENT + 0x400 + 0xB0, self.options['photo_id'])
                    self.events.append((self.f['functions']['lp_photo'], self.state, EVENT + 0x400))
                if since == self.options['writer_at']:
                    self.events.append((self.f['functions']['lp_jpeg_written'], self.state, PHOTO_ID, 0))
                if since == self.options['raw_at']:
                    self.put(EVENT + 0x600 + 0xB0, PHOTO_ID | 1)
                    self.events.append((self.f['functions']['lp_photo'], self.state, EVENT + 0x600))
                if self.power_next is not None and since >= self.power_next:
                    self.power_next = None
                    self.events.append((lp.POWER_READY, 1))
            if (self.options['frames'] and self.u.mem_read(PROFILE, 1)[0] == 3 and
                    self.u.mem_read(PHASE, 1)[0] == 9 and now >= self.frame_at):
                beat = self.options['beat']
                self.frame_at = now + (67 if beat else 33)
                self.beats += 1
                self.slot += beat[self.beats % len(beat)] if beat else 1
                # Two slots queued; the one that leaves the queue is complete.
                for i in range(2):
                    slot, (width, height, pitch) = ID1D + (self.slot + i) % 5 * 0x339800, self.options['frame']
                    self.u.mem_write(EVENT + i * 0x68 + 0x1A, struct.pack('<6H', pitch, pitch, 0, 0, width, height))
                    self.put(EVENT + i * 0x68 + 0x2C, slot, slot + 0x226500)
                self.stock.update(range(0x100EDF18, 0x100EDF4A))
                self.events.append((0x100EDF18, 3, EVENT, 2, SCRATCH + 0x3000))
            if self.options['error_at'] and self.encoder and now >= self.options['error_at']:
                self.options['error_at'] = None
                self.byte(ENC, 7)
                self.encoder = 'error'
                self.events.append((self.f['callback'], 0x420B0082, 0))
            if self.stopping and self.encoder == 'open' and now >= self.stopping and self.emitted == self.fed:
                self.encoder = 'stopped'
                self.byte(ENC, 6)
                self.events.append((self.f['callback'], 0x420B0001, 0))

    def sleep(self, ms):
        self.advance(ms)

    # memory calls
    def nothing(self):
        return 0

    def zero(self, address, size):
        self.u.mem_write(address, bytes(size))

    def copy(self, to, source, size):
        self.u.mem_write(to, bytes(self.u.mem_read(source, size)))

    def heap(self, size):
        if size + sum(self.blocks.values()) > self.options['heap']:
            return 0
        address = self.top if self.top + size < HEAP + HEAP_BYTES else HEAP
        if not self.blocks:
            address = HEAP
        self.top = (address + size + 15) & ~15
        self.blocks[address + 8] = size
        return address + 8

    def release(self, address):
        del self.blocks[address]

    def dma(self, to, source, size):
        if source >= ID2E:
            if self.profile() != 3:
                self.unsafe.append('copied from ID2E outside profile 3')
            self.copy(to, source, size)
        elif to >= HEAP and to < HEAP + HEAP_BYTES:
            self.copies.append((source, size))
        else:
            self.copies.append((source, to, size))
            self.advance(5)
        return 0

    # memory profile
    def profile(self):
        return self.u.mem_read(PROFILE, 1)[0]

    def push(self, queue, item, size):
        copy = SCRATCH + 0x2000
        self.copy(copy, item, size)
        self.pushed = (self.get(copy) & ~1, copy)
        return 1

    def flag(self, target, value):
        if target == 0xC239C2F0:
            self.events.append(self.pushed)
        elif target == EVENT + 0x800 and value == 4:
            if self.encoder not in ('stopped', 'error'):
                self.unsafe.append('encoder closed before its stop was confirmed')
            self.encoder = None
            self.byte(ENC, 0)

    def wait(self, target, mask):
        return 1

    def commit(self, request):
        self.byte(PROFILE, 3)
        self.put(POOLS + 0x1D * 4, ID1D)
        self.put(POOLS + 0x2E * 4, ID2E)
        self.put(POOLS + 0x34 * 4, ID34)
        self.put(HANDLE, 0x1234)
        return 1

    def exit(self):
        self.exits += 1
        if self.encoder:
            self.unsafe.append('left profile 3 with the encoder open')
        if self.u.mem_read(PHASE, 1)[0] != 9:
            self.unsafe.append('left profile 3 during the shot')
        if self.options['exit_refusals'] >= self.exits:
            return
        self.byte(PROFILE, 2)
        for pool in (0x1D, 0x2E, 0x34):
            self.put(POOLS + pool * 4, 0)
        self.put(HANDLE, 0)

    # encoder
    def callbacks(self, first, second):
        self.put(ENC + 8, first, second)

    def enc_open(self, config, memory):
        self.config, self.square = self.get(config, 5), self.field('square')
        self.encoder, self.stopping = 'open', None
        self.at, self.fed, self.done, self.emitted, self.unacked = ID2E, 0, 0, 0, []
        self.byte(ENC, 1)

    def submit(self, frame):
        self.fed += 1
        width, height, pitch = self.options['frame']
        size, y, y_pitch, uv, uv_pitch = self.get(frame, 5)
        if (size, y_pitch, uv_pitch) != (height << 16 | width, pitch, pitch) or uv - y < pitch * height:
            self.unsafe.append(f'bad frame {size:#x} {y_pitch} {uv_pitch}')
        if self.fed - self.done > 9:
            self.unsafe.append('more frames in flight than stage slots')
        return 1

    def kick(self):
        if self.encoder != 'open' or self.fed - self.emitted < 3:
            return 0
        # The firmware hands out one batch at a time from its own stack; callbacks queue here.
        batch = SCRATCH + 0x10000 + self.emitted // 3 % 32 * 0x400
        self.zero(batch, 0x3F0)
        total = 0
        for i in range(3):
            unit = self.units[self.emitted % len(self.units)]
            self.u.mem_write(self.at, unit)
            self.put(batch + 8 + i * 16, self.at, len(unit), 0, 0)
            self.at += len(unit)
            total += len(unit)
            self.emitted += 1
        self.put(batch + 4, total)
        self.put(batch + 0x3C8, 3)
        self.unacked.append(total)
        self.events.append((self.f['callback'], 0x420B0003, batch))
        for _ in range(3):
            self.done += 1
            self.events.append((self.f['callback'], 0x420B0002, 0))
        return 1

    def ack(self, value):
        if not self.unacked or value != self.unacked.pop(0):
            self.unsafe.append('wrong acknowledgement')

    def enc_stop(self):
        self.stopping = self.now + self.options['stop_after']

    # files
    def file_open(self, path, flags):
        name = self.text(path)
        if flags == 0x301:
            self.files[name] = b''
        elif name not in self.files:
            return -1
        self.next_fd += 1
        self.open[self.next_fd] = [name, 0]
        return self.next_fd

    def file_read(self, fd, to, size, out):
        name, at = self.open[fd]
        data = self.files[name][at:at + size]
        self.u.mem_write(to, data)
        self.put(out, len(data))
        self.open[fd][1] += len(data)

    def file_write(self, fd, source, size, out):
        name, at = self.open[fd]
        limit = self.options['write_limit']
        if limit is not None and at + size > limit:
            self.put(out, 0)
            return 1
        self.files[name] += bytes(self.u.mem_read(source, size))
        self.open[fd][1] += size
        self.put(out, size)

    def file_seek(self, fd, offset, whence, out):
        self.open[fd][1] = offset
        return 1

    def file_close(self, fd):
        del self.open[fd]

    def file_delete(self, path):
        del self.files[self.text(path)]

    def file_rename(self, source, target):
        src, dst = self.text(source), self.text(target)
        self.assert_closed_for_rename(src)
        if not self.options['rename_ok'] or dst in self.files:
            return 0x04370081
        self.files[dst] = self.files.pop(src)
        return 0x04370080

    def assert_closed_for_rename(self, source):
        if any(name == source for name, _ in self.open.values()):
            self.unsafe.append('published a file before closing it')

    def lookup(self, number):
        if number != PHOTO_ID:
            return 0
        self.u.mem_write(SCRATCH + 0x4000 + 0x6C, b'A:\\DCIM\\100NZ_30\\DSC_0123.JPG\0')
        return SCRATCH + 0x4000

    def finish(self):
        """Everything a session must give back."""
        problems = []
        if self.profile() != 2 or self.get(HANDLE) or self.u.mem_read(KEEP, 1)[0]:
            problems.append('still in profile 3')
        if self.encoder or self.get(ENC + 8, 2) != (0x10101011, 0x10101013):
            problems.append('encoder not given back')
        if self.blocks or self.open or self.field('armed') or self.field('step') or self.field('watch'):
            problems.append(f'left over: {self.blocks} {self.open} {self.field("step")}')
        return problems


def run(script, mode=LIVE, until=8000, **options):
    camera = Camera(script, **options)
    camera.set('mode', mode)
    camera.ticks(until)
    return camera


@unittest.skipUnless(Uc and SOURCE.exists(), 'requires Unicorn and Z30 C1.20')
class LivePhotoTests(unittest.TestCase):
    SHOT = ((1100, HALF), (4500, HALF | FULL), (4700, 0))

    def result(self, camera, name):
        self.assertEqual(camera.field('result'), RESULT[name])

    def check_file(self, data, frames, first=0):
        from PIL import Image
        s = shared()
        self.assertEqual(Image.open(io.BytesIO(data)).tobytes(), s['pixels'])
        head = data[:data.index(b'\xff\xdb')]
        self.assertEqual(head.count(b'http://ns.adobe.com/xap/1.0/\0'), 1)
        self.assertNotIn(b'MPF\0', head)
        self.assertIn(b'ASCII\0\0\0oplus_8388608', head)
        length = int(re.search(rb"OpCamera:VideoLength='(\d+)'", head)[1])
        self.assertEqual(int(re.search(rb"Item:Length='(\d+)'", head)[1]), length + 32)
        mp4, tail = data[-length - 32:-32], data[-32:]
        self.assertEqual(data[-length - 56:-length - 32], b'\0\0\x30\x0a\x10\0\0\0MotionPhoto_Data')
        self.assertEqual(data[-length - 58:-length - 56], b'\xff\xd9')
        self.assertEqual(tail, b'SEFH' + struct.pack('<6I', 107, 1, 0x0A300000, length + 24, length + 24, 24) + b'SEFT')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'clip.mp4'
            path.write_bytes(mp4)
            info = json.loads(subprocess.run(
                ['ffprobe', '-v', 'error', '-count_frames', '-show_streams', '-show_frames', '-of', 'json', str(path)],
                capture_output=True, check=True).stdout)
            decoded = subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-noautorotate', '-i', str(path), '-fps_mode',
                                      'passthrough', '-f', 'framemd5', '-'], capture_output=True, check=True)
            self.assertEqual(decoded.stderr, b'')
            raw = Path(temp) / 'clip.h264'
            raw.write_bytes(s['headers'] + b''.join(s['units'][first:first + frames]))
            wanted = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(raw), '-fps_mode', 'passthrough', '-f',
                                     'framemd5', '-'], capture_output=True, check=True).stdout
        md5 = lambda text: [line.split(b',')[-1].strip() for line in text.splitlines() if not line.startswith(b'#')]
        self.assertEqual(md5(decoded.stdout), md5(wanted))
        stream = info['streams'][0]
        self.assertEqual((stream['width'], stream['height'], int(stream['nb_read_frames'])), (1632, 1088, frames))
        self.assertEqual(abs(int(stream['side_data_list'][0]['rotation'])), 90)
        key = int(re.search(rb"PresentationTimestampUs='(\d+)'", head)[1])
        self.assertLess(key, float(stream['duration']) * 1e6)
        self.assertAlmostEqual(float(info['frames'][-1]['pts_time']) * 1e6, key, delta=50)
        return stream

    def test_shot_saves_the_last_three_seconds(self):
        camera = run(self.SHOT, until=9000)
        self.assertEqual(camera.finish(), [])
        self.result(camera, 'saved')
        real, count, first = camera.field('real'), camera.field('clip_count'), camera.field('clip_first')
        self.assertGreater(real, 85)
        self.assertEqual(first % 15, 0)
        self.assertEqual(first + count, real)
        stream = self.check_file(camera.files['A:\\DCIM\\100NZ_30\\LVP_0123.JPG'], count, first)
        rate = eval(stream['avg_frame_rate'])
        self.assertAlmostEqual(rate, 30, delta=1.2)

    def test_writer_completion_saves_without_waiting_for_the_late_notification(self):
        for quality, raw_at in ((3, None), (0, 650)):
            with self.subTest(quality=quality):
                camera = run(self.SHOT, until=9000, writer_at=800, photo_at=18072, quality=quality, raw_at=raw_at)
                self.result(camera, 'saved')
                self.assertEqual(camera.field('writer_id'), PHOTO_ID)
                last = (camera.field('trace_head', 4)[1] - 1) % 512
                result = camera.get(camera.state + camera.f['fields']['trace'] + last * 32, 8)
                self.assertEqual((result[1], result[4], result[5]), (10, PHOTO_ID, PHOTO_ID | 1 if raw_at else 0))
                self.assertIn(MOTION, camera.files)
                self.assertNotIn(TEMP, camera.files)
                self.assertEqual(camera.finish(), [])

    def test_power_switch_waits_until_a_late_jpeg_has_been_published(self):
        camera = run(self.SHOT, until=26000, photo_at=18072, power_at=750)
        self.result(camera, 'saved')
        self.assertGreater(len(camera.power_checks), 100)
        self.assertTrue(all(not ready and not visible for _, ready, visible in camera.power_checks[:-1]))
        self.assertEqual(camera.power_checks[-1][1:], (1, True))
        self.assertEqual(camera.finish(), [])

    def test_pending_power_down_does_not_require_the_live_view_phase_to_return(self):
        camera = run(self.SHOT, until=10000, writer_at=800, power_at=700, shot_ms=60000)
        self.result(camera, 'saved')
        self.assertEqual(camera.profile(), 3)
        self.assertEqual(camera.power_checks[-1][1:], (1, True))
        self.assertEqual((camera.blocks, camera.open), ({}, {}))

    def test_power_guard_restores_stock_at_the_deadline_and_never_waits_on_half_press(self):
        camera = Camera()
        camera.stock.update(range(lp.POWER_READY, 0x1026F1B6))
        start = 0xfffff001
        camera.set('save_started', start)
        camera.set('watch', 1)
        camera.put(CLOCK, start)
        self.assertEqual(camera.call(lp.POWER_READY, 1), 1)
        camera.set('full_seen', 1)
        camera.put(CLOCK, (start + 39998) & 0xffffffff)
        self.assertEqual(camera.call(lp.POWER_READY, 0), 0)
        self.assertEqual(camera.call(lp.POWER_READY, 1), 0)
        camera.put(CLOCK, (start + 40000) & 0xffffffff)
        self.assertEqual(camera.call(lp.POWER_READY, 1), 1)
        camera.calls[0x1006ABA2] = lambda mask: 0
        self.assertEqual(camera.call(lp.POWER_READY, 1), 0)

    def test_stock_shutdown_uses_its_retry_timer_when_live_photo_is_pending(self):
        camera = Camera()
        camera.set('save_started', camera.now | 1)
        camera.set('watch', 1)
        camera.set('full_seen', 1)
        camera.stock.update(range(0x1026EF4A, 0x1026EF5A))
        camera.stock.update(range(0x1026EFC4, 0x1026EFD6))
        camera.stock.update(range(0x1026F174, 0x1026F17C))
        camera.stock.update(range(lp.POWER_READY, 0x1026F1B6))
        scheduled = []
        camera.calls[0x1006AE42] = lambda callback, delay: scheduled.append((callback, delay))
        camera.u.reg_write(UC_ARM_REG_SP, STACK)
        camera.u.emu_start(0x1026EF4B, 0x1026EFD6, count=2000)
        self.assertEqual(camera.unsafe, [])
        self.assertEqual(camera.u.reg_read(UC_ARM_REG_PC), 0x1026EFD6)
        self.assertEqual(camera.u.reg_read(UC_ARM_REG_SP), STACK)
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][1], 100)

    def test_rename_failure_preserves_a_complete_copy_under_the_temporary_name(self):
        camera = run(self.SHOT, until=9000, rename_ok=False)
        self.result(camera, 'write')
        self.assertNotIn(MOTION, camera.files)
        self.assertTrue(camera.files[TEMP].endswith(b'SEFT'))
        self.assertEqual(camera.finish(), [])
        self.assertEqual(camera.files['A:\\DCIM\\100NZ_30\\DSC_0123.JPG'], shared()['jpeg'])
        self.assertEqual(camera.fed % 3, 0)

    def test_square_frames_and_encoder_switch(self):
        for frame, square in (((1632, 1088, 1664), 1), ((1920, 1080, 1920), 0)):
            camera = run(self.SHOT, until=9000, frame=frame)
            self.assertEqual(camera.finish(), [])
            self.result(camera, 'saved')
            # On only while the encoder is constructed, so later movies keep their size.
            self.assertEqual((camera.square, camera.field('square'), camera.field('stopping')), (square, 0, 0))
            data = camera.files['A:\\DCIM\\100NZ_30\\LVP_0123.JPG']
            at = data.rindex(b'tkhd')
            self.assertEqual(struct.unpack('>2I', data[at + 80:at + 88]), (frame[0] << 16, frame[1] << 16))
            at = data.rindex(b'avc1')
            self.assertEqual(struct.unpack('>2H', data[at + 28:at + 32]), frame[:2])

    def test_unknown_layout_is_refused(self):
        for frame in ((1280, 720, 1280), (1632, 1088, 2048)):
            camera = run(self.SHOT, until=9000, frame=frame)
            self.assertEqual((camera.finish(), camera.fed), ([], 0))
            self.result(camera, 'no_frames')

    def test_press_before_the_first_frame(self):
        camera = run(((1100, HALF), (1450, HALF | FULL), (1500, 0)), until=6000, frames=False)
        self.assertEqual((camera.finish(), camera.fed), ([], 0))
        self.result(camera, 'short')

    def test_frame_hook(self):
        for armed, wanted in ((0, (1920, 1080)), (1, (1632, 1088))):
            camera = Camera()
            camera.set('armed', armed)
            camera.stock.update(range(lp.FRAME, lp.FRAME + 16))
            camera.u.reg_write(UC_ARM_REG_R8, 1920)
            camera.u.reg_write(UC_ARM_REG_SP, STACK)
            camera.u.emu_start(lp.FRAME | 1, lp.FRAME + 12, count=100)
            self.assertEqual(struct.unpack('<2H', camera.u.mem_read(STACK + 0x10, 4)), wanted)

    def test_encoder_size_hook(self):
        for square, wanted in ((0, (1920, 1080)), (1, (1632, 1088))):
            camera = Camera()
            camera.set('square', square)
            camera.stock.update(range(lp.ENCODER, lp.ENCODER + 20))
            camera.u.reg_write(UC_ARM_REG_SP, STACK)
            camera.u.emu_start(lp.ENCODER | 1, 0x102C9BA0, count=100)
            self.assertEqual((camera.u.reg_read(UC_ARM_REG_LR), camera.u.reg_read(UC_ARM_REG_R3)), wanted)

    def test_stop_timer_hook(self):
        for stopping, wanted in ((0, 3000), (1, lp.STOP_MS)):
            camera = Camera()
            camera.set('stopping', stopping)
            camera.seen = []
            camera.calls[0x10211EE0] = lambda a, b: camera.seen.append((a, b))
            camera.stock.update(range(lp.TIMER, lp.TIMER + 14))
            camera.u.reg_write(UC_ARM_REG_SP, STACK)
            camera.u.emu_start(lp.TIMER | 1, lp.TIMER + 10, count=100)
            self.assertEqual(camera.seen, [(0xC1D6EAC4, wanted)])

    def test_camera_cadence_of_24_fps(self):
        # Measured on the camera: the queue moves every 66.7 ms, by 2, 2, 1, 2, 1 slots.
        camera = run(((1100, HALF), (6500, HALF | FULL), (6600, 0)), until=11000, beat=(2, 2, 1, 2, 1))
        self.assertEqual(camera.finish(), [])
        self.result(camera, 'saved')
        count, first = camera.field('clip_count'), camera.field('clip_first')
        self.assertTrue(72 <= count < 87, count)
        stream = self.check_file(camera.files['A:\\DCIM\\100NZ_30\\LVP_0123.JPG'], count, first)
        self.assertAlmostEqual(eval(stream['avg_frame_rate']), 24, delta=0.6)
        self.assertGreater(camera.field('real'), 115)

    def test_long_hold_keeps_only_the_end(self):
        camera = run(((1100, HALF), (9000, HALF | FULL), (9100, 0)), until=14000)
        self.result(camera, 'saved')
        count, first = camera.field('clip_count'), camera.field('clip_first')
        self.assertTrue(72 <= count < 87 and first > 90, (first, count))
        # The model repeats its 150 units, so this clip may wrap around them.
        self.assertIn('A:\\DCIM\\100NZ_30\\LVP_0123.JPG', camera.files)
        self.assertEqual(camera.finish(), [])

    def test_hold_past_the_limit_starts_a_new_clip(self):
        camera = run(((1100, HALF), (24500, HALF | FULL), (24600, 0)), until=30000)
        self.result(camera, 'saved')
        self.assertEqual(camera.finish(), [])

    def test_release_without_a_shot(self):
        camera = run(((1100, HALF), (3000, 0)))
        self.result(camera, 'none')
        self.assertEqual(camera.finish(), [])
        self.assertGreater(camera.fed, 9)
        self.assertEqual(len(camera.files), 1)

    def test_quick_press_does_not_touch_the_camera(self):
        camera = run(((1100, HALF), (1250, HALF | FULL), (1500, 0)))
        self.assertEqual((camera.fed, camera.exits, camera.field('gen')), (0, 0, 0))

    def test_too_short_clip(self):
        camera = run(((1100, HALF), (1650, HALF | FULL), (1800, 0)))
        self.result(camera, 'short')
        self.assertEqual(camera.finish(), [])

    def test_mode_off(self):
        camera = run(self.SHOT, mode=OFF)
        self.assertEqual((camera.fed, camera.field('gen')), (0, 0))

    def test_late_stop_confirmation_holds_everything(self):
        camera = run(self.SHOT, until=22000, stop_after=9000)
        self.result(camera, 'saved')
        self.assertEqual(camera.finish(), [])
        self.assertEqual(camera.field('hold'), 0)

    def test_profile_exit_is_retried(self):
        camera = run(self.SHOT, until=16000, exit_refusals=4)
        self.result(camera, 'saved')
        self.assertEqual((camera.finish(), camera.exits), ([], 5))

    def test_profile_exit_keeps_failing(self):
        camera = run(((1100, HALF), (3000, 0), (30000, HALF), (32000, 0)), until=40000, exit_refusals=16)
        # Retried between presses; the second press works again.
        self.assertEqual(camera.finish(), [])
        self.assertGreater(camera.exits, 16)

    def test_profile_entry_refused(self):
        camera = run(self.SHOT, enter_ok=False)
        self.result(camera, 'enter')
        self.assertEqual((camera.finish(), camera.fed), ([], 0))

    def test_low_memory(self):
        camera = run(self.SHOT, heap=3 << 20)
        self.result(camera, 'low_memory')
        self.assertEqual((camera.finish(), camera.field('gen')), ([], 0))

    def test_encoder_error(self):
        camera = run(self.SHOT, error_at=3000)
        self.result(camera, 'encoder')
        self.assertEqual(camera.finish(), [])

    def test_raw_only_photo(self):
        camera = run(self.SHOT, quality=1, photo_id=PHOTO_ID | 1, power_at=750)
        self.result(camera, 'no_jpeg')
        self.assertEqual((camera.fed, camera.field('gen')), (0, 0))
        self.assertEqual((camera.finish(), len(camera.files)), ([], 1))

    def test_full_card_removes_the_partial_file(self):
        camera = run(self.SHOT, until=9000, write_limit=300000)
        self.result(camera, 'write')
        self.assertEqual((camera.finish(), len(camera.files)), ([], 1))

    def test_existing_file_is_kept(self):
        camera = Camera(self.SHOT)
        camera.files['A:\\DCIM\\100NZ_30\\LVP_0123.JPG'] = b'old'
        camera.set('mode', LIVE)
        camera.ticks(9000)
        self.assertEqual(camera.files['A:\\DCIM\\100NZ_30\\LVP_0123.JPG'], b'old')
        self.assertIn('A:\\DCIM\\100NZ_30\\LVP_0124.JPG', camera.files)

    def test_probe(self):
        camera = run(((1100, HALF), (4000, 0)), mode=PROBE)
        self.result(camera, 'probe')
        self.assertEqual((camera.finish(), camera.fed), ([], 0))
        self.assertEqual(len(camera.files['A:\\WL_LIVE.YUV']), 0x339800)
        self.assertAlmostEqual(camera.field('fps10'), 300, delta=20)
        camera = run(((1100, HALF), (4000, 0)), mode=PROBE, frames=False)
        self.result(camera, 'no_frames')
        self.assertEqual(camera.finish(), [])

    def test_busy_camera_is_left_alone(self):
        for address in (0xC18292AC, KEEP, ENC, 0xC1885FC8, 0xC18A7028):
            camera = Camera(self.SHOT)
            camera.byte(address, 1)
            camera.set('mode', LIVE)
            camera.ticks(6000)
            self.result(camera, 'not_ready')
            self.assertEqual(camera.field('gen'), 0)

    def test_status_texts_match_the_results(self):
        from z30_extensions.features.research import live_photo_ui as ui
        names = re.search(r'enum result \{(.*?)\}', lp.SOURCE.read_text(encoding='utf-8'), re.S)[1].split(',')
        self.assertEqual([n.strip() for n in names][1:12][-1], 'R_WRITE')
        self.assertEqual(len(ui.STATUS), 4 + 11)

    def test_icon_shows_that_live_photo_is_on(self):
        camera = Camera()
        icon = lambda: camera.call(camera.f['functions']['lp_icon'], camera.state)
        self.assertEqual(icon(), 0)
        camera.set('mode', LIVE)
        for step in range(7):                          # idle, recording .. saving: one icon
            camera.set('step', step)
            self.assertEqual(icon(), 1)
        camera.set('result', RESULT['no_jpeg'])
        self.assertEqual(icon(), 1)
        camera.set('mode', OFF)
        self.assertEqual(icon(), 0)
        camera.set('mode', LIVE)
        camera.set('hold', 1)                          # needs a restart: not working any more
        self.assertEqual(icon(), 0)

    def test_icon_pixels(self):
        from z30_extensions.features.research import live_photo_osd as osd
        icon = osd.pixels()
        self.assertEqual(len(icon), osd.W * osd.H * 4)
        self.assertEqual(set(icon[3::4]), {0, 255})
        self.assertEqual(len(shared()['plan'].features['live_photo_osd']['templates']), 1)

    # The hook sites run their real stock code here.
    def site(self, start, end, armed, stock=(), **registers):
        camera = Camera()
        camera.set('armed', armed)
        camera.seen = []
        for address, value in stock:
            def record(a, b, c, d, value=value):
                camera.seen.append((a, b, c, d))
                return value
            camera.calls[address] = record
        camera.stock.update(range(start, start + 16))
        for name, value in registers.items():
            camera.u.reg_write(dict(r0=UC_ARM_REG_R0, r4=UC_ARM_REG_R4, r5=UC_ARM_REG_R5, r10=UC_ARM_REG_R10)[name], value)
        camera.u.reg_write(UC_ARM_REG_SP, STACK)
        camera.u.emu_start(start | 1, end, count=4000)
        self.assertEqual((camera.unsafe, camera.u.reg_read(UC_ARM_REG_PC), camera.u.reg_read(UC_ARM_REG_SP)),
                         ([], end, STACK))
        return camera

    def test_source_gate(self):
        for armed, wanted, calls in ((0, 0, 1), (1, 1, 0)):
            camera = self.site(lp.GATE, 0x1009943E, armed, ((0x10099228, 0),), r5=SCRATCH, r4=SCRATCH)
            self.assertEqual((camera.u.reg_read(UC_ARM_REG_R0), len(camera.seen)), (wanted, calls))

    def test_rate_columns(self):
        for start, end, call, index in ((0x1009ADBC, 0x1009ADC6, 0x1009A9E8, 1), (0x1009AF26, 0x1009AF30, 0x1009A9E8, 1),
                                        (0x1009EB34, 0x1009EB40, 0x100E696C, 2)):
            for armed, wanted in ((0, 0), (1, 4)):
                camera = self.site(start, end, armed, ((call, 0x77),), r0=SCRATCH + 0x500, r4=SCRATCH + 0x600, r10=0x55)
                self.assertEqual(camera.seen[0][index], wanted)
                self.assertEqual(camera.seen[0][0], 0x55 if index == 1 else 0)
                self.assertEqual(camera.u.reg_read(UC_ARM_REG_R0), 0x77)

    def test_queue_hook_keeps_the_stock_result(self):
        for armed in (0, 1):
            camera = Camera()
            camera.set('armed', armed)
            camera.stock.update(range(0x100EDF18, 0x100EDF4A))
            for i in range(2):
                camera.put(EVENT + i * 0x68 + 0x2C, 0x1000 + i)
            camera.call(0x100EDF18, 3, EVENT, 2, SCRATCH + 0x3000)
            self.assertEqual([camera.get(SCRATCH + 0x3000 + i * 0x40 + 12) for i in range(2)], [0x1000, 0x1001])
            self.assertEqual(camera.get(SCRATCH + 0x3000 + 0x100 + 12), 1)
            camera.call(0x100EDF18, 3, 0, 2, SCRATCH + 0x3000)

    def test_photo_hook_keeps_the_stock_call(self):
        camera = Camera()
        camera.set('watch', 1)
        camera.seen = []
        camera.calls[0x10101010] = lambda a, b: camera.seen.append((a, b))
        camera.stock.update(range(lp.LEAVE, lp.LEAVE + 10))
        camera.put(EVENT + 0x14, 0x10101011)
        camera.put(EVENT + 0x400 + 0xB0, PHOTO_ID)
        camera.u.reg_write(UC_ARM_REG_R4, EVENT + 0x400)
        camera.u.reg_write(UC_ARM_REG_R5, EVENT)
        camera.u.reg_write(UC_ARM_REG_SP, STACK)
        camera.u.emu_start(lp.LEAVE | 1, lp.LEAVE + 10, count=2000)
        self.assertEqual((camera.unsafe, camera.seen, camera.field('photo_id')),
                         ([], [(0x041A0031, EVENT + 0x400)], PHOTO_ID))

    def test_jpeg_writer_hook_keeps_the_result_and_accepts_only_a_successful_jpeg(self):
        for watched, photo_id, rc, want in ((1, PHOTO_ID, 0, PHOTO_ID), (0, PHOTO_ID, 0, 0),
                                            (1, PHOTO_ID | 1, 0, 0), (1, PHOTO_ID, 3, 0)):
            with self.subTest(watched=watched, photo_id=photo_id, rc=rc):
                camera = Camera()
                camera.set('watch', watched)
                camera.stock.update(range(lp.JPEG_WRITTEN, lp.JPEG_WRITTEN + 8))
                camera.put(EVENT + 0x30, photo_id)
                camera.u.reg_write(UC_ARM_REG_R0, rc)
                camera.u.reg_write(UC_ARM_REG_R5, EVENT)
                camera.u.reg_write(UC_ARM_REG_SP, STACK)
                camera.u.emu_start(lp.JPEG_WRITTEN | 1, lp.JPEG_WRITTEN + 8, count=2000)
                self.assertEqual(camera.unsafe, [])
                self.assertEqual(camera.u.reg_read(UC_ARM_REG_PC), lp.JPEG_WRITTEN + 8)
                self.assertEqual(camera.u.reg_read(UC_ARM_REG_SP), STACK)
                self.assertEqual(camera.u.reg_read(UC_ARM_REG_R0), rc)
                self.assertEqual(camera.u.reg_read(UC_ARM_REG_R5), 0)
                self.assertEqual(camera.u.mem_read(EVENT + 0x8C, 1), bytes([rc]))
                self.assertEqual(camera.field('writer_id'), want)


if __name__ == '__main__':
    unittest.main()
