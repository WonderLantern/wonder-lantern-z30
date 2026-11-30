# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
"""Pre-rendered 1:1 Nikon-style modal dialog sprite (384x88, 16-color indexed).

Displays a centered dark translucent Nikon dialog with crisp double border,
amber hourglass icon, and anti-aliased Chinese/English "正在应用 LUT..." text.
"""
import base64
import struct
import zlib

WIDTH, HEIGHT = 384, 88
POS_X, POS_Y = 168, 196

# 16-entry palette: each u32 is Y | (Cb << 8) | (Cr << 16) | (Alpha << 24) in BT.601 studio swing.
PALETTE = (
    0x00808010, 0xB0808010, 0xFF80808A, 0xFF808040,
    0xF2808025, 0xF5808040, 0xF880805F, 0xFA80807E,
    0xFC80809D, 0xFE8080BA, 0xFF8080D2, 0xFF8080E2,
    0xF88D6650, 0xFC975276, 0xFFA04099, 0xFFA238B1,
)

_DATA_B64 = (
    'eNrt3D9v2kAUAHDnG4R8A9pvUPINcsbmT8NiqlaspGrEylRWT2V1IzleoyrCK399a8dILJnLwgwL'
    'I4n7zvbhQ+CQBeOT3hOy7OOIfrbfPZ8tOYqSkzgURcl9kDhyynm+IHFcnJ1/uiLSxuXHs3yBSByF'
    'i/yVzP5L9KMf/ehHP/rRj370ox/96Ec/+tGPfvSjP465vwkp/avYX03o0vwpbv0pZtWf1MXqiFuj'
    'Rrby/+k11E/jwz+mPBy22d8Sm9HebPqE305KQaPGerjRX2ilMn7Xof86bnnsQXguLH7FTEp1I15X'
    'CbVt27u37cmp/fMZW+5kT3TUQUlByUIzaI8H+FkuAdfa5zfqN7ReV9Opn2zgzpcJfhi+Lm8yqPD9'
    'm374FU2t/r/WIImmif4HSIN+JcP+lb9YiOkP5IbgH5W3/L91SCo1S/5n/99iu/hv+WGsbvxmmQxg'
    'd2jxQP1J1U/82Xp7+Ip+q0tiv9Vi7cF5eLP+pOt/8f3Zrp8dW2CPKoK/3WVXs7aTqfxn1+Darp/V'
    '/zKYK32eJ4YLRz7chUz5//r+56T8eaAVC5LEse1v4CeeCuU0OBvZ8leT/N5EyB+HjHWAD8tJfk9n'
    'ficT+RO4TKcf+5sOo9PiWEua/3hsaTnpj99p0vEvCX5IfViZaKyiGnvrzzjo3Em9fr4k10/BD9UT'
    'LsaPX9zwXOzJn0GX70SK/rl/PU++fgl+aDZvIae6fBq947fobf2O6txvuGr4Oap/vQznQAf97NLL'
    'Z0bBQvSzoQADAJZdwv0m1cLPcedvMPdZTd/hH4eOoPwMK3v97Qm9V0mqx/95FpRQ4X5RuGcpkX6L'
    'r3+lzU275mmRf9A48fOT1XIBIQwAsxeHDufBjuKuY2zavwfDc6QNgznGSf3R/W/tYEejJGz8CP2D'
    'KF3w+c/xnv/I4pfz+ecTjyo+v0U/+tGPfvSjH/3oRz/60Y9+9KMf/ehHP/rf4Zf8/VnZ31+W/f1x'
    '2d/fVyT//wn/AQY7GV8='
)


def palette_bytes():
    return struct.pack(f"<{len(PALETTE)}I", *PALETTE)


def sprite_bytes():
    raw = zlib.decompress(base64.b64decode(_DATA_B64))
    assert len(raw) == (WIDTH * HEIGHT) // 2
    return raw
