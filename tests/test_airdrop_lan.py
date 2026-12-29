# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Real Thumb sender through the stock socket wrappers to a local TLS peer.

The radio, task, file system and network core use the Quick Share fixture.
Requires the official BearSSL archive in build/ (or WL_BEARSSL) and stock firmware.
"""

import contextlib
import gzip
import http.client
import os
import plistlib
import socket
import ssl
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_tcp_test as trial
import build_airdrop

try:
    import airdrop_peer as ad
except ImportError as error:
    raise unittest.SkipTest('needs cryptography') from error

BEAR = Path(os.environ.get('WL_BEARSSL', trial.ROOT / 'build/bearssl-0.6.tar.gz'))
CONFIG = r'A:\Z30\LINUX\AIRDROP.BIN'
JPG = b'\xff\xd8' + bytes(range(256)) * 1023 + bytes(252) + b'\xff\xd9'


@unittest.skipUnless(BEAR.is_file(), 'needs bearssl-0.6.tar.gz')
class AirDropLanTests(trial.TcpFixture):
    @staticmethod
    def module():
        return build_airdrop.compile_code(BEAR)[0]

    def setUp(self):
        self.key, self.cert = ad.identity()
        other, self.peer = ad.identity()
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.verify_mode = ssl.CERT_REQUIRED
        self.context.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(self.cert))
        with tempfile.TemporaryDirectory() as folder:
            pem = Path(folder) / 'server.pem'
            pem.write_bytes(
                ssl.DER_cert_to_PEM_cert(self.peer).encode('ascii')
                + other.private_bytes(ad.ser.Encoding.PEM, ad.ser.PrivateFormat.PKCS8, ad.ser.NoEncryption())
            )
            self.context.load_cert_chain(pem)

    def serve(self, listener, mode):
        photo = self.photo
        raw, _ = listener.accept()
        raw.settimeout(10)
        with raw:
            if mode == 'pin':
                with self.assertRaises((ssl.SSLError, ConnectionError)):
                    self.context.wrap_socket(raw, server_side=True)
                return
            with self.context.wrap_socket(raw, server_side=True) as conn, conn.makefile('rb') as stream:
                self.assertEqual(conn.version(), 'TLSv1.2')
                self.assertEqual(conn.getpeercert(binary_form=True), self.cert)

                def request(path):
                    self.assertEqual(stream.readline(), b'POST /' + path + b' HTTP/1.1\r\n')
                    fields = http.client.parse_headers(stream)
                    size = int(fields['Content-Length'])
                    self.assertLessEqual(size, len(photo) + 1024)
                    self.assertNotIn('Transfer-Encoding', fields)
                    if path == b'Upload':
                        self.assertEqual(fields['Content-Type'], 'application/x-cpio')
                        self.assertEqual(int(fields['TotalBytes']), size)
                    data = stream.read(size)
                    self.assertEqual(len(data), size)
                    return data

                self.assertEqual(plistlib.loads(request(b'Discover')), {})
                plist = plistlib.dumps({'ReceiverComputerName': 'Local test'}, fmt=plistlib.FMT_BINARY)
                conn.sendall(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nbpl\r\n')
                conn.sendall(b'%x\r\n' % (len(plist) - 3) + plist[3:] + b'\r\n0\r\n\r\n')
                ask = plistlib.loads(request(b'Ask'))
                self.assertEqual(ask['SenderComputerName'], 'Nikon Z30')
                self.assertRegex(ask['SenderID'], '^[0-9a-f]{12}$')
                name = 'DSC_2217.JPG' if mode == 'playback' else 'DSC_2218.JPG'
                self.assertEqual([f['FileBomPath'] for f in ask['Files']], ['./' + name])
                if mode in ('reject', 'ambiguous'):
                    conn.sendall(
                        b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n'
                        if mode == 'reject'
                        else b'HTTP/1.1 200 OK\r\nContent-Length: 0\r\nContent-Length: 1\r\n\r\n'
                    )
                    self.assertFalse(stream.read(1))
                    return
                ok = b'HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n'
                conn.sendall(ok)
                archive = gzip.decompress(request(b'Upload'))
                self.assertEqual(archive[:6], b'070707')
                start = 76 + int(archive[59:65], 8)
                self.assertEqual(archive[76:start], b'./' + name.encode() + b'\0')
                self.assertEqual(int(archive[65:76], 8), len(photo))
                self.assertTrue(archive[start:-87] == photo)
                self.assertEqual(archive[-11:], b'TRAILER!!!\0')
                if mode == 'missing':
                    return
                conn.sendall(ok)
                self.assertFalse(stream.read(1))

    def exchange(self, mode):
        self.photo = JPG
        with contextlib.ExitStack() as stack, ThreadPoolExecutor() as pool:
            listener = stack.enter_context(socket.create_server(('127.0.0.1', 0)))
            listener.settimeout(5)
            address = listener.getsockname()
            if mode == 'proxy':
                self.photo = (trial.ROOT / 'src/wl_builder/samples/3.jpg').read_bytes()
                bridge = stack.enter_context(socket.create_server(('127.0.0.1', 0)))
                stack.enter_context(mock.patch.object(socket, 'create_server', return_value=bridge))
                forward = pool.submit(ad.proxy, *address, bridge.getsockname(), '127.0.0.1')
                address = bridge.getsockname()
            peer = self.peer if mode != 'pin' else ad.identity()[1]
            conf = ad.make_config(*address, peer, self.key, self.cert)
            older = mode == 'playback'
            files = {
                CONFIG: conf,
                trial.WIFI_FILE: b'Studio\nprivate-test-wifi\n',
                trial.PHOTO_FILE: b'\xff\xd8newest' if older else self.photo,
                trial.OLDER_FILE: JPG if older else b'\xff\xd8older',
            }
            fx = self.camera(files, chunk=733)
            worker = pool.submit(self.serve, listener, mode)
            if older:
                row = self.report['features']['airdrop_playback']['row']
                self.assertEqual(row, trial.ui.PLAYBACK_ROWS + 1)
                self.assertTrue(self.choose(fx, trial.OLDER | 1, row=row))
                self.assertTrue(self.choose(fx, trial.NEWEST))  # race with Quick Share
                self.assertEqual(len(fx.posted), 1)
                result = self.run_task(fx)
            else:
                result = self.run_trial(fx, 'start_airdrop')
            try:
                worker.result()
                if mode == 'proxy':
                    forward.result()
            except Exception as error:
                raise AssertionError(f'Camera status {result!r}, last calls {fx.log[-5:]}') from error
        self.assertEqual(fx.held, [5, -5])
        self.assertFalse(fx.opened)
        self.assertEqual(fx.log[-4:], [9, 'leave', 'deinit', 'power'])
        self.assertFalse(fx.opened_to)
        memory = bytes(fx.u.mem_read(self.state, trial.tcp_test.STATE_BYTES))
        for secret in (conf[14:46], conf[46:78], b'private-test-wifi'):
            self.assertNotIn(secret, memory)
        return result

    def test_displayed_jpg_with_mutual_tls(self):
        self.context.set_ciphers('ECDHE-ECDSA-AES128-GCM-SHA256')
        self.assertEqual(self.exchange('playback'), 'OK: AirDrop HTTP 200')

    def test_real_jpg_through_tcp_proxy(self):
        self.assertEqual(self.exchange('proxy'), 'OK: AirDrop HTTP 200')

    def test_original_quick_share_row_is_separate(self):
        fx = self.camera({trial.PHOTO_FILE: JPG})
        self.assertTrue(self.choose(fx, trial.NEWEST))
        self.assertEqual(self.run_task(fx), 'Fail: PHONE.TXT')
        self.assertFalse(fx.log)

    def test_newest_jpg_without_upload_confirmation(self):
        self.assertEqual(self.exchange('missing'), 'No upload reply')

    def test_no_data_on_refusal_or_bad_framing(self):
        self.assertEqual(self.exchange('reject'), 'Ask HTTP 403')
        self.assertEqual(self.exchange('ambiguous'), 'No acceptance')

    def test_mismatched_receiver(self):
        self.assertTrue(self.exchange('pin').startswith('AirDrop TLS err'))

    def test_preflight(self):
        config = ad.make_config('127.0.0.1', 1234, self.peer, self.key, self.cert)
        for bad in (b'', config[:-1], config + b'\0', b'WAD2' + config[4:], bytes(1800)):
            fx = self.camera({CONFIG: bad, trial.PHOTO_FILE: JPG})
            self.assertEqual(self.run_trial(fx, 'start_airdrop'), 'Check AIRDROP.BIN')
            self.assertFalse(fx.log or fx.opened)
        fx = self.camera({CONFIG: config, trial.PHOTO_FILE: JPG}, fail='in use')
        self.assertEqual(self.run_trial(fx, 'start_airdrop'), 'Fail: radio in use')
        self.assertFalse(fx.log or fx.opened)


if __name__ == '__main__':
    unittest.main()
