#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-MIT-NC
# Copyright (c) 2026 Miku-Z. See licenses/Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt.
"""Standalone white-box Flexible Color .NP3 -> Nikon Z30 1,024-byte Direct-ISP .YF4 compiler.

Directly evaluates the white-box Kaiji 65^3 CLUT + h730/CML10 pipeline at the exact
continuous sample points required by the Z30 C 1.20 EXPEED 6 Direct-ISP hardware model
(MP01 + HS01 + 3x65 RG01) -- with ZERO .cube intermediate files, ZERO 33^3 grid
discretisation, and ZERO trilinear cube resampling.

Dependencies:
  - NumPy
  - whitebox_fc.py + assets/kaiji_fc_assets.npz (co-located in this directory)

Usage:
  python np3_to_yf4.py "VitalityFilm Pmango.NP3"
  python np3_to_yf4.py "a.NP3" "b.NP3" --out-dir C:\\out
  python np3_to_yf4.py "a.NP3" --output "a.YF4"
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
import time
from pathlib import Path

import numpy as np

_HERE = Path(__file__).resolve().parent
try:
    from . import whitebox_fc as wfc  # noqa: E402
except ImportError:
    if str(_HERE) not in sys.path:
        sys.path.insert(0, str(_HERE))
    import whitebox_fc as wfc  # noqa: E402

# ---------------------------------------------------------------------------
# Z30 C 1.20 Direct-ISP .YF4 binary layout & ROM calibration constants
# ---------------------------------------------------------------------------
YF4_HEADER_BYTES = 512
YF4_MAGIC = 0x3446595A          # 'ZYF4'
MIPU_BLOCK_OFFSET = 0x60
MIPU_BLOCK_BYTES = 144
MIPU_MAGIC = 0x3130504D         # 'MP01'
MIPU_FLAG_VALID = 1
MIPU_FLAG_BW = 2
MIPU_FLAG_DIRECT_ISP = 4
MIPU_FLAG_RGB65 = 8
HSL_BLOCK_OFFSET = MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES  # 0xF0 (240)
HSL_SECTORS = 32
HSL_BLOCK_BYTES = 8 + HSL_SECTORS * 8                    # 264 bytes
HSL_MAGIC = 0x31305348          # 'HS01'
HSL_FLAG_VALID = 1
RGB65_MAGIC = 0x31304752        # 'RG01'
RGB65_FLAG_VALID = 1
RGB65_POINTS = 65
RGB65_BLOCK_BYTES = 8 + 3 * RGB65_POINTS * 2 + 2         # 400 bytes
RGB65_FILE_BYTES = YF4_HEADER_BYTES + 512                # 1024 bytes

# Verified Z30 C 1.20 Standard Picture Control downstream ROM tables:
# B16_0 (0x116C8164, 257-pt / 32767 -> 33-pt) late luma S-curve & A6_0 (0x116C869C, Q11 / 2048).
Z30_STD_B16_33 = (
    0.00000, 0.00467, 0.01996, 0.04266, 0.07581, 0.11728, 0.16645, 0.22379, 0.28755,
    0.35426, 0.42073, 0.48531, 0.54707, 0.60497, 0.65804, 0.70595, 0.74850, 0.78619,
    0.81954, 0.84927, 0.87640, 0.90002, 0.92056, 0.93854, 0.95444, 0.96844, 0.98038,
    0.99069, 0.99939, 1.00000, 1.00000, 1.00000, 1.00000,
)
Z30_STD_A6_33 = (
    0.2999, 0.9139, 1.5030, 2.0410, 2.5034, 2.8751, 3.1573, 3.3511, 3.4585,
    3.4843, 3.4493, 3.3760, 3.2890, 3.2071, 3.1294, 3.0503, 2.9663, 2.8818,
    2.8046, 2.7363, 2.6752, 2.6197, 2.5679, 2.5179, 2.4697, 2.4223, 2.3750,
    2.3277, 2.2808, 2.2343, 2.1885, 2.1426, 2.0973,
)
Z30_STD_Y_SCALE_IN = 1.00
Z30_STD_Y_SCALE_OUT = 1.00

# EXPEED 6 32-sector HSL hardware quadrant indexing: CCW hue index h=0..31 -> hw sector k=0..31.
# Verified on Z30 hardware (B04 orthogonal HS01 probe + Call It Love / Pmango / Fabio):
# Q1/Q3 reversed quadrants mirror via 2's-complement (24 - idx, 16 - idx), placing the four
# cardinal axes at hw=8 (0 deg), hw=24 (90 deg), hw=0 (180 deg), hw=16 (270 deg).
HSL_HUE_TO_HW = (
     8, 25, 26, 27, 28, 29, 30, 31,   # Q0:   0.. 90 deg (Cb_709 >= 0, Cr_709 >= 0)
    24, 23, 22, 21, 20, 19, 18, 17,   # Q1:  90..180 deg (Cb_709 <  0, Cr_709 >= 0)
     0,  1,  2,  3,  4,  5,  6,  7,   # Q2: 180..270 deg (Cb_709 <  0, Cr_709 <  0)
    16, 15, 14, 13, 12, 11, 10,  9,   # Q3: 270..360 deg (Cb_709 >= 0, Cr_709 <  0)
)
HSL_EF_GAIN = 1.18
HSL_PHASE_OFFSET = 0.0
HSL_MAX_NORM = 1.50
MONO_SPREAD = 1.0 / 255.0


# ---------------------------------------------------------------------------
# Colourimetry & Z30 EXPEED 6 forward/inverse hardware model
# ---------------------------------------------------------------------------
def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    rgb = np.clip(rgb, 0.0, 1.0)
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])), axis=-1)


def delta_e2000_lab(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]
    C1 = np.sqrt(a1 * a1 + b1 * b1)
    C2 = np.sqrt(a2 * a2 + b2 * b2)
    C_bar = 0.5 * (C1 + C2)
    C_bar7 = C_bar ** 7
    G = 0.5 * (1.0 - np.sqrt(C_bar7 / (C_bar7 + 25.0 ** 7)))
    a1p, a2p = (1.0 + G) * a1, (1.0 + G) * a2
    C1p = np.sqrt(a1p * a1p + b1 * b1)
    C2p = np.sqrt(a2p * a2p + b2 * b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0
    dLp = L2 - L1
    dCp = C2p - C1p
    dh = h2p - h1p
    dhp = np.where(
        C1p * C2p == 0.0,
        0.0,
        np.where(np.abs(dh) <= 180.0, dh, np.where(dh > 180.0, dh - 360.0, dh + 360.0)),
    )
    dHp = 2.0 * np.sqrt(np.maximum(0.0, C1p * C2p)) * np.sin(np.radians(0.5 * dhp))
    Lbp = 0.5 * (L1 + L2)
    Cbp = 0.5 * (C1p + C2p)
    hsum = h1p + h2p
    hbp = np.where(
        C1p * C2p == 0.0,
        hsum,
        np.where(
            np.abs(h1p - h2p) <= 180.0,
            0.5 * hsum,
            np.where(hsum < 360.0, 0.5 * (hsum + 360.0), 0.5 * (hsum - 360.0)),
        ),
    )
    T = (
        1.0
        - 0.17 * np.cos(np.radians(hbp - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * hbp))
        + 0.32 * np.cos(np.radians(3.0 * hbp + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * hbp - 63.0))
    )
    dtheta = 30.0 * np.exp(-(((hbp - 275.0) / 25.0) ** 2))
    Cbp7 = Cbp ** 7
    RC = 2.0 * np.sqrt(Cbp7 / (Cbp7 + 25.0 ** 7))
    L50 = (Lbp - 50.0) ** 2
    SL = 1.0 + 0.015 * L50 / np.sqrt(20.0 + L50)
    SC = 1.0 + 0.045 * Cbp
    SH = 1.0 + 0.015 * Cbp * T
    RT = -np.sin(np.radians(2.0 * dtheta)) * RC
    tL, tC, tH = dLp / SL, dCp / SC, dHp / SH
    return np.sqrt(np.maximum(0.0, tL * tL + tC * tC + tH * tH + RT * tC * tH))


def photo_weight(rgb_in: np.ndarray) -> np.ndarray:
    in_chroma = np.max(rgb_in, axis=-1) - np.min(rgb_in, axis=-1)
    in_luma = 0.299 * rgb_in[..., 0] + 0.587 * rgb_in[..., 1] + 0.114 * rgb_in[..., 2]
    return (1.0 / (0.20 + in_chroma * in_chroma)) * (0.4 + 0.6 * np.sin(np.pi * np.clip(in_luma, 0.05, 0.95)))


def _mipu_quantize(params: np.ndarray) -> dict:
    a01, a02, a10, a12, a20, a21 = params[:6]
    rows_f = [[1.0 - a01 - a02, a01, a02], [a10, 1.0 - a10 - a12, a12], [a20, a21, 1.0 - a20 - a21]]
    cmat = []
    for r in range(3):
        row = [max(-4096, min(4095, int(round(v * 1024.0)))) for v in rows_f[r]]
        row[r] = max(-4096, min(4095, row[r] + (1024 - sum(row))))
        cmat.extend(row)
    tones = []
    for ch in range(3):
        curve, prev = [], 0
        for v in params[6 + 17 * ch:6 + 17 * (ch + 1)]:
            q = min(4096, max(prev, int(round(float(v) * 4096.0))))
            curve.append(q)
            prev = q
        tones.append(curve)
    y2c = [max(0, min(2560, int(round(float(v) * 1024.0)))) for v in params[57:62]]
    return dict(flags=MIPU_FLAG_VALID, cmat=cmat, tone_r=tones[0], tone_g=tones[1], tone_b=tones[2], y2c=y2c)


def pack_mipu_block(compiled: dict) -> bytes:
    buf = struct.pack(
        "<2I9hh17H17H17H5H2H",
        MIPU_MAGIC, compiled["flags"],
        *compiled["cmat"], 0,
        *compiled["tone_r"], *compiled["tone_g"], *compiled["tone_b"],
        *compiled["y2c"], 0, 0,
    )
    assert len(buf) == MIPU_BLOCK_BYTES
    return buf


def pack_hs01_block(hs01: dict) -> bytes:
    if not hs01 or not (hs01.get("flags", 0) & HSL_FLAG_VALID):
        return b"\0" * HSL_BLOCK_BYTES
    vals = []
    for a, b, e, f in hs01["sectors"]:
        vals.extend((int(a), int(b), int(e), int(f)))
    buf = struct.pack("<2I128h", HSL_MAGIC, int(hs01["flags"]), *vals)
    assert len(buf) == HSL_BLOCK_BYTES
    return buf


def pack_rg01_block(rg01: dict) -> bytes:
    if not rg01 or not (rg01.get("flags", 0) & RGB65_FLAG_VALID):
        return b"\0" * RGB65_BLOCK_BYTES
    curves = []
    for key in ("rgb_r", "rgb_g", "rgb_b"):
        seq = rg01[key]
        if len(seq) != RGB65_POINTS:
            raise ValueError(f"{key} expected {RGB65_POINTS} entries, got {len(seq)}")
        prev, out = 0, []
        for v in seq:
            q = max(prev, min(4095, int(v)))
            out.append(q)
            prev = q
        curves.append(out)
    buf = struct.pack("<2I65H65H65HH", RGB65_MAGIC, int(rg01["flags"]), *curves[0], *curves[1], *curves[2], 0)
    assert len(buf) == RGB65_BLOCK_BYTES
    return buf


def invert_stock_to_pre_lin(rgb_stock: np.ndarray, y_scale: float = Z30_STD_Y_SCALE_IN) -> np.ndarray:
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    idx_max = int(np.argmax(b16_y >= 1.0)) + 1
    yp = 0.299 * rgb_stock[..., 0] + 0.587 * rgb_stock[..., 1] + 0.114 * rgb_stock[..., 2]
    cbp = -0.168736 * rgb_stock[..., 0] - 0.331264 * rgb_stock[..., 1] + 0.5 * rgb_stock[..., 2]
    crp = 0.5 * rgb_stock[..., 0] - 0.418688 * rgb_stock[..., 1] - 0.081312 * rgb_stock[..., 2]
    yr = np.interp(np.clip(yp, 0.0, 1.0), b16_y[:idx_max], b16_x[:idx_max]) * y_scale
    gp = np.maximum(0.2, np.interp(np.clip(yr, 0.0, 1.0), b16_x, a6_g))
    cbr, crr = cbp / gp, crp / gp
    r_pre = np.stack((yr + 1.402 * crr, yr - 0.344136 * cbr - 0.714136 * crr, yr + 1.772 * cbr), axis=-1)
    return np.power(np.clip(r_pre, 0.0, 1.0), 2.2)


def b16_stage12_ycc(rgb_pre_lin, curve65, cmat_6, y_scale=Z30_STD_Y_SCALE_OUT, return_y_raw: bool = False):
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    u65 = np.linspace(0.0, 1.0, RGB65_POINTS)

    a01, a02, a10, a12, a20, a21 = cmat_6
    M = np.array([
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ], dtype=np.float64)
    cm = np.clip(np.einsum("ij,...j->...i", M, rgb_pre_lin), 0.0, 1.0)
    x = np.power(cm, 1.0 / 2.2)
    out = np.stack([np.interp(x[..., ch], u65, curve65[ch]) for ch in range(3)], axis=-1)
    y_raw = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    cb_raw = -0.168736 * out[..., 0] - 0.331264 * out[..., 1] + 0.5 * out[..., 2]
    cr_raw = 0.5 * out[..., 0] - 0.418688 * out[..., 1] - 0.081312 * out[..., 2]
    y_post = np.interp(np.clip(y_raw / y_scale, 0.0, 1.0), b16_x, b16_y)
    g_post = np.interp(np.clip(y_raw, 0.0, 1.0), b16_x, a6_g)
    if return_y_raw:
        return y_post, cb_raw * g_post, cr_raw * g_post, y_raw
    return y_post, cb_raw * g_post, cr_raw * g_post


def _hsl_sector_index(cb: np.ndarray, cr: np.ndarray):
    """Map BT.601 chroma (cb, cr) to EXPEED 6 32-sector CCW interpolation indices (h0, h1, fr).

    EXPEED 6 indexes the 32-sector HSL table on unnormalized BT.709 colour-difference axes
    (B - Y_709, R - Y_709) using the per-quadrant L1 ratio |Cr| / (|Cb| + |Cr|) with zero
    phase offset. Converting from BT.601 (cb, cr) is an exact scale-invariant 2x2 matrix:
      B - Y_709 = 1.890188 * cb + 0.212685 * cr
      R - Y_709 = 0.118188 * cb + 1.614685 * cr
    """
    cb7 = 1.890188 * cb + 0.212685 * cr
    cr7 = 0.118188 * cb + 1.614685 * cr
    acb = np.abs(cb7)
    acr = np.abs(cr7)
    denom = acb + acr
    safe_denom = np.where(denom > 1e-12, denom, 1.0)
    u = np.where(denom > 1e-12, acr / safe_denom, 0.0)
    q = np.where(
        cr7 >= 0.0,
        np.where(cb7 >= 0.0, 0, 1),
        np.where(cb7 < 0.0, 2, 3),
    )
    frac_q = np.where((q & 1) == 0, u, 1.0 - u)
    hf = (q * 8.0 + frac_q * 8.0 + HSL_PHASE_OFFSET) % HSL_SECTORS
    h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
    h1 = (h0 + 1) % HSL_SECTORS
    fr = hf - np.floor(hf)
    return h0, h1, fr


def b16_forward_rgb65_hsl(rgb_pre_lin, curve65, cmat_6, y2c_5, sectors_q8=None, y_scale=Z30_STD_Y_SCALE_OUT):
    y, cb, cr, y_raw = b16_stage12_ycc(rgb_pre_lin, curve65, cmat_6, y_scale=y_scale, return_y_raw=True)
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    g0 = np.interp(np.clip(y_raw, 0.0, 1.0), b16_x, a6_g)
    if sectors_q8 is not None:
        sec = np.asarray(sectors_q8, dtype=np.float64) / 256.0
        hw_map = np.asarray(HSL_HUE_TO_HW, dtype=np.int32)
        h0, h1, fr = _hsl_sector_index(cb, cr)
        k0, k1 = hw_map[h0], hw_map[h1]
        a = sec[k0, 0] * (1.0 - fr) + sec[k1, 0] * fr
        b = sec[k0, 1] * (1.0 - fr) + sec[k1, 1] * fr
        e = sec[k0, 2] * (1.0 - fr) + sec[k1, 2] * fr
        f = sec[k0, 3] * (1.0 - fr) + sec[k1, 3] * fr
        y = y + HSL_EF_GAIN * (e * cb + f * cr)
        g_eff = np.interp(np.clip(y, 0.0, 1.0), b16_y, a6_g)
        ratio = np.where(g0 > 1e-4, g_eff / g0, 1.0)
        cb, cr = (a * cb + b * cr) * ratio, (-b * cb + a * cr) * ratio
        y = np.clip(y, 0.0, 1.0)
    ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
    ay = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
    scale = np.interp(np.clip(y_raw, 0.0, 1.0), ax, ay)
    cb = cb * scale
    cr = cr * scale
    return np.clip(np.stack((y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr, y + 1.772 * cb), axis=-1), 0.0, 1.0)


# ---------------------------------------------------------------------------
# Direct white-box evaluator (pre-builds Kaiji 65^3 CLUT once; no .cube)
# ---------------------------------------------------------------------------
class WhiteboxDirectEvaluator:
    """Evaluates an NP3 directly at arbitrary continuous Z30 camera-Standard sRGB points.

    Parses non-FC TLV records (Phase 5) and enforces an explicit error guard when
    an unsupported classic point operator such as non-default 0x0b00 Hue is active.
    Pass disable_nonfc=True (CLI --disable-nonfc) for Phase-4 baseline behavior.
    """

    def __init__(
        self,
        np3_path: str | Path,
        assets=None,
        profile: str = "z30",
        apply_cam2nx: bool = False,
        disable_nonfc: bool = False,
        nonfc: bool | None = None,
        mode: str | None = None,
    ):
        self.np3_path = Path(np3_path)
        self.nonfc_enabled = wfc._resolve_nonfc_enabled(disable_nonfc, nonfc, mode)
        self.parsed = wfc.parse_np3(str(self.np3_path), disable_nonfc=disable_nonfc, nonfc=nonfc, mode=mode)
        self.nonfc = self.parsed.get("nonfc")
        if self.nonfc_enabled and self.nonfc is not None:
            wfc._nonfc.assert_point_ops_supported(self.nonfc)
        base_id = int(self.parsed.get("base_id", -1))
        if base_id != 0x20:
            raise ValueError(
                f"{self.np3_path.name}: base_id=0x{base_id:02x} is not Flexible Color (0x20)"
            )
        self.assets = assets if assets is not None else wfc.load_assets()
        self.profile = profile
        self.apply_cam2nx = apply_cam2nx
        self.icc_bytes = self.assets["icc_srgb_mntr"].tobytes()
        fc, t2 = wfc.fc_from_any(self.parsed)
        self.clut65 = wfc.build_kaiji_clut65({"fc": fc, "np3_type2": t2}, None, self.assets, profile=profile, h730=True)

    def __call__(self, rgb_cam_std: np.ndarray) -> np.ndarray:
        arr = np.asarray(rgb_cam_std, dtype=np.float64)
        orig_shape = arr.shape
        X = np.clip(arr.reshape(-1, 3), 0.0, 1.0)
        if self.apply_cam2nx:
            X = wfc.apply_scalar_cam2nx(X)
        W = wfc.standard_srgb_to_fc_working(X, None, self.assets)
        rgb16 = np.clip(np.floor(W * 65535.0 + 0.5), 0, 65535).astype(np.uint16)
        lab = wfc.h730_tetrahedral(rgb16, self.clut65)
        out = wfc.lab16_to_srgb(lab, self.icc_bytes, mode="d50_matrix")
        if self.nonfc_enabled and self.nonfc is not None:
            out, _applied = wfc.apply_nonfc_point_ops(out, self.nonfc)
        return np.clip(out, 0.0, 1.0).reshape(orig_shape)


# ---------------------------------------------------------------------------
# Joint alternating RG01 + MP01 + HS01 optimizer (feature: joint-yf4-optimizer)
#
# Outer loop over 3-5 alternating block-coordinate refinement cycles (default 5) on the REAL
# quantized .YF4 parameter formats:
#   Block 1  HS01  32-sector Q8 (a, b, e, f) given the current MP01 + RG01
#   Block 2  MP01  3x3 m3x3 (row-sum=1024) + y2c_5 given the active HS01 + RG01
#   Block 3  RG01  3x65 monotone Q12 curves given the active MP01 + HS01
# Each candidate is snapped back to its hardware Q-format, scored with the actual
# hardware forward model b16_forward_rgb65_hsl() on an internal training probe set,
# and committed ONLY on strict weighted-DE2000 improvement (P95 / gray guards).
# The disjoint validation probe set is reserved for final holdout reporting.
# ---------------------------------------------------------------------------
_Y2C_AX = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
_B16_X = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
_B16_Y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
_A6_G = np.asarray(Z30_STD_A6_33, dtype=np.float64)
_U65 = np.linspace(0.0, 1.0, RGB65_POINTS)
_JOINT_FIT_SEED = 20260601
_JOINT_VAL_SEED = 20260602
_JOINT_N_RAND_FIT = 5888
_JOINT_N_RAND_VAL = 2816
_JOINT_N_GRAY = 256
_JOINT_ACCEPT_REL = 2e-4      # strict decrease gate (0.02 % relative) on train weighted DE2000
_JOINT_P95_GUARD_REL = 0.03   # P95 regression guard (relative to block-start train P95)
_JOINT_GRAY_GUARD_ABS = 0.04  # gray dE regression guard (absolute, floor)
_JOINT_GRAY_GUARD_REL = 0.04  # gray dE regression guard (relative to block-start train gray)


def _de2000_ref_weights(lab_ref: np.ndarray):
    """Per-point DE2000 inverse-scale / hue-projection weights evaluated at a reference Lab."""
    Lr = lab_ref[:, 0]
    Cr = np.sqrt(lab_ref[:, 1] ** 2 + lab_ref[:, 2] ** 2)
    SL = 1.0 + 0.015 * (Lr - 50.0) ** 2 / np.sqrt(20.0 + (Lr - 50.0) ** 2)
    SC = 1.0 + 0.045 * Cr
    SH = 1.0 + 0.015 * Cr
    cos_h = np.where(Cr > 1e-4, lab_ref[:, 1] / np.maximum(Cr, 1e-4), 1.0)
    sin_h = np.where(Cr > 1e-4, lab_ref[:, 2] / np.maximum(Cr, 1e-4), 0.0)
    return 1.0 / SL, 1.0 / SC, 1.0 / SH, cos_h, sin_h


def _scaled_de_residual(lab: np.ndarray, ref_lab: np.ndarray, ref_w, sw: np.ndarray) -> np.ndarray:
    """(N, 3) locally DE2000-shaped Lab residual (dL/SL, dC/SC, dH/SH) * sample weight."""
    wL, wC, wH, ch, sh = ref_w
    d = lab - ref_lab
    rL = d[:, 0] * wL * sw
    rC = (d[:, 1] * ch + d[:, 2] * sh) * wC * sw
    rH = (-d[:, 1] * sh + d[:, 2] * ch) * wH * sw
    return np.stack((rL, rC, rH), axis=-1)


def _y2c_scale_curve(y_raw: np.ndarray, y2c5) -> np.ndarray:
    ay = np.array([y2c5[0], y2c5[0], y2c5[1], y2c5[2], y2c5[3], y2c5[4], y2c5[4]], dtype=np.float64)
    return np.interp(np.clip(y_raw, 0.0, 1.0), _Y2C_AX, ay)


def _cmat6_to_matrix(cmat6) -> np.ndarray:
    a01, a02, a10, a12, a20, a21 = [float(v) for v in cmat6]
    return np.array([
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ], dtype=np.float64)


def _mp_floats_from_dict(mp: dict):
    cm = mp["cmat"]
    cmat6 = np.array([cm[1], cm[2], cm[3], cm[5], cm[6], cm[7]], dtype=np.float64) / 1024.0
    y2c5 = np.asarray(mp["y2c"], dtype=np.float64) / 1024.0
    return cmat6, y2c5


def _quantize_mp(cmat6, y2c5, c65f) -> dict:
    """Snap (cmat6, y2c5) to the real MP01 Q-format; tone_x come decimated from c65f (RG01)."""
    vec = np.concatenate([
        np.asarray(cmat6, dtype=np.float64),
        np.clip(np.asarray(c65f, dtype=np.float64)[:, ::4], 0.0, 1.0).ravel(),
        np.asarray(y2c5, dtype=np.float64),
    ])
    return _mipu_quantize(vec)


def _rg_q_from_dict(rg01: dict) -> np.ndarray:
    q = np.vstack([rg01["rgb_r"], rg01["rgb_g"], rg01["rgb_b"]]).astype(np.int64)
    q = np.clip(q, 0, 4095)
    return np.maximum.accumulate(q, axis=1)


def _rg_float_from_q(rg_q) -> np.ndarray:
    return np.asarray(rg_q, dtype=np.float64) / 4095.0


def _quantize_rg(c65f) -> np.ndarray:
    """Snap continuous 3x65 curves to real RG01 Q12 0..4095 monotone integers."""
    c = np.clip(np.asarray(c65f, dtype=np.float64), 0.0, 1.0)
    out = np.empty((3, RGB65_POINTS), dtype=np.int64)
    for ch in range(3):
        q = np.clip(np.rint(c[ch] * 4095.0).astype(np.int64), 0, 4095)
        out[ch] = np.maximum.accumulate(q)
    return out


def _hw_to_theta(hs_q) -> np.ndarray:
    """HW-sector-ordered Q8/float sectors -> CCW hue-ordered continuous theta (32, 4)."""
    hw = np.asarray(hs_q, dtype=np.float64) / 256.0
    th = np.empty((HSL_SECTORS, 4), dtype=np.float64)
    for h in range(HSL_SECTORS):
        th[h] = hw[HSL_HUE_TO_HW[h]]
    return th


def _theta_to_hw(theta) -> np.ndarray:
    """CCW hue-ordered continuous theta -> HW-sector-ordered Q8 integer sectors (32, 4)."""
    max_q8 = int(round(HSL_MAX_NORM * 256.0))
    hw = np.zeros((HSL_SECTORS, 4), dtype=np.int64)
    hw[:, 0] = 256
    for h in range(HSL_SECTORS):
        aq = max(64, min(max_q8, int(round(float(theta[h, 0]) * 256.0))))
        bq = max(-256, min(256, int(round(float(theta[h, 1]) * 256.0))))
        mag_q = float(np.hypot(aq, bq))
        if mag_q > max_q8:
            s_q = max_q8 / mag_q
            aq = max(64, min(max_q8, int(np.floor(aq * s_q))))
            bq = max(-256, min(256, int(round(bq * s_q))))
            while aq * aq + bq * bq > max_q8 * max_q8 and aq > 64:
                aq -= 1
        hw[HSL_HUE_TO_HW[h]] = (
            aq,
            bq,
            max(-475, min(475, int(round(float(theta[h, 2]) * 256.0)))),
            max(-475, min(475, int(round(float(theta[h, 3]) * 256.0)))),
        )
    return hw


def _project_hs_theta(theta) -> np.ndarray:
    th = np.array(theta, dtype=np.float64, copy=True)
    th[:, 0] = np.clip(th[:, 0], 64.0 / 256.0, HSL_MAX_NORM)
    th[:, 1] = np.clip(th[:, 1], -1.0, 1.0)
    nrm = np.hypot(th[:, 0], th[:, 1])
    over = nrm > HSL_MAX_NORM
    if np.any(over):
        sc = HSL_MAX_NORM / nrm[over]
        th[over, 0] *= sc
        th[over, 1] *= sc
    th[:, 2] = np.clip(th[:, 2], -475.0 / 256.0, 475.0 / 256.0)
    th[:, 3] = np.clip(th[:, 3], -475.0 / 256.0, 475.0 / 256.0)
    return th


def _project_mp_params(p) -> np.ndarray:
    q = np.array(p, dtype=np.float64, copy=True)
    q[:6] = np.clip(q[:6], -0.30, 0.30)
    q[6] = np.clip(q[6], 0.65, 1.05)
    q[7:11] = np.clip(q[7:11], 0.60, 1.25)
    return q


def _project_c65(c, blk_pre=None) -> np.ndarray:
    arr = np.clip(np.asarray(c, dtype=np.float64), 0.0, 1.0)
    if blk_pre is not None:
        arr[:, 0] = np.minimum(arr[:, 0], np.asarray(blk_pre, dtype=np.float64) + 0.015)
    return np.maximum.accumulate(arr, axis=1)


def _target_blk_pre_rgb(eval_fn, y_scale: float) -> np.ndarray:
    """Invert eval_fn([0, 0, 0]) to per-channel RG01 pre-curve black-point targets."""
    blk_rgb = np.clip(np.asarray(eval_fn(np.zeros((1, 3), dtype=np.float64))[0], dtype=np.float64), 0.0, 1.0)
    blk_y = float(0.299 * blk_rgb[0] + 0.587 * blk_rgb[1] + 0.114 * blk_rgb[2])
    blk_cb = float(-0.168736 * blk_rgb[0] - 0.331264 * blk_rgb[1] + 0.5 * blk_rgb[2])
    blk_cr = float(0.5 * blk_rgb[0] - 0.418688 * blk_rgb[1] - 0.081312 * blk_rgb[2])
    idx_max = int(np.argmax(_B16_Y >= 1.0)) + 1
    blk_yr = float(np.interp(blk_y, _B16_Y[:idx_max], _B16_X[:idx_max]) * y_scale)
    blk_gp = float(max(0.2, np.interp(np.clip(blk_yr, 0.0, 1.0), _B16_X, _A6_G)))
    blk_cbr, blk_crr = blk_cb / blk_gp, blk_cr / blk_gp
    return np.clip(np.array([
        blk_yr + 1.402 * blk_crr,
        blk_yr - 0.344136 * blk_cbr - 0.714136 * blk_crr,
        blk_yr + 1.772 * blk_cbr,
    ], dtype=np.float64), 0.0, 1.0)


class _JointYF4Optimizer:
    """Alternating block-coordinate refinement of quantized MP01 + HS01 + RG01 parameters."""

    gray_sw = 2.5        # extra residual weight on the 256 neutral-axis probes (keeps gray dE tight)
    rg_w_bend = 48.0     # RG01 second-difference curvature regularisation weight
    rg_w_anchor = 2.0    # RG01 pull toward the block-start quantised curve
    rg_w_toe = 50.0      # RG01 cross-channel toe-split weight on deep-shadow nodes (j=0..2)
    rg_w_blk = 100.0     # RG01 per-channel black-point anchor weight on node j=0 toward blk_pre_rgb
    focus_n = 0          # optional extra dark + highlight probes in TRAIN only (A/B tested: 0 wins on w_mean/P95)
    focus_sw = 1.5       # residual weight of the dark/highlight focus probes (used when focus_n > 0)

    def __init__(self, eval_fn, mp_out: dict, rg_out: dict, hs_q8_init, y_scale: float, y_scale_in: float):
        self.eval_fn = eval_fn
        self.y_scale = y_scale
        self.y_scale_in = y_scale_in
        self.blk_pre_rgb = _target_blk_pre_rgb(eval_fn, y_scale)
        self.mp = dict(mp_out)
        self.rg_q = _rg_q_from_dict(rg_out)
        self.hs_q = _theta_to_hw(_hw_to_theta(hs_q8_init))
        self.tr = self._make_set(_JOINT_FIT_SEED, _JOINT_N_RAND_FIT, with_focus=True)
        self.va = self._make_set(_JOINT_VAL_SEED, _JOINT_N_RAND_VAL, with_focus=False)

    # -- probe sets ---------------------------------------------------------
    def _make_set(self, seed: int, n_rand: int, with_focus: bool = False) -> dict:
        rng = np.random.default_rng(seed)
        st_rand = rng.uniform(0.015, 0.985, size=(n_rand, 3))
        if with_focus:
            # Cover [0.0, 0.03) explicitly in TRAIN so RG01 nodes 0..5 have real neutral constraints
            g_dark = np.linspace(0.0, 0.03, 24, endpoint=False)
            g_rest = np.linspace(0.03, 0.98, _JOINT_N_GRAY - len(g_dark))
            g_lin = np.concatenate((g_dark, g_rest))
        else:
            g_lin = np.linspace(0.02, 0.98, _JOINT_N_GRAY)
        blocks = [st_rand, np.stack((g_lin, g_lin, g_lin), axis=-1)]
        n_focus = int(self.focus_n) if with_focus else 0
        if n_focus > 0:
            frng = np.random.default_rng(seed + 7919)
            st_dark = frng.uniform(0.015, 0.20, size=(n_focus, 3))
            st_high = frng.uniform(0.80, 0.985, size=(n_focus, 3))
            blocks.extend([st_dark, st_high])
        st = np.vstack(blocks)
        pre = invert_stock_to_pre_lin(st, y_scale=self.y_scale_in)
        tgt = self.eval_fn(st)
        lab = srgb_to_lab(tgt)
        wt = photo_weight(st)
        sw = np.sqrt(wt / np.mean(wt))
        ig = n_rand + _JOINT_N_GRAY
        sw[n_rand:ig] *= self.gray_sw
        if with_focus:
            sw[n_rand:n_rand + 8] *= 2.0
        if n_focus > 0:
            sw[ig:] *= self.focus_sw
        rw = _de2000_ref_weights(lab)
        return dict(st=st, pre=pre, lab=lab, wt=wt, sw=sw, rw=rw, n_rand=n_rand, n_gray=_JOINT_N_GRAY)

    # -- real hardware-forward evaluation (quantized params only) -----------
    def _eval_set(self, dset: dict, mp=None, rg_q=None, hs_q=None):
        mp = self.mp if mp is None else mp
        rg_q = self.rg_q if rg_q is None else rg_q
        hs_q = self.hs_q if hs_q is None else hs_q
        cmat6, y2c5 = _mp_floats_from_dict(mp)
        c65 = _rg_float_from_q(rg_q)
        rgb = b16_forward_rgb65_hsl(
            dset["pre"], c65, cmat6, y2c5, np.asarray(hs_q, dtype=np.float64), y_scale=self.y_scale
        )
        lab = srgb_to_lab(rgb)
        de = delta_e2000_lab(lab, dset["lab"])
        nr = dset["n_rand"]
        ng = dset["n_gray"]
        w_mean = float(np.average(de[:nr], weights=dset["wt"][:nr]))
        p95 = float(np.percentile(de[:nr], 95))
        gray_mean = float(np.mean(de[nr:nr + ng]))
        return w_mean, p95, gray_mean

    @staticmethod
    def _accept(cand, best, base=None) -> bool:
        """Strict weighted-DE2000 improvement over `best`, P95/gray guarded against `base` (or `best`)."""
        cw, cp, cg = cand
        bw, bp, bg = best
        _, bp0, bg0 = best if base is None else base
        return (
            cw < bw * (1.0 - _JOINT_ACCEPT_REL)
            and cp <= bp0 * (1.0 + _JOINT_P95_GUARD_REL) + 1e-4
            and cg <= bg0 + max(_JOINT_GRAY_GUARD_ABS, _JOINT_GRAY_GUARD_REL * bg0)
        )

    def _pre_hs(self, dset: dict, mp: dict, rg_q: np.ndarray) -> dict:
        """Stage-12 + HS-pre state for fixed MP01/RG01 on a probe set."""
        cmat6, y2c5 = _mp_floats_from_dict(mp)
        c65 = _rg_float_from_q(rg_q)
        y, cb, cr, y_raw = b16_stage12_ycc(
            dset["pre"], c65, list(cmat6), y_scale=self.y_scale, return_y_raw=True
        )
        g0 = np.interp(np.clip(y_raw, 0.0, 1.0), _B16_X, _A6_G)
        y2c_s = _y2c_scale_curve(y_raw, y2c5)
        h0, h1, fr = _hsl_sector_index(cb, cr)
        return dict(y0=y, cb0=cb, cr0=cr, g0=g0, y2c_s=y2c_s, h0=h0, h1=h1, fr=fr)

    # -- Block 1: HS01 (32-sector Q8) ---------------------------------------
    def refine_hs(self, max_iters: int = 7):
        d = self.tr
        cur = self._eval_set(d)
        hs0 = self.hs_q.copy()
        theta0 = _hw_to_theta(hs0)
        st = self._pre_hs(d, self.mp, self.rg_q)
        h0, h1, fr = st["h0"], st["h1"], st["fr"]
        w0, w1 = 1.0 - fr, fr
        sw = d["sw"]
        y0, cb0, cr0, g0, y2c_s = st["y0"], st["cb0"], st["cr0"], st["g0"], st["y2c_s"]
        ref_lab, rw = d["lab"], d["rw"]

        def _eval_rgb(a, b, e, f):
            y = y0 + HSL_EF_GAIN * (e * cb0 + f * cr0)
            g_eff = np.interp(np.clip(y, 0.0, 1.0), _B16_Y, _A6_G)
            ratio = np.where(g0 > 1e-4, g_eff / g0, 1.0)
            cb = (a * cb0 + b * cr0) * ratio * y2c_s
            cr = (-b * cb0 + a * cr0) * ratio * y2c_s
            y = np.clip(y, 0.0, 1.0)
            return np.clip(np.stack((
                y + 1.402 * cr,
                y - 0.344136 * cb - 0.714136 * cr,
                y + 1.772 * cb,
            ), axis=-1), 0.0, 1.0)

        def _scaled_res(a, b, e, f):
            lab = srgb_to_lab(_eval_rgb(a, b, e, f))
            return _scaled_de_residual(lab, ref_lab, rw, sw)

        D1 = np.zeros((HSL_SECTORS, HSL_SECTORS), dtype=np.float64)
        for k in range(HSL_SECTORS):
            D1[k, k] = -1.0
            D1[k, (k + 1) % HSL_SECTORS] = 1.0
        S32 = D1.T @ D1
        I32 = np.eye(HSL_SECTORS)
        R_reg = np.zeros((128, 128), dtype=np.float64)
        sm_w = (120.0, 120.0, 80.0, 80.0)
        pr_w = (18.0, 18.0, 12.0, 12.0)
        for p_idx in range(4):
            R_reg[p_idx::4, p_idx::4] = sm_w[p_idx] * S32 + pr_w[p_idx] * I32
        pr_diag = np.tile(np.array(pr_w, dtype=np.float64), HSL_SECTORS)

        theta = theta0.copy()
        best_hw, best_cur = hs0.copy(), cur
        base_cur = cur
        lam, eps_h = 10.0, 2e-3
        for _ in range(max_iters):
            p0, p1 = theta[h0], theta[h1]
            a = p0[:, 0] * w0 + p1[:, 0] * w1
            b = p0[:, 1] * w0 + p1[:, 1] * w1
            e = p0[:, 2] * w0 + p1[:, 2] * w1
            f = p0[:, 3] * w0 + p1[:, 3] * w1
            res0 = _scaled_res(a, b, e, f)

            J_loc = np.empty((len(a), 3, 4), dtype=np.float64)
            J_loc[:, :, 0] = (_scaled_res(a + eps_h, b, e, f) - res0) / eps_h
            J_loc[:, :, 1] = (_scaled_res(a, b + eps_h, e, f) - res0) / eps_h
            J_loc[:, :, 2] = (_scaled_res(a, b, e + eps_h, f) - res0) / eps_h
            J_loc[:, :, 3] = (_scaled_res(a, b, e, f + eps_h) - res0) / eps_h

            JtJ_loc = np.einsum("nki,nkj->nij", J_loc, J_loc)
            Jtr_loc = np.einsum("nki,nk->ni", J_loc, res0)

            H_blk = np.zeros((HSL_SECTORS, HSL_SECTORS, 4, 4), dtype=np.float64)
            g_blk = np.zeros((HSL_SECTORS, 4), dtype=np.float64)
            np.add.at(H_blk, (h0, h0), JtJ_loc * (w0 * w0)[:, None, None])
            np.add.at(H_blk, (h1, h1), JtJ_loc * (w1 * w1)[:, None, None])
            cross = JtJ_loc * (w0 * w1)[:, None, None]
            np.add.at(H_blk, (h0, h1), cross)
            np.add.at(H_blk, (h1, h0), cross)
            np.add.at(g_blk, h0, Jtr_loc * w0[:, None])
            np.add.at(g_blk, h1, Jtr_loc * w1[:, None])

            H_mat = H_blk.transpose(0, 2, 1, 3).reshape(128, 128) + R_reg
            g_vec = g_blk.reshape(128) + (R_reg @ theta.ravel() - pr_diag * theta0.ravel())

            accepted = False
            for _try in range(6):
                step = np.linalg.solve(H_mat + lam * np.eye(128), -g_vec).reshape(HSL_SECTORS, 4)
                cand_th = _project_hs_theta(theta + step)
                hw_cand = _theta_to_hw(cand_th)
                if np.array_equal(hw_cand, best_hw):
                    break
                cand_cur = self._eval_set(d, hs_q=hw_cand)
                if self._accept(cand_cur, best_cur, base_cur):
                    best_hw, best_cur, theta = hw_cand, cand_cur, cand_th
                    lam = max(lam * 0.5, 1.0)
                    accepted = True
                    break
                lam *= 4.0
            if not accepted or lam > 1e5:
                break
        return best_hw, best_cur

    # -- Block 2: MP01 (m3x3 + y2c_5) ---------------------------------------
    def refine_mp(self, max_iters: int = 7):
        d = self.tr
        cur = self._eval_set(d)
        c65 = _rg_float_from_q(self.rg_q)
        sec = np.asarray(self.hs_q, dtype=np.float64)
        pre, ref_lab, rw, sw = d["pre"], d["lab"], d["rw"], d["sw"]
        cmat6_0, y2c5_0 = _mp_floats_from_dict(self.mp)
        y_scale = self.y_scale

        def residuals(qv):
            rgb = b16_forward_rgb65_hsl(pre, c65, qv[:6], qv[6:11], sec, y_scale=y_scale)
            lab = srgb_to_lab(rgb)
            r = _scaled_de_residual(lab, ref_lab, rw, sw).ravel()
            y2 = qv[6:11]
            reg = np.concatenate((
                qv[:6] * 22.0,                 # matrix regularisation (mirrors single-pass LM creg)
                (y2[1:] - y2[:-1]) * 12.0,     # y2c smoothness
                (y2 - 1.0) * 8.0,              # y2c centering
            ))
            return np.concatenate((r, reg))

        def cost(qv):
            r = residuals(qv)
            return float(r @ r)

        p = _project_mp_params(np.concatenate([cmat6_0, y2c5_0]))
        best_mp, best_cur = self.mp, cur
        base_cur = cur
        lam, eps = 1e-3, 1e-4
        for _ in range(max_iters):
            r = residuals(p)
            J = np.empty((r.size, 11), dtype=np.float64)
            for k in range(11):
                q = p.copy()
                q[k] += eps
                J[:, k] = (residuals(q) - r) / eps
            jtj, jtr = J.T @ J, J.T @ r
            accepted = False
            noop = False
            for _try in range(6):
                step = np.linalg.solve(jtj + lam * np.diag(np.diag(jtj) + 1e-9), -jtr)
                cand = _project_mp_params(p + step)
                mp_cand = _quantize_mp(cand[:6], cand[6:11], c65)
                if mp_cand["cmat"] == best_mp["cmat"] and mp_cand["y2c"] == best_mp["y2c"]:
                    noop = True
                    break
                cand_cur = self._eval_set(d, mp=mp_cand)
                if self._accept(cand_cur, best_cur, base_cur):
                    p = cand
                    best_mp, best_cur = mp_cand, cand_cur
                    lam = max(lam / 3.0, 1e-7)
                    accepted = True
                    break
                lam *= 4.0
            if not accepted or noop or lam > 1e6:
                break
        return best_mp, best_cur

    # -- Block 3: RG01 (3x65 monotone curves) -------------------------------
    def refine_rg(self, max_iters: int = 8, w_bend: float = None, w_anchor: float = None):
        w_bend = self.rg_w_bend if w_bend is None else w_bend
        w_anchor = self.rg_w_anchor if w_anchor is None else w_anchor
        d = self.tr
        cur = self._eval_set(d)
        base_cur = cur
        cmat6, y2c5 = _mp_floats_from_dict(self.mp)
        M = _cmat6_to_matrix(cmat6)
        pre, ref_lab, rw, sw = d["pre"], d["lab"], d["rw"], d["sw"]
        y_scale = self.y_scale

        # Fixed linear stage: cm -> x -> interpolation knots / fractions on the 65-pt grid
        cm = np.clip(pre @ M.T, 0.0, 1.0)
        x = np.power(cm, 1.0 / 2.2)
        u = x * (RGB65_POINTS - 1)
        k0 = np.clip(np.floor(u).astype(np.int64), 0, RGB65_POINTS - 2)
        frac = np.clip(u - k0, 0.0, 1.0)

        # Fixed HS coefficients per sample (hue binning is fixed by the linear stage)
        st = self._pre_hs(d, self.mp, self.rg_q)
        h0, h1, fr = st["h0"], st["h1"], st["fr"]
        theta = _hw_to_theta(self.hs_q)
        p0, p1 = theta[h0], theta[h1]
        w0, w1 = 1.0 - fr, fr
        a_s = p0[:, 0] * w0 + p1[:, 0] * w1
        b_s = p0[:, 1] * w0 + p1[:, 1] * w1
        e_s = p0[:, 2] * w0 + p1[:, 2] * w1
        f_s = p0[:, 3] * w0 + p1[:, 3] * w1

        def _downstream_lab(out):
            y_raw = 0.299 * out[:, 0] + 0.587 * out[:, 1] + 0.114 * out[:, 2]
            cb_raw = -0.168736 * out[:, 0] - 0.331264 * out[:, 1] + 0.5 * out[:, 2]
            cr_raw = 0.5 * out[:, 0] - 0.418688 * out[:, 1] - 0.081312 * out[:, 2]
            y_post = np.interp(np.clip(y_raw / y_scale, 0.0, 1.0), _B16_X, _B16_Y)
            g0 = np.interp(np.clip(y_raw, 0.0, 1.0), _B16_X, _A6_G)
            cb = cb_raw * g0
            cr = cr_raw * g0
            y = y_post + HSL_EF_GAIN * (e_s * cb + f_s * cr)
            g_eff = np.interp(np.clip(y, 0.0, 1.0), _B16_Y, _A6_G)
            ratio = np.where(g0 > 1e-4, g_eff / g0, 1.0)
            cb2 = (a_s * cb + b_s * cr) * ratio
            cr2 = (-b_s * cb + a_s * cr) * ratio
            y = np.clip(y, 0.0, 1.0)
            scale = _y2c_scale_curve(y_raw, y2c5)
            cb2 = cb2 * scale
            cr2 = cr2 * scale
            rgb = np.clip(np.stack((
                y + 1.402 * cr2,
                y - 0.344136 * cb2 - 0.714136 * cr2,
                y + 1.772 * cb2,
            ), axis=-1), 0.0, 1.0)
            return srgb_to_lab(rgb)

        ch_idx = np.arange(3)[None, :]
        k_lo = k0
        k_hi = k0 + 1
        f_hi = frac
        f_lo = 1.0 - frac

        def _curve_out(c):
            return c[ch_idx, k_lo] * f_lo + c[ch_idx, k_hi] * f_hi

        npar = 3 * RGB65_POINTS
        c_init = _rg_float_from_q(self.rg_q)
        # Curvature (second-difference), toe neutrality (j=0..2), black-point anchor, and curve anchor
        n_curv = RGB65_POINTS - 2
        B = np.zeros((3 * n_curv, npar), dtype=np.float64)
        for ch in range(3):
            for j in range(n_curv):
                row = ch * n_curv + j
                B[row, ch * RGB65_POINTS + j] = 1.0
                B[row, ch * RGB65_POINTS + j + 1] = -2.0
                B[row, ch * RGB65_POINTS + j + 2] = 1.0
        toe_w = (1.0, 0.5, 0.25)
        n_toe = len(toe_w)
        T = np.zeros((3 * n_toe, npar), dtype=np.float64)
        blk_split = self.blk_pre_rgb - float(np.mean(self.blk_pre_rgb))
        toe_tgt = np.zeros(3 * n_toe, dtype=np.float64)
        for ch in range(3):
            for j, tw in enumerate(toe_w):
                row = ch * n_toe + j
                toe_tgt[row] = tw * blk_split[ch]
                for ch2 in range(3):
                    T[row, ch2 * RGB65_POINTS + j] = tw * (2.0 / 3.0 if ch2 == ch else -1.0 / 3.0)
        K_blk = np.zeros((3, npar), dtype=np.float64)
        for ch in range(3):
            K_blk[ch, ch * RGB65_POINTS] = 1.0
        blk_vec = self.blk_pre_rgb
        H_reg = (
            (w_bend ** 2) * (B.T @ B)
            + (w_anchor ** 2) * np.eye(npar)
            + (self.rg_w_toe ** 2) * (T.T @ T)
            + (self.rg_w_blk ** 2) * (K_blk.T @ K_blk)
        )
        idx6 = np.empty((len(k0), 6), dtype=np.int64)
        for ch in range(3):
            idx6[:, 2 * ch] = ch * RGB65_POINTS + k0[:, ch]
            idx6[:, 2 * ch + 1] = ch * RGB65_POINTS + k0[:, ch] + 1

        c = c_init.copy()
        best_rg, best_cur = self.rg_q.copy(), cur
        lam, eps_c = 1e-2, 5e-4
        for _ in range(max_iters):
            out0 = _curve_out(c)
            r0 = _scaled_de_residual(_downstream_lab(out0), ref_lab, rw, sw).ravel()
            Jout = np.empty((len(out0), 3, 3), dtype=np.float64)
            for ch in range(3):
                out_p = out0.copy()
                out_p[:, ch] += eps_c
                rp = _scaled_de_residual(_downstream_lab(out_p), ref_lab, rw, sw).ravel()
                Jout[:, :, ch] = ((rp - r0) / eps_c).reshape(-1, 3)
            J6 = np.empty((len(out0), 3, 6), dtype=np.float64)
            for ch in range(3):
                J6[:, :, 2 * ch] = Jout[:, :, ch] * f_lo[:, ch][:, None]
                J6[:, :, 2 * ch + 1] = Jout[:, :, ch] * f_hi[:, ch][:, None]
            Hloc = np.einsum("nki,nkj->nij", J6, J6)
            gloc = np.einsum("nki,nk->ni", J6, r0.reshape(-1, 3))
            flat = (idx6[:, :, None] * npar + idx6[:, None, :]).ravel()
            JtJ = np.bincount(flat, weights=Hloc.ravel(), minlength=npar * npar).reshape(npar, npar)
            Jtr = np.bincount(idx6.ravel(), weights=gloc.ravel(), minlength=npar)
            cf = c.ravel()
            g_reg = (
                (w_bend ** 2) * (B.T @ (B @ cf))
                + (w_anchor ** 2) * (cf - c_init.ravel())
                + (self.rg_w_toe ** 2) * (T.T @ (T @ cf - toe_tgt))
                + (self.rg_w_blk ** 2) * (K_blk.T @ (K_blk @ cf - blk_vec))
            )
            H_tot = JtJ + H_reg
            g_tot = Jtr + g_reg

            accepted = False
            noop = False
            for _try in range(6):
                step = np.linalg.solve(
                    H_tot + lam * np.diag(np.diag(H_tot) + 1e-9), -g_tot
                ).reshape(3, RGB65_POINTS)
                cand = _project_c65(c + step, blk_pre=self.blk_pre_rgb)
                rg_cand = _quantize_rg(cand)
                if np.array_equal(rg_cand, best_rg):
                    noop = True
                    break
                cand_cur = self._eval_set(d, rg_q=rg_cand)
                if self._accept(cand_cur, best_cur, base_cur):
                    c = _rg_float_from_q(rg_cand)
                    best_rg, best_cur = rg_cand, cand_cur
                    lam = max(lam * 0.4, 1e-4)
                    accepted = True
                    break
                lam *= 5.0
            if not accepted or noop or lam > 1e8:
                break
        return best_rg, best_cur

    def mp_with_tones(self, mp: dict, rg_q) -> dict:
        """Keep MP01 tone_r/g/b consistent with the final RG01 curves (17-pt Q12 decimation)."""
        out = dict(mp)
        c65 = _rg_float_from_q(rg_q)
        tones = []
        for ch in range(3):
            curve, prev = [], 0
            for v in c65[ch, ::4]:
                q = min(4096, max(prev, int(round(float(v) * 4096.0))))
                curve.append(q)
                prev = q
            tones.append(curve)
        out["tone_r"], out["tone_g"], out["tone_b"] = tones
        return out


def _joint_refine_yf4(eval_fn, mp_out, rg_out, sec_init_hw, y_scale, y_scale_in, cycles: int = 5):
    """Run the alternating joint optimizer and return real packed-format (MP01, HS01, RG01, fit_stats)."""
    cycles = max(1, min(6, int(cycles)))
    opt = _JointYF4Optimizer(eval_fn, mp_out, rg_out, sec_init_hw, y_scale, y_scale_in)
    history = []

    def _hist(tag, tr, va):
        history.append(dict(
            stage=tag,
            train_w_mean=float(tr[0]), train_p95=float(tr[1]), train_gray=float(tr[2]),
            holdout_w_mean=float(va[0]), holdout_p95=float(va[1]), holdout_gray=float(va[2]),
        ))

    tr_cur = opt._eval_set(opt.tr)
    va_cur = opt._eval_set(opt.va)
    _hist("init", tr_cur, va_cur)
    cycles_run = 0
    for cyc in range(cycles):
        cycles_run = cyc + 1
        improved = 0

        hs_new, tr_new = opt.refine_hs()
        if _JointYF4Optimizer._accept(tr_new, tr_cur):
            opt.hs_q = hs_new
            tr_cur = tr_new
            improved += 1
        _hist(f"c{cyc + 1}_hs", tr_cur, opt._eval_set(opt.va))

        mp_new, tr_new = opt.refine_mp()
        if _JointYF4Optimizer._accept(tr_new, tr_cur):
            opt.mp = mp_new
            tr_cur = tr_new
            improved += 1
        _hist(f"c{cyc + 1}_mp", tr_cur, opt._eval_set(opt.va))

        rg_new, tr_new = opt.refine_rg()
        if _JointYF4Optimizer._accept(tr_new, tr_cur):
            opt.rg_q = rg_new
            tr_cur = tr_new
            improved += 1
        _hist(f"c{cyc + 1}_rg", tr_cur, opt._eval_set(opt.va))

        # Guarantee at least 3 alternating cycles; stop early afterwards when a full cycle stalls.
        if improved == 0 and cyc >= 2:
            break

    opt.mp = opt.mp_with_tones(opt.mp, opt.rg_q)
    tr_final = opt._eval_set(opt.tr)
    va_final = opt._eval_set(opt.va)
    _hist("final", tr_final, va_final)

    rg_q = opt.rg_q
    hs_arr = opt.hs_q
    fit_stats = dict(
        is_bw=False,
        holdout_de2000_wmean=float(va_final[0]),
        holdout_de2000_p95=float(va_final[1]),
        holdout_gray_de2000=float(va_final[2]),
        train_de2000_wmean=float(tr_final[0]),
        train_de2000_p95=float(tr_final[1]),
        train_gray_de2000=float(tr_final[2]),
        joint_cycles=cycles_run,
        joint_history=history,
    )
    hs01 = dict(flags=HSL_FLAG_VALID, sectors=[tuple(int(v) for v in row) for row in hs_arr.tolist()])
    rg01 = dict(
        flags=RGB65_FLAG_VALID,
        rgb_r=[int(v) for v in rg_q[0]],
        rgb_g=[int(v) for v in rg_q[1]],
        rgb_b=[int(v) for v in rg_q[2]],
    )
    return opt.mp, hs01, rg01, fit_stats


# ---------------------------------------------------------------------------
# Direct continuous-oracle RGB65 Direct-ISP compiler (no .cube intermediate)
# ---------------------------------------------------------------------------
def compile_eval_fn_to_rgb65_isp(
    eval_fn,
    y_scale: float = Z30_STD_Y_SCALE_OUT,
    y_scale_in: float = Z30_STD_Y_SCALE_IN,
    joint: bool = True,
    joint_cycles: int = 5,
):
    """Compile a continuous colour oracle eval_fn(rgb_cam_std)->sRGB directly into (MP01, HS01, RG01)."""
    identity_hs = dict(flags=0, sectors=[(256, 0, 0, 0)] * HSL_SECTORS)
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    idx_max = int(np.argmax(b16_y >= 1.0)) + 1
    u65 = np.linspace(0.0, 1.0, RGB65_POINTS)
    u33 = np.linspace(0.0, 1.0, 33)

    # 1. Exact 15^3 full-gamut chromatic probe (reused for both B&W detection and LM fit)
    us = np.linspace(0.015, 0.985, 15)
    Bs, Gs, Rs = np.meshgrid(us, us, us, indexing="ij")
    rgb_stock = np.stack((Rs, Gs, Bs), axis=-1).reshape(-1, 3)
    tgt = eval_fn(rgb_stock)

    is_bw = float(np.max(np.max(tgt, axis=-1) - np.min(tgt, axis=-1))) <= MONO_SPREAD

    # 2. Exact 65-point neutral diagonal probe
    s65 = np.interp(np.clip(u65 / y_scale_in, 0.0, 1.0), b16_x, b16_y)
    tgt_diag65 = eval_fn(np.stack((s65, s65, s65), axis=-1))
    yt65 = 0.299 * tgt_diag65[:, 0] + 0.587 * tgt_diag65[:, 1] + 0.114 * tgt_diag65[:, 2]
    y_pre65 = np.interp(np.clip(yt65, 0.0, 1.0), b16_y[:idx_max], b16_x[:idx_max]) * y_scale

    k0 = int(np.searchsorted(u65, 0.875 * y_scale_in, side="right")) - 1
    k1 = max(0, k0 - 4)
    slope = (y_pre65[k0] - y_pre65[k1]) / max(u65[k0] - u65[k1], 1e-9)
    slope = min(max(slope, 0.0), y_scale / y_scale_in)
    for k in range(k0 + 1, RGB65_POINTS):
        follow = y_pre65[k0] + slope * (u65[k] - u65[k0])
        y_pre65[k] = max(y_pre65[k], min(follow, u65[k] * (y_scale / y_scale_in)))

    if is_bw:
        c65_bw = np.maximum.accumulate(np.clip(y_pre65, 0.0, 1.0))
        q65 = [max(0, min(4095, int(round(float(v) * 4095.0)))) for v in c65_bw]
        q17 = [max(0, min(4096, int(round(float(v) * 4096.0)))) for v in c65_bw[::4]]
        mp_bw = dict(
            flags=MIPU_FLAG_VALID | MIPU_FLAG_BW | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65,
            cmat=[1024, 0, 0, 0, 1024, 0, 0, 0, 1024],
            tone_r=q17, tone_g=q17, tone_b=q17,
            y2c=[0, 0, 0, 0, 0],
        )
        rg_bw = dict(flags=RGB65_FLAG_VALID, rgb_r=q65, rgb_g=q65, rgb_b=q65)
        return mp_bw, identity_hs, rg_bw, dict(is_bw=True, holdout_de2000_wmean=0.0, holdout_de2000_p95=0.0, holdout_gray_de2000=0.0)

    g65 = np.maximum(0.8, np.interp(np.clip(y_pre65, 0.0, 1.0), b16_x, a6_g))
    shadow_damp = np.clip((u65 - 0.03) / 0.10, 0.0, 1.0)
    cb65 = shadow_damp * (-0.168736 * tgt_diag65[:, 0] - 0.331264 * tgt_diag65[:, 1] + 0.5 * tgt_diag65[:, 2]) / g65
    cr65 = shadow_damp * (0.5 * tgt_diag65[:, 0] - 0.418688 * tgt_diag65[:, 1] - 0.081312 * tgt_diag65[:, 2]) / g65
    init_c65 = np.clip(np.stack([
        y_pre65 + 1.402 * cr65,
        y_pre65 - 0.344136 * cb65 - 0.714136 * cr65,
        y_pre65 + 1.772 * cb65,
    ], axis=0), 0.0, 1.0)
    for ch in range(3):
        init_c65[ch] = np.maximum.accumulate(init_c65[ch])
    init_c33 = init_c65[:, ::2]
    y_pre65_mono = np.maximum.accumulate(np.clip(y_pre65, 0.0, 1.0))
    fine_luma65 = y_pre65_mono - np.interp(u65, u33, y_pre65_mono[::2])
    fine_res65 = np.tile(fine_luma65, (3, 1))

    rgb_pre_lin = invert_stock_to_pre_lin(rgb_stock, y_scale=y_scale_in)
    tgt_lab = srgb_to_lab(tgt)
    w = photo_weight(rgb_stock)
    sw = np.sqrt(w / np.mean(w))

    def _de2000_weights(lab_ref):
        Lr = lab_ref[:, 0]
        Cr = np.sqrt(lab_ref[:, 1] ** 2 + lab_ref[:, 2] ** 2)
        SL = 1.0 + 0.015 * (Lr - 50.0) ** 2 / np.sqrt(20.0 + (Lr - 50.0) ** 2)
        SC = 1.0 + 0.045 * Cr
        SH = 1.0 + 0.015 * Cr
        cos_h = np.where(Cr > 1e-4, lab_ref[:, 1] / np.maximum(Cr, 1e-4), 1.0)
        sin_h = np.where(Cr > 1e-4, lab_ref[:, 2] / np.maximum(Cr, 1e-4), 0.0)
        return 1.0 / SL, 1.0 / SC, 1.0 / SH, cos_h, sin_h

    wL, wC, wH, ch_r, sh_r = _de2000_weights(tgt_lab)

    # 3. Exact 33-point neutral axis + exact black point
    s33 = np.interp(np.clip(u33 / y_scale_in, 0.0, 1.0), b16_x, b16_y)
    neut_pre_lin = np.power(np.stack((u33, u33, u33), axis=-1), 2.2)
    neut_tgt = eval_fn(np.stack((s33, s33, s33), axis=-1))
    neut_tgt_lab = srgb_to_lab(neut_tgt)
    nwL, nwC, nwH, nch_r, nsh_r = _de2000_weights(neut_tgt_lab)

    blk_rgb = eval_fn(np.zeros((1, 3), dtype=np.float64))[0]
    blk_y = float(0.299 * blk_rgb[0] + 0.587 * blk_rgb[1] + 0.114 * blk_rgb[2])
    blk_pre = float(np.interp(blk_y, b16_y[:idx_max], b16_x[:idx_max]) * y_scale)

    def params_to_c65(p):
        c33 = p[6:105].reshape(3, 33)
        c65 = np.stack([np.interp(u65, u33, c33[ch]) for ch in range(3)], axis=0) + fine_res65
        c65 = np.clip(c65, 0.0, 1.0)
        for ch in range(3):
            c65[ch] = np.maximum.accumulate(c65[ch])
        return c65

    def project_clean(p):
        q = p.copy()
        q[:6] = np.clip(q[:6], -0.30, 0.30)
        t = np.clip(q[6:105].reshape(3, 33), 0.0, 1.0)
        for ch in range(3):
            t[ch, 0] = min(t[ch, 0], blk_pre + 0.015)
            t[ch] = np.maximum.accumulate(t[ch])
        q[6:105] = t.ravel()
        q[105] = np.clip(q[105], 0.65, 1.05)
        q[106:110] = np.clip(q[106:110], 0.60, 1.25)
        return q

    def solve_hs(p):
        c65 = params_to_c65(p)
        y2c_5 = list(p[105:110])
        y, cb, cr, y_raw = b16_stage12_ycc(rgb_pre_lin, c65, list(p[:6]), y_scale=y_scale, return_y_raw=True)
        ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
        ay = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
        y2c_s = np.interp(np.clip(y_raw, 0.0, 1.0), ax, ay)
        cbt = -0.168736 * tgt[:, 0] - 0.331264 * tgt[:, 1] + 0.5 * tgt[:, 2]
        crt = 0.5 * tgt[:, 0] - 0.418688 * tgt[:, 1] - 0.081312 * tgt[:, 2]
        h0, h1, fr = _hsl_sector_index(cb, cr)
        Phi = np.zeros((len(y), HSL_SECTORS), dtype=np.float64)
        idx_n = np.arange(len(y))
        Phi[idx_n, h0] += (1.0 - fr)
        Phi[idx_n, h1] += fr
        D1 = np.zeros((HSL_SECTORS, HSL_SECTORS), dtype=np.float64)
        for k in range(HSL_SECTORS):
            D1[k, k] = -1.0
            D1[k, (k + 1) % HSL_SECTORS] = 1.0
        S = D1.T @ D1
        I32 = np.eye(HSL_SECTORS)
        Z32 = np.zeros((HSL_SECTORS, HSL_SECTORS))
        A_ab = np.vstack([
            np.hstack([Phi * (y2c_s * cb * sw)[:, None], Phi * (y2c_s * cr * sw)[:, None]]),
            np.hstack([Phi * (y2c_s * cr * sw)[:, None], Phi * (-y2c_s * cb * sw)[:, None]]),
        ])
        b_ab = np.concatenate([cbt * sw, crt * sw])
        H_ab = A_ab.T @ A_ab + np.block([[0.20 * S + 0.02 * I32, Z32], [Z32, 0.20 * S + 0.02 * I32]])
        rhs_ab = A_ab.T @ b_ab + np.concatenate([np.full(HSL_SECTORS, 0.02), np.zeros(HSL_SECTORS)])
        sol_ab = np.linalg.solve(H_ab, rhs_ab)
        a32 = np.clip(sol_ab[:HSL_SECTORS], 0.25, HSL_MAX_NORM)
        b32 = np.clip(sol_ab[HSL_SECTORS:], -1.0, 1.0)
        ab_norm = np.hypot(a32, b32)
        over = ab_norm > HSL_MAX_NORM
        if np.any(over):
            ab_scale = HSL_MAX_NORM / ab_norm[over]
            a32[over] *= ab_scale
            b32[over] *= ab_scale

        cb_rot = (Phi @ a32 * cb + Phi @ b32 * cr) * y2c_s
        cr_rot = (-Phi @ b32 * cb + Phi @ a32 * cr) * y2c_s
        e32 = np.zeros(HSL_SECTORS, dtype=np.float64)
        f32 = np.zeros(HSL_SECTORS, dtype=np.float64)
        reg_ef = np.block([[0.12 * S + 0.008 * I32, Z32], [Z32, 0.12 * S + 0.008 * I32]]) * 1500.0
        base_ef = np.hstack([Phi * (HSL_EF_GAIN * cb)[:, None], Phi * (HSL_EF_GAIN * cr)[:, None]])
        wt = sw * wL
        for _ in range(3):
            y_cur = y + base_ef[:, :HSL_SECTORS] @ e32 + base_ef[:, HSL_SECTORS:] @ f32
            rgb_cur = np.clip(np.stack((
                y_cur + 1.402 * cr_rot,
                y_cur - 0.344136 * cb_rot - 0.714136 * cr_rot,
                y_cur + 1.772 * cb_rot,
            ), axis=-1), 0.0, 1.0)
            L_cur = srgb_to_lab(rgb_cur)[:, 0]
            rgb_eps = np.clip(np.stack((
                y_cur + 1e-3 + 1.402 * cr_rot,
                y_cur + 1e-3 - 0.344136 * cb_rot - 0.714136 * cr_rot,
                y_cur + 1e-3 + 1.772 * cb_rot,
            ), axis=-1), 0.0, 1.0)
            dL_dy = np.maximum(10.0, (srgb_to_lab(rgb_eps)[:, 0] - L_cur) / 1e-3)
            J_ef = base_ef * (dL_dy * wt)[:, None]
            r_L = (tgt_lab[:, 0] - L_cur) * wt
            delta = np.linalg.solve(J_ef.T @ J_ef + reg_ef, J_ef.T @ r_L)
            e32 = np.clip(e32 + delta[:HSL_SECTORS], -1.85, 1.85)
            f32 = np.clip(f32 + delta[HSL_SECTORS:], -1.85, 1.85)

        max_q8 = int(round(HSL_MAX_NORM * 256.0))
        hw_s = [(256, 0, 0, 0)] * HSL_SECTORS
        for h in range(HSL_SECTORS):
            aq = max(64, min(max_q8, int(round(float(a32[h]) * 256.0))))
            bq = max(-256, min(256, int(round(float(b32[h]) * 256.0))))
            mag_q = float(np.hypot(aq, bq))
            if mag_q > max_q8:
                s_q = max_q8 / mag_q
                aq = max(64, min(max_q8, int(np.floor(aq * s_q))))
                bq = max(-256, min(256, int(round(bq * s_q))))
                while aq * aq + bq * bq > max_q8 * max_q8 and aq > 64:
                    aq -= 1
            hw_s[HSL_HUE_TO_HW[h]] = (
                aq,
                bq,
                max(-475, min(475, int(round(float(e32[h]) * 256.0)))),
                max(-475, min(475, int(round(float(f32[h]) * 256.0)))),
            )
        return hw_s

    def lm_fit(start, sectors=None, iters=18):
        def residuals(p):
            c65 = params_to_c65(p)
            tones = p[6:105].reshape(3, 33)
            y2c_v = p[105:110]
            rgb_p = b16_forward_rgb65_hsl(rgb_pre_lin, c65, list(p[:6]), list(y2c_v), sectors, y_scale=y_scale)
            pred = srgb_to_lab(rgb_p)
            d = pred - tgt_lab
            dL = d[:, 0] * wL
            dC = (d[:, 1] * ch_r + d[:, 2] * sh_r) * wC
            dH = (-d[:, 1] * sh_r + d[:, 2] * ch_r) * wH
            n_rgb = b16_forward_rgb65_hsl(neut_pre_lin, c65, list(p[:6]), list(y2c_v), sectors, y_scale=y_scale)
            n_pred = srgb_to_lab(n_rgb)
            nd = n_pred - neut_tgt_lab
            ndL = nd[:, 0] * nwL
            ndC = (nd[:, 1] * nch_r + nd[:, 2] * nsh_r) * nwC
            ndH = (-nd[:, 1] * nsh_r + nd[:, 2] * nch_r) * nwH
            n0_rgb = b16_forward_rgb65_hsl(neut_pre_lin, c65, list(p[:6]), list(y2c_v), None, y_scale=y_scale)
            n0_d = srgb_to_lab(n0_rgb) - neut_tgt_lab
            n0_a = n0_d[:, 1] * 6.0
            n0_b = n0_d[:, 2] * 6.0
            bend = (tones[:, 3:] - 2 * tones[:, 2:-1] + tones[:, 1:-2]).ravel() * 16.0
            creg = p[:6] * 22.0
            t_mean = tones.mean(axis=0, keepdims=True)
            s_toe = ((tones[:, :3] - t_mean[:, :3]) * 140.0).ravel()
            y2_diff = (y2c_v[1:] - y2c_v[:-1]) * 12.0
            y2_reg = (y2c_v - 1.0) * 8.0
            return np.concatenate((
                (dL * sw), (dC * sw), (dH * sw),
                (ndL * 10.0), (ndC * 10.0), (ndH * 10.0),
                n0_a, n0_b,
                bend, creg, s_toe, y2_diff, y2_reg,
            ))

        def cost(p):
            r = residuals(p)
            return float(r @ r)

        n_chr = len(rgb_pre_lin)
        n_neu = len(neut_pre_lin)
        o_nd = 3 * n_chr
        o_n0 = o_nd + 3 * n_neu
        o_bend = o_n0 + 2 * n_neu
        o_creg = o_bend + 90
        o_stoe = o_creg + 6

        J_bend = np.zeros((90, 99), dtype=np.float64)
        for ch in range(3):
            for j in range(30):
                row = ch * 30 + j
                J_bend[row, ch * 33 + j + 1] = 16.0
                J_bend[row, ch * 33 + j + 2] = -32.0
                J_bend[row, ch * 33 + j + 3] = 16.0
        J_stoe = np.zeros((9, 99), dtype=np.float64)
        for ch in range(3):
            for j in range(3):
                row = ch * 3 + j
                for ch2 in range(3):
                    J_stoe[row, ch2 * 33 + j] = (2.0 / 3.0 if ch2 == ch else -1.0 / 3.0) * 140.0

        def compute_jacobian(p, r):
            jac = np.zeros((r.size, p.size), dtype=np.float64)
            for k in (*range(6), *range(105, 110)):
                q = p.copy()
                q[k] += eps
                jac[:, k] = (residuals(q) - r) / eps

            a01, a02, a10, a12, a20, a21 = p[:6]
            M = np.array([
                [1.0 - a01 - a02, a01, a02],
                [a10, 1.0 - a10 - a12, a12],
                [a20, a21, 1.0 - a20 - a21],
            ], dtype=np.float64)
            u_chr = np.power(np.clip(rgb_pre_lin @ M.T, 0.0, 1.0), 1.0 / 2.2)
            u_neu = np.power(np.clip(neut_pre_lin @ M.T, 0.0, 1.0), 1.0 / 2.2)
            c33_cur = p[6:105].reshape(3, 33)
            c65_raw = np.stack([np.interp(u65, u33, c33_cur[ch]) for ch in range(3)], axis=0) + fine_res65

            jac[o_bend:o_creg, 6:105] = J_bend
            jac[o_stoe:o_stoe + 9, 6:105] = J_stoe

            for ch in range(3):
                isolated, fallback = [], []
                raw_ch = c65_raw[ch]
                for k in range(33):
                    lo = max(0, 2 * k - 1)
                    hi = min(64, 2 * k + 1)
                    seg = raw_ch[lo:hi + 1]
                    ok = (np.all(seg > 2.0 * eps) and np.all(seg < 1.0 - 2.0 * eps))
                    if ok and hi + 1 < 65:
                        ok = bool(np.all(np.diff(raw_ch[lo:hi + 2]) > 2.0 * eps))
                    if ok and lo > 0:
                        ok = bool(raw_ch[lo] - raw_ch[lo - 1] > 2.0 * eps)
                    if ok:
                        isolated.append(k)
                    else:
                        fallback.append(k)

                for parity in (0, 1):
                    grp = [k for k in isolated if (k & 1) == parity]
                    if not grp:
                        continue
                    q = p.copy()
                    for k in grp:
                        q[6 + ch * 33 + k] += eps
                    dr = (residuals(q) - r) / eps
                    u_c = u_chr[:, ch] * 32.0
                    u_n = u_neu[:, ch] * 32.0
                    for k in grp:
                        col = 6 + ch * 33 + k
                        mc = np.abs(u_c - k) < 1.0
                        if np.any(mc):
                            jac[:n_chr, col][mc] = dr[:n_chr][mc]
                            jac[n_chr:2 * n_chr, col][mc] = dr[n_chr:2 * n_chr][mc]
                            jac[2 * n_chr:3 * n_chr, col][mc] = dr[2 * n_chr:3 * n_chr][mc]
                        mn = np.abs(u_n - k) < 1.0
                        if np.any(mn):
                            jac[o_nd:o_nd + n_neu, col][mn] = dr[o_nd:o_nd + n_neu][mn]
                            jac[o_nd + n_neu:o_nd + 2 * n_neu, col][mn] = dr[o_nd + n_neu:o_nd + 2 * n_neu][mn]
                            jac[o_nd + 2 * n_neu:o_n0, col][mn] = dr[o_nd + 2 * n_neu:o_n0][mn]
                            jac[o_n0:o_n0 + n_neu, col][mn] = dr[o_n0:o_n0 + n_neu][mn]
                            jac[o_n0 + n_neu:o_bend, col][mn] = dr[o_n0 + n_neu:o_bend][mn]

                for k in fallback:
                    col = 6 + ch * 33 + k
                    q = p.copy()
                    q[col] += eps
                    jac[:, col] = (residuals(q) - r) / eps
            return jac

        p = project_clean(start)
        c, lam, eps = cost(p), 1e-3, 1e-4
        for _ in range(iters):
            r = residuals(p)
            jac = compute_jacobian(p, r)
            jtj, jtr = jac.T @ jac, jac.T @ r
            improved = False
            for _ in range(8):
                step = np.linalg.solve(jtj + lam * np.diag(np.diag(jtj) + 1e-9), -jtr)
                cand = project_clean(p + step)
                cc = cost(cand)
                if cc < c:
                    p, c, lam, improved = cand, cc, max(lam / 3, 1e-7), True
                    break
                lam *= 4
            if not improved or lam > 1e6:
                break
        return p

    p0 = np.concatenate([np.zeros(6), init_c33.ravel(), np.ones(5)])
    p1 = lm_fit(p0, sectors=None, iters=12)
    sec1 = solve_hs(p1)
    p2 = lm_fit(p1, sectors=sec1, iters=12)
    sec2 = solve_hs(p2)
    p3 = lm_fit(p2, sectors=sec2, iters=10)
    sec3 = solve_hs(p3)

    c65_final = params_to_c65(p3)
    p_mp = np.concatenate([p3[:6], c65_final[:, ::4].ravel(), p3[105:110]])
    mp_out = _mipu_quantize(p_mp)
    mp_out["flags"] = int(mp_out["flags"]) | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65
    q65_all = []
    for ch in range(3):
        prev, row = 0, []
        for v in c65_final[ch]:
            q = max(prev, min(4095, int(round(float(v) * 4095.0))))
            row.append(q)
            prev = q
        q65_all.append(row)
    rg_out = dict(flags=RGB65_FLAG_VALID, rgb_r=q65_all[0], rgb_g=q65_all[1], rgb_b=q65_all[2])

    # 4. Post-quantization joint 32-sector HS01 refinement evaluated directly against white-box oracle
    def _refine_hs01_joint_q8(init_hw_sectors):
        cm_q = mp_out["cmat"]
        cmat_q6 = [
            cm_q[1] / 1024.0, cm_q[2] / 1024.0, cm_q[3] / 1024.0,
            cm_q[5] / 1024.0, cm_q[6] / 1024.0, cm_q[7] / 1024.0,
        ]
        y2c_q5 = [v / 1024.0 for v in mp_out["y2c"]]
        c65_q = np.array([rg_out["rgb_r"], rg_out["rgb_g"], rg_out["rgb_b"]], dtype=np.float64) / 4095.0
        ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
        ay = np.array([y2c_q5[0], y2c_q5[0], y2c_q5[1], y2c_q5[2], y2c_q5[3], y2c_q5[4], y2c_q5[4]])
        max_q8 = int(round(HSL_MAX_NORM * 256.0))

        def _prep_set(seed, n_rand, n_gray):
            rng = np.random.default_rng(seed)
            st_rand = rng.uniform(0.015, 0.985, size=(n_rand, 3))
            g_lin = np.linspace(0.02, 0.98, n_gray)
            st_gray = np.stack((g_lin, g_lin, g_lin), axis=-1)
            st = np.vstack((st_rand, st_gray))
            pre = invert_stock_to_pre_lin(st, y_scale=y_scale_in)
            y0, cb0, cr0, y_raw0 = b16_stage12_ycc(pre, c65_q, cmat_q6, y_scale=y_scale, return_y_raw=True)
            g0 = np.interp(np.clip(y_raw0, 0.0, 1.0), b16_x, a6_g)
            y2c_s = np.interp(np.clip(y_raw0, 0.0, 1.0), ax, ay)
            h0, h1, fr = _hsl_sector_index(cb0, cr0)
            tgt_s = eval_fn(st)
            tlab = srgb_to_lab(tgt_s)
            wt = photo_weight(st)
            sw_s = np.sqrt(wt / np.mean(wt))
            sw_s[n_rand:] *= 1.5
            wL_s, wC_s, wH_s, ch_s, sh_s = _de2000_weights(tlab)
            return dict(
                y0=y0, cb0=cb0, cr0=cr0, g0=g0, y2c_s=y2c_s, h0=h0, h1=h1, fr=fr,
                tlab=tlab, wt=wt, sw=sw_s, wL=wL_s, wC=wC_s, wH=wH_s, ch=ch_s, sh=sh_s, n_rand=n_rand,
            )

        fit_d = _prep_set(20260601, 5888, 256)
        val_d = _prep_set(20260602, 2816, 256)

        def _eval_rgb_from_abef(d, a, b, e, f):
            y = d["y0"] + HSL_EF_GAIN * (e * d["cb0"] + f * d["cr0"])
            g_eff = np.interp(np.clip(y, 0.0, 1.0), b16_y, a6_g)
            ratio = np.where(d["g0"] > 1e-4, g_eff / d["g0"], 1.0)
            cb = (a * d["cb0"] + b * d["cr0"]) * ratio * d["y2c_s"]
            cr = (-b * d["cb0"] + a * d["cr0"]) * ratio * d["y2c_s"]
            y = np.clip(y, 0.0, 1.0)
            return np.clip(np.stack((
                y + 1.402 * cr,
                y - 0.344136 * cb - 0.714136 * cr,
                y + 1.772 * cb,
            ), axis=-1), 0.0, 1.0)

        def _theta_to_hw_q8(theta):
            hw = [(256, 0, 0, 0)] * HSL_SECTORS
            for h in range(HSL_SECTORS):
                aq = max(64, min(max_q8, int(round(float(theta[h, 0]) * 256.0))))
                bq = max(-256, min(256, int(round(float(theta[h, 1]) * 256.0))))
                mag_q = float(np.hypot(aq, bq))
                if mag_q > max_q8:
                    s_q = max_q8 / mag_q
                    aq = max(64, min(max_q8, int(np.floor(aq * s_q))))
                    bq = max(-256, min(256, int(round(bq * s_q))))
                    while aq * aq + bq * bq > max_q8 * max_q8 and aq > 64:
                        aq -= 1
                hw[HSL_HUE_TO_HW[h]] = (
                    aq,
                    bq,
                    max(-475, min(475, int(round(float(theta[h, 2]) * 256.0)))),
                    max(-475, min(475, int(round(float(theta[h, 3]) * 256.0)))),
                )
            return hw

        def _hw_to_theta(hw):
            th = np.zeros((HSL_SECTORS, 4), dtype=np.float64)
            for h in range(HSL_SECTORS):
                th[h] = np.asarray(hw[HSL_HUE_TO_HW[h]], dtype=np.float64) / 256.0
            return th

        def _eval_holdout(hw_sec):
            th = _hw_to_theta(hw_sec)
            fr = val_d["fr"]
            w0, w1 = 1.0 - fr, fr
            p0, p1 = th[val_d["h0"]], th[val_d["h1"]]
            a = p0[:, 0] * w0 + p1[:, 0] * w1
            b = p0[:, 1] * w0 + p1[:, 1] * w1
            e = p0[:, 2] * w0 + p1[:, 2] * w1
            f = p0[:, 3] * w0 + p1[:, 3] * w1
            lab = srgb_to_lab(_eval_rgb_from_abef(val_d, a, b, e, f))
            de = delta_e2000_lab(lab, val_d["tlab"])
            nr = val_d["n_rand"]
            w_mean = float(np.average(de[:nr], weights=val_d["wt"][:nr]))
            p95 = float(np.percentile(de[:nr], 95))
            gray_mean = float(np.mean(de[nr:]))
            return w_mean, p95, gray_mean

        theta0 = _hw_to_theta(init_hw_sectors)
        base_wm, base_p95, base_gray = _eval_holdout(init_hw_sectors)
        best_hw = init_hw_sectors
        best_metrics = (base_wm, base_p95, base_gray)

        D1 = np.zeros((HSL_SECTORS, HSL_SECTORS), dtype=np.float64)
        for h in range(HSL_SECTORS):
            D1[h, h] = -1.0
            D1[h, (h + 1) % HSL_SECTORS] = 1.0
        S32 = D1.T @ D1
        I32 = np.eye(HSL_SECTORS)
        R_reg = np.zeros((128, 128), dtype=np.float64)
        sm_w = (120.0, 120.0, 80.0, 80.0)
        pr_w = (18.0, 18.0, 12.0, 12.0)
        for p_idx in range(4):
            R_reg[p_idx::4, p_idx::4] = sm_w[p_idx] * S32 + pr_w[p_idx] * I32
        pr_diag = np.tile(np.array(pr_w, dtype=np.float64), HSL_SECTORS)

        theta = theta0.copy()
        h0, h1, fr = fit_d["h0"], fit_d["h1"], fit_d["fr"]
        w0, w1 = 1.0 - fr, fr
        sw_f = fit_d["sw"]
        eps_h = 2e-3
        lam_h = 10.0

        def _scaled_res(a, b, e, f):
            lab = srgb_to_lab(_eval_rgb_from_abef(fit_d, a, b, e, f))
            d = lab - fit_d["tlab"]
            rL = d[:, 0] * fit_d["wL"] * sw_f
            rC = (d[:, 1] * fit_d["ch"] + d[:, 2] * fit_d["sh"]) * fit_d["wC"] * sw_f
            rH = (-d[:, 1] * fit_d["sh"] + d[:, 2] * fit_d["ch"]) * fit_d["wH"] * sw_f
            return np.stack((rL, rC, rH), axis=-1)

        for _ in range(5):
            p0, p1 = theta[h0], theta[h1]
            a = p0[:, 0] * w0 + p1[:, 0] * w1
            b = p0[:, 1] * w0 + p1[:, 1] * w1
            e = p0[:, 2] * w0 + p1[:, 2] * w1
            f = p0[:, 3] * w0 + p1[:, 3] * w1
            res0 = _scaled_res(a, b, e, f)

            J_loc = np.empty((len(a), 3, 4), dtype=np.float64)
            J_loc[:, :, 0] = (_scaled_res(a + eps_h, b, e, f) - res0) / eps_h
            J_loc[:, :, 1] = (_scaled_res(a, b + eps_h, e, f) - res0) / eps_h
            J_loc[:, :, 2] = (_scaled_res(a, b, e + eps_h, f) - res0) / eps_h
            J_loc[:, :, 3] = (_scaled_res(a, b, e, f + eps_h) - res0) / eps_h

            JtJ_loc = np.einsum("nki,nkj->nij", J_loc, J_loc)
            Jtr_loc = np.einsum("nki,nk->ni", J_loc, res0)

            H_blk = np.zeros((HSL_SECTORS, HSL_SECTORS, 4, 4), dtype=np.float64)
            g_blk = np.zeros((HSL_SECTORS, 4), dtype=np.float64)
            np.add.at(H_blk, (h0, h0), JtJ_loc * (w0 * w0)[:, None, None])
            np.add.at(H_blk, (h1, h1), JtJ_loc * (w1 * w1)[:, None, None])
            cross = JtJ_loc * (w0 * w1)[:, None, None]
            np.add.at(H_blk, (h0, h1), cross)
            np.add.at(H_blk, (h1, h0), cross)
            np.add.at(g_blk, h0, Jtr_loc * w0[:, None])
            np.add.at(g_blk, h1, Jtr_loc * w1[:, None])

            H_mat = H_blk.transpose(0, 2, 1, 3).reshape(128, 128) + R_reg
            g_vec = g_blk.reshape(128) + (R_reg @ theta.ravel() - pr_diag * theta0.ravel())
            step = np.linalg.solve(H_mat + lam_h * np.eye(128), -g_vec).reshape(HSL_SECTORS, 4)
            cand_th = theta + step
            cand_th[:, 0] = np.clip(cand_th[:, 0], 64.0 / 256.0, HSL_MAX_NORM)
            cand_th[:, 1] = np.clip(cand_th[:, 1], -1.0, 1.0)
            cand_norm = np.hypot(cand_th[:, 0], cand_th[:, 1])
            over = cand_norm > HSL_MAX_NORM
            if np.any(over):
                cand_scale = HSL_MAX_NORM / cand_norm[over]
                cand_th[over, 0] *= cand_scale
                cand_th[over, 1] *= cand_scale
            cand_th[:, 2] = np.clip(cand_th[:, 2], -475.0 / 256.0, 475.0 / 256.0)
            cand_th[:, 3] = np.clip(cand_th[:, 3], -475.0 / 256.0, 475.0 / 256.0)

            hw_cand = _theta_to_hw_q8(cand_th)
            c_wm, c_p95, c_gray = _eval_holdout(hw_cand)
            if c_wm < best_metrics[0] and c_wm < base_wm * 0.99 and c_p95 <= base_p95 * 1.02 and c_gray <= base_gray + 0.05:
                best_metrics = (c_wm, c_p95, c_gray)
                best_hw = hw_cand
                theta = cand_th
                lam_h = max(lam_h * 0.5, 1.0)
            else:
                if c_wm < best_metrics[0]:
                    theta = cand_th
                    lam_h = max(lam_h * 0.7, 1.0)
                else:
                    lam_h *= 3.0
                    if lam_h > 1e4:
                        break
        return best_hw, best_metrics

    # Legacy single-pass tail: quantized-state joint 32-sector HS01 refinement (defines the
    # --no-joint baseline output).
    sec_final, (wm, p95, gmean) = _refine_hs01_joint_q8(sec3)
    if joint:
        # Alternating joint optimizer starts from the quantized single-pass state (sec3) and
        # only accepts strict train-set hardware-forward improvements. As a final safety gate
        # the joint candidate is compared with the legacy single-pass output on the independent
        # validation probe set; if it does not strictly beat it, the legacy output is kept.
        mp_j, hs_j, rg_j, fit_stats = _joint_refine_yf4(
            eval_fn, mp_out, rg_out, sec3, y_scale, y_scale_in, cycles=joint_cycles
        )
        fit_stats.update(
            baseline_singlepass_holdout_wmean=float(wm),
            baseline_singlepass_holdout_p95=float(p95),
            baseline_singlepass_holdout_gray=float(gmean),
        )
        if fit_stats["holdout_de2000_wmean"] < float(wm) * (1.0 - _JOINT_ACCEPT_REL):
            fit_stats["joint_selected"] = True
            return mp_j, hs_j, rg_j, fit_stats
        fit_stats["joint_selected"] = False
        fit_stats["joint_candidate_holdout_wmean"] = fit_stats["holdout_de2000_wmean"]
        fit_stats["joint_candidate_holdout_p95"] = fit_stats["holdout_de2000_p95"]
        fit_stats["joint_candidate_holdout_gray"] = fit_stats["holdout_gray_de2000"]
        fit_stats["holdout_de2000_wmean"] = float(wm)
        fit_stats["holdout_de2000_p95"] = float(p95)
        fit_stats["holdout_gray_de2000"] = float(gmean)
        return mp_out, dict(flags=HSL_FLAG_VALID, sectors=sec_final), rg_out, fit_stats

    fit_stats = dict(
        is_bw=False,
        holdout_de2000_wmean=wm,
        holdout_de2000_p95=p95,
        holdout_gray_de2000=gmean,
    )
    return mp_out, dict(flags=HSL_FLAG_VALID, sectors=sec_final), rg_out, fit_stats


# ---------------------------------------------------------------------------
# Cloud NP3 white-box contract helpers
# ---------------------------------------------------------------------------
_NP3_TAG_VERSION = 0x00000100
_NP3_TAG_BASE = 0x00000300
_NP3_TAG_HUE = 0x00000B00


def _np3_hue_payload_non_neutral(raw) -> bool:
    """True when 0x00000B00 payload carries a non-neutral Hue offset.

    Follows nonfc_ops.decode_two_byte(): first byte 0x00 (per-base default)
    or 0xFF (unset) means neutral/unset; otherwise value = (b0 - 128) / b1
    (0x80 => 0.0 neutral, any other value including 0x01 => non-neutral).
    """
    if raw is None:
        return False
    payload = bytes(raw)
    if not payload:
        return False
    b0 = int(payload[0])
    if b0 in (0x00, 0xFF):
        return False
    return (b0 - 128) != 0


def _parse_np3_tlv_records(data: bytes) -> dict:
    records = {}
    offset = 4
    total = len(data)
    while offset + 8 <= total:
        tag, length = struct.unpack_from(">II", data, offset)
        offset += 8
        if tag == 0:
            break
        if offset + length > total:
            raise ValueError("NP3 TLV record overruns file")
        records[tag] = data[offset:offset + length]
        offset += length
    return records


def _recipe_base_is_fc20(recipe: dict) -> bool:
    for key in ("base_id", "internal_base"):
        if key in recipe and recipe[key] is not None:
            val = recipe[key]
            if isinstance(val, str):
                try:
                    val = int(val, 0)
                except ValueError:
                    return False
            try:
                return int(val) == 0x20
            except (TypeError, ValueError):
                return False
    base_name = recipe.get("base_name")
    if base_name is not None:
        bn = str(base_name).strip().lower()
        return "flexible" in bn and "mono" not in bn
    return False


def _recipe_hue_is_neutral(recipe: dict) -> bool:
    params = recipe.get("params")
    if isinstance(params, dict) and "hue" in params:
        h = params.get("hue")
        if h is None:
            return True
        try:
            if float(h) != 0.0:
                return False
        except (TypeError, ValueError):
            return False
    nonfc = recipe.get("nonfc")
    if isinstance(nonfc, dict):
        active = nonfc.get("active_point_tags") or ()
        for t in active:
            if t == _NP3_TAG_HUE or str(t).lower() == "0x0b00":
                return False
        if bool(nonfc.get("has_active_point")) and not isinstance(params, dict):
            return False
        tags = nonfc.get("tags")
        if isinstance(tags, dict):
            ent = tags.get("0x0b00", tags.get(0x0B00))
            if isinstance(ent, dict):
                if ent.get("raw_hex"):
                    try:
                        if _np3_hue_payload_non_neutral(bytes.fromhex(str(ent["raw_hex"]))):
                            return False
                    except ValueError:
                        return False
    return True


def can_compile_whitebox(recipe_or_path) -> bool:
    """True iff the NP3 is a v0310 Flexible Color (base 0x20) without Hue (0x0B00) shift.

    Accepts a path (str/Path) or an np3.read_np3() recipe dict.  Any error or
    ambiguous input returns False.
    """
    try:
        target = recipe_or_path
        if isinstance(target, (str, bytes)) or hasattr(target, "__fspath__"):
            if isinstance(target, bytes):
                target = target.decode("utf-8")
            data = Path(target).read_bytes()
            if len(data) < 4 or data[:4] != b"NCP\x00":
                return False
            records = _parse_np3_tlv_records(data)
            if _NP3_TAG_VERSION not in records:
                return False
            version = records[_NP3_TAG_VERSION].split(b"\x00", 1)[0].decode("ascii", "replace").strip()
            if version != "0310":
                return False
            base_raw = records.get(_NP3_TAG_BASE, b"")
            if len(base_raw) < 2:
                return False
            if struct.unpack_from(">H", base_raw, 0)[0] != 0x20:
                return False
            return not _np3_hue_payload_non_neutral(records.get(_NP3_TAG_HUE))
        if isinstance(target, dict):
            version = target.get("version")
            if isinstance(version, bytes):
                version = version.decode("ascii", "replace")
            if version is None or str(version).strip() != "0310":
                return False
            if not _recipe_base_is_fc20(target):
                return False
            return _recipe_hue_is_neutral(target)
        return False
    except Exception:
        return False


def _normalize_isp_blocks(mipu: dict, hs01: dict, rg01: dict) -> tuple[dict, dict, dict]:
    mp = {
        "flags": int(mipu["flags"]),
        "cmat": [int(v) for v in mipu["cmat"]],
        "tone_r": [int(v) for v in mipu["tone_r"]],
        "tone_g": [int(v) for v in mipu["tone_g"]],
        "tone_b": [int(v) for v in mipu["tone_b"]],
        "y2c": [int(v) for v in mipu["y2c"]],
    }
    if len(mp["cmat"]) != 9:
        raise ValueError(f"MP01 cmat must have 9 entries, got {len(mp['cmat'])}")
    for key in ("tone_r", "tone_g", "tone_b"):
        if len(mp[key]) != 17:
            raise ValueError(f"MP01 {key} must have 17 entries, got {len(mp[key])}")
    if len(mp["y2c"]) != 5:
        raise ValueError(f"MP01 y2c must have 5 entries, got {len(mp['y2c'])}")
    hs = {
        "flags": int(hs01["flags"]),
        "sectors": [tuple(int(v) for v in row) for row in hs01["sectors"]],
    }
    if len(hs["sectors"]) != HSL_SECTORS:
        raise ValueError(f"HS01 sectors must have {HSL_SECTORS} entries, got {len(hs['sectors'])}")
    rg = {
        "flags": int(rg01["flags"]),
        "rgb_r": [int(v) for v in rg01["rgb_r"]],
        "rgb_g": [int(v) for v in rg01["rgb_g"]],
        "rgb_b": [int(v) for v in rg01["rgb_b"]],
    }
    for key in ("rgb_r", "rgb_g", "rgb_b"):
        if len(rg[key]) != RGB65_POINTS:
            raise ValueError(f"RG01 {key} must have {RGB65_POINTS} entries, got {len(rg[key])}")
    return mp, hs, rg


def compile_np3_whitebox_to_isp(
    np3_path,
    asset_path=None,
    apply_cam2nx: bool = False,
    cycles: int = 5,
) -> tuple[dict, dict, dict]:
    """Compile an NP3 directly into packer-ready (MP01, HS01, RG01) dicts."""
    assets = wfc.load_assets(asset_path)
    evaluator = WhiteboxDirectEvaluator(
        np3_path,
        assets=assets,
        apply_cam2nx=bool(apply_cam2nx),
    )
    mipu, hs01, rg01, _fit_stats = compile_eval_fn_to_rgb65_isp(
        evaluator,
        joint=True,
        joint_cycles=cycles,
    )
    mipu = dict(mipu, flags=int(mipu["flags"]) | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65)
    return _normalize_isp_blocks(mipu, hs01, rg01)


def convert_np3_to_yf4(
    np3_path: str | Path,
    out_path: str | Path | None = None,
    *,
    title: str | None = None,
    profile: str = "z30",
    apply_cam2nx: bool = False,
    assets=None,
    joint: bool = True,
    joint_cycles: int = 5,
    disable_nonfc: bool = False,
    nonfc: bool | None = None,
    mode: str | None = None,
) -> dict:
    """Convert a Flexible Color .NP3 directly into a 1,024-byte Z30 Direct-ISP .YF4 (no .cube).

    joint=True (default): RG01+MP01+HS01 alternating joint optimizer; joint=False: legacy single-pass.
    """
    t0 = time.perf_counter()
    src = Path(np3_path)
    dst = Path(out_path) if out_path is not None else src.with_suffix(".YF4")
    evaluator = WhiteboxDirectEvaluator(
        src,
        assets=assets,
        profile=profile,
        apply_cam2nx=apply_cam2nx,
        disable_nonfc=disable_nonfc,
        nonfc=nonfc,
        mode=mode,
    )
    t_clut = time.perf_counter() - t0

    mipu, hs01, rg01, fit_stats = compile_eval_fn_to_rgb65_isp(
        evaluator, joint=joint, joint_cycles=joint_cycles
    )
    mipu = dict(mipu, flags=int(mipu["flags"]) | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65)
    mipu_blob = pack_mipu_block(mipu)
    hs01_blob = pack_hs01_block(hs01)
    rg01_blob = pack_rg01_block(rg01)
    digest = hashlib.sha256(mipu_blob + hs01_blob + rg01_blob).digest()

    label_str = title or evaluator.parsed.get("name") or src.stem
    label = str(label_str).encode("ascii", "replace")[:32].ljust(32, b"\0")
    buf = bytearray(RGB65_FILE_BYTES)
    struct.pack_into("<4I", buf, 0, YF4_MAGIC, 1, YF4_HEADER_BYTES, 0)
    buf[16:48] = digest
    buf[48:80] = label
    buf[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES] = mipu_blob
    buf[HSL_BLOCK_OFFSET:HSL_BLOCK_OFFSET + HSL_BLOCK_BYTES] = hs01_blob
    buf[YF4_HEADER_BYTES:YF4_HEADER_BYTES + RGB65_BLOCK_BYTES] = rg01_blob

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(bytes(buf))
    t_total = time.perf_counter() - t0

    return dict(
        source=str(src),
        output=str(dst),
        name=label_str,
        has_curve=bool(evaluator.parsed.get("has_curve", False)),
        bytes=RGB65_FILE_BYTES,
        sha256=digest.hex(),
        clut_seconds=round(t_clut, 3),
        total_seconds=round(t_total, 3),
        mode="joint" if joint else "single-pass",
        fit=fit_stats,
        nonfc_enabled=bool(evaluator.nonfc_enabled),
        nonfc=wfc._nonfc.summary(evaluator.nonfc),
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Direct white-box Flexible Color .NP3 -> Nikon Z30 1,024-byte .YF4 compiler (no .cube intermediate)"
    )
    ap.add_argument("inputs", nargs="+", help="One or more Flexible Color .NP3 files")
    ap.add_argument("-o", "--output", help="Output .YF4 file path (only valid when converting a single .NP3)")
    ap.add_argument("--out-dir", help="Output directory for generated .YF4 files (default: same folder as each .NP3)")
    ap.add_argument("--title", help="Custom 32-byte ASCII label in YF4 header (single file)")
    ap.add_argument("--profile", default="z30", choices=["z30", "id268", "d3s"])
    ap.add_argument("--cam2nx", action="store_true", help="Apply extra Z30 camera-Standard -> NX Standard luma curve (only for legacy NX-Standard assets)")
    ap.add_argument("--no-cam2nx", action="store_true", help="Deprecated no-op (cam2nx is already disabled by default)")
    ap.add_argument("--assets", default=None, help="Optional path to kaiji_fc_assets.npz")
    ap.add_argument(
        "--no-joint",
        action="store_true",
        help="Disable the RG01+MP01+HS01 alternating joint optimizer (fallback to legacy single-pass compile)",
    )
    ap.add_argument(
        "--joint-cycles",
        type=int,
        default=5,
        help="Outer alternating cycles for the joint optimizer (default: 5; clamped to 1..6)",
    )
    ap.add_argument(
        "--disable-nonfc",
        action="store_true",
        help="Disable Phase-5 non-FC TLV handling and guards (Phase-4 baseline behavior)",
    )
    args = ap.parse_args(argv)

    if args.output and len(args.inputs) != 1:
        ap.error("--output can only be used with a single input .NP3 file; use --out-dir for batch conversion")

    assets = wfc.load_assets(args.assets)
    for inp in args.inputs:
        src = Path(inp)
        if args.output:
            dst = Path(args.output)
        elif args.out_dir:
            dst = Path(args.out_dir) / (src.stem + ".YF4")
        else:
            dst = src.with_suffix(".YF4")
        res = convert_np3_to_yf4(
            src,
            dst,
            title=args.title,
            profile=args.profile,
            apply_cam2nx=bool(args.cam2nx and not args.no_cam2nx),
            assets=assets,
            joint=not args.no_joint,
            joint_cycles=args.joint_cycles,
            disable_nonfc=args.disable_nonfc,
            mode="disabled" if args.disable_nonfc else "default",
        )
        fit = res["fit"]
        nonfc_hex = ",".join(res["nonfc"].get("active_spatial_tags", [])) or "-"
        print(
            f"[OK] {src.name} -> {dst}\n"
            f"     bytes={res['bytes']} sha256={res['sha256'][:16]}... "
            f"curve={'yes' if res['has_curve'] else 'no'} "
            f"mode={res['mode']} nonfc={'off' if not res['nonfc_enabled'] else 'on'} (active_spatial={nonfc_hex}) "
            f"time={res['total_seconds']:.2f}s (clut={res['clut_seconds']:.2f}s)\n"
            f"     1KB-HW-fit holdout DE2000: w_mean={fit['holdout_de2000_wmean']:.3f}, "
            f"P95={fit['holdout_de2000_p95']:.3f}, gray={fit['holdout_gray_de2000']:.3f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
