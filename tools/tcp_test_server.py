# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""PC side of the modules/tcp_test camera trial: check 4096 bytes and answer them."""

import argparse
import socket
import struct
import zlib

EXPECTED = bytes((i * 7 + (i >> 8)) & 0xFF for i in range(4096))


def serve_one(connection):
    """Return a one-line result for this connection."""
    connection.settimeout(15)
    data = b''
    try:
        while len(data) < len(EXPECTED):
            part = connection.recv(len(EXPECTED) - len(data))
            if not part:
                return f'closed after {len(data)} of {len(EXPECTED)} bytes'
            data += part
        connection.sendall(b'WLTCPOK1' + struct.pack('<I', zlib.crc32(data)))
        try:
            connection.recv(1)  # wait for the camera to close
        except TimeoutError:
            pass
    except OSError as error:
        return f'failed after {len(data)} bytes: {error}'
    if data != EXPECTED:
        wrong = next(i for i, (a, b) in enumerate(zip(data, EXPECTED, strict=True)) if a != b)
        return f'4096 bytes arrived but differ from byte {wrong}: {data[wrong : wrong + 16].hex()}'
    return 'OK: all 4096 bytes are right, answer sent'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=5055)
    args = parser.parse_args()
    with socket.create_server(('', args.port)) as server:
        server.settimeout(1)  # so Ctrl+C works on Windows
        print(f'Waiting for the camera on port {args.port} (Ctrl+C to stop)', flush=True)
        try:
            while True:
                try:
                    connection, address = server.accept()
                except TimeoutError:
                    continue
                with connection:
                    print(f'{address[0]}: connected', flush=True)
                    print(f'{address[0]}: {serve_one(connection)}', flush=True)
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
