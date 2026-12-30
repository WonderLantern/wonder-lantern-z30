# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Send one file to an Android phone over Quick Share, from a PC.

This is the reference for a camera port, so it only uses what the Z30 network
core offers: IPv4 TCP and one UDP socket.  It lists the phones that are visible
on the network and sends to the one you pick; --qr waits for a phone that
scanned a code instead.  Protocol facts come from the public-domain
NearDrop project (https://github.com/grishka/NearDrop, PROTOCOL.md).

The phone and this PC must be on the same Wi-Fi network, and Quick Share on the
phone must be visible to everyone.

With --bluetooth (Windows only) the phone is found and reached over Bluetooth instead.

With --join as well, the file moves to a network that the phone opens: this PC leaves its own
Wi-Fi for that time and goes back afterwards.

Two trials for sending without a shared network; the file stays on the first connection:
  --ask-hotspot    say that this side can join a hotspot, and show what the phone offers
  --offer-hotspot  offer the camera's trial hotspot Z30-TEST (start it on the camera first)
In Google's open source (github.com/google/nearby, bwu_manager.cc) the receiver makes the
hotspot and ignores an offer from the sender.
"""

import argparse
import base64
import ctypes
import hashlib
import hmac
import mimetypes
import os
import queue
import re
import secrets
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from xml.sax.saxutils import escape

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

SERVICE = '_FC9F5ED42C8A._tcp.local'
MDNS = ('224.0.0.251', 5353)
CHUNK = 512 * 1024
BLUETOOTH_CHUNK = 32 * 1024
SERVICE_ID = b'NearbySharing'
MAX_FRAME = 5 * 1024 * 1024
KEEP_ALIVE_SECONDS = 10
FINISH_SECONDS = 30
OFFER_SECONDS = 20
ASK_SECONDS = 1  # then ask for a network; the phone did not offer one by itself in 10 s
SETTLE_SECONDS = 2  # after the first phone, for others to show up
JOIN_SECONDS = 20
JOIN_ATTEMPTS = 3
UPGRADE_SIZE = 1000000  # below this the receiver does not look for a faster network (sharing/constants.h)
NEXT_PROTOCOL = b'AES_256_CBC-HMAC_SHA256'
P256_SHA512 = 100

# OfflineFrame.V1Frame.FrameType
CONNECTION_REQUEST, CONNECTION_RESPONSE, PAYLOAD_TRANSFER = 1, 2, 3
KEEP_ALIVE, DISCONNECTION = 5, 6
UPGRADE = 4  # BANDWIDTH_UPGRADE_NEGOTIATION, and its event types
PATH_AVAILABLE, LAST_WRITE, SAFE_TO_CLOSE, INTRODUCE, UPGRADE_FAILURE, INTRODUCE_ACK, PATH_REQUEST = range(1, 8)
UPGRADE_EVENTS = {
    1: 'offers',
    2: 'last write',
    3: 'safe to close',
    4: 'introduction',
    5: 'refuses',
    6: 'introduction answer',
    7: 'asks for an offer',
}
BLUETOOTH, WIFI_HOTSPOT, WIFI_LAN, WIFI_DIRECT = 2, 3, 5, 8
MEDIUMS = {2: 'Bluetooth', 3: 'hotspot', 4: 'BLE', 5: 'Wi-Fi LAN', 6: 'Wi-Fi Aware', 8: 'Wi-Fi Direct', 9: 'WebRTC'}
CAMERA_HOTSPOT = (b'Z30-TEST', b'z30camera', 5055, b'192.168.49.1', 2437)  # modules/tcp_test, channel 6
# sharing.nearby V1Frame.FrameType
INTRODUCTION, RESPONSE, PAIRED_ENCRYPTION, PAIRED_RESULT, CANCEL = 1, 2, 3, 4, 6
BYTES, FILE = 1, 2
RESPONSE_TEXT = {0: 'unknown', 2: 'declined', 3: 'not enough space', 4: 'unsupported file type', 5: 'timed out'}


class QuickShareError(Exception):
    pass


class PhoneClosed(QuickShareError):
    pass


# ---------------------------------------------------------------- protobuf


def varint(value):
    value &= (1 << 64) - 1
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def message(*fields):
    """Serialize (number, int | bytes) pairs."""
    out = bytearray()
    for number, value in fields:
        if isinstance(value, int):
            out += varint(number << 3) + varint(value)
        else:
            out += varint(number << 3 | 2) + varint(len(value)) + value
    return bytes(out)


def parse(data):
    """Return {number: last value}; enough for every message used here."""
    out, pos = {}, 0

    def read():
        nonlocal pos
        value = shift = 0
        while True:
            if pos >= len(data) or shift > 63:
                raise QuickShareError('Bad protobuf integer')
            byte = data[pos]
            pos += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    while pos < len(data):
        key = read()
        kind = key & 7
        if kind == 0:
            value = read()
        else:
            size = {1: 8, 5: 4}.get(kind)
            if kind == 2:
                size = read()
            if size is None or pos + size > len(data):
                raise QuickShareError('Bad protobuf field')
            value = data[pos : pos + size]
            pos += size
        out[key >> 3] = value
    return out


def field(values, *path):
    for number in path[:-1]:
        inner = values.get(number, b'')
        if not isinstance(inner, bytes):
            raise QuickShareError('Unexpected protobuf type')
        values = parse(inner)
    return values.get(path[-1])


# ------------------------------------------------------------------ crypto


def hkdf(key, salt, info, length=32):
    prk = hmac.digest(salt or bytes(32), key, 'sha256')
    out = block = b''
    index = 1
    while len(out) < length:
        block = hmac.digest(prk, block + info + bytes([index]), 'sha256')
        out += block
        index += 1
    return out[:length]


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def pin_code(auth_key):
    # C-style remainder: the sign follows the dividend.
    value, factor = 0, 1
    for byte in auth_key:
        total = value + (byte - 256 if byte > 127 else byte) * factor
        value = abs(total) % 9973 * (1 if total >= 0 else -1)
        factor = factor * 31 % 9973
    return f'{abs(value):04d}'


def signed_bytes(value):
    return value.to_bytes(value.bit_length() // 8 + 1, 'big')


def public_key_message(key):
    numbers = key.public_numbers()
    return message((1, 1), (2, message((1, signed_bytes(numbers.x)), (2, signed_bytes(numbers.y)))))


def shared_secret(private, peer):
    values = parse(peer)
    x, y = field(values, 2, 1), field(values, 2, 2)
    if values.get(1) != 1 or not x or not y:
        raise QuickShareError('Phone sent no P-256 key')
    numbers = ec.EllipticCurvePublicNumbers(int.from_bytes(x, 'big'), int.from_bytes(y, 'big'), ec.SECP256R1())
    try:
        public = numbers.public_key()
    except ValueError as error:
        raise QuickShareError('Phone sent an invalid P-256 key') from error
    return hashlib.sha256(private.exchange(ec.ECDH(), public)).digest()


def derive_keys(secret, client_init, server_init):
    """Return auth key, then (AES, HMAC) for the client and for the server."""
    transcript = client_init + server_init
    auth = hkdf(secret, b'UKEY2 v1 auth', transcript)
    following = hkdf(secret, b'UKEY2 v1 next', transcript)
    d2d, secure = (hashlib.sha256(s).digest() for s in (b'D2D', b'SecureMessage'))
    sides = []
    for side in (b'client', b'server'):
        base = hkdf(following, d2d, side)
        sides.append((hkdf(base, secure, b'ENC:2'), hkdf(base, secure, b'SIG:1')))
    return auth, sides[0], sides[1]


def seal(keys, sequence, frame):
    pad = padding.PKCS7(128).padder()
    plain = pad.update(message((1, frame), (2, sequence))) + pad.finalize()
    iv = secrets.token_bytes(16)
    aes = Cipher(algorithms.AES(keys[0]), modes.CBC(iv)).encryptor()
    metadata = message((1, 13), (2, 1))  # DEVICE_TO_DEVICE_MESSAGE, version 1
    header = message((1, 1), (2, 2), (5, iv), (6, metadata))
    body = message((1, header), (2, aes.update(plain) + aes.finalize()))
    return message((1, body), (2, hmac.digest(keys[1], body, 'sha256')))


def unseal(keys, sequence, data):
    outer = parse(data)
    body, signature = outer.get(1, b''), outer.get(2, b'')
    if not hmac.compare_digest(hmac.digest(keys[1], body, 'sha256'), signature):
        raise QuickShareError('Bad message signature')
    inner = parse(body)
    aes = Cipher(algorithms.AES(keys[0]), modes.CBC(field(inner, 1, 5))).decryptor()
    pad = padding.PKCS7(128).unpadder()
    plain = pad.update(aes.update(inner[2]) + aes.finalize()) + pad.finalize()
    values = parse(plain)
    if values.get(2) != sequence:
        raise QuickShareError(f'Message out of order: {values.get(2)}, expected {sequence}')
    return values[1]


def offline(kind, number, inner):
    return message((1, 1), (2, message((1, kind), (number, inner))))


def sharing(kind, number, inner):
    return message((1, 1), (2, message((1, kind), (number, inner))))


def payload(identifier, kind, total, offset, body, last):
    header = message((1, identifier), (2, kind), (3, total), (4, 0))
    chunk = [(1, int(last)), (2, offset)] + ([(3, body)] if body else [])
    return offline(PAYLOAD_TRANSFER, 4, message((1, 1), (2, header), (3, message(*chunk))))


# --------------------------------------------------------------- transport


class Link:
    """Length-prefixed frames; encrypted once keys are set."""

    def __init__(self, sock):
        self.sock, self.buffer = sock, bytearray()
        self.send_keys = self.receive_keys = None
        self.sent = self.received = 0
        self.plain = False  # on the phone's own network, when its offer says so
        self.parts = {}
        self.events = []  # what the phone sent, for diagnosis
        self.upgrades = []  # (event, medium) of every upgrade frame from the phone
        self.log = lambda text: None
        self.endpoint = b''
        self.keep_offers = False
        self.offer = None  # UpgradePathInfo of the last offer, when keep_offers is set
        self.leaving = False  # after our last write on a connection that is being replaced
        self.last_send = time.monotonic()

    def write(self, data):
        self.sock.sendall(struct.pack('>I', len(data)) + data)
        self.last_send = time.monotonic()

    def send(self, frame):
        if self.plain:
            return self.write(frame)
        self.sent += 1
        self.write(seal(self.send_keys, self.sent, frame))

    def read(self, timeout):
        """Return one raw frame, or None when nothing arrived in time."""
        deadline = time.monotonic() + timeout
        while True:
            if len(self.buffer) >= 4:
                size = struct.unpack_from('>I', self.buffer)[0]
                if size > MAX_FRAME:
                    raise QuickShareError('Frame too large')
                if len(self.buffer) >= 4 + size:
                    data = bytes(self.buffer[4 : 4 + size])
                    del self.buffer[: 4 + size]
                    return data
            wait = max(0, deadline - time.monotonic())
            if not select.select([self.sock], [], [], wait)[0]:
                return None
            data = self.sock.recv(65536)
            if not data:
                raise PhoneClosed('Phone closed the connection')
            self.buffer += data

    def need(self, timeout=15):
        data = self.read(timeout)
        if data is None:
            raise QuickShareError('Phone did not answer')
        return data

    def send_bytes(self, data):
        identifier = secrets.randbits(63)
        self.send(payload(identifier, BYTES, len(data), 0, data, False))
        self.send(payload(identifier, BYTES, len(data), len(data), b'', True))

    def keep_alive(self, ack=False):
        self.send(offline(KEEP_ALIVE, 6, message((1, int(ack)))))

    def poll(self, timeout):
        """Handle one encrypted frame; return a complete sharing frame or None."""
        data = self.read(timeout)
        if not self.leaving and time.monotonic() - self.last_send >= KEEP_ALIVE_SECONDS:
            self.keep_alive()
        if data is None:
            return None
        frame = parse(data)
        clear = isinstance(frame.get(1), int)  # an encrypted message has bytes there
        if clear:
            # Not counted. Google's receiver lets the same two kinds through on an encrypted connection.
            kind = field(frame, 2, 1)
            if not self.plain and kind not in (KEEP_ALIVE, DISCONNECTION):
                raise QuickShareError(f'Phone sent frame {kind} without encryption')
        elif self.plain:
            raise QuickShareError('Phone went on with encryption')
        else:
            self.received += 1
            frame = parse(unseal(self.receive_keys, self.received, data))
            kind = field(frame, 2, 1)
        event = f'frame {kind}' + (' not encrypted' if clear and not self.plain else '')
        if kind == PAYLOAD_TRANSFER:
            event += f' packet {field(frame, 2, 4, 1)}'
            if field(frame, 2, 4, 1) == 2:
                event += f' control {field(frame, 2, 4, 4, 1)}'
        self.events.append(event)
        if kind == KEEP_ALIVE:
            if not self.leaving and not field(frame, 2, 6, 1):
                self.keep_alive(ack=True)
        elif kind == UPGRADE:
            self.upgrade(parse(field(frame, 2, 5) or b''))
        elif kind == DISCONNECTION:
            raise PhoneClosed('Phone disconnected')
        elif kind == PAYLOAD_TRANSFER and field(frame, 2, 4, 2, 2) == BYTES:
            identifier = field(frame, 2, 4, 2, 1)
            chunk = parse(field(frame, 2, 4, 3) or b'')
            whole = self.parts.pop(identifier, b'') + chunk.get(3, b'')
            if len(whole) > MAX_FRAME:
                raise QuickShareError('Message too large')
            if chunk.get(1, 0) & 1:
                values = parse(whole)
                if field(values, 2, 1) == CANCEL:
                    raise QuickShareError('Cancelled on the phone')
                return values
            self.parts[identifier] = whole
        return None

    def upgrade(self, values):
        """Show an upgrade frame; keep an offer or turn it down."""
        event, info = values.get(1, 0), values.get(2, b'')
        path = parse(info)
        medium = path.get(1, 0)
        self.upgrades.append((event, medium))
        text = f'  Phone {UPGRADE_EVENTS.get(event, f"event {event}")}: {MEDIUMS.get(medium, f"medium {medium}")}'
        access = parse(path.get({WIFI_HOTSPOT: 2, WIFI_DIRECT: 6}.get(medium), b''))
        if access:
            gateway = access.get(4 if medium == WIFI_HOTSPOT else 5, b'')
            frequency = access.get(5 if medium == WIFI_HOTSPOT else 4)
            text += (
                f'; network {access.get(1, b"").decode("utf-8", "replace")}, password of {len(access.get(2, b""))}'
                f' characters, address {gateway.decode("utf-8", "replace") if isinstance(gateway, bytes) else gateway}'
                f':{access.get(3)}, {frequency if frequency and frequency < 10000 else "unknown"} MHz'
            )
        self.log(text)
        if event == PATH_AVAILABLE:
            if self.keep_offers and access:
                self.offer = info
            else:
                self.refuse(info)

    def refuse(self, info):
        self.send(offline(UPGRADE, 5, message((1, UPGRADE_FAILURE), (2, info))))

    def move_to(self, sock, acknowledged, plain):
        """Continue on another connection.

        plain: the offer lets both sides stop encrypting. An Android 17 phone then does so whatever we
        answer, and takes encrypted frames for garbage. The Wi-Fi of the phone is still encrypted, with
        a password that came over the encrypted connection. Otherwise keys and counters stay the same.
        """
        fresh = Link(sock)
        # This exchange itself is never encrypted.
        fresh.write(
            offline(
                UPGRADE,
                5,
                message((1, INTRODUCE), (3, message((1, self.endpoint), (2, int(plain)), (3, self.endpoint)))),
            )
        )
        if acknowledged:
            answer = parse(fresh.need(10))
            if field(answer, 2, 1) != UPGRADE or field(answer, 2, 5, 1) != INTRODUCE_ACK:
                raise QuickShareError('Phone did not accept the new connection')
        # Empty the old connection: each side says when it wrote its last frame and when it read the other's.
        self.send(offline(UPGRADE, 5, message((1, LAST_WRITE))))
        self.leaving = True
        seen, told, deadline = len(self.upgrades), False, time.monotonic() + 15
        while True:
            events = [event for event, _ in self.upgrades[seen:]]
            if LAST_WRITE in events and not told:
                self.send(offline(UPGRADE, 5, message((1, SAFE_TO_CLOSE))))
                told = True
            if told and SAFE_TO_CLOSE in events:
                break
            if time.monotonic() >= deadline:
                raise QuickShareError('Phone did not finish the change of connection')
            self.poll(0.5)
        old = self.sock
        try:
            self.write(offline(DISCONNECTION, 7, b''))  # not encrypted, so it does not count
            self.read(1)
        except (OSError, QuickShareError):
            pass
        old.close()
        self.sock, self.buffer, self.leaving, self.plain = sock, fresh.buffer, False, plain

    def request_hotspot(self):
        """Ask the phone to open a network; some receivers only do it when asked."""
        request = message((1, bytes([WIFI_DIRECT, WIFI_HOTSPOT])), (2, joining_metadata()))
        self.send(offline(UPGRADE, 5, message((1, PATH_REQUEST), (2, message((1, WIFI_DIRECT), (10, request))))))

    def offer_hotspot(self):
        ssid, password, port, gateway, frequency = CAMERA_HOTSPOT
        self.send(
            offline(
                UPGRADE,
                5,
                message(
                    (1, PATH_AVAILABLE),
                    (
                        2,
                        message(
                            (1, WIFI_HOTSPOT),
                            (2, message((1, ssid), (2, password), (3, port), (4, gateway), (5, frequency))),
                            (7, 0),
                            (9, 1),
                        ),
                    ),
                ),
            )
        )

    def expect(self, kind, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            values = self.poll(1)
            if values is not None and field(values, 2, 1) == kind:
                return values
        raise QuickShareError('Phone did not answer in time')


def endpoint_info(name):
    raw = name.encode()[:60].decode(errors='ignore').encode()
    return bytes([1 << 5]) + secrets.token_bytes(16) + bytes([len(raw)]) + raw


def joining_metadata():
    """MediumMetadata of a side that can join a network but not host one."""
    role = message((2, 1), (4, 1))  # Wi-Fi Direct client, hotspot client
    # 5 GHz; no access point; role; Wi-Fi Direct with a password (without it the phone skips Wi-Fi Direct)
    return message((1, 1), (6, -1), (12, role), (13, bytes([1])))


def handshake(link, name, mediums=(WIFI_LAN,)):
    """UKEY2 as the client; returns the authentication key."""
    endpoint = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(4))
    link.endpoint = endpoint.encode()
    link.write(
        offline(
            CONNECTION_REQUEST,
            2,
            message(
                (1, endpoint.encode()),
                (2, name.encode()),
                *((5, medium) for medium in mediums),
                (6, endpoint_info(name)),
                *([] if len(mediums) == 1 else [(7, joining_metadata())]),
            ),
        )
    )
    private = ec.generate_private_key(ec.SECP256R1())
    finish = message((1, 4), (2, message((1, public_key_message(private.public_key())))))
    commitment = message((1, P256_SHA512), (2, hashlib.sha512(finish).digest()))
    client_init = message(
        (1, 2), (2, message((1, 1), (2, secrets.token_bytes(32)), (3, commitment), (4, NEXT_PROTOCOL)))
    )
    link.write(client_init)

    server_init = link.need()
    outer = parse(server_init)
    if outer.get(1) != 3:
        raise QuickShareError('Phone refused the key exchange')
    inner = parse(outer[2])
    if (inner.get(1), inner.get(3), len(inner.get(2, b''))) != (1, P256_SHA512, 32):
        raise QuickShareError('Phone chose an unsupported key exchange')
    auth, client, server = derive_keys(shared_secret(private, inner[4]), client_init, server_init)
    link.write(finish)
    link.write(offline(CONNECTION_RESPONSE, 3, message((1, 0), (3, 1), (4, message((1, 100))))))  # accept; OS: Linux

    answer = parse(link.need(60))
    if field(answer, 2, 1) != CONNECTION_RESPONSE or field(answer, 2, 3, 3) != 1:
        raise QuickShareError('Phone rejected the connection')
    link.send_keys, link.receive_keys = client, server
    return auth


def take_offer(link, network):
    """Join the network the phone offered and move the session there; True when it worked."""
    info, link.offer = link.offer, None
    path = parse(info)
    direct = path.get(1) == WIFI_DIRECT
    access = parse(path[6 if direct else 2])
    gateway = access.get(5 if direct else 4, b'').decode('ascii', 'replace')
    started, sock = time.monotonic(), None
    try:
        local = network.join(access[1].decode(), access[2].decode(), gateway)
        link.log(f'  Joined after {time.monotonic() - started:.1f} s')
        sock = socket.create_connection((gateway, access[3]), timeout=10, source_address=(local, 0))
        sock.settimeout(60)
    except (OSError, KeyError, UnicodeDecodeError, QuickShareError) as error:
        link.log(f'  Could not use this network: {error}')
        if sock:
            sock.close()
        link.refuse(info)
        return False
    plain = bool(path.get(7))
    link.log('  Protected by the Wi-Fi only, as the phone wants it' if plain else '  Still encrypted')
    link.move_to(sock, bool(path.get(9)), plain)  # from here on there is no way back
    link.log(f"  Now on the phone's network, after {time.monotonic() - started:.1f} s")
    return True


def send_file(
    sock, path, name, qr_key=None, log=print, ask_hotspot=False, offer_hotspot=False, medium=WIFI_LAN, network=None
):
    size = path.stat().st_size
    if not size:
        raise QuickShareError('File is empty')
    link = Link(sock)
    link.log = log
    # The trials leave out the connection's own medium, so that the phone does not simply stay on it.
    auth = handshake(link, name, (WIFI_HOTSPOT, WIFI_DIRECT) if ask_hotspot or offer_hotspot or network else (medium,))
    link.keep_offers = network is not None
    log(f'Connected. PIN {pin_code(auth)}')
    if offer_hotspot:
        link.offer_hotspot()
        log('Offered the hotspot Z30-TEST')

    paired = [(1, secrets.token_bytes(72)), (2, secrets.token_bytes(6))]
    if qr_key is not None:
        r, s = utils.decode_dss_signature(qr_key.sign(auth, ec.ECDSA(hashes.SHA256())))
        paired.append((4, r.to_bytes(32, 'big') + s.to_bytes(32, 'big')))
    link.send_bytes(sharing(PAIRED_ENCRYPTION, 4, message(*paired)))
    link.expect(PAIRED_ENCRYPTION, 30)
    link.send_bytes(sharing(PAIRED_RESULT, 5, message((1, 3))))  # UNABLE
    link.expect(PAIRED_RESULT, 30)

    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    kind = {'image': 1, 'video': 2, 'audio': 4}.get(mime.split('/')[0], 0)
    identifier = secrets.randbits(63)
    link.send_bytes(
        sharing(
            INTRODUCTION,
            2,
            message((1, message((1, path.name.encode()), (2, kind), (3, identifier), (4, size), (5, mime.encode())))),
        )
    )
    log('Waiting for the phone to accept ...')
    status = field(link.expect(RESPONSE, 120), 2, 3, 1)
    if status != 1:
        raise QuickShareError(f'Phone answered: {RESPONSE_TEXT.get(status, status)}')

    if ask_hotspot or network:
        # The phone starts its network after the user accepted.
        log('Accepted, waiting for the phone to offer a network ...')
        for asked in (False, True):
            if asked and not link.upgrades:
                log('  Asking the phone to open a network ...')
                link.request_hotspot()
            deadline = time.monotonic() + (OFFER_SECONDS if asked else ASK_SECONDS)
            while time.monotonic() < deadline and not any(event == PATH_AVAILABLE for event, _ in link.upgrades):
                link.poll(0.2)
        attempts = JOIN_ATTEMPTS if network else 0
        while attempts and link.offer:
            attempts -= 1
            if take_offer(link, network):
                medium = WIFI_DIRECT
                break
            deadline = time.monotonic() + OFFER_SECONDS / 2
            while attempts and not link.offer and time.monotonic() < deadline:
                link.poll(0.2)
        link.keep_offers = False
        if link.offer:
            link.refuse(link.offer)
        if network and medium != WIFI_DIRECT:
            log('  Staying on the first connection')
    started, offset = time.monotonic(), 0
    with path.open('rb') as stream:
        chunk = BLUETOOTH_CHUNK if medium == BLUETOOTH else CHUNK
        while offset < size:
            data = stream.read(min(chunk, size - offset))
            if not data:
                raise QuickShareError('File got shorter while sending')
            link.send(payload(identifier, FILE, size, offset, data, False))
            offset += len(data)
            link.poll(0)
    link.send(payload(identifier, FILE, size, size, b'', True))
    seconds = max(time.monotonic() - started, 1e-3)
    log(f'Sent {size} bytes in {seconds:.1f} s ({size / seconds / 1e6:.1f} MB/s), waiting for the phone to finish ...')
    ended = finish(link)
    log(f'  phone sent: {link.events}')
    log(f'{ended} after {time.monotonic() - started - seconds:.1f} s')
    if ask_hotspot and not any(event == PATH_AVAILABLE for event, _ in link.upgrades):
        log('The phone offered no network')
    if offer_hotspot and not link.upgrades:
        log('The phone did not answer the offer')


def finish(link):
    """Let the phone end the session; leaving first can fail a complete file."""
    link.events.clear()
    deadline = time.monotonic() + FINISH_SECONDS
    while time.monotonic() < deadline:
        try:
            values = link.poll(1)
        except PhoneClosed as error:
            return str(error)
        except ConnectionError as error:
            return f'Connection lost ({error})'
        if values is not None:
            link.events.append(f'sharing frame {field(values, 2, 1)}')
    link.send(offline(DISCONNECTION, 7, b''))
    link.sock.shutdown(socket.SHUT_WR)
    return 'Phone never disconnected, so this side did'


# --------------------------------------------------------------- discovery


def dns_name(text):
    return b''.join(bytes([len(p)]) + p.encode() for p in text.split('.')) + b'\0'


def dns_query():
    # Top bit of the class asks for a unicast answer.
    return struct.pack('>6H', 0, 0, 1, 0, 0, 0) + dns_name(SERVICE) + struct.pack('>2H', 12, 0x8001)


def dns_records(data):
    """Yield (name labels, type, rdata, rdata offset); raises on bad packets."""

    def name(pos):
        labels, end, hops = [], None, 0
        while True:
            size = data[pos]
            if size >= 0xC0:
                end = pos + 2 if end is None else end
                pos = (size & 0x3F) << 8 | data[pos + 1]
                hops += 1
                if hops > 20:
                    raise ValueError('DNS name loop')
            elif size:
                labels.append(data[pos + 1 : pos + 1 + size].decode('utf-8', 'replace'))
                pos += 1 + size
            else:
                return labels, pos + 1 if end is None else end

    _, _, questions, *counts = struct.unpack_from('>6H', data)
    pos = 12
    for _ in range(questions):
        pos = name(pos)[1] + 4
    for _ in range(sum(counts)):
        labels, pos = name(pos)
        kind, _, _, size = struct.unpack_from('>2HIH', data, pos)
        pos += 10
        if pos + size > len(data):
            raise ValueError('Short DNS record')
        yield labels, kind, data[pos : pos + size]
        pos += size


def parse_answer(data, source, found):
    """Merge one mDNS packet into {instance: {'ip', 'port', 'info'}}."""
    suffix = [p.lower() for p in SERVICE.split('.')]
    try:
        records = list(dns_records(data))
    except (ValueError, IndexError, struct.error):
        return
    for labels, kind, rdata in records:
        if len(labels) < 2 or [p.lower() for p in labels[1:]] != suffix:
            continue
        item = found.setdefault(labels[0], {'ip': source})
        if kind == 33 and len(rdata) >= 6:
            item['port'] = struct.unpack_from('>H', rdata, 4)[0]
        elif kind == 16:
            pos = 0
            while pos < len(rdata):
                text = rdata[pos + 1 : pos + 1 + rdata[pos]]
                pos += 1 + rdata[pos]
                if text.startswith(b'n='):
                    try:
                        item['info'] = unb64(text[2:].decode())
                    except ValueError:
                        pass


def describe(info, token, name_key):
    """Return (device name or None, whether it scanned our QR code)."""
    if len(info) < 17:
        return None, False
    pos, name = 17, None
    if not info[0] & 0x10:
        if len(info) < 18:
            return None, False
        name = info[18 : 18 + info[17]].decode('utf-8', 'replace')
        pos = 18 + info[17]
    while pos + 2 <= len(info):
        kind, size = info[pos], info[pos + 1]
        value = info[pos + 2 : pos + 2 + size]
        pos += 2 + size
        if kind != 1:
            continue
        if value == token:
            return name, True
        if len(value) > 28:
            try:
                plain = AESGCM(name_key).decrypt(value[:12], value[12:], token)
            except InvalidTag:
                continue
            return plain.decode('utf-8', 'replace'), True
    return name, False


def extras(info):
    """List the (type, length) records after the name, for diagnosis."""
    pos, out = 17, []
    if not info[0] & 0x10 and len(info) > 17:
        pos = 18 + info[17]
    while pos + 2 <= len(info):
        out.append((info[pos], info[pos + 1]))
        pos += 2 + info[pos + 1]
    return out


def fresh(reported, mode, instance, item, token, name_key):
    """Describe a phone once per advertisement, (None, None) if nothing is new.

    A phone that is already visible keeps its instance name and only updates
    its endpoint info after the scan, so the info is part of the key.
    """
    if not {'port', 'info'} <= item.keys():
        return None, None
    state = (mode, instance, item['port'], item['info'])
    if state in reported:
        return None, None
    reported.add(state)
    return describe(item['info'], token, name_key)


def local_addresses():
    addresses = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    return sorted(a for a in addresses if not a.startswith(('127.', '169.254.'))) or ['0.0.0.0']


def open_sockets():
    """'simple' needs only a plain UDP socket; 'group' joins the mDNS group."""
    out = []
    for address in local_addresses():
        for mode in ('simple', 'group'):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
                if mode == 'group':
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(('', MDNS[1]))
                    sock.setsockopt(
                        socket.IPPROTO_IP,
                        socket.IP_ADD_MEMBERSHIP,
                        socket.inet_aton(MDNS[0]) + socket.inet_aton(address),
                    )
                else:
                    sock.bind((address, 0))
            except OSError as error:
                print(f'  {mode} discovery unavailable on {address}: {error}')
                sock.close()
                continue
            out.append((mode, sock))
    return out


def discover(seconds, key=b''):
    """Return [(name, ip, port)]; with a key, only the phone that scanned it."""
    token = hkdf(key, b'', b'advertisingContext', 16)
    name_key = hkdf(key, b'', b'encryptionKey', 16)
    sockets = open_sockets()
    found = {mode: {} for mode in ('simple', 'group')}
    reported, phones, settle = set(), {}, 0
    try:
        deadline, following = time.monotonic() + seconds, 0
        while time.monotonic() < deadline:
            now = time.monotonic()
            if phones and now >= settle:
                break
            if now >= following:
                following = now + 1
                for _, sock in sockets:
                    try:
                        sock.sendto(dns_query(), MDNS)
                    except OSError:
                        pass
            ready = select.select([s for _, s in sockets], [], [], 0.2)[0]
            for mode, sock in sockets:
                if sock not in ready:
                    continue
                try:
                    data, source = sock.recvfrom(9000)
                except OSError:
                    continue
                parse_answer(data, source[0], found[mode])
                for instance, item in found[mode].items():
                    name, match = fresh(reported, mode, instance, item, token, name_key)
                    if name is None and match is None:
                        continue
                    if key:
                        print(
                            f'  [{mode}] {name or "(hidden)"} {item["ip"]}:{item["port"]}'
                            + (' - scanned the code' if match else f' - no code, extra data {extras(item["info"])}')
                        )
                    if match or not key:
                        # Give other phones a moment to answer too.
                        settle = settle or time.monotonic() + 3
                        phones[item['ip'], item['port']] = name or '(hidden)'
    finally:
        for _, sock in sockets:
            sock.close()
    if not phones:
        raise QuickShareError('No phone found. Same Wi-Fi? Quick Share visible to everyone and its page open?')
    return [(name, *address) for address, name in phones.items()]


# --------------------------------------------------------------- Bluetooth


class PhoneNetwork:
    """Join the phone's network with the Windows Wi-Fi commands and go back to the old one."""

    PROFILE = 'Z30-QuickShare-temporary'

    def __init__(self):
        self.interface, self.before = self.current()
        self.used = False

    @staticmethod
    def netsh(*arguments):
        done = subprocess.run(['netsh', 'wlan', *arguments], capture_output=True)
        try:
            return done.returncode, done.stdout.decode()  # depends on the console it runs in
        except UnicodeDecodeError:
            return done.returncode, done.stdout.decode('oem', 'replace')

    @classmethod
    def current(cls):
        """Return (interface, profile in use or None)."""
        text = cls.netsh('show', 'interfaces')[1]
        name = re.search(r'^\s*(?:Name|名称)\s*:\s*(.+?)\s*$', text, re.M)
        if not name:
            raise QuickShareError('This PC has no Wi-Fi adapter that is switched on')
        profile = re.search(r'^\s*(?:Profile|配置文件)\s*:\s*(.+?)\s*$', text, re.M)
        if not profile and re.search(r'^\s*(?:AP )?BSSID\s*:', text, re.M):
            raise QuickShareError('Could not tell which Wi-Fi to go back to')
        return name[1], profile[1] if profile else None

    @classmethod
    def profile(cls, ssid, password):
        return f"""<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1"><name>{cls.PROFILE}</name>
<SSIDConfig><SSID><hex>{ssid.encode().hex().upper()}</hex><name>{escape(ssid)}</name></SSID><nonBroadcast>true</nonBroadcast></SSIDConfig>
<connectionType>ESS</connectionType><connectionMode>manual</connectionMode>
<MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>
<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>{escape(password)}</keyMaterial></sharedKey></security></MSM>
</WLANProfile>"""

    def join(self, ssid, password, gateway):
        """Return this PC's address in the phone's network."""
        folder = Path(tempfile.mkdtemp(prefix='quickshare-'))
        file = folder / 'network.xml'
        try:
            file.write_text(self.profile(ssid, password), encoding='utf-8')
            code, text = self.netsh('add', 'profile', f'filename={file}', f'interface={self.interface}', 'user=current')
        finally:
            file.unlink(missing_ok=True)
            folder.rmdir()
        if code:
            raise QuickShareError('Windows refused the network: ' + text.strip())
        self.used = True
        prefix = gateway.rpartition('.')[0] + '.'
        deadline, following = time.monotonic() + JOIN_SECONDS, 0
        while time.monotonic() < deadline:
            address = next((a for a in local_addresses() if a.startswith(prefix)), None)
            if address:
                return address
            if time.monotonic() >= following and self.current_profile() != self.PROFILE:
                self.netsh('connect', f'name={self.PROFILE}', f'interface={self.interface}')
                following = time.monotonic() + 4
            time.sleep(0.3)
        raise QuickShareError(f'not joined within {JOIN_SECONDS} s')

    def current_profile(self):
        try:
            return self.current()[1]
        except QuickShareError:
            return None  # between two networks

    def leave(self):
        """Forget the phone's network and go back; safe to call when nothing was joined."""
        if not self.used:
            return
        self.netsh('delete', 'profile', f'name={self.PROFILE}', f'interface={self.interface}')
        if not self.before:
            return
        for _ in range(5):
            self.netsh('connect', f'name={self.before}', f'interface={self.interface}')
            for _ in range(10):
                time.sleep(0.5)
                if self.current_profile() == self.before:
                    print(f'Back on the Wi-Fi {self.before}')
                    return
        print(f'Could not go back to the Wi-Fi {self.before}, please connect by hand', file=sys.stderr)


def bluetooth_name(text):
    """Return the endpoint info that a phone ready to receive puts in its Bluetooth name, or None."""
    try:
        raw = unb64(text)
    except ValueError:
        return None
    # version and strategy, endpoint id (4), service hash (3), flags, reserved (6), info length, info
    if len(raw) < 16 or raw[0] >> 5 != 1 or raw[5:8] != hashlib.sha256(SERVICE_ID).digest()[:3]:
        return None
    return raw[16 : 16 + raw[15]]


def service_uuid():
    return uuid.UUID(bytes=hashlib.md5(SERVICE_ID).digest(), version=3)


class QuerySet(ctypes.Structure):  # WSAQUERYSETW
    _fields_ = [
        ('size', ctypes.c_uint32),
        ('name', ctypes.c_wchar_p),
        ('service', ctypes.c_void_p),
        ('version', ctypes.c_void_p),
        ('comment', ctypes.c_wchar_p),
        ('space', ctypes.c_uint32),
        ('provider', ctypes.c_void_p),
        ('context', ctypes.c_wchar_p),
        ('protocols', ctypes.c_uint32),
        ('protocol', ctypes.c_void_p),
        ('query', ctypes.c_wchar_p),
        ('addresses', ctypes.c_uint32),
        ('address', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('blob', ctypes.c_void_p),
    ]


class AddressInfo(ctypes.Structure):  # CSADDR_INFO
    _fields_ = [
        ('local', ctypes.c_void_p),
        ('local_size', ctypes.c_int),
        ('remote', ctypes.c_void_p),
        ('remote_size', ctypes.c_int),
        ('type', ctypes.c_int),
        ('protocol', ctypes.c_int),
    ]


def bluetooth_devices():
    """One inquiry (about 10 s) by Windows; returns [(name, address)]."""
    winsock = ctypes.WinDLL('ws2_32', use_last_error=True)
    winsock.WSALookupServiceNextW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    winsock.WSALookupServiceEnd.argtypes = [ctypes.c_void_p]
    query = QuerySet(size=ctypes.sizeof(QuerySet), space=16)  # NS_BTH
    lookup, out = ctypes.c_void_p(), []
    # LUP_CONTAINERS | LUP_RETURN_NAME | LUP_RETURN_ADDR | LUP_FLUSHCACHE
    flags = 0x2 | 0x10 | 0x100 | 0x1000
    if winsock.WSALookupServiceBeginW(ctypes.byref(query), flags, ctypes.byref(lookup)):
        error = winsock.WSAGetLastError()
        if error == 10108:  # WSASERVICE_NOT_FOUND: nothing in range
            return out
        raise QuickShareError(f'Bluetooth search failed (Windows error {error}). Is Bluetooth on?')
    try:
        while True:
            buffer, size = ctypes.create_string_buffer(8192), ctypes.c_uint32(8192)
            if winsock.WSALookupServiceNextW(lookup, flags, ctypes.byref(size), buffer):
                error = winsock.WSAGetLastError()
                if error != 10110:  # WSA_E_NO_MORE
                    raise QuickShareError(f'Bluetooth search failed (Windows error {error})')
                return out
            item = QuerySet.from_buffer(buffer)
            if item.addresses:
                remote = AddressInfo.from_address(item.address).remote
                out.append((item.name or '', struct.unpack('<Q', ctypes.string_at(remote + 2, 8))[0]))
    finally:
        winsock.WSALookupServiceEnd(lookup)


def ble_phone(text):
    """Decode one Quick Share advertisement; returns (endpoint id, info, address or 0) or None.

    The long form is read from the phone; the short one ("fast") fits into the advert itself and
    has no Bluetooth address.
    """
    raw = bytes.fromhex(text)
    if not raw or raw[0] >> 5 != 2:
        return None
    fast = bool(raw[0] & 2)
    if not fast and raw[1:4] != hashlib.sha256(SERVICE_ID).digest()[:3]:
        return None
    start = 2 if fast else 8
    size = raw[1] if fast and len(raw) > 1 else int.from_bytes(raw[4:8], 'big')
    data = raw[start : start + size]
    pos = 1 if fast else 4  # version and strategy, then the service hash
    if len(data) != size or len(data) < pos + 5 or data[0] >> 5 != 1:
        return None
    end = pos + 5 + data[pos + 4]
    if len(data) < end:
        return None
    address = 0 if fast else int.from_bytes(data[end : end + 6], 'big')
    return data[pos : pos + 4].decode('ascii', 'replace'), data[pos + 5 : end], address


def build_ble_helper(source='quickshare_ble.cs', parts=('Devices', 'Foundation', 'Storage')):
    """Compile a helper next to this file with the C# compiler that is part of Windows."""
    windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    framework = windows / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319'
    references = [windows / 'System32' / 'WinMetadata' / f'Windows.{n}.winmd' for n in parts]
    references += [
        framework / f'System.Runtime{n}.dll' for n in ('', '.WindowsRuntime', '.InteropServices.WindowsRuntime')
    ]
    program = Path(tempfile.mkdtemp(prefix='quickshare-')) / Path(source).with_suffix('.exe').name
    done = subprocess.run(
        [
            str(framework / 'csc.exe'),
            '/nologo',
            '/platform:x64',
            f'/out:{program}',
            *(f'/r:{r}' for r in references),
            str(Path(__file__).with_name(source)),
        ],
        capture_output=True,
        text=True,
        errors='replace',
    )
    if done.returncode:
        raise QuickShareError('Could not build the Bluetooth LE helper: ' + done.stdout.strip())
    return program


def ble_lines(program, seconds=15):
    """Yield the helper's lines as they come, None while it is silent; stops it when no longer read."""
    process = subprocess.Popen([str(program), str(seconds)], stdout=subprocess.PIPE, text=True, errors='replace')
    lines = queue.Queue()

    def read():
        for line in process.stdout:
            lines.put(line.rstrip())
        lines.put('')

    threading.Thread(target=read, daemon=True).start()
    try:
        while True:
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                line = None
            if line == '':
                return
            yield line
    finally:
        process.kill()
        process.wait()


def discover_bluetooth(seconds, search=bluetooth_devices, ble=None):
    """Return [(name, address)] of phones ready to receive, from Bluetooth LE and from device names."""
    if ble is None:
        program = build_ble_helper()
        ble = lambda: ble_lines(program)
    shown, deadline = set(), time.monotonic() + seconds

    def show(text):
        if text not in shown:
            shown.add(text)
            print('  ' + text)

    while True:
        ready, settle = {}, None
        for line in ble():
            if settle and time.monotonic() >= settle:
                break
            if line is None:
                continue
            kind, *rest = line.split(' ')
            if kind == 'NOTE':
                show(line[5:])
            if kind not in ('ADV', 'GATT') or len(rest) != 3:
                continue
            try:
                phone = ble_phone(rest[2])
            except ValueError:
                phone = None
            if phone is None:
                show(f'{kind} {rest[2]}')
                continue
            endpoint, info, address = phone
            name = describe(info, b'', bytes(16))[0] or '(hidden)'
            show(f'{kind} {endpoint}: {name}, Bluetooth address {"given" if address else "not given"}')
            if address:
                ready[address] = name
                settle = settle or time.monotonic() + SETTLE_SECONDS
        if ready:
            return [(name, address) for address, name in ready.items()]
        # Slow and so far never needed: phones that show themselves in classic Bluetooth.
        for name, address in search():
            info = bluetooth_name(name)
            if info is not None:
                ready[address] = describe(info, b'', bytes(16))[0] or '(hidden)'
        if ready:
            return [(name, address) for address, name in ready.items()]
        if time.monotonic() >= deadline:
            raise QuickShareError('No phone gave its Bluetooth address. Quick Share page open and visible to everyone?')


def address_text(address):
    return ':'.join(f'{address >> shift & 0xFF:02X}' for shift in range(40, -1, -8))


def open_rfcomm(address):
    """Open the Quick Share service; Windows looks its channel up on the phone. Returns (socket, error)."""
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    target = struct.pack('<HQ16sI', socket.AF_BLUETOOTH, address, service_uuid().bytes_le, 0)  # SOCKADDR_BTH
    winsock = ctypes.WinDLL('ws2_32')
    winsock.connect.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    if not winsock.connect(sock.fileno(), target, len(target)):
        return sock, 0
    error = winsock.WSAGetLastError()
    sock.close()
    return None, error


def connect_bluetooth(address, attempts=5, attempt=open_rfcomm, pause=1.5):
    """The same phone gave 10022, 10051 and success within a minute, so one failure means little."""
    for number in range(1, attempts + 1):
        sock, error = attempt(address)
        if sock is not None:
            return sock
        print(f'  Attempt {number} of {attempts} failed (Windows error {error})')
        if number < attempts:
            time.sleep(pause)
    raise QuickShareError('Bluetooth connection failed. Quick Share page still open on the phone?')


def choose(phones, wanted=None, ask=input):
    if wanted:
        phones = [p for p in phones if p[0] == wanted]
        if len(phones) != 1:
            raise QuickShareError(f'{len(phones)} phones are called {wanted}')
        return phones[0]
    for index, (name, address, *_) in enumerate(phones, 1):
        print(f'  {index}. {name}  {address if isinstance(address, str) else address_text(address)}')
    while True:
        answer = ask('Send to number (Enter to cancel): ').strip()
        if not answer:
            raise QuickShareError('Cancelled')
        if answer.isdecimal() and 1 <= int(answer) <= len(phones):
            return phones[int(answer) - 1]


def qr_parameter(private):
    point = private.public_key().public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
    return b'\0\0' + point


def qr_matrix(data):
    """QR version 5-L, byte mode, mask 0: one block, up to 106 bytes.

    The Quick Share address is always 84 bytes, so no other size is needed.
    """
    size, capacity, checks = 37, 108, 26
    if len(data) > capacity - 2:
        raise ValueError('Too long for this QR size')
    bits = f'0100{len(data):08b}' + ''.join(f'{b:08b}' for b in data) + '0000'
    words = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    words += [(0xEC, 0x11)[i % 2] for i in range(capacity - len(words))]

    power, value = [], 1
    for _ in range(255):
        power.append(value)
        value = value << 1 ^ (0x11D if value & 0x80 else 0)
    log = {v: i for i, v in enumerate(power)}

    def times(a, b):
        return power[(log[a] + log[b]) % 255] if a and b else 0

    generator = [1]
    for i in range(checks):
        generator = [a ^ times(b, power[i]) for a, b in zip(generator + [0], [0] + generator, strict=True)]
    rest = words + [0] * checks
    for i in range(capacity):
        factor = rest[i]
        for j, g in enumerate(generator):
            rest[i + j] ^= times(g, factor)
    words += rest[capacity:]

    grid = [[None] * size for _ in range(size)]
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < size and 0 <= left + c < size:
                    ring = max(abs(r - 3), abs(c - 3))
                    grid[top + r][left + c] = int(ring not in (2, 4))
    for r in range(-2, 3):
        for c in range(-2, 3):
            grid[30 + r][30 + c] = int(max(abs(r), abs(c)) != 1)
    for i in range(8, size - 8):
        grid[6][i] = grid[i][6] = 1 - i % 2
    form = 0b111011111000100  # level L, mask 0
    for i in range(15):
        bit = form >> i & 1
        grid[i if i < 6 else i + 1 if i < 8 else size - 15 + i][8] = bit
        grid[8][size - 1 - i if i < 8 else 7 if i == 8 else 14 - i] = bit
    grid[size - 8][8] = 1

    stream = iter(''.join(f'{w:08b}' for w in words))
    column, up = size - 1, True
    while column > 0:
        if column == 6:
            column -= 1
        for r in range(size - 1, -1, -1) if up else range(size):
            for c in (column, column - 1):
                if grid[r][c] is None:
                    grid[r][c] = int(next(stream, '0')) ^ int((r + c) % 2 == 0)
        column, up = column - 2, not up
    return grid


def show_qr(url):
    grid = qr_matrix(url.encode())
    side = len(grid) + 8
    path = ''.join(f'M{c + 4} {r + 4}h1v1h-1z' for r, row in enumerate(grid) for c, dark in enumerate(row) if dark)
    page = Path(tempfile.mkdtemp(prefix='quickshare-')) / 'code.html'
    page.write_text(
        '<!doctype html><title>Quick Share</title><body style="margin:0;background:#fff;text-align:center">'
        f'<svg viewBox="0 0 {side} {side}" style="height:95vh" shape-rendering="crispEdges">'
        f'<path d="{path}"/></svg>',
        encoding='utf-8',
    )
    webbrowser.open(page.as_uri())
    return page


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('file', type=Path)
    parser.add_argument('--name', default='Z30', help='name shown on the phone')
    parser.add_argument('--seconds', type=int, default=60, help='how long to look for the phone')
    parser.add_argument('--to', metavar='NAME', help='send to this phone without asking')
    parser.add_argument('--qr', action='store_true', help='show a code to scan instead of a list')
    parser.add_argument('--bluetooth', action='store_true', help='find and reach the phone over Bluetooth')
    trial = parser.add_mutually_exclusive_group()
    trial.add_argument('--ask-hotspot', action='store_true', help='show which network the phone offers')
    trial.add_argument('--offer-hotspot', action='store_true', help="offer the camera's hotspot Z30-TEST")
    trial.add_argument(
        '--join', action='store_true', help='send over a network that the phone opens (with --bluetooth)'
    )
    args = parser.parse_args()
    if args.join and not args.bluetooth:
        parser.error('--join needs --bluetooth')
    if not args.file.is_file():
        parser.error(f'No such file: {args.file}')
    if args.bluetooth and (args.qr or sys.platform != 'win32'):
        parser.error('--bluetooth needs Windows and does not work with --qr')
    if (args.ask_hotspot or args.join) and args.file.stat().st_size < UPGRADE_SIZE:
        parser.error(f'a network is only offered for a file of at least {UPGRADE_SIZE} bytes')
    private = ec.generate_private_key(ec.SECP256R1()) if args.qr else None
    network = None
    try:
        network = PhoneNetwork() if args.join else None
        if private:
            key = qr_parameter(private)
            image = show_qr('https://quickshare.google/qrcode#key=' + b64(key))
            print(f'Scan the code with the phone camera: {image}')
            name, *address = discover(args.seconds, key)[0]
        else:
            print('Looking for phones ...')
            found = discover_bluetooth(args.seconds) if args.bluetooth else discover(args.seconds)
            name, *address = choose(found, args.to)
        print(f'Connecting to {name}')
        with (
            connect_bluetooth(*address) if args.bluetooth else socket.create_connection(tuple(address), timeout=10)
        ) as sock:
            sock.settimeout(60)
            send_file(
                sock,
                args.file,
                args.name,
                private,
                ask_hotspot=args.ask_hotspot,
                offer_hotspot=args.offer_hotspot,
                medium=BLUETOOTH if args.bluetooth else WIFI_LAN,
                network=network,
            )
    except (QuickShareError, OSError, EOFError) as error:
        print(f'Failed: {error}', file=sys.stderr)
        return 1
    finally:
        if network:
            network.leave()
    return 0


if __name__ == '__main__':
    sys.exit(main())
