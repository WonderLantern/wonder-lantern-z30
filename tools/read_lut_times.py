"""Read the Photo LUT segment times of the last 8 photos over USB (ReadMem 0x9FF1, needs Z30/WL.DEV).

It also prints the encode timeline of the last 4 shots (features/photo/encode_timing.py): each
effect's time on each image of the shot (main, previews), with the start offset in the shot,
so the gaps show the stock work in between (mostly the JPEG encoder). The date stamp and the
stock work after the last image (encoding it, writing the card) are not in the timeline.

The LUT hook keeps, for each of the last 8 main images (previews excluded), the total time and
its segments (photo_lut.ST_HIST). The camera does not shoot while USB is connected: shoot with
USB unplugged, then plug in and run this; the times stay in RAM until the camera powers off.
The state sits at [menu block] + state_offset; the menu block pointer is photo_lut.MENU_BLOCK_CELL.

Usage:
  python tools/read_lut_times.py                       (state_offset from a 'full' card build)
  python tools/read_lut_times.py --presets full other  (the presets the WL.PATCH was built with)
  python tools/read_lut_times.py --state-offset 238032 (skip the build)
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
from z30_extensions.features.photo import encode_timing as et, photo_lut as pl

STATE_BYTES = pl.ST_HIST + pl.HIST_ENTRIES * pl.HIST_ENTRY_BYTES


def state_offset(source, presets):
    """The LUT state's offset in the menu block, from an in-memory card build (nothing is written)."""
    from z30_extensions import card
    from z30_extensions.container import extract_eg
    stock = extract_eg(Path(source).read_bytes())
    preset = presets[0] if len(presets) == 1 else presets
    _, report = card.build_card(stock, preset, card.build_resident(stock))
    control = report['features'].get('photo_lut_control')
    if not control:
        raise SystemExit(f'Photo LUT is not in the {" ".join(presets)} build')
    return control['state_offset']


def read(dev, addr, size):
    code, data = dev.run(0x9FF1, (addr, size))
    if code != 0x2001:
        raise SystemExit(f'ReadMem {addr:#x} failed: {code:#x} (WL.DEV on the card?)')
    return bytes(data)


def menu_base(dev):
    base = struct.unpack('<I', read(dev, pl.MENU_BLOCK_CELL, 4))[0]
    if not base:
        raise SystemExit('Menu block not allocated yet')
    return base


def history(dev, offset):
    """(photos so far, entries oldest first, ST_PEER) from the LUT state."""
    state = read(dev, menu_base(dev) + offset, STATE_BYTES)
    count = struct.unpack_from('<I', state, pl.ST_COUNT)[0]
    entries = [struct.unpack_from('<8I', state, pl.ST_HIST + k * pl.HIST_ENTRY_BYTES)
               for k in range(pl.HIST_ENTRIES)]
    # Unused entries are zero; a count outside the last 8 photos is stale or garbage.
    entries = sorted(e for e in entries if 0 < e[0] <= count and count - e[0] < pl.HIST_ENTRIES)
    return count, entries, struct.unpack_from('<I', state, pl.ST_PEER)[0]


def line(entry):
    n, size, mode, total, load, pre, kernel, post = entry
    strength, shift, slot, peer = mode & 0xFF, (mode >> 8) & 0xFF, (mode >> 16) & 0xFF, mode >> 24
    return (f"#{n:<3} LUT {slot:<2} {size & 0xFFFF}x{size >> 16} {(4 - strength) * 25:>3}% "
            f"table/{1 << (2 * shift)}: total {total:>5} ms = load {load} + pre-cache {pre} "
            f"+ kernel {kernel} + post-cache {post}; worker {peer} strips")


def timeline(dev, offset):
    """encode_timing.parse() of the timeline block after the LUT state."""
    return et.parse(read(dev, menu_base(dev) + offset + et.TL_OFFSET, et.TL_BYTES))


def shot_lines(shots):
    out = []
    for k, (_, entries) in enumerate(shots, 1):
        end = max(off + ms for _, _, off, ms in entries)
        per = {}
        for _, effect, _, ms in entries:
            per[effect] = per.get(effect, 0) + ms
        busy = sum(per.values())
        out.append(f'Shot {k}: {end} ms from the first effect to the last one done, effects {busy} ms '
                   f'({", ".join(f"{et.EFFECTS[e]} {ms}" for e, ms in sorted(per.items()))}), '
                   f'stock work in between {end - busy} ms')
        for site, effect, off, ms in entries:
            name = et.SITES[site] if site < len(et.SITES) else 'other'
            out.append(f'  +{off:>5} ms  {name:<13} {et.EFFECTS[effect]:<11} {ms:>5} ms')
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--presets', nargs='+', default=['full'])
    parser.add_argument('--source', default=str(ROOT / 'Z_30_0120.bin'))
    parser.add_argument('--state-offset', type=lambda v: int(v, 0))
    args = parser.parse_args()
    offset = args.state_offset if args.state_offset is not None else state_offset(args.source, args.presets)
    print(f'state_offset {offset} ({offset:#x})')
    import ptp_wpd
    dev = ptp_wpd.Camera()
    count, entries, peer_word = history(dev, offset)
    if not entries:
        print('No photo through the LUT yet')
    for entry in entries:
        print(line(entry))
    if peer_word >> 31:
        print(f'Last photo: the worker task timed out ({peer_word & 0xFFFF} strips done)')
    if (peer_word >> 30) & 1:
        print('Last photo: the hook itself ran on core 1 (same core as the worker)')
    if count > len(entries):
        print(f'({count} photos so far; the last {len(entries)} shown)')
    shots = timeline(dev, offset)
    print()
    print('Encode timeline (last 4 shots, oldest first):' if shots else 'No encode timeline yet')
    for text in shot_lines(shots):
        print(text)


if __name__ == '__main__':
    main()
