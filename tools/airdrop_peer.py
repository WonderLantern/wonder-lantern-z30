# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Set up one AirDrop destination for the Z30 research build.

  python tools/airdrop_peer.py native --cert trusted-receiver.cer
  python tools/airdrop_peer.py browse
  python tools/airdrop_peer.py inspect fe80::1%awdl0 8770
  python tools/airdrop_peer.py pair fe80::1%awdl0 8770 --sha256 HEX --via 192.168.1.2:5056
  python tools/airdrop_peer.py proxy fe80::1%awdl0 8770 --listen 192.168.1.2:5056 --camera 192.168.1.3

Native mode creates AWDL.BIN offline from one independently trusted receiver
certificate. Obtaining that certificate from a phone remains unverified.
For LAN mode, verify the fingerprint independently before pairing. Use the
advertised port. For a directly reachable IPv4 receiver omit --via and skip the
proxy. Copy AWDL.BIN or AIRDROP.BIN to Z30/LINUX/ on the card. Keep both private.
"""

import argparse
import hashlib
import ipaddress
import os
import secrets
import select
import socket
import ssl
import struct
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec, rsa


def identity():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'Nikon Z30')])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    return key, cert.public_bytes(ser.Encoding.DER)


def make_config(address: str, port: int, peer_der: bytes, key: ec.EllipticCurvePrivateKey, cert_der: bytes) -> bytes:
    """WAD1 uses network byte order. The peer key is the TLS signature verification key."""
    address = ipaddress.IPv4Address(address)
    if address.is_unspecified or address.is_multicast or address.is_reserved or not 1 <= port <= 65535:
        raise ValueError('Expected a unicast IPv4 address and port 1..65535')
    return struct.pack('!4s4sH', b'WAD1', address.packed, port) + _credentials(peer_der, key, cert_der)


def make_native_config(peer_der: bytes, key: ec.EllipticCurvePrivateKey, cert_der: bytes) -> bytes:
    """WAD2 discovers the endpoint on AWDL. All six LAN endpoint bytes must be zero."""
    return b'WAD2' + bytes(6) + _credentials(peer_der, key, cert_der)


def _credentials(peer_der, key, cert_der):
    if (
        not isinstance(key, ec.EllipticCurvePrivateKey)
        or not isinstance(key.curve, ec.SECP256R1)
        or not 0 < len(cert_der) <= 1024
    ):
        raise ValueError('Expected a P-256 camera identity with at most 1024 certificate bytes')
    camera = x509.load_der_x509_certificate(cert_der).public_key()
    if (
        not isinstance(camera, ec.EllipticCurvePublicKey)
        or camera.public_numbers() != key.public_key().public_numbers()
    ):
        raise ValueError('Camera key and certificate differ')
    peer = x509.load_der_x509_certificate(peer_der).public_key()
    if isinstance(peer, ec.EllipticCurvePublicKey) and isinstance(peer.curve, ec.SECP256R1):
        pin = peer.public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)
    elif (
        isinstance(peer, rsa.RSAPublicKey) and peer.key_size in (2048, 3072, 4096) and peer.public_numbers().e == 65537
    ):
        pin = peer.public_numbers().n.to_bytes(peer.key_size // 8, 'big')
    else:
        raise ValueError('Receiver needs P-256 or RSA 2048/3072/4096 with exponent 65537')
    header = struct.pack('!HH', len(pin), len(cert_der))
    return header + secrets.token_bytes(32) + key.private_numbers().private_value.to_bytes(32, 'big') + pin + cert_der


def receiver_certificate(path):
    """Read one public certificate. Refuse ambiguous bundles or trailing data."""
    data = path.read_bytes()
    pem = data.strip()
    if pem.startswith(b'-----BEGIN CERTIFICATE-----'):
        if pem.count(b'-----BEGIN ') != 1 or not pem.endswith(b'-----END CERTIFICATE-----'):
            raise ValueError('Expected exactly one receiver certificate')
        return x509.load_pem_x509_certificate(pem).public_bytes(ser.Encoding.DER)
    if x509.load_der_x509_certificate(data).public_bytes(ser.Encoding.DER) != data:
        raise ValueError('Expected exactly one receiver certificate')
    return data


def check_fingerprint(peer_der, expected):
    if not secrets.compare_digest(bytes.fromhex(expected.replace(':', '')), hashlib.sha256(peer_der).digest()):
        raise ValueError('Receiver certificate fingerprint mismatch')


def private_file(path, data):
    with open(path, 'xb', opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
        out.write(data)


def connect(host, port):
    """Accept numeric IPv6 zones as well as %awdl0. Darwin needs SO_RECV_ANYIF before connect."""
    zone = host.partition('%')[2]
    if sys.platform != 'darwin' or not (zone.startswith('awdl') or zone.isdecimal()):
        return socket.create_connection((host, port), timeout=15)
    endpoint = socket.getaddrinfo(host, port, socket.AF_INET6, socket.SOCK_STREAM)[0][4]
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        sock.settimeout(15)
        sock.setsockopt(socket.SOL_SOCKET, 0x1104, 1)
        sock.connect(endpoint)
        return sock
    except BaseException:
        sock.close()
        raise


def inspect(host, port, key, cert_der):
    # Self-signed peers. The caller checks the explicit fingerprint before writing the pin.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with tempfile.TemporaryDirectory() as folder:
        pem = Path(folder) / 'client.pem'
        cert = ssl.DER_cert_to_PEM_cert(cert_der).encode('ascii')
        private_file(pem, cert + key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
        ctx.load_cert_chain(pem)
    with connect(host, port) as raw, ctx.wrap_socket(raw) as tls:
        return tls.getpeername()[0], tls.getpeercert(binary_form=True)


def browse(interface):
    try:
        from zeroconf import IPVersion, ServiceBrowser, ServiceStateChange, Zeroconf
    except ImportError as error:
        raise ValueError('Install zeroconf for browsing, or supply a known host and port') from error

    def found(zeroconf, service_type, name, state_change):
        if state_change != ServiceStateChange.Removed:
            info = zeroconf.get_service_info(service_type, name)
            if info:
                for ip in info.parsed_addresses(IPVersion.V6Only):
                    print(f'{name!r}  {ip}%{interface}  {info.port}', flush=True)

    idx = socket.if_nametoindex(interface)
    with Zeroconf(interfaces=[idx], ip_version=IPVersion.V6Only, apple_p2p=sys.platform == 'darwin') as zc:
        browser = ServiceBrowser(zc, '_airdrop._tcp.local.', handlers=[found])
        try:
            time.sleep(12)
        finally:
            browser.cancel()


def relay(camera, receiver, limit=3 << 30, idle=120):
    """Keep at most one chunk queued in each direction. Allow replies after a half-close."""
    other = {camera: receiver, receiver: camera}
    reading, pending = set(other), {}
    for sock in reading:
        sock.setblocking(False)
    deadline = time.monotonic() + 900
    while reading or pending:
        wait = min(idle, deadline - time.monotonic())
        ready = [s for s in reading if other[s] not in pending]
        readable, writable, _ = select.select(ready, list(pending), [], max(0, wait))
        if wait <= 0 or not (readable or writable):
            raise TimeoutError('Forwarding timed out')
        for s in readable:
            try:
                data = s.recv(65536)
            except BlockingIOError:
                continue
            limit -= len(data)
            if limit < 0:
                raise ValueError('Forwarding size limit exceeded')
            if data:
                pending[other[s]] = memoryview(data)
            else:
                reading.remove(s)
                other[s].shutdown(socket.SHUT_WR)
        for s in writable:
            try:
                sent = s.send(pending[s])
            except BlockingIOError:
                continue
            if sent == 0:
                raise ConnectionError('Forwarding socket closed')
            pending[s] = pending[s][sent:]
            if not pending[s]:
                del pending[s]


def lan_ip(value):
    address = ipaddress.IPv4Address(value)
    if not any(
        address in ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8')
    ):
        raise ValueError('Use a specific private or loopback IPv4 address')
    return str(address)


def tcp_port(value):
    port = int(value)
    if not 1 <= port <= 65535:
        raise ValueError('Port must be in 1..65535')
    return port


def lan_endpoint(value):
    addr, port = value.split(':')
    return lan_ip(addr), tcp_port(port)


def proxy(host, port, listen, camera):
    listen = lan_ip(listen[0]), tcp_port(listen[1])
    camera = lan_ip(camera)
    with socket.create_server(listen, backlog=1) as listener:
        print(f'Waiting on {listen[0]}:{listen[1]} for {camera}', flush=True)
        end = time.monotonic() + 180
        while time.monotonic() < end:
            listener.settimeout(max(0.1, end - time.monotonic()))
            conn, address = listener.accept()
            if address[0] == camera:
                break
            conn.close()
        else:
            raise TimeoutError('Camera did not connect')
    with conn, connect(host, port) as remote:
        relay(conn, remote)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    native = commands.add_parser('native', help='create a direct AWDL pin file offline')
    native.add_argument('--cert', type=Path, required=True, help='one trusted receiver certificate in DER or PEM')
    native.add_argument('--sha256', help='also check the SHA-256 fingerprint of the DER certificate')
    native.add_argument('--output', type=Path, default=Path('AWDL.BIN'))
    commands.add_parser('browse', help='list nearby services for 12 seconds').add_argument(
        '--interface', default='awdl0'
    )
    for cmd in ('inspect', 'pair', 'proxy'):
        sub = commands.add_parser(cmd)
        sub.add_argument('host')
        sub.add_argument('port', type=tcp_port)
        if cmd == 'pair':
            sub.add_argument('--sha256', required=True, help='verified receiver certificate fingerprint in hex')
            sub.add_argument('--via', type=lan_endpoint, metavar='IP:PORT')
            sub.add_argument('--output', type=Path, default=Path('AIRDROP.BIN'))
        if cmd == 'proxy':
            sub.add_argument('--listen', type=lan_endpoint, required=True, metavar='IP:PORT')
            sub.add_argument('--camera', type=lan_ip, required=True, metavar='IP')
    args = parser.parse_args(argv)
    try:
        if args.command == 'native':
            peer = receiver_certificate(args.cert)
            if args.sha256 is not None:
                check_fingerprint(peer, args.sha256)
            key, cert = identity()
            private_file(args.output, make_native_config(peer, key, cert))
            print(f'Created {args.output} offline. Keep this private key file secure.')
            return
        if args.command == 'browse':
            return browse(args.interface)
        if args.command == 'proxy':
            return proxy(args.host, args.port, args.listen, args.camera)
        key, cert = identity()
        address, peer = inspect(args.host, args.port, key, cert)
        if args.command == 'inspect':
            print(f'{address} port {args.port}  SHA-256 {hashlib.sha256(peer).hexdigest()} (unverified)')
            return
        check_fingerprint(peer, args.sha256)
        if not args.via and ':' in address:
            parser.error('IPv6 receivers need --via IP:PORT for the camera to connect')
        destination = args.via or (address, args.port)
        private_file(args.output, make_config(*destination, peer, key, cert))
        print(f'Created {args.output} for {destination[0]}:{destination[1]}. Keep this private key file secure.')
    except (OSError, ValueError, UnsupportedAlgorithm) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
