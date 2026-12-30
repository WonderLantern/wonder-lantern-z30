# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Send one file to a Xiaomi, OPPO or vivo phone with the sharing function it came with, from a PC.

The phones call it the Mutual Transmission Alliance (MTA).  This is the reference for a camera port.
Protocol facts come from CatShare (MIT, https://github.com/kmod-midori/CatShare):

  1. The phone shows itself over Bluetooth LE.
  2. This side opens a Wi-Fi Direct network and an HTTPS server, and writes the network's name,
     password and the port to the phone over Bluetooth.
  3. The phone joins, opens a WebSocket, asks its user, and downloads a ZIP archive.

Windows only.  Turn on the phone's sharing function and make it visible to everyone; Wi-Fi and
Bluetooth must be on.  This PC normally keeps its own Wi-Fi connection.

Not working yet (2026-12-25, POCO F7 Pro, Android 17, HyperOS 4, Intel AX201): the phone takes the
message and finds the network, but Windows refuses to let it in (association status 12).  The mobile
hotspot of Windows does the same.  The phone finds the network whatever address the message has.

  --scan      only list the phones
  --network   only open the network, to see whether this PC can; press Enter to close it
  --camera    allow only the encryption planned for the camera (TLS 1.2, P-256, AES-128-GCM)
"""

import argparse
import base64
import datetime
import hashlib
import json
import mimetypes
import queue
import re
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_der_public_key,
)
from cryptography.x509.oid import NameOID

ADVERT_SERVICE = bytes.fromhex('00003331000010008000008123456789')
FIXED_IV = b'0102030405060708'  # the same for everyone, as text
CAMERA_CIPHER = 'ECDHE-ECDSA-AES128-GCM-SHA256'
WEBSOCKET_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
BLOCK = 65535  # the most one stored deflate block holds
LETTERS = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'


class MtaError(Exception):
    """What went wrong, in words for the user."""


# Bluetooth: what phones say, and the message that hands over the network


class Phones:
    """Collects advert sections; a phone sends its mark and its name in separate packets."""

    def __init__(self):
        self.seen = {}

    def add(self, line):
        """Take one DATA line of the helper; returns the phone when it is complete for the first time."""
        _, address, random, signal, kind, text = line.split(' ')
        phone = self.seen.setdefault(address, {'address': address, 'random': random, 'signal': int(signal)})
        data = bytes.fromhex(text)
        if kind in ('06', '07'):
            ids = [data[i : i + 16][::-1] for i in range(0, len(data) - 15, 16)]
            phone['mta'] = phone.get('mta') or ADVERT_SERVICE in ids
        elif len(data) == 8:  # 16-bit id, then 6 bytes; the id itself is the 5 GHz mark and the brand
            phone['fast'], phone['brand'] = data[1] == 1, data[0]
        elif len(data) == 29 and data[:2] == b'\xff\xff':
            body = data[2:]
            name = body[10:26].split(b'\0')[0].decode('utf-8', 'ignore')
            phone['name'] = name[:-1] + '...' if name.endswith('\t') else name
            phone['id'] = body[8:10].hex()
        if phone.get('mta') and 'name' in phone and not phone.get('told'):
            phone['told'] = True
            return phone
        return None


def session_cipher(private, peer_key):
    """The phone's key is a Base64 X.509 public key; the raw ECDH secret is the AES-256 key."""
    peer = load_der_public_key(base64.b64decode(peer_key))
    if not isinstance(peer, ec.EllipticCurvePublicKey) or peer.curve.name != 'secp256r1':
        raise MtaError('The phone sent a key of an unknown kind')
    return Cipher(algorithms.AES(private.exchange(ec.ECDH(), peer)), modes.CTR(FIXED_IV))


def network_message(status, sender, name, password, mac, port):
    """The JSON for the phone. The network's data is encrypted when the phone gave a key."""
    message = {'id': sender, 'ssid': name, 'psk': password, 'mac': mac, 'port': port}
    if status.get('key'):
        private = ec.generate_private_key(ec.SECP256R1())
        cipher = session_cipher(private, status['key'])
        for field in ('ssid', 'psk', 'mac'):
            coder = cipher.encryptor()
            message[field] = base64.b64encode(coder.update(message[field].encode()) + coder.finalize()).decode()
        public = private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        message['key'] = base64.b64encode(public).decode()
    return json.dumps(message, separators=(',', ':')).encode()


# The archive: written in one pass, so that the camera need not read the card twice


def zip_size(name, size):
    """How long zip_stream's output is, known before the file is read."""
    entry = len(name.encode())
    blocks = max(1, -(-size // BLOCK))
    return 30 + entry + size + 5 * blocks + 16 + 46 + entry + 22


def zip_stream(name, size, chunks):
    """A ZIP archive with one file, not compressed.

    Java's reader refuses a really stored entry whose checksum comes after the data, so the data goes
    into deflate blocks of the kind that holds plain bytes.
    """
    entry = name.encode()
    now = time.localtime()
    stamp = (
        now.tm_hour << 11 | now.tm_min << 5 | now.tm_sec // 2,
        (now.tm_year - 1980) << 9 | now.tm_mon << 5 | now.tm_mday,
    )
    flags = 0x0808  # checksum after the data, UTF-8 name
    yield struct.pack('<IHHHHHIIIHH', 0x04034B50, 20, flags, 8, *stamp, 0, 0, 0, len(entry), 0) + entry
    crc = done = 0
    held = b''
    chunks = iter(chunks)
    while True:
        want = min(BLOCK, size - done)
        while len(held) < want:
            more = next(chunks, b'')
            if not more:
                raise MtaError('The file became shorter while it was sent')
            held += more
        block, held = held[:want], held[want:]
        done += want
        crc = zlib.crc32(block, crc)
        yield struct.pack('<BHH', done == size, want, want ^ 0xFFFF) + block
        if done == size:
            break
    packed = size + 5 * max(1, -(-size // BLOCK))
    yield struct.pack('<IIII', 0x08074B50, crc, packed, size)
    start = 30 + len(entry) + packed + 16
    yield (
        struct.pack(
            '<IHHHHHHIIIHHHHHII', 0x02014B50, 20, 20, flags, 8, *stamp, crc, packed, size, len(entry), 0, 0, 0, 0, 0, 0
        )
        + entry
    )
    yield struct.pack('<IHHHHIIH', 0x06054B50, 0, 0, 1, 1, 46 + len(entry), start, 0)


# What the phone offers when it opens an encrypted connection: decides what the camera must support

CIPHERS = {
    0x1301: 'TLS13-AES128-GCM', 0x1302: 'TLS13-AES256-GCM', 0x1303: 'TLS13-CHACHA20',
    0xC02B: 'ECDHE-ECDSA-AES128-GCM', 0xC02C: 'ECDHE-ECDSA-AES256-GCM', 0xCCA9: 'ECDHE-ECDSA-CHACHA20',
    0xC02F: 'ECDHE-RSA-AES128-GCM', 0xC030: 'ECDHE-RSA-AES256-GCM', 0xCCA8: 'ECDHE-RSA-CHACHA20',
    0xC009: 'ECDHE-ECDSA-AES128-SHA', 0xC00A: 'ECDHE-ECDSA-AES256-SHA', 0xC013: 'ECDHE-RSA-AES128-SHA',
    0xC014: 'ECDHE-RSA-AES256-SHA', 0x009C: 'RSA-AES128-GCM', 0x009D: 'RSA-AES256-GCM',
    0x002F: 'RSA-AES128-SHA', 0x0035: 'RSA-AES256-SHA',
}  # fmt: skip
GROUPS = {23: 'P-256', 24: 'P-384', 25: 'P-521', 29: 'X25519'}
VERSIONS = {0x0301: '1.0', 0x0302: '1.1', 0x0303: '1.2', 0x0304: '1.3'}


def client_hello(data):
    """Read ciphers, curves and versions from the first TLS record; None when it is not one."""
    try:
        if data[0] != 22 or data[5] != 1:
            return None
        pos = 9 + 2 + 32
        pos += 1 + data[pos]
        size = struct.unpack_from('>H', data, pos)[0]
        ciphers = struct.unpack_from(f'>{size // 2}H', data, pos + 2)
        pos += 2 + size
        pos += 1 + data[pos]
        end = pos + 2 + struct.unpack_from('>H', data, pos)[0]
        pos += 2
        groups, versions = (), (struct.unpack_from('>H', data, 9)[0],)
        while pos + 4 <= end:
            kind, size = struct.unpack_from('>HH', data, pos)
            pos += 4
            if kind == 10:
                groups = struct.unpack_from(f'>{(size - 2) // 2}H', data, pos + 2)
            elif kind == 43:
                versions = struct.unpack_from(f'>{(size - 1) // 2}H', data, pos + 1)
            pos += size
    except (IndexError, struct.error):
        return None

    def names(table, values):
        # Values like 0x1A1A are fillers that clients add on purpose.
        return [table.get(v, f'{v:04X}') for v in values if v & 0x0F0F != 0x0A0A or v >> 8 != v & 255]

    return {'versions': names(VERSIONS, versions), 'ciphers': names(CIPHERS, ciphers), 'groups': names(GROUPS, groups)}


def peek_hello(sock):
    """Look at the first record without taking it from the connection."""
    data = b''
    for _ in range(100):
        data = sock.recv(16384, socket.MSG_PEEK)
        if not data or len(data) >= 5 and len(data) >= 5 + struct.unpack_from('>H', data, 3)[0]:
            break
        time.sleep(0.02)
    return client_hello(data)


def server_context(folder, camera=False):
    """A certificate made for this run; the phones accept any."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    file = Path(folder) / 'server.pem'
    file.write_bytes(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()) + certificate.public_bytes(Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if camera:
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        context.set_ciphers(CAMERA_CIPHER)
        context.set_ecdh_curve('prime256v1')
    context.load_cert_chain(file)
    file.unlink()
    return context


# The server


def read_exactly(stream, size):
    data = stream.read(size)
    if data is None or len(data) != size:
        raise ConnectionError('closed')
    return data


def websocket_frame(kind, data):
    size = len(data)
    head = bytes([size]) if size < 126 else b'\x7e' + struct.pack('>H', size)
    return bytes([0x80 | kind]) + head + data


def read_websocket(stream):
    """One message: (kind, data). The phone's frames are masked."""
    kind, whole = None, b''
    while True:
        first, second = read_exactly(stream, 2)
        size = second & 127
        if size == 126:
            size = struct.unpack('>H', read_exactly(stream, 2))[0]
        elif size == 127:
            size = struct.unpack('>Q', read_exactly(stream, 8))[0]
        if size > 1 << 20:
            raise MtaError('The phone sent a message that is too long')
        mask = read_exactly(stream, 4) if second & 128 else bytes(4)
        data = bytes(b ^ mask[i & 3] for i, b in enumerate(read_exactly(stream, size)))
        if first & 15 >= 8:  # ping, pong and close may come between the parts of a message
            return first & 15, data
        kind = first & 15 or kind
        whole += data
        if first & 128:
            return kind, whole


class Server:
    """Offers one file. `result` gets 'ok', 'refused' or an error text."""

    def __init__(self, file, sender, name, context, host='', say=print):
        self.file, self.size, self.sender, self.name = Path(file), Path(file).stat().st_size, sender, name
        self.context, self.say = context, say
        self.task = str(secrets.randbelow(1 << 31))
        self.result = queue.Queue()
        self.connected = threading.Event()
        self.hello = None
        self.sent = False
        self.sock = socket.create_server((host, 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def close(self):
        self.sock.close()

    def accept(self):
        while True:
            try:
                sock, address = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(sock, address[0]), daemon=True).start()

    def serve(self, sock, address):
        sock.settimeout(120)
        try:
            with sock:
                hello = peek_hello(sock)
                self.connected.set()
                if hello and hello != self.hello:
                    self.hello = hello
                    self.say(f'{address} offers TLS {", ".join(hello["versions"])}')
                    self.say(f'  ciphers: {", ".join(hello["ciphers"])}')
                    self.say(f'  curves: {", ".join(hello["groups"])}')
                with self.context.wrap_socket(sock, server_side=True) as link:
                    self.say(f'{address} connected: {link.version()} {link.cipher()[0]}')
                    stream = link.makefile('rb')
                    while self.request(link, stream):
                        pass
        except MtaError as error:
            self.result.put(str(error))
        except (OSError, ValueError) as error:
            self.say(f'{address}: {error}')

    def request(self, link, stream):
        """Answer one request; False when the connection is finished."""
        line = stream.readline(8192).decode('latin-1').split()
        if len(line) != 3:
            return False
        headers = {}
        while (text := stream.readline(8192).decode('latin-1').strip()) and len(headers) < 100:
            key, _, value = text.partition(':')
            headers[key.lower()] = value.strip()
        method, target, _ = line
        path = urlsplit(target)
        self.say(f'{method} {path.path}')
        if path.path == '/websocket' and 'sec-websocket-key' in headers:
            digest = hashlib.sha1(headers['sec-websocket-key'].encode() + WEBSOCKET_GUID).digest()
            link.sendall(
                b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                b'Sec-WebSocket-Accept: ' + base64.b64encode(digest) + b'\r\n\r\n'
            )
            self.talk(link, stream)
            return False
        if path.path == '/download' and parse_qs(path.query).get('taskId') == [self.task]:
            self.download(link, method == 'HEAD')
        else:
            link.sendall(b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n')
        return headers.get('connection', '').lower() != 'close'

    def download(self, link, head):
        name = '0/' + self.file.name
        length = zip_size(name, self.size)
        link.sendall(f'HTTP/1.1 200 OK\r\nContent-Type: application/zip\r\nContent-Length: {length}\r\n\r\n'.encode())
        if head:
            return
        start = time.monotonic()
        with self.file.open('rb') as source:
            for part in zip_stream(name, self.size, iter(lambda: source.read(1 << 18), b'')):
                link.sendall(part)
        self.sent = True
        seconds = max(time.monotonic() - start, 0.001)
        self.say(f'Sent {length} bytes in {seconds:.1f} s ({length / seconds / 1e6:.1f} MB/s)')

    def talk(self, link, stream):
        def send(text):
            self.say(f'  > {text}')
            link.sendall(websocket_frame(1, text.encode()))

        def action(number, name, value):
            send(f'action:{number}:{name}?' + json.dumps(value, ensure_ascii=False, separators=(',', ':')))

        offered = False
        action(0, 'versionNegotiation', {'version': 1, 'versions': [1]})
        while True:
            kind, data = read_websocket(stream)
            if kind == 8:
                link.sendall(websocket_frame(8, data[:2]))
                return
            if kind == 9:
                link.sendall(websocket_frame(10, data))
            if kind != 1:
                continue
            text = data.decode('utf-8', 'replace')
            self.say(f'  < {text}')
            match = re.fullmatch(r'(\w+):(\d+):(\w+)(?:\?(.*))?', text, re.DOTALL)
            if not match:
                continue
            what, number, name, value = match.groups()
            if what == 'ack' and name.lower() == 'versionnegotiation' and not offered:
                offered = True
                action(
                    1,
                    'sendRequest',
                    {
                        'taskId': self.task,
                        'id': self.task,
                        'senderId': self.sender,
                        'senderName': self.name,
                        'fileName': self.file.name,
                        'mimeType': mimetypes.guess_type(self.file.name)[0] or 'application/octet-stream',
                        'fileCount': 1,
                        'totalSize': self.size,
                    },
                )
            elif what == 'action':
                send(f'ack:{number}:{name}')
                if name.lower() == 'status':
                    status = json.loads(value or '{}')
                    if status.get('type') == 1:
                        self.result.put('ok')
                    elif status.get('type') == 3 and status.get('reason') == 'user refuse':
                        self.result.put('refused')
                    else:
                        self.result.put(f'The phone reports {status.get("type")}: {status.get("reason")}')


# Windows


class Helper:
    """One run of mta_windows.cs."""

    def __init__(self, program, *arguments):
        self.process = subprocess.Popen(
            [str(program), *map(str, arguments)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            errors='replace',
        )
        self.lines = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            self.lines.put(line.rstrip())
        self.lines.put(None)

    def wait(self, word, seconds):
        """The rest of the next line that starts with `word`; other lines are shown."""
        end = time.monotonic() + seconds
        while True:
            try:
                line = self.lines.get(timeout=max(end - time.monotonic(), 0.01))
            except queue.Empty:
                raise MtaError(f'No answer from Windows ({word})') from None
            if line is None:
                raise MtaError(f'The Windows helper stopped ({word})')
            kind, _, rest = line.partition(' ')
            if kind == word:
                return rest
            if kind == 'ERROR':
                raise MtaError(rest)
            print('  ' + rest)

    def show(self):
        """Print what came in the meantime."""
        while not self.lines.empty():
            line = self.lines.get()
            if line:
                print('  ' + line.removeprefix('NOTE '))

    def send(self, text):
        self.process.stdin.write(text + '\n')
        self.process.stdin.flush()

    def close(self):
        try:
            self.process.stdin.close()
            self.process.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()


def scan(program, seconds):
    phones, found = Phones(), []
    helper = Helper(program, 'scan', seconds)
    try:
        while (line := helper.lines.get()) is not None:
            if line.startswith('ERROR'):
                raise MtaError(line[6:])
            if line.startswith('DATA') and (phone := phones.add(line)):
                found.append(phone)
                print(
                    f'{len(found)}. {phone["name"]}  {phone["signal"]} dBm, brand {phone.get("brand", 0)}, '
                    f'5 GHz: {"yes" if phone.get("fast") else "no"}'
                )
    finally:
        helper.close()
    return found


def random_text(size):
    return ''.join(secrets.choice(LETTERS) for _ in range(size))


def open_group(program):
    """Returns (helper, name, password, adapter address)."""
    name, password = 'DIRECT-' + random_text(8), random_text(8)
    helper = Helper(program, 'group', name, password)
    try:
        ip, address = helper.wait('GROUP', 20).split()
    except BaseException:
        helper.close()
        raise
    mac = ':'.join(address[i : i + 2] for i in range(0, 12, 2)).lower()
    print(f'Network {name} is open: {ip}, {mac}')
    return helper, name, password, mac


def hand_over(program, phone, sender, name, password, mac, port):
    helper = Helper(program, 'talk', phone['address'], phone['random'])
    try:
        status = json.loads(bytes.fromhex(helper.wait('STATUS', 45)))
        print(f'  the phone says: state {status.get("state")}, key: {"yes" if status.get("key") else "no"}')
        helper.send(network_message(status, sender, name, password, mac, port).hex())
        helper.wait('WRITTEN', 20)
    finally:
        helper.close()


def choose(phones, wanted):
    if not phones:
        raise MtaError('No phone found. Turn on its sharing function and make it visible to everyone.')
    if wanted:
        phones = [p for p in phones if wanted.lower() in p['name'].lower()]
        if len(phones) != 1:
            raise MtaError(f'{len(phones)} phones match {wanted}')
    if len(phones) == 1:
        return phones[0]
    answer = input('Number of the phone: ')
    if not answer.isdigit() or not 1 <= int(answer) <= len(phones):
        raise MtaError('No such number')
    return phones[int(answer) - 1]


def send(program, args):
    print('Looking for phones ...')
    phone = choose(scan(program, args.seconds), args.to)
    sender = secrets.token_hex(2)
    group = server = None
    try:
        with tempfile.TemporaryDirectory(prefix='mta-') as folder:
            context = server_context(folder, args.camera)
        server = Server(args.file, sender, args.name, context)
        group, name, password, mac = open_group(program)
        print(f'Telling {phone["name"]} about the network')
        hand_over(program, phone, sender, name, password, mac, server.port)
        print('Waiting for the phone to join')
        joined = server.connected.wait(25)
        group.show()
        if not joined:
            raise MtaError('The phone did not connect')
        try:
            result = server.result.get(timeout=180)
        except queue.Empty:
            raise MtaError('The phone did not finish') from None
        if result == 'refused':
            print('The phone declined')
        elif result != 'ok':
            raise MtaError(result)
        else:
            print('Done: the phone has the file')
        time.sleep(1)  # lets the last acknowledgement arrive
    finally:
        if group:
            group.show()
            group.close()
        if server:
            server.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('file', type=Path, nargs='?')
    parser.add_argument('--name', default='Z30', help='name shown on the phone')
    parser.add_argument('--seconds', type=int, default=10, help='how long to look for phones')
    parser.add_argument('--to', metavar='NAME', help='send to this phone without asking')
    parser.add_argument('--camera', action='store_true')
    only = parser.add_mutually_exclusive_group()
    only.add_argument('--scan', action='store_true')
    only.add_argument('--network', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('needs Windows')
    if not (args.scan or args.network) and not (args.file and args.file.is_file()):
        parser.error('which file?')
    try:
        from quickshare_send import QuickShareError, build_ble_helper

        try:
            program = build_ble_helper('mta_windows.cs', ('Devices', 'Foundation', 'Networking', 'Security', 'Storage'))
        except QuickShareError as error:
            raise MtaError(str(error)) from error
        if args.scan:
            print(f'{len(scan(program, args.seconds))} phones')
        elif args.network:
            group, name, password, _ = open_group(program)
            try:
                input(f'Password {password}. Press Enter to close the network. ')
            finally:
                group.show()
                group.close()
        else:
            send(program, args)
    except (MtaError, OSError, EOFError, ValueError) as error:
        print(f'Failed: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
