# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the network core's Bluetooth LE state the TCP trial saved: A:\\Z30\\L1DUMP.BIN, one of the names
the installed USB reader knows (kit-tcp-test8a: A:\\Z30\\TCPTEST.LOG, only with a card reader).

  python tools/z30_ptp_xfer.py pull --file l1-dump --out build/ble-dump.bin
  python tools/read_ble_dump.py build/ble-dump.bin

Prints the known fields of each copy, then every byte that differs between stock's advertisement
(copy 0) and ours (copy 2). After "Quick Share trial" the same file holds the events of that trial
instead, and this prints them one per line."""

import struct
import sys
from pathlib import Path

REGIONS = ((0xC1367400, 320), (0xC136F9C0, 576), (0xC1372180, 576), (0xC1370FC0, 64))
NAMES = ('stock', 'stock renamed', 'ours', 'ours, Quick Share data')
FIELDS = (
    ('LE requests waiting', 0xC1367460, 128),
    ('advertising flags', 0xC136FB18, 2),
    ('chip: parameters', 0xC13721C4, 16),
    ('chip: advert', 0xC13721E0, 32),
    ('chip: scan response', 0xC1372220, 32),
    ('chip: enable', 0xC1372240, 16),
    ('chip: random address', 0xC1372294, 6),
    ('chip: last event', 0xC1372340, 24),
)
EVENTS = {
    0x4000 + i: name
    for i, name in enumerate(
        (
            'access complete',
            'PIN wanted',
            'confirmation wanted',
            'passkey wanted',
            'passkey shown',
            'inquiry: device',
            'inquiry: end',
            'remote name',
            'signal strength',
            'power change',
            'link up',
            'link down',
            'service lookup',
            'pairing complete',
            'device list changed',
        )
    )
}
EVENTS |= {
    0x4100 + i: f'serial port: {name}'
    for i, name in enumerate(('connected', 'disconnected', 'read', 'write', 'modem', 'request'))
}
EVENTS |= {
    0x700D: 'Wi-Fi: join taken (0)',
    0x700E: 'Wi-Fi: left',
    0x700F: 'Wi-Fi: address taken (0)',
    0x900A: 'Wi-Fi: network lost',
    0x900B: 'Wi-Fi: DHCP address',
    0x900C: 'Wi-Fi: made-up address',
    0x900D: 'Wi-Fi: no address',
    0x900E: 'Wi-Fi: join ended (0 good)',
}
EVENTS |= {0x9000 + i: 'Wi-Fi: event' for i in range(10)}
EVENTS |= {
    0: 'radio on',
    1: 'radio off',
    2: 'Bluetooth on',
    3: 'Bluetooth off',
    0x1100: 'open: result',
    0x1102: 'close: result',
    0x2002: 'advert: address',
    0x2003: 'advert: power',
    0x2007: 'advert: data',
    0x2008: 'advert: scan answer',
    0x2009: 'advert: parameters',
    0x200A: 'advert: start',
    0x200B: 'advert: stop',
    0x5001: 'advert on air',
    0x5002: 'advert stopped',
    0xF000: 'lookup in the core: pointer, size',
    0xF001: 'open: try, taken (2)',
    0xF002: 'photo: number (0 newest), size',
    # Quick Share. Steps 1-12: request, key, key answer, encrypted, paired, picture announced, network asked
    # for, joined (1 yes), introduced there, first connection left, picture from this byte on, all sent;
    # 1xx a frame of kind xx (value 1: message, 2: file), 2xx a complete message of kind xx, its size.
    0xF100: 'step',
    0xF101: 'in: frames before, size',
    0xF102: 'out: number, size',
    0xF103: 'failed: number, frames in',
    0xF104: 'network: event, medium',
    0xF105: 'the phone answered (1 yes, 2 no)',
    0xF106: 'seed: different of 128',
    0xF107: 'no answer to request',
    0xF108: 'offer: MHz, port',
    0xF109: 'network step',
    0xF10A: 'core forgets old addresses (1)',
    0xF10B: 'forgot: times, last (0 one)',
}
# F109: what the step came to.
NETWORK = {
    1: 'Wi-Fi on (1)',
    2: 'join failed',
    3: 'joined (1)',
    4: 'address asked for (0)',
    5: 'address (1 yes)',
    6: 'socket',
    7: 'socket times refused',
    8: 'connected (0)',
    9: 'connect error',
}
COPY = 16 + sum(size for _, size in REGIONS)


def copies(data):
    """{number: (clock, on air, {address: byte})}"""
    found = {}
    for at in range(0, len(data) - COPY + 1, COPY):
        magic, number, clock, on_air = struct.unpack_from('<4I', data, at)
        if magic != 0x31454C42:
            continue
        memory, at = {}, at + 16
        for address, size in REGIONS:
            memory.update(zip(range(address, address + size), data[at : at + size]))
            at += size
        found[number] = clock, on_air, memory
    return found


def events(data):
    """[(ms, event, two values)] of a connection trial, and where its own service lookup was."""
    magic, count, query, _ = struct.unpack_from('<4I', data)
    if magic != 0x31435442:
        return None, 0
    return list(struct.iter_unpack('<4I', data[16 : 16 + 16 * count])), query


def main(path):
    data = Path(path).read_bytes()
    log, query = events(data)
    if log is not None:
        print(f'our lookup at {query:#x}')
        for clock, event, a, b in log:
            print(
                f'{(clock - log[0][0] & 0xFFFFFFFF) / 1000:8.2f} s  {event:04X} {f"network: {NETWORK[a]}" if event == 0xF109 else EVENTS.get(event, "?"):34} {a:08X} {b:08X}'
            )
        return 0
    found = copies(data)
    for number, (clock, on_air, memory) in sorted(found.items()):
        print(f'== {NAMES[number]}: {clock} ms, start event {on_air}')
        for name, address, size in FIELDS:
            print(f'  {name:20} {bytes(memory[a] for a in range(address, address + size)).hex(" ")}')
    if 0 in found and 2 in found:
        print('== differences, stock -> ours')
        for address in found[0][2]:
            a, b = found[0][2][address], found[2][2][address]
            if a != b:
                print(f'  {address:#x} {a:02x} -> {b:02x}')
    return 0 if found else 'No copies in this file'


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
