# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare stock Z30 C 1.20 wireless components with Z fc C 1.81 (D36), offline.

Print JSON only. With --zfc-eg, also compare every network-core byte directly.
No camera access, radio operations, firmware output or code execution on either target.
"""

import argparse
import binascii
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from z30_extensions.container import CONTAINER_SIZE, extract_eg
from z30_extensions.platform.z30_120 import BASE, StockImage, sha256

# GATE_B1_PREP_ZFC_ALIGN and STAGE_D13B_ZFC_SOFT_REBOOT use EG without its final CRC16.
ZFC_SIZE = 0x2166378
ZFC_SHA256 = '40ff6006c793108cedf0010d25c39d6156e4dfae5494edd1a0a7deeceb6ea693'
ZFC_NET_SHA256 = 'edf92463bb60999ec5acb7d0540927bba7d80e573a145d4af9ba606d25f6424d'
Z30_LOADER, ZFC_LOADER = 0x10396A44, 0x10395A98
NET_BASE, NET_SIZE = 0xC1000000, 0x204A00
DATE_OFFSET, ZFC_DATE = 0xD6A84, 'Dec  8 2022'

# Hashes measured on the above Z fc EG at the network loader's actual (length, pointer)
# descriptors. Earlier Gate B0-2C table windows start 128 bytes later. D36's SoftAP
# analysis window starts at the descriptor pointer but extends 128 bytes past its end.
COMPONENTS = {
    'station': (0xC46FC, 'c1fb99067b0070cb45238099596a53568dcbbc3612bce67fc9ba45c55930023e'),
    'softap': (0xC4704, '3cca3516131a12472fe940ea4b0417720b645b38c49b46e7818a921677fec93b'),
    'nvram': (0xC4724, '1b1b13a6837b1f808ea55ec79339988b2a3846a5dcffd330ef629b29303685d0'),
}


def _network(eg, loader):
    length_word, source, destination = struct.unpack_from('<3I', eg, loader - BASE)
    if (
        destination != NET_BASE
        or length_word != source + NET_SIZE
        or not BASE <= source < length_word <= BASE + len(eg) - 4
    ):
        raise ValueError('Unexpected network image mapping')
    if struct.unpack_from('<I', eg, length_word - BASE)[0] != NET_SIZE:
        raise ValueError('Unexpected network image length')
    return eg[source - BASE : length_word - BASE]


def _reference(eg):
    if len(eg) == ZFC_SIZE + 2 and binascii.crc_hqx(eg, 0) == 0:
        eg = eg[:-2]
    if len(eg) != ZFC_SIZE or sha256(eg) != ZFC_SHA256:
        raise ValueError('Expected the original Z fc C 1.81 EG from the D36 baseline')
    net = _network(eg, ZFC_LOADER)
    if sha256(net) != ZFC_NET_SHA256:
        raise ValueError('Z fc network image disagrees with the D36 fingerprint')
    return net


def _components(network):
    result = {}
    for name, (descriptor, expected) in COMPONENTS.items():
        size, address = struct.unpack_from('<2I', network, descriptor)
        start = address - NET_BASE
        if not size or not 0 <= start < start + size <= len(network):
            raise ValueError(f'Invalid {name} descriptor')
        block = network[start : start + size]
        digest = sha256(block)
        record = dict(network_offset=hex(start), bytes=size, sha256=digest, matches_zfc=digest == expected)
        if name != 'nvram':
            banners = re.findall(rb'43455c0-roml/[!-~]+ Version: ([ -~]+?) CRC: ([0-9a-f]{8})', block)
            if len(banners) != 1:
                raise ValueError(f'Expected one BCM43455c0 banner in {name}')
            version, crc = banners[0]
            record.update(version=version.decode('ascii'), banner_crc=crc.decode('ascii'))
        result[name] = record
    return result


def inspect(eg, zfc_eg=None):
    network = _network(StockImage(eg).data, Z30_LOADER)
    end = DATE_OFFSET + len(ZFC_DATE)
    date = network[DATE_OFFSET:end].decode('ascii')
    # Compare to the published full-image digest with only the known build-date field
    # accounted for. Do not infer equivalence from the version banners alone.
    digest = hashlib.sha256(memoryview(network)[:DATE_OFFSET])
    digest.update(ZFC_DATE.encode('ascii'))
    digest.update(memoryview(network)[end:])
    core = dict(
        bytes=NET_SIZE,
        sha256=sha256(network),
        zfc_sha256=ZFC_NET_SHA256,
        build_date_offset=hex(DATE_OFFSET),
        build_date=date,
        zfc_build_date=ZFC_DATE,
        matches_outside_build_date=digest.hexdigest() == ZFC_NET_SHA256,
    )
    if zfc_eg is not None:
        reference = _reference(zfc_eg)
        core['different_bytes'] = sum(a != b for a, b in zip(network, reference, strict=True))
        core['different_bytes_outside_build_date'] = core['different_bytes'] - sum(
            a != b for a, b in zip(network[DATE_OFFSET:end], reference[DATE_OFFSET:end], strict=True)
        )
    return dict(
        comparison='direct and D36 SHA-256' if zfc_eg is not None else 'D36 SHA-256',
        network_core=core,
        components=_components(network),
        limitations=[
            'Embedded stock images only. Main CPU entry points and runtime memory ownership are model-specific.',
            'No verification of fitted radio, live driver state, AWDL RX/TX or Apple receiver compatibility.',
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path, help='Stock Z_30_0120.bin or its original EG module')
    parser.add_argument('--zfc-eg', type=Path, help='Optional stock eg1985_018100.bi, with or without the CRC16')
    args = parser.parse_args()
    try:
        source = args.source.read_bytes()
        eg = extract_eg(source) if len(source) == CONTAINER_SIZE else source
        report = inspect(eg, args.zfc_eg.read_bytes() if args.zfc_eg else None)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
