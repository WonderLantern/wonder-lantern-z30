# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the camera's AirDrop body encoder on ARM. Only the SD and TLS callbacks are simulated."""

import gzip
import plistlib
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'modules' / 'tcp_test'
CODE, DATA, STACK, END = 0x10000, 0x100000, 0x200000, 0x300000
FILE, NAME, SENDER, OUT, BUF = DATA, DATA + 64, DATA + 256, DATA + 512, DATA + 4096
SENDER_ID = 'abCDef012345'
CTX = 0x1234


def odc_entry(path, content=b''):
    """POSIX odc fields are zero-padded octal, even for the trailer's name length."""
    inode, mode = (0, 0) if path == 'TRAILER!!!' else (1, 0o100644)
    fields = ''.join(f'{v:06o}' for v in (0, inode, mode, 0, 0, 1, 0))
    header = f'070707{fields}{0:011o}{len(path) + 1:06o}{len(content):011o}'
    return header.encode('ascii') + path.encode('ascii') + b'\0' + content


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs unicorn and the ARM compiler')
class AirDropCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Link at address zero, run elsewhere as the card patch does.
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'module.ld').write_text((SOURCE / 'module.ld').read_text().replace('tcp_test', 'ad_ask'))
            (work / 'io.S').write_text(
                '.syntax unified\n.thumb\n.text\n'
                + ''.join(f'.global {name}\n.thumb_func\n{name}: bx lr\nnop\n' for name in ('ad_read', 'ad_write'))
            )
            flags = (
                '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding '
                '-fno-builtin -fPIE -fno-common -fno-jump-tables -ffunction-sections -nostdlib -nostartfiles '
                '-static -Wl,-T,module.ld'
            ).split()
            subprocess.run(
                ['arm-none-eabi-gcc', *flags, '-o', 'ad.elf', str(SOURCE / 'airdrop.c'), 'io.S'], cwd=tmp, check=True
            )
            subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', 'ad.elf', 'ad.bin'], cwd=tmp, check=True)
            names = subprocess.check_output(['arm-none-eabi-nm', 'ad.elf'], cwd=tmp, text=True)
            cls.symbols = {p[2]: CODE + (int(p[0], 16) & ~1) for p in map(str.split, names.splitlines()) if len(p) == 3}
            cls.code = (work / 'ad.bin').read_bytes()

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, DATA, STACK, END):
            self.u.mem_map(base, 0x10000)
        self.u.mem_write(CODE, self.code)
        self.u.mem_write(SENDER, SENDER_ID.encode() + b'\0')
        for name in ('ad_read', 'ad_write'):
            addr = self.symbols[name]
            self.u.hook_add(UC_HOOK_CODE, self.io, begin=addr, end=addr)
        self.content = bytes(range(256)) * 257
        self.events = []
        self.uploaded = bytearray()
        self.consumed = self.fail_at = 0
        self.buf, self.cap = BUF, 8192

    def call(self, name, *args):
        for r, value in zip((reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3), args):
            self.u.reg_write(r, value)
        self.u.reg_write(reg.UC_ARM_REG_SP, STACK + 0x10000)
        self.u.reg_write(reg.UC_ARM_REG_LR, END | 1)
        self.u.emu_start(self.symbols[name] | 1, END, timeout=5_000_000)
        self.assertEqual(self.u.reg_read(reg.UC_ARM_REG_PC), END)
        return self.u.reg_read(reg.UC_ARM_REG_R0)

    def io(self, u, address, *_):
        ctx, ptr, n = (u.reg_read(r) for r in (reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2))
        self.assertEqual(ctx, CTX)
        self.assertGreater(n, 0)
        reading = address == self.symbols['ad_read']
        self.events.append(('read' if reading else 'write', n))
        if len(self.events) == self.fail_at:
            u.reg_write(reg.UC_ARM_REG_R0, 0)
            return
        if reading:
            self.assertEqual(ptr % 64, 0)
            self.assertTrue(self.buf <= ptr and ptr + n <= self.buf + self.cap)
            part = self.content[self.consumed : self.consumed + n]
            self.assertEqual(len(part), n)
            u.mem_write(ptr, part)
            self.consumed += n
        else:
            self.uploaded.extend(u.mem_read(ptr, n))
        u.reg_write(reg.UC_ARM_REG_R0, 1)

    def file(self, name, size):
        self.u.mem_write(NAME, name.encode() + b'\0')
        self.u.mem_write(FILE, struct.pack('<II', NAME, size))

    def upload(self, fail_at=0):
        self.events = []
        self.uploaded = bytearray()
        self.consumed = 0
        self.fail_at = fail_at
        return self.call('ad_upload', CTX, FILE, self.buf, self.cap)

    def plist(self, function, *args):
        n = self.call(function, OUT, 1024, *args)
        self.assertTrue(0 < n <= 1024)
        body = bytes(self.u.mem_read(OUT, n))
        for cap in (0, n - 1, n):
            self.u.mem_write(OUT, b'\xff' * (n + 1))
            self.assertEqual(self.call(function, OUT, cap, *args), n if cap == n else 0)
            self.assertEqual(bytes(self.u.mem_read(OUT + cap, n + 1 - cap)), b'\xff' * (n + 1 - cap))
        self.assertEqual(bytes(self.u.mem_read(OUT, n)), body)
        return plistlib.loads(body, fmt=plistlib.FMT_BINARY)

    def test_discover_ask_and_archive_names(self):
        self.assertEqual(self.plist('ad_discover'), {})
        for name, uti in (
            ('A.JPG', 'public.jpeg'),
            ('_DSC-123.nEf', 'com.nikon.raw-image'),
            ('A' * 11 + '.MOV', 'com.apple.quicktime-movie'),
            ('X' * 59 + '.Mp4', 'public.mpeg-4'),
        ):
            with self.subTest(name=name):
                self.file(name, 256)
                ask = self.plist('ad_ask', FILE, SENDER)
                self.assertEqual(ask['BundleID'], 'com.apple.finder')
                self.assertEqual(ask['SenderID'], SENDER_ID)
                self.assertEqual(ask['SenderModelName'], 'Nikon Z30')
                self.assertEqual(ask['SenderComputerName'], 'Nikon Z30')
                self.assertIs(ask['ConvertMediaFormats'], False)
                self.assertEqual(ask['Items'], [])
                (item,) = ask['Files']
                self.assertIs(item['ConvertMediaFormats'], False)
                self.assertIs(item['FileIsDirectory'], False)
                self.assertEqual(item['FileName'], name)
                self.assertEqual(item['FileType'], uti)
                self.assertEqual(item['FileBomPath'], './' + name)
                self.assertEqual(self.upload(), 1)
                archive = odc_entry(item['FileBomPath'], self.content[:256]) + odc_entry('TRAILER!!!')
                self.assertEqual(gzip.decompress(self.uploaded), archive)

    def test_bad_name_or_size_never_touches_io(self):
        for name in (
            '',
            '.JPG',
            'A.JPG.',
            '../A.JPG',
            'A/B.JPG',
            'A\\B.JPG',
            'A:B.JPG',
            'A\r\nB.JPG',
            'A..JPG',
            'A.HEIC',
            'A.NEF.JPG',
            'A.MP\x14',
            '相片.JPG',
            'A' * 60 + '.JPG',
        ):
            with self.subTest(name=name):
                self.file(name, 100)
                self.assertEqual(self.call('ad_ask', OUT, 1024, FILE, SENDER), 0)
                self.assertEqual(self.call('ad_upload_size', FILE), 0)
                self.assertEqual(self.upload(), 0)
                self.assertEqual(self.events, [])
        # 178 bytes of odc metadata, 131053 block headers, 18 bytes of gzip header and trailer.
        largest = 0xFFFFFFFF - (178 + 5 * 131053 + 18)
        self.file('DSC_0001.JPG', largest)
        self.assertEqual(self.call('ad_upload_size', FILE), 0xFFFFFFFF)
        for size in (0, largest + 1, 0xFFFFFFFF):
            self.file('DSC_0001.JPG', size)
            self.assertEqual(self.call('ad_upload_size', FILE), 0)
            self.assertEqual(self.call('ad_ask', OUT, 1024, FILE, SENDER), 0)
            self.assertEqual(self.upload(), 0)
            self.assertEqual(self.events, [])

    def test_invalid_sender_id(self):
        self.file('A.NEF', 1)
        for sender in (b'', b'0123456789a', b'0123456789abc', b'0123456789ag', b'0123456789a\n'):
            self.u.mem_write(SENDER, sender + b'\0')
            self.assertEqual(self.call('ad_ask', OUT, 1024, FILE, SENDER), 0)

    def test_card_reads_and_stored_block_boundaries(self):
        # The 91-byte odc prefix and the 87-byte trailer can each move a block boundary.
        for size in (1, 8191, 8192, 8193, 32589, 32590, 32591, 32676, 32677, 32678, 65358, 65359):
            with self.subTest(size=size):
                self.file('DSC_0001.JPG', size)
                self.buf = BUF + (size % 2)
                self.assertEqual(self.upload(), 1)
                self.assertEqual(self.consumed, size)
                self.assertEqual(len(self.uploaded), self.call('ad_upload_size', FILE))
                raw = odc_entry('./DSC_0001.JPG', self.content[:size]) + odc_entry('TRAILER!!!')
                self.assertEqual(gzip.decompress(self.uploaded), raw)  # includes CRC32 and ISIZE verification
                at = 10
                for start in range(0, len(raw), 32768):
                    n = min(32768, len(raw) - start)
                    final = int(start + n == len(raw))
                    self.assertEqual(struct.unpack_from('<BHH', self.uploaded, at), (final, n, n ^ 0xFFFF))
                    at += 5 + n
                self.assertEqual(at + 8, len(self.uploaded))

    def test_abort_at_each_read_and_write(self):
        self.file('DSC_0001.JPG', 32769)
        self.assertEqual(self.upload(), 1)
        events = self.events
        self.assertEqual([n for event, n in events if event == 'read'], [8192] * 4 + [1])
        for i, event in enumerate(events, 1):
            with self.subTest(index=i, event=event):
                self.assertEqual(self.upload(i), 0)
                self.assertEqual(self.events, events[:i])
        self.buf, self.cap = BUF + 1, 126  # no whole aligned cache line available
        self.assertEqual(self.upload(), 0)
        self.assertEqual(self.events, [])


if __name__ == '__main__':
    unittest.main()
