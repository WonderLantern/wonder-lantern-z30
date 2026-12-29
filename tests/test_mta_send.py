# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The sender for Xiaomi, OPPO and vivo phones against a local receiver that plays the phone."""

import base64
import io
import json
import os
import socket
import ssl
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

try:
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
except ImportError as error:
    raise unittest.SkipTest('cryptography is not installed') from error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import mta_send as mta


class Phone:
    """The receiving side, written from CatShare's P2pReceiverService."""

    def __init__(self, port):
        self.port = port
        self.context = ssl.create_default_context()
        self.context.check_hostname = False
        self.context.verify_mode = ssl.CERT_NONE

    def open(self, target, extra=''):
        raw = socket.create_connection(('127.0.0.1', self.port), timeout=10)
        link = self.context.wrap_socket(raw)
        link.sendall(f'GET {target} HTTP/1.1\r\nHost: x\r\n{extra}\r\n'.encode())
        stream = link.makefile('rb')
        status = int(stream.readline().split()[1])
        headers = {}
        while text := stream.readline().decode().strip():
            key, value = text.split(': ', 1)
            headers[key.lower()] = value
        return link, stream, status, headers

    def start(self):
        self.link, self.stream, status, headers = self.open(
            '/websocket',
            'Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n'
            'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n',
        )
        assert status == 101 and headers['sec-websocket-accept'] == 's3pPLMBiTxaQ9kYGzzhZRbK+xOo='

    def say(self, text):
        data, mask = text.encode(), os.urandom(4)
        size = bytes([128 | len(data)]) if len(data) < 126 else b'\xfe' + struct.pack('>H', len(data))
        self.link.sendall(b'\x81' + size + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def hear(self):
        kind, data = mta.read_websocket(self.stream)
        assert kind == 1
        return data.decode()

    def request(self):
        """Go up to the question for the user; returns what the sender offers."""
        self.start()
        head, _, value = self.hear().partition('?')
        assert head == 'action:0:versionNegotiation' and json.loads(value) == {'version': 1, 'versions': [1]}
        self.say('ack:0:versionNegotiation')
        head, _, value = self.hear().partition('?')
        assert head == 'action:1:sendRequest'
        self.say('ack:1:sendRequest')
        return json.loads(value)

    def status(self, task, kind, reason):
        self.say('action:99:status?' + json.dumps({'taskId': task, 'id': task, 'type': kind, 'reason': reason}))
        assert self.hear() == 'ack:99:status'


class SendTests(unittest.TestCase):
    def server(self, data=b'photo' * 40000, camera=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        file = Path(folder.name) / 'DSC_0001.JPG'
        file.write_bytes(data)
        server = mta.Server(
            file, 'ab12', 'Z30', mta.server_context(folder.name, camera), '127.0.0.1', lambda text: None
        )
        self.addCleanup(server.close)
        self.assertEqual(os.listdir(folder.name), ['DSC_0001.JPG'])  # the key does not stay on the disk
        return server, data

    def test_whole_transfer(self):
        for camera in (False, True):
            with self.subTest(camera=camera):
                server, data = self.server(camera=camera)
                phone = Phone(server.port)
                offer = phone.request()
                self.addCleanup(phone.link.close)
                self.assertEqual(
                    (offer['fileName'], offer['totalSize'], offer['fileCount']), ('DSC_0001.JPG', 200000, 1)
                )
                self.assertEqual(
                    (offer['mimeType'], offer['senderName'], offer['senderId']), ('image/jpeg', 'Z30', 'ab12')
                )
                link, stream, status, headers = phone.open('/download?taskId=' + offer['taskId'])
                body = stream.read(int(headers['content-length']))
                link.close()
                self.assertEqual((status, headers['content-type']), (200, 'application/zip'))
                with zipfile.ZipFile(io.BytesIO(body)) as archive:
                    self.assertEqual(archive.namelist(), ['0/DSC_0001.JPG'])
                    self.assertEqual(archive.read('0/DSC_0001.JPG'), data)
                phone.status(offer['taskId'], 1, 'ok')
                self.assertEqual(server.result.get(timeout=5), 'ok')
                if camera:
                    self.assertEqual(phone.link.cipher()[:2], (mta.CAMERA_CIPHER, 'TLSv1.2'))
                self.assertIn('ECDHE-ECDSA-AES128-GCM', server.hello['ciphers'])
                self.assertIn('P-256', server.hello['groups'])
                self.assertIn('1.2', server.hello['versions'])

    def test_declined_and_failed(self):
        for reason, result in (('user refuse', 'refused'), ('no space', 'The phone reports 3: no space')):
            with self.subTest(reason=reason):
                server, _ = self.server()
                phone = Phone(server.port)
                task = phone.request()['taskId']
                phone.status(task, 3, reason)
                phone.link.close()
                self.assertEqual(server.result.get(timeout=5), result)
                self.assertFalse(server.sent)

    def test_wrong_task(self):
        server, _ = self.server()
        for target in ('/download?taskId=1x', '/download', '/other'):
            link, _, status, _ = Phone(server.port).open(target)
            link.close()
            self.assertEqual(status, 404)


class ZipTests(unittest.TestCase):
    def test_sizes_and_order(self):
        for size in (0, 1, mta.BLOCK - 1, mta.BLOCK, mta.BLOCK + 1, 3 * mta.BLOCK):
            with self.subTest(size=size):
                data = os.urandom(size)
                name = '0/照片.JPG'
                pieces = [data[i : i + 10007] for i in range(0, size, 10007)]
                archive = b''.join(mta.zip_stream(name, size, pieces))
                self.assertEqual(len(archive), mta.zip_size(name, size))
                with zipfile.ZipFile(io.BytesIO(archive)) as opened:
                    self.assertIsNone(opened.testzip())
                    self.assertEqual(opened.read(name), data)
                # Read it from the front as the phone does, without the list at the end.
                start = 30 + len(name.encode())
                reader = zlib.decompressobj(-15)
                self.assertEqual(reader.decompress(archive[start:]), data)
                self.assertTrue(reader.eof)
                self.assertEqual(struct.unpack('<IIII', reader.unused_data[:16])[::3], (0x08074B50, size))

    def test_short_file(self):
        with self.assertRaises(mta.MtaError):
            list(mta.zip_stream('0/a', 100, [b'x' * 50]))


class BluetoothTests(unittest.TestCase):
    def lines(self, name, mark='FF01', service=None):
        service = service or mta.ADVERT_SERVICE[::-1].hex()
        body = bytes(8) + b'\x12\x34' + name.encode().ljust(16, b'\0')[:16] + b'\x01'
        return [
            f'DATA AABBCCDDEEFF 1 -50 07 {service}',
            f'DATA AABBCCDDEEFF 1 -50 16 {mark}123400000000',
            f'DATA AABBCCDDEEFF 1 -51 16 FFFF{body.hex()}',
        ]

    def test_adverts(self):
        phones = mta.Phones()
        found = [phones.add(line) for line in self.lines('小米 15')]
        self.assertEqual(found[:2], [None, None])
        self.assertEqual(found[2]['name'], '小米 15')
        self.assertEqual((found[2]['fast'], found[2]['brand'], found[2]['id']), (True, 0xFF, '1234'))
        self.assertIsNone(phones.add(self.lines('小米 15')[2]))  # reported once
        self.assertEqual(mta.Phones().seen, {})

    def test_other_devices(self):
        phones = mta.Phones()
        self.assertEqual([phones.add(line) for line in self.lines('x', service='00' * 16)], [None] * 3)

    def test_name_cut_short(self):
        phones = mta.Phones()
        self.assertEqual([phones.add(line) for line in self.lines('Long name here\t')][2]['name'], 'Long name here...')

    def test_network_message(self):
        private = ec.generate_private_key(ec.SECP256R1())
        key = base64.b64encode(
            private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        ).decode()
        values = ('DIRECT-abcdefgh', 'password', '02:11:22:33:44:55')
        sent = json.loads(mta.network_message({'state': 0, 'key': key}, 'ab12', *values, 4321))
        self.assertEqual((sent['id'], sent['port']), ('ab12', 4321))
        cipher = mta.session_cipher(private, sent['key'])
        for field, value in zip(('ssid', 'psk', 'mac'), values):
            coder = cipher.decryptor()
            self.assertEqual(coder.update(base64.b64decode(sent[field])).decode(), value)
        plain = json.loads(mta.network_message({'state': 0}, 'ab12', *values, 4321))
        self.assertEqual((plain['ssid'], plain['psk'], plain['mac']), values)
        self.assertNotIn('key', plain)

    def test_not_a_hello(self):
        for data in (b'', b'GET / HTTP/1.1\r\n\r\n', bytes([22, 3, 1, 0, 5, 1, 0])):
            self.assertIsNone(mta.client_hello(data))


if __name__ == '__main__':
    unittest.main()
