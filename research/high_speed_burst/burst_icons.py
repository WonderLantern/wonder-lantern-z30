# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Export the production icons for lab inspection."""

from z30_extensions.features.photo.burst_icons import icon, mask, png


def export(folder):
    folder.mkdir(exist_ok=True, parents=True)
    preview = bytearray()
    for width in (72, 64):
        pair = []
        for name in ('C20', 'C30'):
            (folder / f'{name}-{width}.png').write_bytes(icon(name, width))
            pair.append(mask(name, width))
        for y in range(-4, width // 2 + 4):
            row = bytearray()
            for data in pair:
                pad = bytes((80 - width) // 2)
                row += pad + (data[y * width : (y + 1) * width] if 0 <= y < width // 2 else bytes(width)) + pad
            preview += b''.join(bytes([v]) * 4 for v in row) * 4
    (folder / 'preview.png').write_bytes(png(640, len(preview) // 640, preview))


if __name__ == '__main__':
    from pathlib import Path
    import sys

    export(Path(sys.argv[1]))
