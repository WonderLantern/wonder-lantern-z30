# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Synthetic DNS payloads sent to the position-independent ARM parser under Unicorn."""

import itertools
import shutil
import struct
import subprocess
import tempfile
import unittest
from ipaddress import IPv6Address
from pathlib import Path

try:
    from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'modules' / 'tcp_test'
CODE, DATA, STACK, END = 0x10000, 0x100000, 0x200000, 0x300000
SLOT, SRC, OUT = DATA, DATA + 512, DATA + 1024
STATE = struct.Struct('<64s128s16sH16s2xIII')
IP = IPv6Address('fe80::123:4567:89ab:cdef').packed
OTHER = IPv6Address('fe80::21').packed
SERVICE = b'\x08_airdrop\x04_tcp\x05local\0'
INSTANCE = b'012345abcdef'
HOST = b'\x08Mac-Mini\x05local\0'
PORT = 8770
PTR, SRV, AAAA = 12, 33, 28


def label(data):
    return bytes([len(data)]) + data


def pointer(at):
    return struct.pack('!H', 0xC000 | at)


def question(name, kind):
    return name + struct.pack('!HH', kind, 1)


def rr(name, kind, data, ttl=120, cls=0x8001):
    return name + struct.pack('!HHIH', kind, cls, ttl, len(data)) + data


def ptr(instance=INSTANCE, ttl=4500):
    return rr(SERVICE, PTR, label(instance) + SERVICE, ttl, 1)


def srv(host=HOST, instance=INSTANCE, port=PORT, ttl=120):
    return rr(label(instance) + SERVICE, SRV, struct.pack('!HHH', 0, 0, port) + host, ttl)


def aaaa(host=HOST, ip=IP, ttl=60):
    return rr(host, AAAA, ip, ttl)


def response(*answers, questions=(), authority=(), extra=(), flags=0x8400):
    counts = (len(questions), len(answers), len(authority), len(extra))
    return struct.pack('!6H', 0, flags, *counts) + b''.join(questions + answers + authority + extra)


def compressed():
    # Both the SRV owner and the AAAA owner point into preceding compressed RDATA.
    q = question(SERVICE, PTR)
    record = rr(pointer(12), PTR, label(INSTANCE) + pointer(12), cls=1)
    instance_at = 12 + len(q) + 12
    host_at = 12 + len(q) + len(record) + 12 + 6
    target = label(b'Mac-Mini') + pointer(12 + SERVICE.index(b'\x05local'))
    endpoint = rr(pointer(instance_at), SRV, struct.pack('!HHH', 0, 0, PORT) + target)
    return response(record, questions=(q,), extra=(endpoint, aaaa(pointer(host_at))))


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs unicorn and the ARM compiler')
class AWDLDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'module.ld').write_text((SOURCE / 'module.ld').read_text().replace('tcp_test', 'awdl_mdns_query'))
            flags = (
                '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding '
                '-fno-builtin -fPIE -fno-common -fno-jump-tables -ffunction-sections -nostdlib -nostartfiles '
                '-static -Wl,-T,module.ld'
            ).split()
            subprocess.run(
                ['arm-none-eabi-gcc', *flags, '-o', 'dns.elf', str(SOURCE / 'awdl_mdns.c')], cwd=tmp, check=True
            )
            subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', 'dns.elf', 'dns.bin'], cwd=tmp, check=True)
            names = subprocess.check_output(['arm-none-eabi-nm', 'dns.elf'], cwd=tmp, text=True)
            cls.symbols = {p[2]: CODE + (int(p[0], 16) & ~1) for p in map(str.split, names.splitlines()) if len(p) == 3}
            cls.code = (work / 'dns.bin').read_bytes()

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, DATA, STACK, END):
            self.u.mem_map(base, 0x10000)
        self.u.mem_write(CODE, self.code)

    def call(self, name, *args):
        for r, value in zip((reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3), args):
            self.u.reg_write(r, value)
        self.u.reg_write(reg.UC_ARM_REG_SP, STACK + 0x10000)
        self.u.reg_write(reg.UC_ARM_REG_LR, END | 1)
        self.u.emu_start(self.symbols['awdl_mdns_' + name] | 1, END, count=2_000_000)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_PC), END)
        result = self.u.reg_read(reg.UC_ARM_REG_R0)
        return -1 if result == 0xFFFFFFFF else result

    def receive(self, packet, source=IP):
        start = DATA + 0x10000 - len(packet)  # unmapped page immediately after the last octet
        if packet:
            self.u.mem_write(start, packet)
        self.u.mem_write(SRC, source)
        return self.call('receive', SLOT, start, len(packet), SRC)

    def state(self):
        return bytes(self.u.mem_read(SLOT, STATE.size))

    def query(self, name, kind):
        expected = response(questions=(question(name, kind),), flags=0)
        n = len(expected)
        self.u.mem_write(OUT, b'\xff' * (n + 1))
        self.assertEqual(self.call('query', OUT, n - 1, SLOT), 0)
        self.assertEqual(self.u.mem_read(OUT, n + 1), b'\xff' * (n + 1))
        self.assertEqual(self.call('query', OUT, n, SLOT), n)
        self.assertEqual(self.u.mem_read(OUT, n + 1), expected + b'\xff')

    def test_compressed_response_and_reverse_order(self):
        for msg in [compressed(), *(response(*order) for order in itertools.permutations((ptr(), srv(), aaaa())))]:
            self.u.mem_write(SLOT, bytes(STATE.size))
            self.query(SERVICE, PTR)
            self.assertEqual(self.receive(msg), 1)
            instance, host, address, port, source, *_ = STATE.unpack(self.state())
            self.assertEqual(instance.rstrip(b'\0'), INSTANCE)
            self.assertEqual(host.rstrip(b'\0'), b'Mac-Mini.local')
            self.assertEqual((address, port, source), (IP, PORT, IP))
            self.assertEqual(self.call('query', OUT, 512, SLOT), 0)

    def test_separate_packets_ttl_and_literal_dots(self):
        instance = 'Mac.测试'.encode()
        host = b'\x03Mac\x02en\x05local\0'
        self.assertEqual(self.receive(response(ptr(instance, ttl=90))), 0)
        self.query(label(instance) + SERVICE, SRV)
        self.assertEqual(self.receive(response(srv(host, instance.lower(), port=9200, ttl=70))), 0)
        self.query(host, AAAA)
        self.assertEqual(self.receive(response(aaaa(host.upper(), ttl=40))), 1)
        self.assertEqual(STATE.unpack(self.state())[3:], (9200, IP, 90, 70, 40))
        self.call('age', SLOT, 39)
        self.assertEqual(self.call('query', OUT, 512, SLOT), 0)
        self.call('age', SLOT, 1)
        self.query(host, AAAA)
        self.assertEqual(STATE.unpack(self.state())[2], bytes(16))
        self.assertEqual(self.receive(response(aaaa(host))), 1)
        self.call('age', SLOT, 30)
        self.query(label(instance) + SERVICE, SRV)
        self.assertEqual(STATE.unpack(self.state())[2:4], (bytes(16), 0))
        self.call('age', SLOT, 0xFFFFFFFF)
        self.assertEqual(self.state(), bytes(STATE.size))

    def test_goodbyes_and_cache_flush(self):
        self.assertEqual(self.receive(compressed()), 1)
        self.assertEqual(self.receive(response(srv(b'\0', port=0))), 0)
        self.query(label(INSTANCE) + SERVICE, SRV)
        self.assertEqual(self.receive(compressed()), 1)
        self.assertEqual(self.receive(response(aaaa(ttl=0))), 0)
        self.query(HOST, AAAA)
        self.assertEqual(self.receive(response(aaaa())), 1)
        new = b'\x05phone\x05local\0'
        self.assertEqual(self.receive(response(srv(new))), 0)
        self.query(new, AAAA)
        self.assertEqual(self.receive(response(aaaa())), 0)
        self.assertEqual(self.receive(response(aaaa(new))), 1)
        self.assertEqual(self.receive(response(srv(new, ttl=0))), 0)
        self.query(label(INSTANCE) + SERVICE, SRV)
        self.assertEqual(self.receive(compressed()), 1)
        self.assertEqual(self.receive(response(ptr(ttl=0), ptr(b'new'))), 0)
        self.query(label(b'new') + SERVICE, SRV)
        self.assertEqual(self.receive(response(ptr(b'new', ttl=0))), 0)
        self.assertEqual(self.state(), bytes(STATE.size))

    def test_no_cross_peer_or_cross_service_binding(self):
        for ip in ('::1', 'ff02::fb', '2001:db8::1', 'fe80:1::42'):
            source = IPv6Address(ip).packed
            self.assertEqual(self.receive(response(ptr(), srv(), aaaa(ip=source)), source), 0)
            self.assertEqual(self.state(), bytes(STATE.size))
        for msg in (
            response(ptr(), srv(), aaaa(), flags=0),
            response(ptr(), srv(), aaaa(), flags=0x8403),
            response(authority=(ptr(), srv(), aaaa())),
            response(rr(SERVICE, PTR, label(INSTANCE) + SERVICE, cls=3)),
            response(rr(SERVICE, PTR, label(INSTANCE) + SERVICE[:-1] + label(b'elsewhere') + b'\0')),
            response(rr(SERVICE, PTR, label(b'one') + label(b'two') + SERVICE)),
            response(ptr(b'\0bad')),
            response(ptr(b'\xc0\x80')),
            response(ptr(b'\xed\xa0\x80')),
            response(ptr(b'\xe2\x82')),
            response(ptr(ttl=0)),
            response(ptr(ttl=0x80000001)),
        ):
            self.assertEqual(self.receive(msg), 0)
            self.assertEqual(self.state(), bytes(STATE.size))
        self.assertEqual(self.receive(response(ptr())), 0)
        pending = self.state()
        self.assertEqual(self.receive(response(ptr(), srv(), aaaa(ip=OTHER)), OTHER), 0)
        self.assertEqual(self.receive(response(srv(instance=b'Other'), aaaa())), 0)
        self.assertEqual(self.receive(response(srv(b'\x03x.y\x05local\0'), aaaa())), 0)
        self.assertEqual(self.receive(response(srv(port=0), aaaa())), 0)
        self.assertEqual(self.state(), pending)
        self.assertEqual(self.receive(response(srv(), aaaa(ip=OTHER), aaaa(b'\x01x\x05local\0'))), 0)
        self.query(HOST, AAAA)
        self.assertEqual(self.receive(response(aaaa(ip=OTHER)), OTHER), 0)
        self.assertEqual(self.receive(response(aaaa())), 1)
        complete = self.state()
        self.assertEqual(self.receive(response(ptr(b'Other'), srv(instance=b'Other'))), 0)
        self.assertEqual(self.state(), complete)

    def test_long_names_preserve_dns_label_boundaries(self):
        instance = b'Z' * 63
        first, second = label(b'a' * 63), label(b'b' * 57)
        host = first + second + b'\x05local\0'
        self.assertEqual(self.receive(response(ptr(instance))), 0)
        self.query(label(instance) + SERVICE, SRV)
        self.assertEqual(self.receive(response(srv(first + second + b'\x01c\x05local\0', instance))), 0)
        self.query(label(instance) + SERVICE, SRV)
        self.assertEqual(self.receive(response(srv(host, instance))), 0)
        self.query(host, AAAA)
        self.assertEqual(self.receive(response(aaaa(host))), 1)

    def test_truncation_bad_compression_and_atomic_updates(self):
        self.assertEqual(self.receive(response(ptr(ttl=9))), 0)
        pending = self.state()
        msg = compressed()
        for i in range(len(msg)):
            self.assertEqual(self.receive(msg[:i]), -1, i)
            self.assertEqual(self.state(), pending)
        for bad in (
            msg + b'\0',
            bytes(2049),
            response(rr(pointer(12), PTR, b'\0')),
            response(rr(pointer(13), PTR, b'\0'), questions=(question(SERVICE, PTR),)),
            response(rr(pointer(4), PTR, b'\0')),
            response(rr(pointer(4095), PTR, b'\0')),
            response(rr(b'\x01x' + pointer(12), PTR, b'\0')),
            response(rr(b'\x40' + bytes(64) + b'\0', PTR, b'\0')),
            response(rr(label(b'x' * 63) * 4 + b'\0', PTR, b'\0')),
            response(rr(SERVICE, PTR, label(INSTANCE) + SERVICE + b'\0')),
            response(ptr(), rr(SERVICE, SRV, bytes(6))),
            response(ptr(), srv(), rr(HOST, AAAA, bytes(15))),
            response(ptr(), srv(), srv(port=7777), aaaa()),
            response(ptr(), srv(), aaaa(), rr(SERVICE, PTR, b'\xc0')),
        ):
            self.assertEqual(self.receive(bad), -1, bad[:80])
            self.assertEqual(self.state(), pending)


if __name__ == '__main__':
    unittest.main()
