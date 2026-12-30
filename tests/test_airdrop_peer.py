# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The PC helper against local sockets only. No AWDL interface or Apple device needed."""

import contextlib
import hashlib
import io
import os
import socket
import ssl
import struct
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
try:
    import airdrop_peer as ad
except ModuleNotFoundError as error:
    if error.name != 'cryptography':
        raise
    raise unittest.SkipTest('cryptography is not installed') from error


class PeerTests(unittest.TestCase):
    def setUp(self):
        self.key, self.cert = ad.identity()
        self.peer, self.der = ad.identity()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = self.stack.enter_context(tempfile.TemporaryDirectory())

    def test_camera_config(self):
        config = ad.make_config('10.2.3.4', 8770, self.der, self.key, self.cert)
        self.assertEqual(struct.unpack('!4s4BHHH', config[:14]), (b'WAD1', 10, 2, 3, 4, 8770, 65, len(self.cert)))
        other = ad.make_config('10.2.3.4', 8770, self.der, self.key, self.cert)
        self.assertNotEqual(config[14:46], other[14:46])
        self.assertEqual(int.from_bytes(config[46:78], 'big'), self.key.private_numbers().private_value)
        peer_pk = self.peer.public_key().public_bytes(ad.ser.Encoding.X962, ad.ser.PublicFormat.UncompressedPoint)
        self.assertEqual(config[78:143], peer_pk)
        self.assertEqual(config[143:], self.cert)
        with self.assertRaises(ValueError):
            ad.make_config('10.2.3.4', 8770, self.der, self.key, self.der)

    def test_native_offline_der_and_pem(self):
        folder = Path(self.directory)
        source = folder / 'trusted.cer'
        pin = self.peer.public_key().public_bytes(ad.ser.Encoding.X962, ad.ser.PublicFormat.UncompressedPoint)
        digest = hashlib.sha256(self.der).digest().hex(':').upper()
        saved = []
        with (
            mock.patch.object(socket, 'socket', side_effect=AssertionError('network access')),
            mock.patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS access')),
            mock.patch.object(ad, 'inspect', side_effect=AssertionError('network pairing')),
            mock.patch.object(ad, 'proxy', side_effect=AssertionError('proxy')),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            for data, options, output in (
                (self.der, [], folder / 'one.bin'),
                (ssl.DER_cert_to_PEM_cert(self.der).encode(), ['--sha256', digest], folder / 'two.bin'),
            ):
                source.write_bytes(data)
                ad.main(['native', '--cert', str(source), '--output', str(output), *options])
                self.assertEqual(source.read_bytes(), data)
                config = output.read_bytes()
                self.assertEqual(config[:10], b'WAD2' + bytes(6))
                self.assertEqual(struct.unpack('!HH', config[10:14]), (65, len(config) - 143))
                self.assertEqual(config[78:143], pin)
                key = ad.ec.derive_private_key(int.from_bytes(config[46:78], 'big'), ad.ec.SECP256R1())
                self.assertEqual(ad.x509.load_der_x509_certificate(config[143:]).public_key(), key.public_key())
                if os.name == 'posix':
                    self.assertFalse(output.stat().st_mode & 0o077)
                saved.append(config)
        self.assertNotEqual(saved[0][14:46], saved[1][14:46])
        self.assertNotEqual(saved[0][46:78], saved[1][46:78])

    def test_native_default_and_refuses_overwrite(self):
        source = Path(self.directory) / 'peer.der'
        source.write_bytes(self.der)
        args = ['native', '--cert', str(source)]
        with mock.patch.object(ad, 'private_file') as create, contextlib.redirect_stdout(io.StringIO()):
            ad.main(args)
            self.assertEqual(create.call_args.args[0], Path('AWDL.BIN'))
        with contextlib.redirect_stderr(io.StringIO()):
            for name in ('AWDL.BIN', 'AIRDROP.BIN', 'peer.der'):
                output = source.parent / name
                if output != source:
                    output.write_bytes(b'previous credentials')
                original = output.read_bytes()
                with self.assertRaises(SystemExit):
                    ad.main(args + ['--output', str(output)])
                self.assertEqual(output.read_bytes(), original)

    def test_native_rejects_ambiguous_input_or_wrong_pin(self):
        source = Path(self.directory) / 'peer.pem'
        output = source.parent / 'AWDL.BIN'
        pem = ssl.DER_cert_to_PEM_cert(self.der).encode()
        args = ['native', '--cert', str(source), '--output', str(output)]
        with contextlib.redirect_stderr(io.StringIO()):
            for data, options in (
                (pem + pem, []),
                (pem + b'-----BEGIN PRIVATE KEY-----', []),
                (self.der + self.der, []),
                (b'not a certificate', []),
                (self.der, ['--sha256', '00' * 32]),
                (pem, ['--sha256', 'not hex']),
                (pem, ['--via', '10.0.0.2:5056']),
            ):
                source.write_bytes(data)
                with self.assertRaises(SystemExit):
                    ad.main(args + options)
                self.assertFalse(output.exists())

    def test_native_unsupported_receiver_and_camera_keys(self):
        for key in (
            ad.ec.generate_private_key(ad.ec.SECP384R1()),
            ad.rsa.generate_private_key(public_exponent=65537, key_size=1024),
            ad.rsa.generate_private_key(public_exponent=3, key_size=2048),
        ):
            with mock.patch.object(ad.ec, 'generate_private_key', return_value=key):
                _, cert = ad.identity()
            with self.assertRaisesRegex(ValueError, 'Receiver needs'):
                ad.make_native_config(cert, self.key, self.cert)
            with self.assertRaisesRegex(ValueError, 'camera identity'):
                ad.make_native_config(self.der, key, cert)
        with self.assertRaisesRegex(ValueError, 'differ'):
            ad.make_native_config(self.der, self.key, self.der)

    def test_rsa_public_key_encoding(self):
        key = ad.rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with mock.patch.object(ad.ec, 'generate_private_key', return_value=key):
            _, cert = ad.identity()
        config = ad.make_config('127.0.0.1', 8770, cert, self.key, self.cert)
        self.assertEqual(int.from_bytes(config[10:12], 'big'), 256)
        self.assertEqual(int.from_bytes(config[78:334], 'big'), key.public_key().public_numbers().n)
        self.assertEqual(config[334:], self.cert)
        native = ad.make_native_config(cert, self.key, self.cert)
        self.assertEqual(native[:10], b'WAD2' + bytes(6))
        self.assertEqual(native[10:14], config[10:14])
        self.assertEqual(native[46:], config[46:])

    def test_matching_pin_required_to_create_new_file(self):
        out = Path(self.directory) / 'AIRDROP.BIN'
        args = ['pair', 'fe80::2%awdl0', '8770', '--output', str(out), '--sha256']
        digest = hashlib.sha256(self.der).hexdigest()
        with (
            mock.patch.object(ad, 'inspect', return_value=('fe80::2', self.der)),
            contextlib.redirect_stderr(io.StringIO()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            via = ['--via', '192.168.1.2:5056']
            for options in (['00' * 32, *via], [digest]):
                with self.assertRaises(SystemExit):
                    ad.main(args + options)
                self.assertFalse(out.exists())
            ad.main(args + [digest] + via)
            saved = out.read_bytes()
            self.assertEqual(saved[:10], struct.pack('!4s4BH', b'WAD1', 192, 168, 1, 2, 5056))
            if os.name == 'posix':
                self.assertFalse(out.stat().st_mode & 0o077)
            with self.assertRaises(SystemExit):
                ad.main(args + [digest] + via)
            self.assertEqual(saved, out.read_bytes())

    def test_tls_probe_through_one_shot_proxy(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(self.cert))
        pem = Path(self.directory) / 'server.pem'
        pem.write_bytes(
            ssl.DER_cert_to_PEM_cert(self.der).encode('ascii')
            + self.peer.private_bytes(ad.ser.Encoding.PEM, ad.ser.PrivateFormat.PKCS8, ad.ser.NoEncryption())
        )
        ctx.load_cert_chain(pem)
        receiver = self.stack.enter_context(socket.create_server(('127.0.0.1', 0)))
        receiver.settimeout(5)
        proxy = self.stack.enter_context(socket.create_server(('127.0.0.1', 0)))
        endpoint = proxy.getsockname()

        def accept():
            sock, _ = receiver.accept()
            sock.settimeout(5)
            with sock, ctx.wrap_socket(sock, server_side=True) as tls:
                return tls.version(), tls.getpeercert(binary_form=True), tls.recv(1)

        with (
            mock.patch.object(socket, 'create_server', return_value=proxy),
            contextlib.redirect_stdout(io.StringIO()),
            ThreadPoolExecutor() as pool,
        ):
            target = pool.submit(accept)
            forward = pool.submit(ad.proxy, *receiver.getsockname(), endpoint, '127.0.0.1')
            self.assertEqual(ad.inspect(*endpoint, self.key, self.cert), ('127.0.0.1', self.der))
            self.assertEqual(target.result(), ('TLSv1.2', self.cert, b''))
            forward.result()
            self.assertEqual(proxy.fileno(), -1)

    def test_proxy_guards(self):
        for value in ('0.0.0.0:8888', '8.8.8.8:23', '192.168.1.1:0', '127.0.0.1:65536', ':80'):
            with self.assertRaises(ValueError):
                ad.lan_endpoint(value)
        camera, a = socket.socketpair()
        receiver, b = socket.socketpair()
        with camera, a, receiver, b:
            with self.assertRaises(TimeoutError):
                ad.relay(a, b, idle=0.01)
            camera.sendall(b'abc')
            with self.assertRaises(ValueError):
                ad.relay(a, b, limit=2)

    def test_reply_after_large_upload_and_half_close(self):
        payload = bytes(range(256)) * 1024
        camera, a = socket.socketpair()
        receiver, b = socket.socketpair()
        with camera, a, receiver, b, ThreadPoolExecutor() as pool:
            camera.settimeout(3)
            receiver.settimeout(3)
            b.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            task = pool.submit(ad.relay, a, b, len(payload) + 2, 2)
            sent = pool.submit(camera.sendall, payload)
            with receiver.makefile('rb') as data:
                self.assertEqual(data.read(len(payload)), payload)
                sent.result()
                camera.shutdown(socket.SHUT_WR)
                self.assertEqual(data.read(), b'')
            receiver.sendall(b'OK')
            receiver.shutdown(socket.SHUT_WR)
            with camera.makefile('rb') as data:
                self.assertEqual(data.read(), b'OK')
            task.result()

    def test_proxy_filters_before_connecting(self):
        with (
            mock.patch.object(socket, 'create_server') as ctor,
            mock.patch.object(ad, 'connect') as upstream,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            other = mock.Mock()
            ctor.return_value.__enter__.return_value.accept.side_effect = [(other, ('127.0.0.2', 1234)), TimeoutError]
            with self.assertRaises(TimeoutError):
                ad.proxy('127.0.0.1', 8770, ('127.0.0.1', 5056), '127.0.0.1')
            other.close.assert_called_once()
            upstream.assert_not_called()

    def test_darwin_scoped_socket(self):
        endpoint = ('fe80::2', 8770, 0, 17)
        with (
            mock.patch.object(sys, 'platform', 'darwin'),
            mock.patch.object(socket, 'getaddrinfo', return_value=[(0, 0, 0, '', endpoint)]),
            mock.patch.object(socket, 'socket') as ctor,
        ):
            peer = ad.connect('fe80::2%awdl0', 8770)
            self.assertEqual(peer, ctor.return_value)
            peer.assert_has_calls([mock.call.setsockopt(socket.SOL_SOCKET, 0x1104, 1), mock.call.connect(endpoint)])


if __name__ == '__main__':
    unittest.main()
