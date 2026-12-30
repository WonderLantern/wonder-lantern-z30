# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Aggregate discovery statistics from synthetic MPDUs, without radio or network access."""

import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_awdl_frame as frame
import test_awdl_mdns as dns

try:
    from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

CODE, DATA, STACK, END = 0x10000, 0x100000, 0x200000, 0x300000
OUT, TOP = DATA + 4096, DATA + 65536
GROUP = bytes.fromhex('ff02 0000 0000 0000 0000 0000 0000 00fb')
TARGET = b'\x33\x33' + GROUP[-4:]
FIRST, SECOND = frame.REMOTE, bytes.fromhex('02aabbccddee')
OFFER = dns.response(dns.ptr(), dns.srv(), dns.aaaa())


def datagram(answer=OFFER, mac=FIRST, ip=dns.IP, dst=GROUP, src_port=5353, dst_port=5353, hops=255, target=TARGET):
    n = len(answer) + 8
    udp = struct.pack('!4H', src_port, dst_port, n, 0) + answer
    words = ip + dst + struct.pack('!II', n, 17) + udp + bytes(n & 1)
    total = sum(x for (x,) in struct.iter_unpack('!H', words))
    while total >> 16:
        total = (total & 65535) + (total >> 16)
    udp = udp[:6] + struct.pack('!H', (total ^ 65535) or 65535) + udp[8:]
    header = frame.QOS[:4] + target + mac + frame.QOS[16:]
    return header + struct.pack('!IHBB', 6 << 28, n, 17, hops) + ip + dst + udp


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs unicorn and ARM GCC')
class AWDLDiscoveryCountsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = frame.SOURCE
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'size.c').write_text(
                '#include "awdl_discovery.h"\nunsigned size(void){ return sizeof(struct awdl_discovery); }\n'
            )
            flags = (
                '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror '
                '-ffreestanding -fno-builtin -fPIE -fno-jump-tables -nostdlib -static -Wl,-Ttext=0 -Wl,-e,size'
            ).split()
            files = [str(source / f'awdl_{x}.c') for x in ('discovery', 'mdns', 'frame')]
            subprocess.run(
                ['arm-none-eabi-gcc', *flags, f'-I{source}', *files, 'size.c', '-o', 'a.elf'], cwd=tmp, check=True
            )
            subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', 'a.elf', 'a.bin'], cwd=tmp, check=True)
            names = subprocess.check_output(['arm-none-eabi-nm', 'a.elf'], cwd=tmp, text=True)
            cls.fn = {p[2]: CODE + int(p[0], 16) for p in map(str.split, names.splitlines()) if len(p) == 3}
            cls.code = (work / 'a.bin').read_bytes()

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, DATA, STACK, END):
            self.u.mem_map(base, 0x10000)
        self.u.mem_write(CODE, self.code)
        self.size = self.call('size')
        self.assertLess(self.size, 4096)
        self.u.mem_write(OUT, b'\xee' * 32)

    def call(self, name, *args):
        for r, value in zip((reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3), args):
            self.u.reg_write(r, value & 0xFFFFFFFF)
        self.u.reg_write(reg.UC_ARM_REG_SP, STACK + 0x10000)
        self.u.reg_write(reg.UC_ARM_REG_LR, END | 1)
        self.u.emu_start(self.fn[name] | 1, END, count=1_000_000)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_PC), END)
        result = self.u.reg_read(reg.UC_ARM_REG_R0)
        return -1 if result == 0xFFFFFFFF else result

    def feed(self, data, tick=0):
        if data:
            self.u.mem_write(TOP - len(data), data)
        return self.call('awdl_discovery_receive', DATA, TOP - len(data), len(data), tick)

    def counts(self, tick=0):
        self.call('awdl_discovery_counts', DATA, tick, OUT)
        self.assertEqual(self.u.mem_read(OUT + 12, 20), b'\xee' * 20)  # exactly three counters
        return struct.unpack('<III', self.u.mem_read(OUT, 12))

    def test_sync_only_and_non_airdrop_traffic(self):
        self.assertEqual(self.feed(datagram()), 0)  # no prior sync
        self.assertEqual(self.counts(), (1, 0, 0))
        for subtype in (0, 3, 3):
            self.assertEqual(self.feed(frame.peer_action(subtype=subtype)), 1)
        self.assertEqual(self.counts(), (4, 1, 0))
        self.feed(datagram(dns.response(dns.aaaa())))
        self.feed(datagram(dns.response(dns.srv(), dns.aaaa())))
        self.feed(datagram(dns.response(dns.ptr(), dns.srv(), dns.aaaa(), flags=0)))
        self.assertEqual(self.counts(), (7, 1, 0))
        for part in (dns.ptr(), dns.srv(), dns.aaaa(ip=dns.OTHER)):
            self.feed(datagram(dns.response(part)))
        self.assertEqual(self.counts(), (10, 1, 0))
        self.feed(datagram(dns.response(dns.aaaa())))
        self.assertEqual(self.counts(), (11, 1, 1))

    def test_two_peers_and_no_binding_across_addresses(self):
        self.feed(frame.peer_action())
        self.feed(frame.peer_action(SECOND))
        self.feed(datagram(dns.response(dns.ptr())))
        self.feed(datagram(dns.response(dns.srv(), dns.aaaa()), mac=SECOND))
        self.feed(datagram(OFFER, mac=SECOND))  # another MAC claims an already pinned address
        other = dns.response(dns.ptr(b'peer2'), dns.srv(instance=b'peer2'), dns.aaaa(ip=dns.OTHER))
        self.feed(datagram(other, ip=dns.OTHER))
        self.assertEqual(self.counts(), (6, 2, 0))
        self.feed(datagram(other, mac=SECOND, ip=dns.OTHER))
        self.feed(datagram(dns.compressed()))
        self.feed(datagram(dns.compressed()))
        self.assertEqual(self.counts(), (9, 2, 2))
        self.feed(datagram(dns.response(dns.ptr(ttl=0))))
        self.assertEqual(self.counts(), (10, 2, 1))
        self.call('awdl_discovery_clear', DATA)
        self.assertEqual(bytes(self.u.mem_read(DATA, self.size)), bytes(self.size))

    def test_wrap_sync_age_and_service_ttl(self):
        start = 0xFFFFFF00
        self.feed(frame.peer_action(), start)
        self.feed(frame.peer_action(SECOND), start + 200)
        self.feed(datagram(dns.response(dns.ptr(), dns.srv(), dns.aaaa(ttl=1))), start + 400)
        self.feed(frame.peer_action(), start + 1200)
        self.assertEqual(self.counts(start + 1399), (4, 2, 1))
        self.assertEqual(self.counts(start + 1400), (4, 2, 0))
        self.assertEqual(self.counts(start + 1700), (4, 1, 0))
        self.feed(datagram(), start + 2699)
        self.assertEqual(self.counts(start + 2699), (5, 1, 1))
        self.assertEqual(self.counts(start + 2700), (5, 0, 0))
        self.assertEqual(bytes(self.u.mem_read(DATA + 4, self.size - 4)), bytes(self.size - 4))

    def test_slot_limit_and_reuse(self):
        macs = [bytes([2, 0, 0, 1, 2, i]) for i in range(9)]
        for mac in macs:
            self.feed(frame.peer_action(mac))
        self.assertEqual(self.counts(), (9, 8, 0))
        self.feed(frame.peer_action(macs[0]), 500)
        self.feed(frame.peer_action(macs[-1]), 1500)
        self.assertEqual(self.counts(1500), (11, 2, 0))

    def test_invalid_headers_lengths_checksums_and_dns(self):
        self.assertEqual(self.feed(b''), -1)
        self.assertEqual(self.feed(frame.peer_action(mac=bytes(6))), -1)
        self.assertEqual(self.feed(frame.peer_action(mac=bytes([255] * 6))), -1)
        self.assertEqual(self.counts(), (2, 0, 0))
        self.feed(frame.peer_action())
        valid = datagram()
        invalid = [
            datagram(mac=SECOND),
            datagram(dst=dns.IP),
            datagram(src_port=5354),
            datagram(dst_port=5354),
            datagram(target=bytes(6)),
            datagram(hops=254),
            datagram(ip=GROUP),
            datagram(dns.response(dns.ptr(), dns.srv(), dns.aaaa()) + b'\x01'),
            valid[:88] + bytes(2) + valid[90:],  # UDP checksum missing
            valid[:-1] + bytes([valid[-1] ^ 1]),
            valid[:86] + b'\0\x08' + valid[88:],  # inconsistent UDP length
        ]
        for raw in invalid:
            self.assertLessEqual(self.feed(raw), 0)
        for n in range(1, len(valid)):
            self.assertEqual(self.feed(valid[:n]), -1)
        self.assertEqual(self.counts()[1:], (1, 0))
        self.assertEqual(self.feed(valid), 1)
        self.assertEqual(self.counts()[1:], (1, 1))


if __name__ == '__main__':
    unittest.main()
