# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Quick Share sender against a local receiver that plays the phone."""

import hashlib
import secrets
import socket
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError as error:
    raise unittest.SkipTest('cryptography is not installed') from error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import quickshare_send as qs


class Phone(threading.Thread):
    def __init__(self, sock, qr_public=None, status=1):
        super().__init__(daemon=True)
        self.link, self.qr_public, self.status = qs.Link(sock), qr_public, status
        self.error = self.file = self.meta = None
        self.silent = False
        self.offer = None
        self.hosts = 0  # how many networks to open, one after another
        self.moved = False
        self.plain = True  # whether the opened network goes on without encryption
        self.said = b''  # sharing frames after the user accepted
        self.clear = None  # frame to send without encryption at the end

    def run(self):
        try:
            self.serve()
        except Exception as error:
            self.error = error
        finally:
            self.link.sock.close()

    def serve(self):
        link = self.link
        request = qs.parse(link.need())
        assert qs.field(request, 2, 1) == qs.CONNECTION_REQUEST
        self.request = qs.field(request, 2, 2)
        assert qs.describe(qs.field(request, 2, 2, 6), b'', bytes(16)) == ('Z30', False)
        client_init = link.need()
        init = qs.parse(qs.parse(client_init)[2])
        assert init[4] == qs.NEXT_PROTOCOL
        private = ec.generate_private_key(ec.SECP256R1())
        server_init = qs.message(
            (1, 3),
            (
                2,
                qs.message(
                    (1, 1),
                    (2, secrets.token_bytes(32)),
                    (3, qs.P256_SHA512),
                    (4, qs.public_key_message(private.public_key())),
                ),
            ),
        )
        link.write(server_init)
        finish = link.need()
        assert hashlib.sha512(finish).digest() == qs.field(init, 3, 2)
        peer = qs.field(qs.parse(finish), 2, 1)
        auth, client, server = qs.derive_keys(qs.shared_secret(private, peer), client_init, server_init)
        assert qs.field(qs.parse(link.need()), 2, 3, 3) == 1
        link.write(qs.offline(qs.CONNECTION_RESPONSE, 3, qs.message((1, 0), (3, 1))))
        link.send_keys, link.receive_keys = server, client

        if self.offer:
            link.send(qs.offline(qs.UPGRADE, 5, qs.message((1, qs.PATH_AVAILABLE), (2, self.offer))))
        paired = link.expect(qs.PAIRED_ENCRYPTION, 5)
        signature = qs.field(paired, 2, 4, 4)
        assert (signature is None) == (self.qr_public is None)
        if signature:
            self.qr_public.verify(
                utils.encode_dss_signature(
                    int.from_bytes(signature[:32], 'big'), int.from_bytes(signature[32:], 'big')
                ),
                auth,
                ec.ECDSA(hashes.SHA256()),
            )
        link.send_bytes(qs.sharing(qs.PAIRED_ENCRYPTION, 4, qs.message((1, b'x' * 72))))
        link.expect(qs.PAIRED_RESULT, 5)
        link.keep_alive()
        link.send_bytes(qs.sharing(qs.PAIRED_RESULT, 5, qs.message((1, 3))))
        self.meta = qs.parse(qs.field(link.expect(qs.INTRODUCTION, 5), 2, 2, 1))
        link.send_bytes(qs.sharing(qs.RESPONSE, 3, qs.message((1, self.status))))
        if self.status != 1:
            return
        for _ in range(self.hosts):
            if self.host():
                break
        data = b''
        while True:
            if link.plain:
                frame = qs.parse(link.need())
                assert isinstance(frame.get(1), int), 'encrypted frame on a plain connection'
            else:
                link.received += 1
                frame = qs.parse(qs.unseal(link.receive_keys, link.received, link.need()))
            kind = qs.field(frame, 2, 1)
            if kind == qs.DISCONNECTION:
                break
            if kind == qs.UPGRADE:
                link.upgrade(qs.parse(qs.field(frame, 2, 5)))
            if kind != qs.PAYLOAD_TRANSFER:
                continue
            if qs.field(frame, 2, 4, 2, 2) == qs.BYTES:  # the camera's trial cancels here
                self.said += qs.field(frame, 2, 4, 3, 3) or b''
                continue
            assert qs.field(frame, 2, 4, 2, 1) == self.meta[3]
            chunk = qs.parse(qs.field(frame, 2, 4, 3))
            assert chunk[2] == len(data)
            data += chunk.get(3, b'')
            if chunk[1] & 1:
                self.file = data
                if not self.silent:
                    # The sender must stay until the phone is done.
                    assert link.read(0.3) is None
                    if self.clear:
                        link.write(self.clear)
                    else:
                        link.send(qs.offline(qs.DISCONNECTION, 7, b''))
                    break

    def host(self):
        """Offer a network, then hand the session over as the receiving side of google/nearby does."""
        link = self.link
        with socket.create_server(('127.0.0.1', 0)) as server:
            server.settimeout(5)
            access = qs.message(
                (1, b'DIRECT-ab'), (2, b'secret-pw'), (3, server.getsockname()[1]), (4, 5180), (5, b'127.0.0.1')
            )
            seen = len(link.upgrades)
            link.send(
                qs.offline(
                    qs.UPGRADE,
                    5,
                    qs.message(
                        (1, qs.PATH_AVAILABLE),
                        (2, qs.message((1, qs.WIFI_DIRECT), (6, access), (7, int(self.plain)), (9, 1))),
                    ),
                )
            )
            while True:
                if qs.select.select([server], [], [], 0)[0]:
                    break
                link.poll(0.05)
                if (qs.UPGRADE_FAILURE, qs.WIFI_DIRECT) in link.upgrades[seen:]:
                    return False
            fresh = qs.Link(server.accept()[0])
        introduction = qs.parse(fresh.need())
        assert qs.field(introduction, 2, 5, 1) == qs.INTRODUCE
        assert qs.field(introduction, 2, 5, 3, 1) == qs.parse(self.request)[1]
        assert bool(qs.field(introduction, 2, 5, 3, 2)) == self.plain
        fresh.write(qs.offline(qs.UPGRADE, 5, qs.message((1, qs.INTRODUCE_ACK), (4, b''))))
        link.send(qs.offline(qs.UPGRADE, 5, qs.message((1, qs.LAST_WRITE))))
        events = lambda: [event for event, _ in link.upgrades[seen:]]
        while qs.LAST_WRITE not in events():
            link.poll(1)
        link.send(qs.offline(qs.UPGRADE, 5, qs.message((1, qs.SAFE_TO_CLOSE))))
        while qs.SAFE_TO_CLOSE not in events():
            link.poll(1)
        assert qs.field(qs.parse(link.need()), 2, 1) == qs.DISCONNECTION  # in clear, not counted
        link.sock.close()
        link.sock, link.buffer, self.moved = fresh.sock, fresh.buffer, True
        link.plain = self.plain
        return True


class Network:
    """Stands in for the Wi-Fi adapter; the first joins fail when asked to."""

    def __init__(self, failures=0):
        self.failures, self.joined = failures, []

    def join(self, ssid, password, gateway):
        self.joined.append((ssid, password, gateway))
        if len(self.joined) <= self.failures:
            raise qs.QuickShareError('not joined')
        return '127.0.0.1'


class QuickShareTest(unittest.TestCase):
    def transfer(
        self,
        content,
        status=1,
        scanned=False,
        silent=False,
        offer=None,
        hosts=0,
        plain=True,
        clear=None,
        log=lambda text: None,
        **options,
    ):
        ours, theirs = socket.socketpair()
        ours.settimeout(10)
        theirs.settimeout(10)
        key = ec.generate_private_key(ec.SECP256R1()) if scanned else None
        phone = Phone(theirs, key and key.public_key(), status)
        phone.silent, phone.offer, phone.hosts, phone.clear, phone.plain = silent, offer, hosts, clear, plain
        phone.start()
        with tempfile.TemporaryDirectory() as folder, ours:
            path = Path(folder) / 'DSC_0001.JPG'
            path.write_bytes(content)
            try:
                qs.send_file(ours, path, 'Z30', key, log=log, **options)
            finally:
                phone.join(10)
        if phone.error:
            raise phone.error
        return phone

    def test_file_arrives_unchanged(self):
        content = secrets.token_bytes(qs.CHUNK * 2 + 12345)
        phone = self.transfer(content)
        self.assertEqual(phone.file, content)
        self.assertEqual(
            (phone.meta[1], phone.meta[2], phone.meta[4], phone.meta[5]),
            (b'DSC_0001.JPG', 1, len(content), b'image/jpeg'),
        )

    def test_shows_and_declines_the_network_a_phone_offers(self):
        for medium, number, rest in (
            (qs.WIFI_HOTSPOT, 2, ((3, 4321), (4, b'192.168.43.1'), (5, 5180))),
            (qs.WIFI_DIRECT, 6, ((3, 4321), (4, 5180), (5, b'192.168.43.1'))),
        ):
            with self.subTest(medium=medium):
                said = []
                offer = qs.message((1, medium), (number, qs.message((1, b'DIRECT-ab'), (2, b'secret-pw'), *rest)))
                phone = self.transfer(b'abc', offer=offer, log=said.append, ask_hotspot=True)
                self.assertEqual((phone.file, phone.link.upgrades), (b'abc', [(qs.UPGRADE_FAILURE, medium)]))
                self.assertIn(qs.message((5, 3), (5, 8)), phone.request)
                self.assertEqual(
                    qs.parse(qs.parse(phone.request)[7]),
                    {1: 1, 6: (1 << 64) - 1, 12: qs.message((2, 1), (4, 1)), 13: b'\x01'},
                )
                (line,) = [text for text in said if 'offers' in text]
                self.assertIn('DIRECT-ab, password of 9 characters, address 192.168.43.1:4321, 5180 MHz', line)
                self.assertNotIn('secret-pw', ''.join(said))
        said = []
        with mock.patch.object(qs, 'OFFER_SECONDS', 0.2):
            phone = self.transfer(b'abc', log=said.append, ask_hotspot=True)
        self.assertEqual(phone.link.upgrades, [(qs.PATH_REQUEST, qs.WIFI_DIRECT)])
        self.assertEqual(said[-1], 'The phone offered no network')

    def test_offers_the_camera_hotspot(self):
        said = []
        phone = self.transfer(b'abc', log=said.append, offer_hotspot=True)
        self.assertEqual((phone.file, phone.link.upgrades), (b'abc', [(qs.PATH_AVAILABLE, qs.WIFI_HOTSPOT)]))
        self.assertTrue(any('refuses: hotspot' in text for text in said), said)

    def test_bluetooth_phones(self):
        info = b'\x20' + bytes(16) + b'\x05Pixel'
        head = b'\x23ABCD\xfc\x9f\x5e\0' + bytes(6)
        ready = qs.b64(head + bytes([len(info)]) + info)
        self.assertEqual(qs.bluetooth_name(ready), info)
        for other in ('Pixel 9', '', 'Joy-Con (L)', qs.b64(b'\x23ABCDxyz\0' + bytes(6) + bytes([len(info)]) + info)):
            self.assertIsNone(qs.bluetooth_name(other))
        rounds = iter([[('Mouse', 1)], [('Mouse', 1), (ready, 0xC35A30017EC3)]])
        found = qs.discover_bluetooth(5, lambda: next(rounds), lambda: [])
        self.assertEqual(found, [('Pixel', 0xC35A30017EC3)])
        self.assertEqual(qs.address_text(found[0][1]), 'C3:5A:30:01:7E:C3')
        with self.assertRaisesRegex(qs.QuickShareError, 'No phone gave'):
            qs.discover_bluetooth(0, lambda: [('Mouse', 1), ('', 2)], lambda: [])
        self.assertEqual(str(qs.service_uuid()), 'a82efa21-ae5c-3dde-9bbc-f16da7b16c5a')

    def test_bluetooth_address_from_low_energy(self):
        # Received from a real phone: endpoint KU66, name hidden, no address.
        fast = '4A17234B5536361132DC9752A50863CC0AFDB6C1306ED3431F1DA0'
        endpoint, info, address = qs.ble_phone(fast)
        self.assertEqual((endpoint, len(info), info[0], address), ('KU66', 17, 0x32, 0))
        info = b'\x20' + bytes(16) + b'\x05Pixel'
        inner = b'\x23\xfc\x9f\x5eABCD' + bytes([len(info)]) + info + bytes.fromhex('C35A30017EC3') + b'\0\0'
        full = (b'\x48\xfc\x9f\x5e' + struct.pack('>I', len(inner)) + inner + b'to').hex().upper()
        self.assertEqual(qs.ble_phone(full), ('ABCD', info, 0xC35A30017EC3))
        for cut in range(0, len(full) - 6, 2):
            self.assertIsNone(qs.ble_phone(full[:cut]))
        lines = [
            None,
            'NOTE x',
            'ADV 25F6201DA60D -51 ' + fast,
            'ADV 1 -50 5661',
            'GATT 1 0 ' + full,
            'GATT 1 1 zz',
            'junk',
        ]
        self.assertEqual(qs.discover_bluetooth(0, lambda: [], lambda: lines), [('Pixel', 0xC35A30017EC3)])

        def endless():
            yield lines[-3]
            while True:
                yield None

        with mock.patch.object(qs, 'SETTLE_SECONDS', 0.05):  # and no slow second search
            self.assertEqual(qs.discover_bluetooth(5, self.fail, endless), [('Pixel', 0xC35A30017EC3)])

    def test_bluetooth_connection_is_retried(self):
        results = iter([(None, 10022), (None, 10051), ('link', 0)])
        self.assertEqual(qs.connect_bluetooth(1, 5, lambda address: next(results), 0), 'link')
        with self.assertRaisesRegex(qs.QuickShareError, 'connection failed'):
            qs.connect_bluetooth(1, 2, lambda address: (None, 10022), 0)

    def test_file_over_bluetooth_uses_small_pieces(self):
        content = secrets.token_bytes(qs.BLUETOOTH_CHUNK * 3 + 5)
        self.assertEqual(self.transfer(content, medium=qs.BLUETOOTH).file, content)

    def test_file_moves_to_the_network_of_the_phone(self):
        content = secrets.token_bytes(qs.CHUNK * 2 + 77)
        for failures, plain in ((0, True), (0, False), (1, True)):
            with self.subTest(failures=failures, plain=plain):
                said, network = [], Network(failures)
                phone = self.transfer(
                    content, hosts=failures + 1, plain=plain, log=said.append, medium=qs.BLUETOOTH, network=network
                )
                self.assertTrue(phone.moved)
                self.assertEqual(phone.file, content)
                self.assertEqual(network.joined, [('DIRECT-ab', 'secret-pw', '127.0.0.1')] * (failures + 1))
                self.assertNotIn('secret-pw', ''.join(said))

    def test_frames_without_encryption(self):
        said = []
        phone = self.transfer(
            b'abc',
            hosts=1,
            plain=False,
            clear=qs.offline(qs.DISCONNECTION, 7, b''),
            log=said.append,
            medium=qs.BLUETOOTH,
            network=Network(),
        )
        self.assertEqual((phone.file, phone.moved), (b'abc', True))
        self.assertIn("  phone sent: ['frame 6 not encrypted']", said)
        with self.assertRaisesRegex(qs.QuickShareError, 'frame 3 without encryption'):
            self.transfer(b'abc', clear=qs.payload(1, qs.BYTES, 1, 0, b'x', True))

    def test_file_stays_when_the_network_cannot_be_joined(self):
        said, network = [], Network(9)
        with mock.patch.object(qs, 'OFFER_SECONDS', 0.4):
            phone = self.transfer(b'abc', hosts=2, log=said.append, medium=qs.BLUETOOTH, network=network)
        self.assertEqual((phone.file, phone.moved, len(network.joined)), (b'abc', False, 2))
        self.assertIn('  Staying on the first connection', said)

    def test_wifi_adapter_goes_back(self):
        calls, state = [], {'profile': 'Home: 5G'}

        def netsh(*arguments):
            calls.append(arguments)
            if arguments[0] == 'connect':
                state['profile'] = arguments[1][5:]
            return 0, f'\n    Name    : WLAN\n    AP BSSID  : 00\n    Profile   : {state["profile"]} \n'

        with (
            mock.patch.object(qs.PhoneNetwork, 'netsh', staticmethod(netsh)),
            mock.patch('builtins.print'),
            mock.patch.object(
                qs,
                'local_addresses',
                lambda: ['192.168.49.7' if state['profile'] == qs.PhoneNetwork.PROFILE else '10.0.0.2'],
            ),
        ):
            network = qs.PhoneNetwork()
            network.leave()
            self.assertEqual(len(calls), 1)  # nothing joined, nothing to undo
            self.assertEqual(network.join('DIRECT-ab', 'secret-pw', '192.168.49.1'), '192.168.49.7')
            file = next(a[2] for a in calls if a[0] == 'add').partition('=')[2]
            self.assertFalse(Path(file).parent.exists())  # it held the password
            network.leave()
        self.assertEqual(state['profile'], 'Home: 5G')
        self.assertIn(('delete', 'profile', f'name={qs.PhoneNetwork.PROFILE}', 'interface=WLAN'), calls)

    def test_scanned_code_is_signed(self):
        self.assertEqual(self.transfer(b'abc', scanned=True).file, b'abc')

    def test_sender_leaves_when_phone_stays_silent(self):
        with mock.patch.object(qs, 'FINISH_SECONDS', 0.2):
            self.assertEqual(self.transfer(b'abc', silent=True).file, b'abc')

    def test_choose_phone(self):
        phones = [('A', '192.168.1.2', 1), ('B', '192.168.1.3', 2)]
        answers = iter(['0', 'x', '2'])
        self.assertEqual(qs.choose(phones, ask=lambda text: next(answers)), phones[1])
        self.assertEqual(qs.choose(phones, 'A'), phones[0])
        with self.assertRaises(qs.QuickShareError):
            qs.choose(phones, 'C')
        with self.assertRaises(qs.QuickShareError):
            qs.choose(phones, ask=lambda text: '')

    def test_declined(self):
        with self.assertRaisesRegex(qs.QuickShareError, 'declined'):
            self.transfer(b'abc', status=2)

    def test_published_constants(self):
        self.assertEqual(
            hashlib.sha256(b'D2D').hexdigest().upper(),
            '82AA55A0D397F88346CA1CEE8D3909B95F13FA7DEB1D4AB38376B8256DA85510',
        )
        # RFC 5869 test case 1
        self.assertEqual(
            qs.hkdf(b'\x0b' * 22, bytes(range(13)), bytes(range(0xF0, 0xFA)), 42).hex(),
            '3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865',
        )

    def test_discovery_answer(self):
        key = b'\0\0\x02' + bytes(32)
        token = qs.hkdf(key, b'', b'advertisingContext', 16)
        name_key = qs.hkdf(key, b'', b'encryptionKey', 16)
        head = b'\x20' + bytes(16) + b'\x05Pixel'
        self.assertEqual(qs.describe(head + b'\x01\x10' + token, token, name_key), ('Pixel', True))
        self.assertEqual(qs.describe(head, token, name_key), ('Pixel', False))
        sealed = bytes(12) + AESGCM(name_key).encrypt(bytes(12), b'Hidden', token)
        hidden = b'\x30' + bytes(16) + bytes([1, len(sealed)]) + sealed
        self.assertEqual(qs.describe(hidden, token, name_key), ('Hidden', True))

        text = b'n=' + qs.b64(head).encode()
        srv = struct.pack('>3H', 0, 0, 40000) + b'\x01a\xc0\x0c'
        name = b'\x04abcd\xc0\x0c'
        packet = (
            struct.pack('>6H', 0, 0x8400, 0, 3, 0, 0)
            + qs.dns_name(qs.SERVICE)
            + struct.pack('>2HIH', 12, 1, 120, 7)
            + name
            + name
            + struct.pack('>2HIH', 33, 1, 120, len(srv))
            + srv
            + name
            + struct.pack('>2HIH', 16, 1, 120, len(text) + 1)
            + bytes([len(text)])
            + text
        )
        found = {}
        qs.parse_answer(packet, '192.168.1.5', found)
        self.assertEqual(found, {'abcd': {'ip': '192.168.1.5', 'port': 40000, 'info': head}})
        qs.parse_answer(packet[:-3], '192.168.1.6', found)
        self.assertEqual(found['abcd']['ip'], '192.168.1.5')

    def test_scan_updates_a_phone_already_seen(self):
        token, seen = b't' * 16, set()
        head = b'\x20' + bytes(16) + b'\x05Pixel'
        item = {'ip': '192.168.1.5', 'port': 40000, 'info': head}
        look = lambda: qs.fresh(seen, 'simple', 'abcd', item, token, bytes(16))
        self.assertEqual(look(), ('Pixel', False))
        self.assertEqual(look(), (None, None))
        item['info'] = head + b'\x01\x10' + token
        self.assertEqual(look(), ('Pixel', True))
        self.assertEqual(qs.extras(item['info']), [(1, 16)])

    def test_qr_code_reads_back(self):
        key = qs.qr_parameter(ec.generate_private_key(ec.SECP256R1()))
        url = b'https://quickshare.google/qrcode#key=' + qs.b64(key).encode()
        self.assertEqual((len(key), len(url)), (35, 84))
        grid = qs.qr_matrix(url)
        self.assertTrue(all(v in (0, 1) for row in grid for v in row))
        form = [grid[r][8] for r in (0, 1, 2, 3, 4, 5, 7, 8)] + [grid[r][8] for r in range(30, 37)]
        self.assertEqual(sum(b << i for i, b in enumerate(form)), 0x77C4)
        self.assertEqual([grid[8][36 - i] for i in range(8)], form[:8])
        self.assertEqual([grid[8][c] for c in (7, 5, 4, 3, 2, 1, 0)], form[8:])

        def reserved(r, c):
            return (
                r == 6
                or c == 6
                or (r < 9 and c < 9)
                or (r < 9 and c > 28)
                or (r > 28 and c < 9)
                or (28 <= r <= 32 and 28 <= c <= 32)
            )

        bits = []
        pairs = [c for c in range(36, 6, -2)] + [5, 3, 1]
        for index, right in enumerate(pairs):
            for step in range(37):
                r = step if index % 2 else 36 - step
                bits += [grid[r][c] ^ ((r + c) % 2 == 0) for c in (right, right - 1) if not reserved(r, c)]
        self.assertEqual(len(bits), 134 * 8 + 7)
        words = [int(''.join(str(int(b)) for b in bits[i : i + 8]), 2) for i in range(0, 134 * 8, 8)]

        def times(a, b):
            out = 0
            while b:
                out ^= a if b & 1 else 0
                a = a << 1 ^ (0x11D if a & 0x80 else 0)
                b >>= 1
            return out

        root = 1
        for _ in range(26):  # a valid block is zero at every generator root
            value = 0
            for word in words:
                value = times(value, root) ^ word
            self.assertEqual(value, 0)
            root = times(root, 2)
        text = ''.join(f'{w:08b}' for w in words)
        self.assertEqual((text[:4], int(text[4:12], 2)), ('0100', 84))
        self.assertEqual(int(text[12 : 12 + 84 * 8], 2).to_bytes(84, 'big'), url)


if __name__ == '__main__':
    unittest.main()
