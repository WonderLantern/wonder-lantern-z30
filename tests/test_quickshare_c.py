# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The camera's Quick Share code (modules/tcp_test/crypto.c, quickshare.c), compiled for the camera
and run under Unicorn: the algorithms against the "cryptography" package, the exchange against the
phone of test_quickshare_send.py. No firmware needed."""

import hashlib
import hmac
import re
import secrets
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import test_quickshare_send as sender  # skips this file too without the package
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

qs = sender.qs
try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

CODE, DATA, STACK, END = 0x10000, 0x100000, 0x200000, 0x300000
LINKS = ('link_send', 'link_receive', 'link_now', 'link_nap', 'link_note', 'link_say', 'link_file', 'link_join')
FAILED, SENT, DECLINED, SILENT, OTHER, UNSURE = range(6)
FRAME_MAX = 16384


class Machine:
    """Calls one compiled function at a time."""

    def __init__(self, elf, symbols, size):
        self.symbols, self.u = symbols, Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, length in ((CODE, 0x10000), (DATA, 0x20000), (STACK, 0x10000), (END, 0x1000)):
            self.u.mem_map(base, length)
        self.u.mem_write(CODE, elf)
        self.stack = STACK + 0x10000

    def put(self, address, data):
        self.u.mem_write(address, bytes(data))
        return address

    def get(self, address, size):
        return bytes(self.u.mem_read(address, size))

    def call(self, name, *args):
        for register, value in zip((reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3), args):
            self.u.reg_write(register, value)
        self.u.reg_write(reg.UC_ARM_REG_SP, self.stack - 16)
        self.u.mem_write(self.stack - 16, struct.pack('<4I', *(list(args[4:]) + [0] * 4)[:4]))
        self.u.reg_write(reg.UC_ARM_REG_LR, END | 1)
        self.u.emu_start(self.symbols[name] | 1, END)
        return self.u.reg_read(reg.UC_ARM_REG_R0)


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs unicorn and the compiler')
class QuickShareCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = ROOT / 'modules' / 'tcp_test'
        with tempfile.TemporaryDirectory() as tmp:
            elf, binary, size = (str(Path(tmp) / n) for n in ('q.elf', 'q.bin', 'size.c'))
            Path(size).write_text(
                '#include "quickshare.h"\nconst unsigned test_sizes[1] = {sizeof(struct quickshare)};\n'
                + ''.join(f'__asm__(".thumb_func\\n.global {n}\\n{n}: bx lr\\nnop");\n' for n in LINKS)
            )
            flags = (
                '-mthumb -mcpu=cortex-a7 -mfloat-abi=soft -Os -std=c11 -Wall -Wextra -Werror -ffreestanding -fno-builtin '
                f'-nostdlib -nostartfiles -static -Wl,-Ttext={CODE:#x} -Wl,-e,quickshare_send'
            ).split()
            subprocess.run(
                [
                    'arm-none-eabi-gcc',
                    *flags,
                    f'-I{source}',
                    '-o',
                    elf,
                    str(source / 'crypto.c'),
                    str(source / 'quickshare.c'),
                    size,
                    '-lgcc',
                ],
                check=True,
            )
            subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', elf, binary], check=True)
            names = subprocess.run(['arm-none-eabi-nm', elf], check=True, capture_output=True, text=True).stdout
            cls.symbols = {p[2]: int(p[0], 16) & ~1 for p in map(str.split, names.splitlines()) if len(p) == 3}
            cls.code = Path(binary).read_bytes()
        (cls.size,) = struct.unpack_from('<I', cls.code, cls.symbols['test_sizes'] - CODE)

    def machine(self):
        return Machine(self.code, self.symbols, self.size)

    def test_hashes(self):
        m = self.machine()
        for size in (0, 1, 55, 56, 63, 64, 65, 111, 112, 119, 127, 128, 129, 300):
            data = secrets.token_bytes(size)
            m.put(DATA + 0x1000, data)
            m.call('sha512', DATA + 0x1000, size, DATA + 0x800)
            self.assertEqual(m.get(DATA + 0x800, 64), hashlib.sha512(data).digest(), size)
            m.call('sha256_start', DATA)
            m.call('sha256_add', DATA, DATA + 0x1000, size // 3)  # in two pieces
            m.call('sha256_add', DATA, DATA + 0x1000 + size // 3, size - size // 3)
            m.call('sha256_end', DATA, DATA + 0x800)
            self.assertEqual(m.get(DATA + 0x800, 32), hashlib.sha256(data).digest(), size)
            key = m.put(DATA + 0x900, secrets.token_bytes(32))
            m.call('hmac_start', DATA, key, 32)
            m.call('sha256_add', DATA, DATA + 0x1000, size)
            m.call('hmac_end', DATA, DATA + 0x800)
            self.assertEqual(m.get(DATA + 0x800, 32), hmac.digest(m.get(key, 32), data, 'sha256'), size)

    def test_aes(self):
        m = self.machine()
        for size in (16, 32, 160):
            key, iv, plain = secrets.token_bytes(32), secrets.token_bytes(16), secrets.token_bytes(size)
            coder = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
            sealed = coder.update(plain) + coder.finalize()
            m.call('aes256_key', DATA, m.put(DATA + 0x400, key))
            m.put(DATA + 0x500, iv)
            m.put(DATA + 0x600, plain)
            m.call('aes256_cbc', DATA, DATA + 0x500, DATA + 0x600, size, 1)
            self.assertEqual(m.get(DATA + 0x600, size), sealed)
            m.call('aes256_cbc', DATA, DATA + 0x500, DATA + 0x600, size, 0)
            self.assertEqual(m.get(DATA + 0x600, size), plain)

    def multiply(self, secret, x, y):
        m = self.machine()
        m.put(DATA, secret.to_bytes(32, 'big'))
        m.put(DATA + 64, x.to_bytes(32, 'big') + y.to_bytes(32, 'big'))
        good = m.call('p256_multiply', DATA, DATA + 64, DATA + 128)
        raw = m.get(DATA + 128, 64)
        return (int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big')) if good else None

    def test_curve(self):
        m, curve = self.machine(), ec.SECP256R1()
        raw = m.get(self.symbols['p256_base'], 64)
        base = int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big')
        for secret in (1 << 254, (1 << 255) - 1, 1 << 254 | 1, *(1 << 254 | secrets.randbits(254) for _ in range(5))):
            mine = ec.derive_private_key(secret, curve)
            numbers = mine.public_key().public_numbers()
            self.assertEqual(self.multiply(secret, *base), (numbers.x, numbers.y))
            other = ec.generate_private_key(curve)
            peer = other.public_key().public_numbers()
            self.assertEqual(
                self.multiply(secret, peer.x, peer.y)[0].to_bytes(32, 'big'),
                other.exchange(ec.ECDH(), mine.public_key()),
            )
        prime = 2**256 - 2**224 + 2**192 + 2**96 - 1
        for x, y in ((0, 0), (base[0], base[1] ^ 1), (base[0] ^ 1, base[1]), (prime, base[1]), (base[0], 2**256 - 1)):
            self.assertIsNone(self.multiply(1 << 254, x, y))

    def ask(
        self,
        phone=None,
        status=1,
        piece=100000,
        change=lambda data: data,
        speed=1.0,
        content=b'photo',
        failures=0,
        short=None,
        **options,
    ):
        """Runs the exchange; returns (result, phone, last status, notes). The first joins fail when asked to;
        short: how many bytes of the file can be read."""
        ours, theirs = socket.socketpair()
        theirs.settimeout(10)
        phone = (phone or sender.Phone)(theirs, status=status)
        for name, value in options.items():
            setattr(phone, name, value)
        phone.start()
        m, said, notes, start, skipped = self.machine(), [], [], time.monotonic(), [0]
        wires, self.networks, self.said, taken = [ours, None], [], said, [0]
        pace = [speed]
        arguments = lambda: [
            m.u.reg_read(r) for r in (reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3)
        ]

        def link(u, address, *_):
            name, (a, b, c, d) = names[address], arguments()
            value = 0
            if name == 'link_send':
                self.assertEqual(a, 0x1234)
                try:
                    wires[b].sendall(m.get(c, d))
                    value = 1
                except OSError:
                    pass
            elif name == 'link_receive':
                self.assertGreater(d, 0)
                self.assertTrue(DATA <= c and c + d <= DATA + self.size)
                if select.select([wires[b]], [], [], 0)[0]:
                    try:
                        data = change(wires[b].recv(min(d, piece)))
                    except OSError:
                        data = b''
                    m.put(c, data)
                    value = len(data) or -1
            elif name == 'link_file':
                self.assertEqual(b % 64, 0)
                self.assertTrue(DATA <= b and b + c <= DATA + self.size)
                part = content[taken[0] : taken[0] + c]
                taken[0] += c
                m.put(b, part)
                value = int(len(part) == c and (short is None or taken[0] <= short))
            elif name == 'link_join':
                raw = m.get(b, 112)
                ssid, password = raw[:33].rstrip(b'\0'), raw[33:97].rstrip(b'\0')
                port, frequency = struct.unpack_from('<2I', raw, 104)
                self.networks.append((ssid, password, socket.inet_ntoa(raw[97:101]), frequency))
                if len(self.networks) > failures:
                    wires[1] = socket.create_connection((socket.inet_ntoa(raw[97:101]), port), timeout=10)
                    self.addCleanup(wires[1].close)
                    value = 1
            elif name == 'link_now':
                value = int((time.monotonic() - start) * 1000) + skipped[0]
            elif name == 'link_nap':
                time.sleep(0.001)
                skipped[0] += int(a * pace[0])
            elif name == 'link_note':
                notes.append((b, c, d))
            elif name == 'link_say':
                text = m.get(b, 32).split(b'\0')[0].decode()
                if text == 'Wait for phone' and not phone.silent:
                    pace[0] = 1.0  # the phone checks that nothing more comes for 0.3 s
                said.append(f'{text} {c if c < 1 << 31 else c - (1 << 32)}' if d else text)
            u.reg_write(reg.UC_ARM_REG_R0, value & 0xFFFFFFFF)

        names = {m.symbols[name]: name for name in LINKS}
        for address in names:
            m.u.hook_add(UC_HOOK_CODE, link, begin=address, end=address)
        m.put(DATA, struct.pack('<I', 0x1234) + secrets.token_bytes(self.size - 4))  # nothing is zero before
        texts = m.put(DATA + 0x18000, b'Z30\0DSC_0001.JPG\0image/jpeg\0')
        file = m.put(DATA + 0x18100, struct.pack('<3I', texts + 4, texts + 17, len(content)))
        result = m.call('quickshare_send', DATA, texts, file)
        for wire in wires:
            if wire:
                wire.close()
        phone.join(15)
        self.assertFalse(phone.is_alive())
        self.assertEqual(m.get(DATA + 4, self.size - 4), bytes(self.size - 4))  # no keys stay behind
        return result, phone, said[-1], notes

    def test_phone_asks_its_user(self):
        for status, expected in ((1, SENT), (2, DECLINED), (3, OTHER)):
            for piece in (100000, 7):
                with self.subTest(status=status, piece=piece):
                    result, phone, said, notes = self.ask(status=status, piece=piece)
                    self.assertIsNone(phone.error)
                    self.assertEqual(result, expected)
                    self.assertTrue(any(re.match(r'See phone, PIN \d{1,4}$', text) for text in self.said), self.said)
                    self.assertEqual(
                        {k: phone.meta[k] for k in (1, 2, 4, 5)}, {1: b'DSC_0001.JPG', 2: 1, 4: 5, 5: b'image/jpeg'}
                    )
                    self.assertTrue(0 < phone.meta[3] < 1 << 63)
                    self.assertEqual(
                        (phone.file, phone.link.upgrades), (b'photo' if status == 1 else None, [])
                    )  # too small for Wi-Fi
                    self.assertIn((0xF105, expected, status), notes)
                    request = qs.parse(phone.request)
                    self.assertEqual((request[2], len(request[1]), len(request[6])), (b'Z30', 4, 21))
                    self.assertIn(qs.message((5, 3), (5, 8)), phone.request)
                    self.assertEqual(request[7], qs.joining_metadata())

    def test_pin_is_the_phones(self):
        pins = []

        class Phone(sender.Phone):
            def serve(self):
                derive = qs.derive_keys

                def keep(*args):
                    out = derive(*args)
                    pins.append(qs.pin_code(out[0]))
                    return out

                with sender.mock.patch.object(qs, 'derive_keys', keep):
                    super().serve()

        for _ in range(3):
            self.ask(Phone, status=2)
            self.assertIn(f'See phone, PIN {int(pins[-1])}', self.said)

    def test_phone_that_stops(self):
        class Silent(sender.Phone):
            stop = 0

            def serve(self):
                for _ in range(self.stop):
                    self.link.need()
                if self.leave:
                    return
                while self.link.sock.recv(4096):
                    pass

        for leave, expected in ((True, '^Phone closed 0$'), (False, '^No answer, step 2$')):
            with self.subTest(leave=leave):
                result, _, said, _ = self.ask(type('Phone', (Silent,), {'stop': 2, 'leave': leave}))
                self.assertEqual(result, FAILED)
                self.assertRegex(said, expected)

    def test_photo_goes_over_the_network_of_the_phone(self):
        content = secrets.token_bytes(1_000_000 + 12345)
        for failures, plain, piece in ((0, True, 100000), (0, False, 100000), (0, True, 7), (2, True, 100000)):
            with self.subTest(failures=failures, plain=plain, piece=piece):
                result, phone, said, notes = self.ask(
                    content=content, failures=failures, hosts=failures + 1, plain=plain, piece=piece, speed=0.2
                )
                self.assertIsNone(phone.error)
                self.assertEqual((result, phone.moved), (SENT, True))
                self.assertTrue(phone.file == content)
                self.assertEqual(self.networks, [(b'DIRECT-ab', b'secret-pw', '127.0.0.1', 5180)] * (failures + 1))
                self.assertNotIn('secret-pw', ''.join(self.said))
                self.assertEqual(
                    [a[1] for a in notes if a[0] == 0xF100 and 7 <= a[1] <= 12 and a[1] != 7],
                    [8] * (failures + 1) + [9, 10, 11, 12],
                )
                self.assertIn('Sending, percent 97', self.said)

    def test_photo_stays_on_bluetooth_without_a_network(self):
        content = secrets.token_bytes(1_000_000)
        for hosts, failures in ((0, 0), (3, 9)):
            with self.subTest(hosts=hosts):
                result, phone, _, _ = self.ask(content=content, failures=failures, hosts=hosts, speed=10.0)
                self.assertIsNone(phone.error)
                self.assertEqual((result, phone.moved, len(self.networks)), (SENT, False, hosts))
                self.assertTrue(phone.file == content)
                if not hosts:
                    self.assertEqual(phone.link.upgrades, [(qs.PATH_REQUEST, qs.WIFI_DIRECT)])

    def test_offers_that_cannot_be_used(self):
        """Wrong ones are turned down; for a small file every offer is."""
        good = {1: b'net', 2: b'secret-pw', 3: 4321, 4: b'192.168.43.1'}
        offer = lambda medium=3, **change: qs.message(
            (1, medium),
            (
                2,
                qs.message(
                    *((k, v) for k, v in {**good, **{int(k[1]): v for k, v in change.items()}}.items() if v is not None)
                ),
            ),
        )
        big, small = bytes(1_000_000), b'photo'
        for bad, content in (
            (offer(4), big),
            (offer(_1=None), big),
            (offer(_1=b'x' * 33), big),
            (offer(_2=b'x' * 64), big),
            (offer(_3=0), big),
            (offer(_3=65536), big),
            (offer(_4=b'192.168.43'), big),
            (offer(_4=b'192.168.43.256'), big),
            (offer(_4=b'192.168.43.1x'), big),
            (offer(_4=b'192.168.43.1.'), big),
            (offer(), small),
        ):
            with self.subTest(bad=bad):
                result, phone, _, _ = self.ask(content=content, offer=bad, speed=20.0)
                self.assertEqual((result, phone.error, self.networks), (SENT, None, []))
                self.assertTrue(phone.file == content)
                self.assertEqual(phone.link.upgrades[0], (qs.UPGRADE_FAILURE, qs.parse(bad)[1]))

    def test_end_of_the_transfer(self):
        content = secrets.token_bytes(100_000)
        result, phone, said, _ = self.ask(content=content, short=70_000)
        self.assertEqual((result, said), (FAILED, 'Fail: photo 65536'))
        self.assertEqual(qs.field(qs.parse(phone.said), 2, 1), qs.CANCEL)
        result, phone, _, _ = self.ask(content=content, silent=True, speed=20.0)
        self.assertEqual((result, phone.error), (UNSURE, None))
        self.assertTrue(phone.file == content)
        result, phone, _, _ = self.ask(content=content, clear=qs.offline(qs.DISCONNECTION, 7, b''))
        self.assertEqual((result, phone.error), (SENT, None))

        class Cancels(sender.Phone):
            def serve(self):
                send, link = self.link.send_bytes, self.link

                def then_cancel(data):
                    send(data)
                    if qs.field(qs.parse(data), 2, 1) == qs.RESPONSE:
                        send(qs.sharing(qs.CANCEL, 0, b''))
                        while link.sock.recv(65536):
                            pass

                link.send_bytes = then_cancel
                super().serve()

        result, _, said, _ = self.ask(Cancels, content=content)
        self.assertEqual((result, said.split(' ')[:2]), (FAILED, ['Phone', 'cancelled']))

    def test_phone_that_fails_during_the_change(self):
        class Stops(sender.Phone):
            def host(self):
                write = qs.Link.write

                def bad(link, data):
                    if link is not self.link and self.how == 'refuse':
                        data = qs.offline(qs.UPGRADE, 5, qs.message((1, qs.UPGRADE_FAILURE)))
                    if link is self.link or self.how == 'refuse':
                        return write(link, data)
                    raise EOFError  # no answer; everything is closed

                with sender.mock.patch.object(qs.Link, 'write', bad):
                    return super().host()

        for how, expected in (('refuse', '^Refused, step 8$'), ('close', '^No answer, step 8$')):
            with self.subTest(how=how):
                result, _, said, _ = self.ask(Stops, content=bytes(1_000_000), hosts=1, how=how, speed=5.0)
                self.assertEqual(result, FAILED)
                self.assertRegex(said, expected)

    def test_user_who_never_answers(self):
        class Patient(sender.Phone):
            def serve(self):
                send = self.link.send_bytes

                def quiet(data):
                    if qs.field(qs.parse(data), 2, 1) != qs.RESPONSE:
                        send(data)

                self.link.send_bytes = quiet
                super().serve()

        result, phone, _, notes = self.ask(Patient, speed=20.0)
        self.assertEqual((result, phone.error), (SILENT, None))
        self.assertEqual(qs.field(qs.parse(phone.said), 2, 1), qs.CANCEL)
        self.assertGreater(sum(note[0] == 0xF102 for note in notes), 15)  # keep-alives while waiting

    def test_damaged_or_wrong_frames(self):
        class Bad(sender.Phone):
            def serve(self):
                link, write, count = self.link, self.link.write, [0]

                def damaged(data):
                    count[0] += 1
                    write(self.damage(data) if count[0] == self.which else data)

                link.write = damaged
                super().serve()

        flip = lambda at: lambda data: data[:at] + bytes([data[at] ^ 1]) + data[at + 1 :]
        point = lambda data: data[:-1] + bytes([data[-1] ^ 1])  # server init ends with the y coordinate
        for which, damage, expected in (
            (1, point, '^Bad key, step 2$'),
            (1, lambda _: b'\x08\x01', '^Refused, step 2$'),
            (2, lambda _: qs.offline(2, 3, qs.message((1, 1), (3, 2))), '^Refused, step 3$'),
            (3, flip(60), '^Fail: decrypt 0$'),
            # The last byte can already be zero. Always change it.
            (3, lambda data: data[:-1] + bytes([data[-1] ^ 1]), '^Fail: decrypt 0$'),
            (4, lambda _: qs.payload(1, qs.BYTES, 1, 0, b'x', True), '^Fail: open frame 3$'),
            (4, lambda _: qs.offline(qs.DISCONNECTION, 7, b''), '^Phone left 1$'),
            (4, lambda _: bytes(FRAME_MAX + 1), f'^Fail: frame {FRAME_MAX + 1}$'),
            (3, lambda _: b'', '^Fail: frame 0$'),
            (3, lambda _: b'\x0a\xff\xff\xff\xff\x0f', '^Fail: decrypt 0$'),
        ):
            with self.subTest(which=which, expected=expected):
                result, _, said, _ = self.ask(type('Phone', (Bad,), {'which': which, 'damage': staticmethod(damage)}))
                self.assertEqual(result, FAILED)
                self.assertRegex(said, expected)

    def test_long_and_repeated_messages(self):
        """The largest message, and one more byte, in several payload pieces."""

        class Long(sender.Phone):
            def serve(self):
                link, send, long = self.link, self.link.send_bytes, [True]

                def first_long(data):
                    if long[0]:
                        long[0] = False
                        head = qs.sharing(9, 9, b'')
                        data9 = (
                            head + b'\x7a' + qs.varint(self.total - len(head) - 3) + bytes(self.total - len(head) - 3)
                        )
                        for at in range(0, len(data9), 3000):
                            part = data9[at : at + 3000]
                            link.send(qs.payload(77, qs.BYTES, len(data9), at, part, at + 3000 >= len(data9)))
                    send(data)

                link.send_bytes = first_long
                super().serve()

        result, phone, _, _ = self.ask(type('Phone', (Long,), {'total': 8192}), status=2)
        self.assertEqual((result, phone.error), (DECLINED, None))
        result, _, said, _ = self.ask(type('Phone', (Long,), {'total': 8193}), status=2)
        self.assertEqual((result, said.split()[0:2]), (FAILED, ['Fail:', 'message']))


if __name__ == '__main__':
    unittest.main()
