# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""ARM AWDL TCP tests. A synthetic peer and a wrapping clock exercise the public link API."""

import shutil
import struct
import subprocess
import tempfile
import unittest
from collections import deque, namedtuple
from pathlib import Path

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'modules' / 'tcp_test'
CODE, DATA, STACK, END = 0x10000, 0x100000, 0x200000, 0x300000
LINK, IO, MAC, SEED, BUF = DATA, DATA + 0x7000, DATA + 0x7100, DATA + 0x7200, DATA + 0x8000
LOCAL, REMOTE = bytes.fromhex('025a46430101'), bytes.fromhex('02aabbccddee')
OUR_IP = bytes.fromhex('fe80000000000000 005a46fffe430101')
PEER_IP = bytes.fromhex('fe80000000000000 00aabbfffeccddee')
OUR_PORT, PEER_PORT = 0xC023, 8770
MASK, ISS, IRS = 0xFFFFFFFF, 0xFFFFFF70, 0xFFFFFFFC
FIN, SYN, RST, PSH, ACK = 1, 2, 4, 8, 16
Segment = namedtuple('Segment', 'seq ack flags window options data')
CALLBACKS = ('receive', 'send', 'now', 'idle')

# Set up just the result of mDNS resolution. The link structure is opaque to Python.
PREPARE = """
#include "awdl_link.h"
#include <string.h>
_Static_assert(sizeof(struct awdl_link) <= 0x7000, "test memory layout");
void prepare(struct awdl_link *s, const struct awdl_io *io, const uint8_t *mac, const uint8_t *seed) {
    awdl_init(s, io, mac, seed);
    memcpy(s->peer.mac, mac + 6, 6);
    memcpy(s->peer.master, mac + 6, 6);
    s->peer.period_tu = 16;
    s->peer.presence_mode = 4;
    s->peer.next_channel = 149;
    memcpy(s->service.address, mac + 12, 16);
    memcpy(s->remote, mac + 12, 16);
    s->service.port = 8770;
    s->paired = s->resolved = 1;
    s->synced = s->advertised = io->now(io->device);
}
"""


def checksum(src, dst, tcp):
    raw = src + dst + struct.pack('!II', len(tcp), 6) + tcp
    if len(raw) % 2:
        raw += b'\0'
    total = sum(n for (n,) in struct.iter_unpack('!H', raw))
    while total > 65535:
        total = (total >> 16) + (total & 65535)
    return total ^ 65535


def packet(seq=IRS + 1, ack=ISS + 1, flags=ACK, data=b'', window=4096, options=b'', port=PEER_PORT, ip=PEER_IP):
    # Construct peer frames independently of the camera's AWDL and TCP encoders.
    prefix = (
        b'\x88\0\0\0' + LOCAL + REMOTE + bytes.fromhex('002500ff9473 1000 0000 aaaa030017f20800 0304 0100 0000 86dd')
    )
    offset = (20 + len(options)) * 4
    tcp = (
        struct.pack('!HHIIBBHHH', port, OUR_PORT, seq & MASK, ack & MASK, offset, flags, window, 0, 0) + options + data
    )
    tcp = tcp[:16] + struct.pack('!H', checksum(ip, OUR_IP, tcp)) + tcp[18:]
    return prefix + struct.pack('!IHBB', 6 << 28, len(tcp), 6, 64) + ip + OUR_IP + tcp


def synack(window=4096, mss=256):
    return packet(seq=IRS, flags=SYN | ACK, window=window, options=struct.pack('!BBH', 2, 4, mss))


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs unicorn and the ARM compiler')
class AWDLLinkTests(unittest.TestCase):
    mss = 896

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'peer.c').write_text(PREPARE)
            (work / 'io.S').write_text(
                '.syntax unified\n.thumb\n.text\n'
                + ''.join(f'.global sim_{name}\n.thumb_func\nsim_{name}: bx lr\nnop\n' for name in CALLBACKS)
            )
            flags = (
                '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding '
                '-fno-builtin -nostdlib -static -Wl,-Ttext=0x10000 -Wl,-e,prepare'
            ).split()
            if cls.mss == 384:
                flags.append('-DWL_AWDL')
            files = [str(SOURCE / f'awdl_{name}.c') for name in ('link', 'frame', 'mdns')]
            subprocess.run(
                ['arm-none-eabi-gcc', *flags, f'-I{SOURCE}', *files, 'peer.c', 'io.S', '-lc', '-lgcc', '-o', 'a.elf'],
                cwd=tmp,
                check=True,
            )
            subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', 'a.elf', 'a.bin'], cwd=tmp, check=True)
            names = subprocess.check_output(['arm-none-eabi-nm', 'a.elf'], cwd=tmp, text=True)
            cls.fn = {p[2]: int(p[0], 16) & ~1 for p in map(str.split, names.splitlines()) if len(p) == 3}
            cls.code = (work / 'a.bin').read_bytes()

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, DATA, STACK, END):
            self.u.mem_map(base, 0x10000)
        self.u.mem_write(CODE, self.code)
        self.u.mem_write(MAC, LOCAL + REMOTE + PEER_IP)
        self.u.mem_write(SEED, struct.pack('!HHI', 0xFFE, OUR_PORT, ISS) + bytes(24))
        self.u.mem_write(IO, struct.pack('<5I', 0x1234, *(self.fn['sim_' + name] | 1 for name in CALLBACKS)))
        for name in CALLBACKS:
            address = self.fn['sim_' + name]
            self.u.hook_add(UC_HOOK_CODE, self.io, name, begin=address, end=address)
        self.elapsed = 0
        self.rx, self.tx = deque(), []
        self.respond = lambda segment: None
        self.call('prepare', IO, MAC, SEED)

    def call(self, name, *args):
        for r, value in zip(
            (reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3), (LINK, *args)
        ):
            self.u.reg_write(r, value)
        self.u.reg_write(reg.UC_ARM_REG_SP, STACK + 0x10000)
        self.u.reg_write(reg.UC_ARM_REG_LR, END | 1)
        self.u.emu_start(self.fn[name] | 1, END, count=8_000_000)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_PC), END)
        result = self.u.reg_read(reg.UC_ARM_REG_R0)
        return -1 if result == MASK else result

    def io(self, u, address, size, name):
        device, ptr, n = (u.reg_read(r) for r in (reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2))
        self.assertEqual(device, 0x1234)
        value = 0
        if name == 'now':
            value = (MASK - 63 + self.elapsed) & MASK
        elif name == 'idle':
            self.elapsed += 25
        elif name == 'receive' and self.rx:
            frame = self.rx.popleft()
            if isinstance(frame, int):
                value = frame & MASK
            else:
                self.assertLessEqual(len(frame), n)
                u.mem_write(ptr, frame)
                value = len(frame)
        elif name == 'send':
            frame = bytes(u.mem_read(ptr, n))
            if frame[0] != 0xD0:  # management frames are covered by test_awdl_frame
                self.assertEqual(frame[4:16], REMOTE + LOCAL)
                ip, tcp = frame[42:], frame[82:]
                self.assertEqual(ip[8:40], OUR_IP + PEER_IP)
                self.assertEqual(struct.unpack_from('!HB', ip, 4), (len(tcp), 6))
                self.assertEqual(checksum(OUR_IP, PEER_IP, tcp), 0)
                sp, dp, seq, ack, off, flags, win = struct.unpack_from('!HHIIBBH', tcp)
                self.assertEqual((sp, dp), (OUR_PORT, PEER_PORT))
                at = (off >> 4) * 4
                self.assertTrue(20 <= at <= len(tcp))
                self.tx.append(Segment(seq, ack, flags, win, tcp[20:at], tcp[at:]))
                self.respond(self.tx[-1])
            value = 1
        u.reg_write(reg.UC_ARM_REG_R0, value)

    def connect(self, window=4096, mss=256):
        self.rx.append(synack(window, mss))
        self.assertEqual(self.call('awdl_connect'), 1)
        self.assertEqual((self.tx[-1].flags, self.tx[-1].ack), (ACK, IRS + 1))

    def write(self, data):
        self.u.mem_write(BUF, data)
        return self.call('awdl_write', BUF, len(data))

    def test_syn_retry_and_invalid_responses(self):
        def reply(seg):
            if seg.flags == SYN and len(self.tx) == 2:
                self.rx.extend(
                    (
                        packet(flags=ACK | RST, ack=ISS),
                        packet(flags=SYN | ACK, ack=ISS + 2),
                        packet(flags=SYN | ACK | FIN),
                        packet(flags=SYN | ACK, options=b'\x02\x04\0\x01'),
                        packet(flags=SYN | ACK, options=b'\x03\x05\0\0'),
                        synack(),
                    )
                )

        self.respond = reply
        self.assertEqual(self.call('awdl_connect'), 1)
        self.assertGreaterEqual(self.elapsed, 400)
        self.assertEqual([seg.flags for seg in self.tx], [SYN, SYN, ACK])
        self.assertEqual(self.tx[0], self.tx[1])
        self.assertEqual(self.tx[0].seq, ISS)
        self.assertEqual(self.tx[0].options, struct.pack('!BBH', 2, 4, self.mss))
        self.assertEqual((self.tx[-1].seq, self.tx[-1].ack), (ISS + 1, IRS + 1))

    def test_invalid_syn_options_do_not_change_the_negotiated_mss(self):
        # A valid MSS option followed by a truncated option invalidates the entire segment.
        self.rx.append(packet(seq=IRS, flags=SYN | ACK, options=b'\x02\x04\x00\x40\x03\x05\x00\x00'))
        self.connect(mss=1400)
        self.respond = lambda seg: self.rx.append(packet(ack=seg.seq + len(seg.data)))
        self.assertEqual(self.write(bytes(1024)), 1024)
        self.assertEqual(max(len(s.data) for s in self.tx), self.mss)

    def test_partial_ack_does_not_open_an_entire_extra_segment(self):
        self.connect(mss=128)
        # Release one byte after the first four segments. No other ACK will arrive.
        self.rx.append(packet(ack=ISS + 2))
        self.assertEqual(self.write(bytes(768)), -1)
        end = max(((seg.seq - ISS - 1) & MASK) + len(seg.data) for seg in self.tx if seg.data)
        self.assertLessEqual(end, 4 * 128 + 1)

    def test_timeout_and_clock_wrap(self):
        self.assertEqual(self.call('awdl_connect'), 0)
        self.assertTrue(1000 < self.elapsed < 30000)
        self.assertTrue(1 < len(self.tx) < 10)
        self.assertTrue(all(seg.flags == SYN and seg.seq == ISS for seg in self.tx))
        self.assertEqual(self.write(b'blocked'), -1)

    def test_drop_middle_segment_and_recover_across_sequence_wrap(self):
        self.connect(window=600, mss=193)
        photo = bytes(range(251)) * 8
        delivered = bytearray()
        dropped = []

        def reply(seg):
            if not seg.data:
                return
            offset = (seg.seq - ISS - 1) & MASK
            self.assertLessEqual(len(seg.data), 193)
            self.assertLessEqual(offset + len(seg.data), len(delivered) + 600)
            self.assertEqual(seg.data, photo[offset : offset + len(seg.data)])
            if offset and not dropped:
                dropped.append(offset)
                return
            if offset == len(delivered):
                delivered.extend(seg.data)
            self.rx.append(packet(ack=ISS + 1 + len(delivered), window=600))

        self.respond = reply
        self.assertEqual(self.write(photo), len(photo))
        self.assertEqual(delivered, photo)
        self.assertGreaterEqual(sum(s.seq == (ISS + 1 + dropped[0]) & MASK for s in self.tx), 2)
        self.assertGreaterEqual(self.elapsed, 300)

    def test_zero_window_probe_and_reopen(self):
        self.connect(window=0)
        data = b'abcdefgh'

        def reply(seg):
            if not seg.data:
                return
            offset = (seg.seq - ISS - 1) & MASK
            self.assertLessEqual(len(seg.data), 1 if offset == 0 else 3)
            self.rx.append(packet(ack=seg.seq + len(seg.data), window=3))

        self.respond = reply
        self.assertEqual(self.write(data), len(data))
        self.assertGreaterEqual(self.elapsed, 300)
        self.assertEqual(b''.join(s.data for s in self.tx), data)

    def test_wrong_acks_cannot_finish_write(self):
        self.connect()
        self.rx.extend((packet(ack=ISS + 100), packet(ack=ISS), packet(seq=IRS + 2, ack=ISS + 4)))
        self.assertEqual(self.write(b'abc'), -1)
        self.assertTrue(300 < self.elapsed < 30000)
        self.assertGreater(sum(s.data == b'abc' for s in self.tx), 1)

    def test_full_receive_queue_reopens_after_drain(self):
        self.connect()
        # While a write waits for its ACK, the peer fills the 8 KiB receive window.
        data = bytes(range(256)) * 32
        for i in range(32):
            self.rx.append(packet(seq=IRS + 1 + 256 * i, ack=ISS + 1 + (i == 31), data=data[i * 256 : (i + 1) * 256]))
        self.assertEqual(self.write(b'x'), 1)
        self.assertEqual(self.tx[-1].window, 0)
        self.assertEqual(self.call('awdl_read', BUF, len(data), 0), len(data))
        self.assertEqual(self.u.mem_read(BUF, len(data)), data)
        self.assertEqual(self.tx[-1].window, len(data))

    def test_driver_failure_aborts_connect(self):
        self.rx.extend((-1, synack()))
        self.assertEqual(self.call('awdl_connect'), 0)
        self.assertEqual(self.elapsed, 0)
        self.assertEqual(self.write(b'blocked'), -1)

    def test_receive_gap_overlap_fin_and_close(self):
        self.connect()
        bad = packet(data=b'bad')
        self.rx.extend(
            (
                bad[:-1] + bytes([bad[-1] ^ 1]),
                packet(data=b'wrong peer', ip=PEER_IP[:-1] + b'\xff'),
                packet(data=b'wrong port', port=1234),
                packet(seq=IRS + 4, data=b'gap'),
                packet(data=b'abc'),
                packet(data=b'abc'),
                packet(seq=IRS + 3, data=b'cdef', flags=ACK | FIN),
            )
        )
        received = bytearray()
        for _ in range(8):
            n = self.call('awdl_read', BUF, 2, 500)
            if n < 0:
                break
            self.assertTrue(0 < n <= 2)
            received.extend(self.u.mem_read(BUF, n))
        self.assertEqual(received, b'abcdef')
        self.assertEqual(self.elapsed, 0)
        self.assertEqual(self.tx[-1].ack, (IRS + 8) & MASK)
        self.assertEqual(self.write(b'late'), -1)
        self.call('awdl_close')
        self.call('awdl_close')
        self.assertEqual([s.flags for s in self.tx if s.flags & FIN], [ACK | FIN])

    def test_read_timeout_and_in_window_reset(self):
        self.connect()
        self.assertEqual(self.call('awdl_read', BUF, 10, 125), -1)
        self.assertEqual(self.elapsed, 125)
        self.rx.extend((packet(seq=IRS + 9, flags=RST), packet(data=b'ok')))
        self.assertEqual(self.call('awdl_read', BUF, 10, 125), 2)
        self.assertEqual(self.u.mem_read(BUF, 2), b'ok')
        self.rx.append(packet(seq=IRS + 3, flags=RST))
        self.assertEqual(self.call('awdl_read', BUF, 10, 125), -1)
        self.assertEqual(self.elapsed, 125)
        self.assertEqual(self.write(b'x'), -1)


class B31MLinkTests(AWDLLinkTests):
    mss = 384


if __name__ == '__main__':
    unittest.main()
