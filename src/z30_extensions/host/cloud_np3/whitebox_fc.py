#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-MIT-NC
# Copyright (c) 2026 Miku-Z. See licenses/Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt.
"""kaiji_whitebox.py -- self-contained pure-NumPy white-box renderer for the
NX Studio Flexible Color (Picture Control base id 0x20) Kaiji colour pipeline.

Assembled by F4 from validated Phase-3 white-box ports (F1a s-builder+Blender,
65^3 CLUT kernel, tetrahedral Lab LUT stage, and Standard->FC working-space mapping).

Public API (final F4 package)
-----------------------------
    parse_np3(path)                      -> dict  (392B / 978B NP3, 41 FC params,
                                                    Type-2 curve, base id, coarse LUT)
    build_kaiji_clut65(np3_params, coef_table)
                                         -> (65,65,65,3) uint16 ID268 RGB->Lab CLUT
                                            axes [r,g,b,ch] (R slowest, B fastest)
    apply_grading_warp(clut65, np3_params, coef_table)
                                         -> (65,65,65,3) uint16 h730 CLUT (65-knot warp)
    np3_to_cube33(np3_path, apply_cam2nx=True)
                                         -> (cube_text, cube33)
                                            cube33 (33,33,33,3) float64 [b,g,r,c] (R fastest),
                                            compatible with z30-direct-isp-tool
                                            (z30_isp.hald / compiler) and f3_benchmark.
    predict_patches(np3_path, rgb_standard)
                                         -> (N,3) float64 output sRGB for NX Standard patches
    whitebox_render(np3_params_or_path, rgb_standard)
                                         -> (N,3) float64 output sRGB

Conventions
-----------
* Internal 41-parameter FC layout:
    0..5   contrast, highlight, shadow, white_level, black_level, saturation
    6..29  Color Blender 8 colours x (Hue, Chroma, Brightness):
           Red, Orange, Yellow, Green, Cyan, Blue, Purple, Magenta
    30..38 Color Grading 3 zones x (Hue, Chroma, Brightness):
           Shadows, MidTones, Highlights (NP3 0x2000 file order is reversed)
    39     Blending (0..100, default 50)
    40     Balance  (-100..100, default 0)
* NP3 scalar records 0x1900..0x1e00 are LE16 raw = 0x0180 + value; the 978-byte
  community presets use raw 0x0101 in records 0x1900..0x1d00 as "unset"
  (neutral 0).  Those five raw values are normalised to 0 here; saturation
  (0x1e00) is always a real value.
* Assets live in kaiji_fc_assets.npz next to this file (or KAIII_ASSETS / path).

Stages modelled (white-box, see BENCHMARK_9PRESETS.md for measured accuracy)
----------------------------------------------------------------------------
  A) NP3 parse + Type-2 257-entry coarse LUT (exact curve engine port).
  B) KaijiParam::method s-buffer builder (0x34370 B) from the prm 0x1002 table:
     Grading 3x4096 shaper, fc1-4 Highlight/Shadow/White/Black 257->4096 curve,
     Color Blender 8-colour tables, static shapers/matrices.
  C) 65^3 RGB->Lab CLUT synthesis kernel.
  D) Color grading warp + tetrahedral 65^3 Lab interpolation.
  E) NKCM/CML10 Lab -> Lch (NKLch2 identity) -> Nikon sRGB profile decode.
  F) Upstream NX Standard sRGB -> FC working RGB mapping.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
from pathlib import Path

import numpy as np

WHITEBOX_VERSION = "5.0.0-phase5-nonfc"
GRID65 = 65
GRID33 = 33

_HERE = Path(__file__).resolve().parent
_DEFAULT_ASSET_NAMES = ("kaiji_fc_assets.npz",)

# ---- Phase 5 non-FC TLV controls (default enabled; --disable-nonfc restores baseline) ----
# nonfc_ops.py parses the legacy Picture Control records (0x0600/0x0700/0x1400/0x1500/
# 0x1600/...) that coexist with the 41 Flexible Color parameters.
# 0x0700/0x1600 are spatial neighbourhood filters (clarity / mid-range sharpening) and
# are NOT foldable into a point cube; 0x0600/0x1400 measured 0.0000 on Hald colour.
# The default point-cube path therefore remains the exact Phase-4 mapping while
# parsing/reporting non-FC state and dispatching any validated exact point operator.
NONFC_ENABLED = True
DISABLE_NONFC = False
try:
    from . import nonfc_ops as _nonfc  # noqa: E402
except ImportError:
    try:
        import nonfc_ops as _nonfc  # noqa: E402
    except ImportError:
        if str(_HERE) not in sys.path:
            sys.path.insert(0, str(_HERE))
        import nonfc_ops as _nonfc  # noqa: E402


def set_nonfc_enabled(enabled: bool = True) -> bool:
    """Enable/disable Phase-5 non-FC TLV handling; returns the new enabled state."""
    global NONFC_ENABLED, DISABLE_NONFC
    NONFC_ENABLED = bool(enabled)
    DISABLE_NONFC = not bool(enabled)
    return NONFC_ENABLED


def enable_nonfc() -> bool:
    return set_nonfc_enabled(True)


def disable_nonfc() -> bool:
    return set_nonfc_enabled(False)


def nonfc_status() -> dict:
    return {
        "enabled": bool(NONFC_ENABLED and not DISABLE_NONFC),
        "nonfc_enabled_global": bool(NONFC_ENABLED),
        "disable_nonfc_global": bool(DISABLE_NONFC),
        "module_version": getattr(_nonfc, "NONFC_MODULE_VERSION", None),
        "point_ops": _nonfc.list_point_ops(),
        "spatial_model": _nonfc.spatial_model_status(),
    }


def _resolve_nonfc_enabled(disable_nonfc: bool = False, nonfc: bool | None = None,
                           mode: str | None = None) -> bool:
    """Resolve the non-FC switch from mode / kwargs / module globals.

    Precedence: mode ('disabled'/'baseline'/'off' wins over everything; 'default'/
    'enabled'/'on'/'auto' enables) > disable_nonfc=True > nonfc=bool > module globals.
    """
    if mode is not None:
        m = str(mode).strip().lower()
        if m in ("disabled", "disable", "off", "baseline", "none", "0", "false", "no"):
            return False
        if m in ("default", "enabled", "enable", "on", "auto", "nonfc", "non-fc", "1", "true", "yes"):
            return True
    if disable_nonfc:
        return False
    if nonfc is not None:
        return bool(nonfc)
    return bool(NONFC_ENABLED and not DISABLE_NONFC)


def apply_nonfc_point_ops(rgb, nonfc_ctx):
    """Apply registered exact non-FC point colour operators (identity when none)."""
    return _nonfc.apply_point_ops(rgb, nonfc_ctx)

COLORS = ["Red", "Orange", "Yellow", "Green", "Cyan", "Blue", "Purple", "Magenta"]
ZONES = ["Shadows", "MidTones", "Highlights"]
CHANNELS = ["Hue", "Chroma", "Brightness"]
SCALAR_NAMES = ["contrast", "highlight", "shadow", "white_level", "black_level", "saturation"]

# Fixed-point double constants (2^16 / 2^18) (fc1-4 White/Black quadratic branch).
_CURVE_Q16_SCALE, _CURVE_Q18_SCALE = 65536.0, 262144.0


# ===========================================================================
# 0. Assets
# ===========================================================================
def find_assets(path=None) -> Path:
    cands = []
    if path is not None:
        cands.append(Path(path))
    env = os.environ.get("KAIII_ASSETS") or os.environ.get("KAIJI_ASSETS")
    if env:
        cands.append(Path(env))
    for base in (_HERE / "assets", _HERE, _HERE.parent / "assets", _HERE.parent, Path.cwd() / "assets", Path.cwd()):
        for n in _DEFAULT_ASSET_NAMES:
            cands.append(base / n)
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError(
        "kaiji_fc_assets.npz not found next to kaiji_whitebox.py; pass assets=... or set KAIJI_ASSETS")


_ASSET_CACHE: dict = {}


def load_assets(path=None) -> dict:
    p = find_assets(path)
    key = str(p.resolve())
    if key in _ASSET_CACHE:
        return _ASSET_CACHE[key]
    z = np.load(p, allow_pickle=False)
    a = {k: z[k] for k in z.files}
    a["_path"] = key
    a["coef_1002_bytes"] = a["coef_1002"].tobytes()
    _ASSET_CACHE[key] = a
    return a


def coef_bytes(coef_table, assets=None) -> bytes:
    """Accept bytes / bytearray / np.uint8 array / npz / dict / path -> raw 1002 table bytes."""
    if coef_table is None:
        if assets is None:
            assets = load_assets()
        return assets["coef_1002_bytes"]
    if isinstance(coef_table, (bytes, bytearray, memoryview)):
        return bytes(coef_table)
    if isinstance(coef_table, np.ndarray):
        return coef_table.astype(np.uint8, copy=False).tobytes()
    if isinstance(coef_table, (str, os.PathLike)):
        p = Path(coef_table)
        if p.suffix == ".npz":
            z = np.load(p, allow_pickle=False)
            for k in ("coef_1002", "coef", "coef_table", "table_1002"):
                if k in z.files:
                    return z[k].astype(np.uint8, copy=False).tobytes()
            raise KeyError(f"{p}: no coef_1002 array")
        return p.read_bytes()
    if isinstance(coef_table, dict):
        for k in ("coef_1002_bytes", "coef_1002", "coef", "coef_table", "table_1002"):
            if k in coef_table:
                return coef_bytes(coef_table[k])
        raise KeyError("coef_table dict has no coef_1002 entry")
    raise TypeError(f"unsupported coef_table type {type(coef_table)!r}")


# ===========================================================================
# 1. NP3 parser (392 B / 978 B v3.10 records)
# ===========================================================================
def _signed(v: int, bits: int = 8) -> int:
    v &= (1 << bits) - 1
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def parse_np3_records(data: bytes) -> dict:
    magic = data[:4]
    if magic not in (b"NCP\x00", b"NP2\x00", b"NP3\x00"):
        raise ValueError(f"not an NP3/NCP file (magic={magic!r})")
    off = 4
    recs = {}
    while off + 8 <= len(data):
        tag = int.from_bytes(data[off:off + 4], "big")
        off += 4
        if tag == 0:
            break
        ln = int.from_bytes(data[off:off + 4], "big")
        off += 4
        recs[tag] = data[off:off + ln]
        off += ln
    return recs


def np3_to_raw_fc(recs: dict) -> tuple[list[int], dict]:
    """Decode the 41 FC parameters from the NP3 records.

    Returns (fc41, info).  `info['scalar_raw']` holds the raw LE16 minus 0x0180
    before neutralisation; `info['neutral_scalar_mask']` marks 0x0101 records.
    """
    fc = [0] * 41
    scalar_raw = []
    neutral = []
    scalar_tags = [0x1900, 0x1A00, 0x1B00, 0x1C00, 0x1D00, 0x1E00]
    for i, tag in enumerate(scalar_tags):
        if tag in recs and len(recs[tag]) >= 2:
            raw = int.from_bytes(recs[tag][:2], "little")
            v = raw - 0x0180
            scalar_raw.append(raw)
            # 978-byte community presets: 0x0101 in 0x1900..0x1d00 means "unset" -> neutral 0.
            if i < 5 and raw == 0x0101:
                neutral.append(True)
                v = 0
            else:
                neutral.append(False)
            fc[i] = int(v)
        else:
            scalar_raw.append(None)
            neutral.append(False)
    if 0x1F00 in recs and len(recs[0x1F00]) >= 24:
        b = recs[0x1F00]
        for i in range(8):
            fc[6 + 3 * i] = int(b[3 * i]) - 128
            fc[7 + 3 * i] = int(b[3 * i + 1]) - 128
            fc[8 + 3 * i] = int(b[3 * i + 2]) - 128
    if 0x2000 in recs and len(recs[0x2000]) >= 20:
        b = recs[0x2000]
        # NP3 0x2000 file order (zone0/1/2) is written DIRECTLY into internal slots
        # 30..32 / 33..35 / 36..38 (F1c NX-parsed impl+0xd0; confirmed by Z30 runtime
        # trace params for Hidamari: [229,4,-20, 352,0,100, 26,14,6, 50,0]).
        slot = (30, 33, 36)
        for z in range(3):
            hue = ((b[z * 4] & 0x0F) << 8) | b[z * 4 + 1]
            fc[slot[z]] = int(hue)
            fc[slot[z] + 1] = int(b[z * 4 + 2]) - 128
            fc[slot[z] + 2] = int(b[z * 4 + 3]) - 128
        fc[39] = int(b[16]) - 128
        fc[40] = int(b[18]) - 128
    return fc, {"scalar_raw": scalar_raw, "neutral_scalar_mask": neutral}


def fc_to_named(fc) -> dict:
    fc = [int(x) for x in fc]
    return {
        "scalars": {n: fc[i] for i, n in enumerate(SCALAR_NAMES)},
        "color_blender": {c: fc[6 + 3 * i:9 + 3 * i] for i, c in enumerate(COLORS)},
        "color_grading": {z: fc[30 + 3 * i:33 + 3 * i] for i, z in enumerate(ZONES)},
        "blending": fc[39],
        "balance": fc[40],
    }


def named_to_fc(obj) -> list[int]:
    """Normalise a named dict / 41-list / {'params': ...} into the 41-int list."""
    if isinstance(obj, (list, tuple, np.ndarray)):
        fc = [int(x) for x in obj]
        if len(fc) != 41:
            raise ValueError(f"FC list needs 41 entries, got {len(fc)}")
        return fc
    if isinstance(obj, dict) and "params" in obj and isinstance(obj["params"], (list, tuple)):
        return named_to_fc(obj["params"])
    fc = [0] * 41
    fc[39] = 50
    if not isinstance(obj, dict):
        raise TypeError(f"cannot interpret params of type {type(obj)!r}")
    sc = obj.get("scalars", {})
    for i, n in enumerate(SCALAR_NAMES):
        if n in sc:
            fc[i] = int(sc[n])
    bl = obj.get("color_blender", {})
    for i, c in enumerate(COLORS):
        if c in bl:
            fc[6 + 3 * i:9 + 3 * i] = [int(v) for v in bl[c]]
        elif c == "Cyan" and "Aqua" in bl:
            fc[6 + 3 * i:9 + 3 * i] = [int(v) for v in bl["Aqua"]]
    gr = obj.get("color_grading", {})
    for zone, alias in (("Shadows", ("Shadows", "Shadow")), ("MidTones", ("MidTones", "Midtones", "MidTone")),
                        ("Highlights", ("Highlights", "Highlight"))):
        i = ZONES.index(zone)
        for key in alias:
            if key in gr:
                fc[30 + 3 * i:33 + 3 * i] = [int(v) for v in gr[key]]
                break
    if "blending" in obj:
        fc[39] = int(obj["blending"])
    if "balance" in obj:
        fc[40] = int(obj["balance"])
    return fc


def parse_np3(path, disable_nonfc: bool = False, nonfc: bool | None = None,
              mode: str | None = None) -> dict:
    """Parse an NP3/NCP file into the public parameter dictionary.

    Phase 5: legacy non-FC TLV records (0x0600/0x0700/0x1400/0x1500/0x1600/...)
    are always inventoried under `out['nonfc']`; `out['nonfc_enabled']` records
    whether non-FC handling is active (default True, `--disable-nonfc` / mode=
    'disabled' / disable_nonfc=True restores the Phase-4 baseline).
    """
    p = Path(path)
    data = p.read_bytes()
    recs = parse_np3_records(data)
    fc, info = np3_to_raw_fc(recs)
    type2 = bytes(recs[0x2]) if 0x2 in recs and len(recs[0x2]) == 578 else None
    nonfc_enabled = _resolve_nonfc_enabled(disable_nonfc, nonfc, mode)
    nonfc_ctx = _nonfc.parse_nonfc_records(recs)
    nonfc_ctx["enabled"] = bool(nonfc_enabled)
    out = {
        "path": str(p),
        "file_name": p.name,
        "size": len(data),
        "magic": data[:4].decode("latin1"),
        "base_id": int.from_bytes(recs[0x300][:2], "big") if 0x300 in recs and len(recs[0x300]) >= 2 else None,
        "name": recs.get(0x200, b"").split(b"\x00")[0].decode("ascii", "replace"),
        "fc": fc,
        "scalars": fc[0:6],
        "color_blender": {c: fc[6 + 3 * i:9 + 3 * i] for i, c in enumerate(COLORS)},
        "color_grading": {z: fc[30 + 3 * i:33 + 3 * i] for i, z in enumerate(ZONES)},
        "blending": fc[39],
        "balance": fc[40],
        "has_curve": type2 is not None,
        "np3_type2": type2,
        "curve257": None,
        "scalar_raw": info["scalar_raw"],
        "neutral_scalar_mask": info["neutral_scalar_mask"],
        "nonfc_enabled": bool(nonfc_enabled),
        "nonfc_unsupported_point": bool(nonfc_enabled and nonfc_ctx.get("has_active_point")
                                        and not _nonfc.list_point_ops()),
        "nonfc": nonfc_ctx,
    }
    if type2 is not None:
        out["curve257"] = curve257_from_np3(type2)
    out["named"] = fc_to_named(fc)
    return out


def fc_from_any(params) -> tuple[list[int], bytes | None]:
    """Return (fc41, type2_payload_or_None) from parse_np3 dict / named dict / 41 list / path."""
    if isinstance(params, (str, os.PathLike)):
        d = parse_np3(params)
        return d["fc"], d["np3_type2"]
    if isinstance(params, dict):
        if "fc" in params and isinstance(params["fc"], (list, tuple, np.ndarray)):
            return [int(x) for x in params["fc"]], params.get("np3_type2")
        t2 = params.get("np3_type2") or params.get("type2")
        return named_to_fc(params), (bytes(t2) if t2 is not None else None)
    if isinstance(params, (list, tuple, np.ndarray)):
        return named_to_fc(params), None
    raise TypeError(f"unsupported params type {type(params)!r}")


# ===========================================================================
# 2. NP3 Type-2 curve engine (monotonic cubic Hermite spline evaluator)
# ===========================================================================
_LN2 = 0.6931471805599453


class _CurveChannel:
    """CNkLutChannel (sub-curve A only, as populated for NP3 Type-2 export)."""

    def __init__(self, index=0):
        self.xmin = 0.0
        self.gamma = 1.0
        self.xmax = 1.0
        self.ymin = 0.0
        self.ymax = 1.0
        self.points = []  # [x, y, _, _, _, m]
        self.dirty = True
        self.index = index

    def add_point(self, x, y):
        xn = (x - self.xmin) / (self.xmax - self.xmin)
        for p in self.points:
            if p[0] == xn:
                p[1] = y
                self.dirty = True
                return
        idx = 0
        while idx < len(self.points) and self.points[idx][0] <= xn:
            idx += 1
        self.points.insert(idx, [xn, y, 0.0, 0.0, 0.0, 0.0])
        self.dirty = True

    def precompute(self):
        n = len(self.points)
        if n < 3 or not self.dirty:
            return
        pts = self.points
        h = [pts[i + 1][0] - pts[i][0] for i in range(n - 1)]
        s = [(pts[i + 1][1] - pts[i][1]) / h[i] for i in range(n - 1)]
        for i in range(n - 1):
            pts[i][5] = s[i]
        m = [0.0] * n
        for i in range(1, n - 1):
            m[i] = (h[i] * s[i - 1] + h[i - 1] * s[i]) / (h[i] + h[i - 1])
        m[0] = 2.0 * s[0] - m[1]
        m[n - 1] = 2.0 * s[n - 2] - m[n - 2]
        c2 = [0.0] * n
        c3 = [0.0] * n
        c4 = [0.0] * n
        c3[0] = 0.5
        c4[0] = (m[0] + m[1]) * 0.75
        for i in range(1, n - 1):
            span = pts[i + 1][0] - pts[i - 1][0]
            inv = 0.5 / span
            c2[i] = (pts[i + 1][0] - pts[i][0]) * inv
            c3i = (pts[i][0] - pts[i - 1][0]) * inv
            c4i = m[i] * 1.5
            den = 1.0 - c2[i] * c3[i - 1]
            c3[i] = c3i / den
            c4[i] = (c4i - c2[i] * c4[i - 1]) / den
        c2[n - 1] = 0.5
        c4_last = (m[n - 2] + m[n - 1]) * 0.75
        den_last = 1.0 - c2[n - 1] * c3[n - 2]
        c4[n - 1] = (c4_last - c2[n - 1] * c4[n - 2]) / den_last
        pts[n - 1][5] = c4[n - 1]
        for i in range(n - 2, -1, -1):
            pts[i][5] = c4[i] - pts[i + 1][5] * c3[i]
        self.dirty = False


def _hermite(pts, x):
    n = len(pts)
    i = 1
    while i < n and pts[i][0] < x:
        i += 1
    x0, y0, _, _, _, m0 = pts[i - 1]
    x1, y1, _, _, _, m1 = pts[i]
    dx = x1 - x0
    t1 = (x - x0) / dx
    t2 = (x1 - x) / dx
    return (((((2.0 - t1) + t2) * y1 - m1 * dx * t2) * (t1 * t1))
            + ((((2.0 - t2) + t1) * y0 + m0 * dx * t1) * (t2 * t2)))


def _linear(pts, x):
    n = len(pts)
    if n == 2:
        return (x - pts[0][0]) * (pts[1][1] - pts[0][1]) / (pts[1][0] - pts[0][0]) + pts[0][1]
    i = 1
    while i < n and pts[i][0] < x:
        i += 1
    x0, y0 = pts[i - 1][0], pts[i - 1][1]
    x1, y1 = pts[i][0], pts[i][1]
    return (x - x0) * (y1 - y0) / (x1 - x0) + y0


def _sample_channel(ch, out_count=257, max_out=0x1000, in_min=0.0, in_max=1.0, flags=0x3C, gamma=1.0):
    """NP3 Type-2 curve evaluator for the NP3 channel (index 0, no secondary/LUT)."""
    ch.precompute()
    y_5 = 1.0 / gamma if gamma > 0.0 else 1.0
    pts = ch.points
    count = len(pts)
    x_first = pts[0][0] if count else 0.0
    y_first = pts[0][1] if count else 0.0
    x_last = pts[-1][0] if count else 1.0
    y_last = pts[-1][1] if count else 1.0
    span = x_last - x_first
    n = out_count
    denom = n - 1 if (n - 1) > 1 else 1
    out = []
    for i in range(n):
        x = float(i) * (in_max - in_min) * (1.0 / float(denom)) + in_min
        v60 = x
        if flags & 0x4:
            v60 = (x - ch.xmin) / (ch.xmax - ch.xmin)
        if x_first < v60:
            if x_last <= v60:
                xv = y_last
            else:
                if flags & 0x10:
                    xv = _hermite(pts, v60)
                    if (flags & 0x20) and (ch.gamma != 1.0):
                        t = (v60 - x_first) / span
                        xv = xv + (t ** (1.0 / ch.gamma) - t)
                else:
                    xv = _linear(pts, v60)
        else:
            xv = y_first
        if 0.0 <= xv:
            if not (xv < 1.0):
                xv = 1.0
        else:
            xv = 0.0
        if flags & 0x8:
            xv = xv * (ch.ymax - ch.ymin) + ch.ymin
        value = xv ** y_5 if y_5 != 1.0 else xv
        out.append(int(float(max_out - 1) * value + 0.5))
    return out


def np3_type2_channel(payload: bytes) -> _CurveChannel:
    """Build the channel from a 578-byte NP3 Type-2 payload (Flexible Color curve payload)."""
    if len(payload) != 578:
        raise ValueError(f"NP3 Type-2 payload must be 578 bytes, got {len(payload)}")
    ch = _CurveChannel(index=0)
    ch.points = []
    count = min(20, payload[8])
    for i in range(count):
        ch.add_point(payload[9 + 2 * i] / 255.0, payload[10 + 2 * i] / 255.0)
    ch.xmin = payload[2] / 255.0
    ch.xmax = payload[3] / 255.0
    ch.ymin = payload[4] / 255.0
    ch.ymax = payload[5] / 255.0
    ch.gamma = payload[6] + 0.01 * payload[7]
    return ch


def curve257_from_np3(type2_payload: bytes) -> list[int]:
    """Sample NP3 Type-2 to the 257-entry 12-bit coarse LUT (count=257, max_out=4096, flags=0x3c)."""
    ch = np3_type2_channel(type2_payload)
    return _sample_channel(ch, out_count=257, max_out=0x1000, in_min=0.0, in_max=1.0, flags=0x3C, gamma=1.0)


def upsample_curve257(coarse) -> np.ndarray:
    """Exact 16x linear upsample 257 -> 4096 (piecewise linear 257->4096 upsample):
    out[i] = a + (((b-a)*(i&15)+8)>>4)."""
    c = np.asarray(coarse, dtype=np.int64)
    if c.size != 257:
        raise ValueError(f"coarse curve needs 257 entries, got {c.size}")
    out = np.empty(4096, dtype=np.int64)
    for i in range(4096):
        k = i >> 4
        f = i & 15
        a = int(c[k])
        b = int(c[k + 1]) if k < 256 else int(c[256])
        r = (b - a) * f
        if r < 0:
            r -= 1
        out[i] = (a + ((r + 8) >> 4)) & 0xFFFF
    return out


# ===========================================================================
# 3. fc1-4 Highlight / Shadow / White / Black default tone curve (B4 exact)
# ===========================================================================
def _trunc_div(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _magic_div(x: int, magic: int, shift: int, add_self=True) -> int:
    m = magic - 0x100000000 if (magic & 0x80000000) else magic
    prod = x * m
    edx = (prod >> 32) & 0xFFFFFFFF
    if edx & 0x80000000:
        edx -= 0x100000000
    r = (x + edx) if add_self else edx
    r &= 0xFFFFFFFF
    if r & 0x80000000:
        r -= 0x100000000
    r >>= shift
    if r < 0:
        r += 1
    return r


def _div_round(x: int, d: int) -> int:
    h = d >> 1
    a = x + h if x >= 0 else x - h
    return _trunc_div(a, d)


def _i16(c: bytes, off: int) -> int:
    return struct.unpack_from("<h", c, off)[0]


def _cu16(c: bytes, off: int) -> int:
    return struct.unpack_from("<H", c, off)[0]


def kaiji_param_scalars(fc) -> tuple[int, int, int, int]:
    """FC[1..4] -> KaijiParam +0x1758..+0x175e (cdiv(6*fc +- 2, 5), fc3, fc4).

    Phase-4 A1 fix: Scalar parameter quantization uses round-half-away-from-zero of 6*fc/5
    (`cdiv(6*fc + (2 if fc>=0 else -2), 5)`), not float truncation int(fc*6/5).
    Verified 0-byte against Z30 runtime s dumps incl. mixed-sign Highlight>0/Shadow<0
    (VitalityFilm_Pmango fc1=54 -> 65, cloudy_forest_y2 fc1=38 -> 46) and synthetic
    probes (fc1/fc2 = 53/-13, +-60, +-50), plus 9/9 Z30 sidecar 65^3 CLUTs 0-LSB.
    """
    def _r65(v):
        v = int(v)
        return (6 * v + 2) // 5 if v >= 0 else -((6 * -v + 2) // 5)
    return (_r65(fc[1]), _r65(fc[2]), int(fc[3]), int(fc[4]))


def build_coarse_curve_fc14(coef: bytes, hl: int, sh: int, wl: int, bl: int) -> list[int]:
    """Exact default branch (Flexible Color default curve branch):
    257-entry coarse u16 LUT (0..4095) for Highlight/Shadow/White/Black."""
    B0 = [_i16(coef, 0x5CAE8 + 2 * k) for k in range(257)]
    hi_idx = 3 if hl >= 0 else 2
    sh_idx = 3 if sh >= 0 else 2
    T1 = [0] * 257

    def F(val):
        if val == 0:
            return 0
        ecx = val + (60 if val >= 0 else -60)
        return _magic_div(ecx, 0x88888889, 6, add_self=True)

    for k in range(257):
        hi = _i16(coef, 0x5CCEA + 8 * k + 2 * hi_idx)
        shc = _i16(coef, 0x5D4F2 + 8 * k + 2 * sh_idx)
        v = B0[k] + F(hi * abs(hl)) + F(shc * abs(sh))
        v &= 0xFFFF
        T1[k] = v - 0x10000 if v >= 0x8000 else v
    cw = _cu16(coef, 0x62364) if wl < 0 else _cu16(coef, 0x62366)
    prod = cw * wl
    W = _magic_div(prod + (50 if prod >= 0 else -50), 0x51EB851F, 5, add_self=False)
    cb = _cu16(coef, 0x62368) if bl < 0 else _cu16(coef, 0x6236A)
    prod = cb * bl
    B = _magic_div(prod + (50 if prod >= 0 else -50), 0x51EB851F, 5, add_self=False)
    eax = (W - B + 0x1000) << 6
    eax = ((eax + 0x80000000) & 0xFFFFFFFF) - 0x80000000
    eax = eax - 128 if eax < 0 else eax + 128
    S0 = _trunc_div(eax, 256)
    T2 = [0] * 257
    A = C = D = 0
    end_lin = 256
    start = 0
    if B > 0:
        cb2 = _cu16(coef, 0x6236E)
        r8d = S0 * cb2 + B * 64
        q1 = _div_round(S0, cb2)
        r9sq = cb2 * cb2
        r8d = -r8d
        a = r8d - (r9sq >> 1) if r8d < 0 else r8d + (r9sq >> 1)
        q2 = _trunc_div(a, r9sq)
        r9c = q1 + q2
        lin_coef = S0 - 2 * cb2 * r9c
        for k in range(cb2):
            T2[k] = _trunc_div(k * lin_coef + k * k * r9c, 64)
        start = cb2
    if W < 0:
        cwn = _cu16(coef, 0x6236C)
        end_lin = cwn
        ecx = S0 * cwn + B * 64
        D0 = 256 - cwn
        r11 = D0 * D0
        eax = 0x40000 - ecx
        h = r11 >> 1
        eax = eax - h if eax < 0 else eax + h
        q1 = _trunc_div(eax, r11)
        q2 = _div_round(S0, D0)
        A = q1 - q2
        C = S0 - 2 * cwn * A
        D = int(_CURVE_Q18_SCALE - A * _CURVE_Q16_SCALE - float(C << 8))
    else:
        end_lin = 256
        A = C = D = 0
    for k in range(start, min(end_lin + 1, 257)):
        T2[k] = _trunc_div(S0 * k + B * 64, 64)
    for k in range(end_lin + 1, 257):
        T2[k] = _trunc_div(A * k * k + C * k + D, 64)
    out = []
    for k in range(257):
        v = T1[k] + T2[k] - B0[k]
        out.append(0 if v < 0 else (4095 if v > 4095 else v))
    return out


def coarse_curve_from_params(fc, type2_payload, coef: bytes) -> list[int]:
    """Custom NP3 Type-2 curve (if present) else fc1-4 default curve."""
    if type2_payload is not None:
        return curve257_from_np3(type2_payload)
    hl, sh, wl, bl = kaiji_param_scalars(fc)
    return build_coarse_curve_fc14(coef, hl, sh, wl, bl)


# ===========================================================================
# 4. Grading / Blending / Balance exact 65-knot -> 4096 LUT (B3 exact)
# ===========================================================================
def _rd(a: int, b: int) -> int:
    if a <= -1:
        return -(((-a) + (b >> 1)) // b)
    return (a + (b >> 1)) // b


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def _cs16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v


def _q_index(v: int) -> int:
    q = (_trunc_div(v, 16)) + 1
    return _clamp(q, 0, 65)


class GradingTables:
    def __init__(self, coef: bytes):
        d = coef
        self.C_BAL = _cu16(d, 0x1BCE4)
        self.C_BOFF = _cu16(d, 0x1BCE6)
        self.C_BLEND = _cu16(d, 0x1BCE8)
        self.C_BRIG = _cu16(d, 0x1BCEA)
        self.T = [_cu16(d, 0x61A6A + 2 * i) for i in range(4)]
        self.BASE = [_cu16(d, 0x61A72 + 2 * i) for i in range(65)]
        self.HUE = [[_i16(d, 0x61AF4 + 6 * h + 2 * c) for c in range(3)] for h in range(360)]
        if (self.C_BAL, self.C_BOFF, self.C_BLEND, self.C_BRIG) != (384, 168, 288, 4160):
            raise ValueError("unexpected 1002 grading constants")
        if self.T != [220, 352, 528, 672] or self.BASE[0] != 100 or self.BASE[30] != 816 or self.BASE[64] != 0:
            raise ValueError("unexpected 1002 grading tables")

    def knots(self, fc) -> dict:
        fc = [int(x) & 0xFFFFFFFF for x in fc]
        blend = fc[39] & 0xFFFF
        bal = fc[40] & 0xFFFF
        if bal >= 0x8000:
            bal -= 0x10000
        S = _rd(bal * self.C_BAL, 100)
        span = self.C_BOFF + _rd(blend * self.C_BLEND, 100)
        T = [t - S for t in self.T]
        q0, q1, q2, q3 = (_q_index(t) for t in T)
        qe = _q_index(T[0] + span)
        qf = _q_index(T[1] - span)
        qg = _q_index(T[2] + span)
        qh = _q_index(T[3] - span)
        Bval = [0] * 3
        Cval = [[0] * 3 for _ in range(3)]
        for z in range(3):
            h = fc[30 + 3 * z] & 0xFFFF
            c = _cs16(fc[31 + 3 * z])
            b = _cs16(fc[32 + 3 * z])
            hv = self.HUE[h] if h < 360 else [0, 0, 0]
            Bval[z] = _rd(self.C_BRIG * b, 100)
            for ch in range(3):
                Cval[z][ch] = _rd(hv[ch] * c, 100)
        B = [0] * 65
        C = [[0, 0, 0] for _ in range(65)]

        def addB(i, v):
            B[i] = (B[i] + v) & 0xFFFF

        def addC(i, ch, v):
            C[i][ch] = (C[i][ch] + v) & 0xFFFF

        def acc(i, bv, cv, w):
            addB(i, _rd(bv * w, 0x100))
            for ch in range(3):
                addC(i, ch, _rd(cv[ch] * w, 0x100))

        for i in range(0, min(q0, 65)):
            addB(i, Bval[0])
            for ch in range(3):
                addC(i, ch, Cval[0][ch])
        for i in range(max(q0, 0), min(qe, 65)):
            w = 0x100 - _rd(((i << 4) - T[0]) << 8, span)
            acc(i, Bval[0], Cval[0], w)
        for i in range(max(qf, 0), min(q1, 65)):
            w = _rd(((i << 4) - (T[1] - span)) << 8, span)
            acc(i, Bval[1], Cval[1], w)
        for i in range(max(q1, 0), min(q2, 65)):
            addB(i, Bval[1])
            for ch in range(3):
                addC(i, ch, Cval[1][ch])
        for i in range(max(q2, 0), min(qg, 65)):
            w = 0x100 - _rd(((i << 4) - T[2]) << 8, span)
            acc(i, Bval[1], Cval[1], w)
        for i in range(max(qh, 0), min(q3, 65)):
            w = _rd(((i << 4) - (T[3] - span)) << 8, span)
            acc(i, Bval[2], Cval[2], w)
        for i in range(max(q3, 0), 65):
            addB(i, Bval[2])
            for ch in range(3):
                addC(i, ch, Cval[2][ch])
        out65 = [[0] * 65 for _ in range(3)]
        for i in range(65):
            base = self.BASE[i]
            bv = _cs16(B[i])
            for ch in range(3):
                cv = _cs16(C[i][ch])
                v = 64 * i + _rd(bv, 16) + _rd(base * cv, 1024)
                out65[ch][i] = _clamp(v, 0, 0xFFF)
        lut = [[0] * 4096 for _ in range(3)]
        for ch in range(3):
            oc = out65[ch]
            for idx in range(4096):
                k = idx >> 6
                f = idx & 63
                if k >= 64:
                    lut[ch][idx] = oc[64]
                else:
                    a, b = oc[k], oc[k + 1]
                    lut[ch][idx] = (a + _rd((b - a) * f, 64)) & 0xFFFF
        return {"B": B, "C": C, "out65": out65, "lut": lut, "S": S, "span": span,
                "q": (q0, q1, q2, q3, qe, qf, qg, qh)}


def grading_out65(fc, coef: bytes):
    return GradingTables(coef).knots(fc)["out65"]


# ===========================================================================
# 5. 65^3 CLUT helpers (axes [r,g,b,ch], R slowest / B fastest)
# ===========================================================================
def clut65_flat_to_grid(u16_flat) -> np.ndarray:
    return np.asarray(u16_flat, dtype=np.uint16).reshape(GRID65, GRID65, GRID65, 3)


def eval_clut65_trilinear(clut65, coords: np.ndarray) -> np.ndarray:
    """Trilinear evaluation. clut65: (65,65,65,3) [r,g,b,ch]; coords (...,3) in [0,1] RGB."""
    c = np.clip(np.asarray(coords, dtype=np.float64), 0.0, 1.0) * (GRID65 - 1)
    i0 = np.minimum(np.floor(c).astype(np.int64), GRID65 - 2)
    f = c - i0
    out = np.zeros(c.shape[:-1] + (3,), dtype=np.float64)
    for dr in (0, 1):
        wr = f[..., 0] if dr else (1.0 - f[..., 0])
        for dg in (0, 1):
            wg = f[..., 1] if dg else (1.0 - f[..., 1])
            for db in (0, 1):
                wb = f[..., 2] if db else (1.0 - f[..., 2])
                w = (wr * wg * wb)[..., None]
                out += w * clut65[i0[..., 0] + dr, i0[..., 1] + dg, i0[..., 2] + db]
    return out


def eval_clut65_tetra(clut65, coords: np.ndarray) -> np.ndarray:
    """Tetrahedral (6-simplex) evaluation of a (65,65,65,3) CLUT at RGB coords in [0,1]."""
    c = np.clip(np.asarray(coords, dtype=np.float64), 0.0, 1.0) * (GRID65 - 1)
    shp = c.shape[:-1]
    c = c.reshape(-1, 3)
    n = c.shape[0]
    i0 = np.minimum(np.floor(c).astype(np.int64), GRID65 - 2)
    f = c - i0
    order = np.argsort(-f, axis=1)
    f_sorted = np.take_along_axis(f, order, axis=1)
    off = np.zeros((n, 4, 3), dtype=np.int64)
    rows = np.arange(n)
    off[:, 1, order[:, 0]] = 1
    off[:, 2, order[:, 0]] = 1
    off[:, 2, order[:, 1]] = 1
    off[:, 3, :] = 1
    idx = i0[:, None, :] + off
    C = clut65[idx[..., 0], idx[..., 1], idx[..., 2]]  # (n,4,3)
    f0, f1, f2 = f_sorted[:, 0], f_sorted[:, 1], f_sorted[:, 2]
    w = np.stack([1.0 - f0, f0 - f1, f1 - f2, f2], axis=1)  # (n,4)
    out = np.einsum("nk,nkc->nc", w, C)
    return out.reshape(shp + (3,))


# ===========================================================================
# SECTION F2a -- CML10 / h730 / ICC downstream chain (verbatim from f2_cms_chain/cms_whitebox.py)
# ===========================================================================
# ---------------------------------------------------------------- ICC parsing
def parse_icc(b: bytes) -> dict:
    size = struct.unpack_from(">I", b, 0)[0]
    info = {
        "size": size, "cmm": b[4:8].decode("latin1"), "ver": b[8:12].hex(),
        "class": b[12:16].decode("latin1"), "space": b[16:20].decode("latin1"),
        "pcs": b[20:24].decode("latin1"), "sig": b[36:40].decode("latin1"),
        "platform": b[40:44].decode("latin1"), "tags": {},
    }
    n = struct.unpack_from(">I", b, 128)[0]
    for i in range(n):
        s, off, sz = struct.unpack_from(">4sII", b, 132 + 12 * i)
        info["tags"][s.decode("latin1")] = (off, sz)
    return info


def parse_mft2(b: bytes, off: int, sz: int) -> dict:
    sig, res, in_ch, out_ch, grid, pad = struct.unpack_from(">4sIBBBB", b, off)
    mat = struct.unpack_from(">9i", b, off + 12)
    in_ent, out_ent = struct.unpack_from(">HH", b, off + 48)
    p = off + 52
    in_tbl = np.frombuffer(b, dtype=">u2", count=in_ch * in_ent, offset=p).reshape(in_ch, in_ent).astype(np.int64)
    p += in_ch * in_ent * 2
    clut_off = p
    clut = np.frombuffer(b, dtype=">u2", count=(grid ** in_ch) * out_ch, offset=p).reshape(-1, out_ch).astype(np.int64)
    p += (grid ** in_ch) * out_ch * 2
    out_tbl = np.frombuffer(b, dtype=">u2", count=out_ch * out_ent, offset=p).reshape(out_ch, out_ent).astype(np.int64)
    return {"sig": sig, "in_ch": in_ch, "out_ch": out_ch, "grid": grid,
            "matrix": [x / 65536.0 for x in mat], "in_ent": in_ent, "out_ent": out_ent,
            "in_tbl": in_tbl, "clut": clut, "out_tbl": out_tbl,
            "clut_off": clut_off, "clut_bytes": (grid ** in_ch) * out_ch * 2}


def get_tag_xyz(b: bytes, off: int) -> np.ndarray:
    return np.array(struct.unpack_from(">3i", b, off + 8), dtype=np.float64) / 65536.0


def get_tag_curv(b: bytes, off: int) -> dict:
    n = struct.unpack_from(">I", b, off + 8)[0]
    if n == 0:
        return {"gamma": 1.0, "vals": None}
    if n == 1:
        return {"gamma": struct.unpack_from(">H", b, off + 12)[0] / 256.0, "vals": None}
    vals = np.frombuffer(b, dtype=">u2", count=n, offset=off + 12).astype(np.int64)
    return {"gamma": None, "vals": vals, "n": n}


# ---------------------------------------------------------------- Lab/Lch encodings
def lab16_to_lab(lab16: np.ndarray) -> np.ndarray:
    """ICC Lab16 -> (L*, a*, b*). L16 0..65535 = 0..100, a/b16 = (a*+128)*256."""
    x = lab16.astype(np.float64)
    out = np.empty_like(x)
    out[..., 0] = x[..., 0] * (100.0 / 65535.0)
    out[..., 1] = x[..., 1] / 256.0 - 128.0
    out[..., 2] = x[..., 2] / 256.0 - 128.0
    return out


def lab_to_lab16(L, a, b) -> np.ndarray:
    L16 = np.clip(np.round(np.asarray(L) * 65535.0 / 100.0), 0, 65535)
    a16 = np.clip(np.round(np.asarray(a) * 256.0 + 32768.0), 0, 65535)
    b16 = np.clip(np.round(np.asarray(b) * 256.0 + 32768.0), 0, 65535)
    return np.stack([L16, a16, b16], axis=-1).astype(np.uint16)


def lab_to_lch16_a(lab16: np.ndarray) -> np.ndarray:
    """CML10 XForm3 (spac Lab -> NKLch2 Lch) plug-in, fitted on 753,312 runtime samples:
       L16  = L16                                   (100% exact)
       da = a16-32768; db = b16-32768
       C16  = rint_f32(sqrt_f32(da^2 + db^2))       (100% exact, float32)
       h16  = round(atan2(db,da) mod 2pi * 65536/(2pi))  (74.1% exact, |err|<=1 LSB)
       h stored as unsigned 16-bit binary angle (65536 = 360 deg, wraps mod 65536).
    """
    lab = lab16.astype(np.int64)
    L = lab[..., 0]
    da = (lab[..., 1] - 32768).astype(np.float32)
    db = (lab[..., 2] - 32768).astype(np.float32)
    C = np.rint(np.sqrt(da * da + db * db)).astype(np.int64)
    a64 = np.arctan2(db.astype(np.float64), da.astype(np.float64))
    turns = (a64 % (2.0 * np.pi)) * (65536.0 / (2.0 * np.pi))
    H = np.rint(turns).astype(np.int64) % 65536
    out = np.empty_like(lab16)
    out[..., 0] = L.astype(np.uint16)
    out[..., 1] = np.clip(C, 0, 65535).astype(np.uint16)
    out[..., 2] = H.astype(np.uint16)
    return out


def lch16_to_lab_a(lch16: np.ndarray) -> np.ndarray:
    """CML10 XForm5 (NKLch2 Lch -> spac Lab) plug-in, fitted on 753,312 runtime samples:
       L16 = L16                                    (100% exact)
       ang = h16 * 360/65536 (rad = h16 * 2pi/65536)
       a16 = 32768 + trunc(C16*cos(ang)); b16 = 32768 + trunc(C16*sin(ang))
       (94.3% / 93.1% exact, |err|<=1 LSB).
    """
    x = lch16.astype(np.float64)
    L = x[..., 0]
    C = x[..., 1]
    rad = x[..., 2] * (2.0 * np.pi / 65536.0)
    da = np.trunc(C * np.cos(rad)).astype(np.int64)
    db = np.trunc(C * np.sin(rad)).astype(np.int64)
    out = np.empty_like(lch16)
    out[..., 0] = L.astype(np.uint16)
    out[..., 1] = np.clip(32768 + da, 0, 65535).astype(np.uint16)
    out[..., 2] = np.clip(32768 + db, 0, 65535).astype(np.uint16)
    return out


# ---------------------------------------------------------------- h730 tetrahedral 65^3
H730_DEFAULT = {"scale": 16.000244140625, "dims": (65, 65, 65),
                "strides": (12675, 195, 3), "round": True}


def h730_scale_cell(rgb16: np.ndarray, scale: float | None = None, rounding: str = "rint"):
    """Exact fixed-point integer conversion for tetrahedral grid lookup:
       cvtdq2ps -> mulps float32 scale -> cvtps2dq (MXCSR round-to-nearest-even)
       cell = scaled >> 14 (psrld);  frac = scaled & 0x3fff (pand 0x3fff)
    `rounding='rint'` = cvtps2dq; 'trunc' kept for A/B diagnostics / scalar-tail probe.
    """
    sc = np.float32(16.000244140625 if scale is None else scale)
    v = rgb16.astype(np.float32) * sc
    if rounding == "rint":
        scaled = np.rint(v).astype(np.int64)
    else:
        scaled = np.trunc(v).astype(np.int64)
    cell = scaled >> 14
    frac = scaled & 0x3FFF
    return cell, frac


def h730_tetrahedral(rgb16: np.ndarray, clut: np.ndarray, vector_path: bool = True,
                     scale: float | None = None) -> np.ndarray:
    """Exact tetrahedral interpolation on 65^3 Lab16 CLUT.

    rgb16: (...,3) uint16 input RGB (pre-CMS working RGB).
    clut : (65,65,65,3) uint16 Lab16 LUT (index order idx=(R*65+G)*65+B, from h730+0x3b8).
    Returns (...,3) uint16 Lab16.

    Vertex order / weights (scalar tetrahedral interpolation tail):
      sort network on (R,G,B) fractions (bits keep original channel stride):
        if Bf < Rf: swap(pos R, pos B);  if Gf < pos0: swap(pos0,G);  if pos2 < pos1: swap(pos1,pos2)
      axes d0,d1,d2 = original channel ids in descending frac order (stable on ties via network)
      base cell = (cellR*12675 + cellG*195 + cellB*3)
      step_c = stride_c if cell_c < 64 else 0        (edge clamp)
      out_c = (w0*LUT[base][c] + w1*LUT[base+s[d0]][c] + w2*LUT[base+s[d0]+s[d1]][c]
               + w3*LUT[base+s[d0]+s[d1]+s[d2]][c] + 0x2000) >> 14
      w0 = 0x4000-f0, w1 = f0-f1, w2 = f1-f2, w3 = f2   (f0>=f1>=f2 sorted fractions)
    If vector_path=True the first floor(n/4)*4 pixels use the SSE path (no +0x2000, pmaddwd);
    the last n%4 pixels use the scalar path.  (Kept for A/B testing against runtime.)
    """
    orig_shape = rgb16.shape
    x = np.asarray(rgb16, dtype=np.uint16).reshape(-1, 3)
    n = x.shape[0]
    out = np.empty((n, 3), dtype=np.uint16)
    dims = (65, 65, 65)
    strides = (12675, 195, 3)
    scale = 16.000244140625 if scale is None else scale
    lut1d = clut.reshape(-1).astype(np.int64)   # u16 elements, triplet index = base//3

    cell, frac = h730_scale_cell(x, scale, rounding="rint")
    cell = np.minimum(cell, np.array(dims) - 1)
    step = np.where(cell < (np.array(dims) - 1), np.array(strides), 0)
    base = cell[:, 0] * strides[0] + cell[:, 1] * strides[1] + cell[:, 2] * strides[2]

    n_vec = (n // 4) * 4 if vector_path else 0
    for lo, hi, is_vec in ((0, n_vec, True), (n_vec, n, False)):
        if hi <= lo:
            continue
        fr = frac[lo:hi]
        st = step[lo:hi]
        bs = base[lo:hi]
        # descending sort, stable on (R,G,B) ties -- equivalent to the asm sorting network:
        #  if R>B swap; if min(R,B)>G swap; if mid>max swap  -> pos0=min, pos1=mid, pos2=max
        order = np.argsort(-fr, axis=1, kind="stable")
        f = np.take_along_axis(fr, order, axis=1)
        s = np.take_along_axis(st, order, axis=1)
        f0, f1, f2 = f[:, 0], f[:, 1], f[:, 2]      # max, mid, min fractions
        s0, s1, s2 = s[:, 0], s[:, 1], s[:, 2]      # steps of max, mid, min axis
        b3 = bs[:, None] + np.array([0, 1, 2])[None, :]
        i0 = b3
        i1 = b3 + s0[:, None]
        i2 = i1 + s1[:, None]
        i3 = i2 + s2[:, None]
        # weights: base = 0x4000-fmax; +max = fmax-fmid; +max+mid = fmid-fmin; +all = fmin
        w0 = 0x4000 - f0
        w1 = f0 - f1
        w2 = f1 - f2
        w3 = f2
        acc = (w0[:, None] * lut1d[i0] + w1[:, None] * lut1d[i1] + w2[:, None] * lut1d[i2]
               + w3[:, None] * lut1d[i3])
        if is_vec:
            # SSE path: LUT+0x8000 -> pmaddwd -> psrad 14 -> packssdw -> +0x8000
            # == clamp(floor(sum(w*LUT)/16384), 0, 65535); no +0x2000 rounding.
            out[lo:hi] = np.clip(acc >> 14, 0, 65535).astype(np.uint16)
        else:
            out[lo:hi] = np.clip((acc + 0x2000) >> 14, 0, 65535).astype(np.uint16)
    return out.reshape(orig_shape)


def load_id268_clut(icc_bytes: bytes) -> np.ndarray:
    """Extract 65^3x3 u16 CLUT from ID268 A2B0 mft2 (index order (R,G,B))."""
    info = parse_icc(icc_bytes)
    off, sz = info["tags"]["A2B0"]
    m = parse_mft2(icc_bytes, off, sz)
    g = m["grid"]
    assert g == 65 and m["in_ch"] == 3 and m["out_ch"] == 3
    return m["clut"].reshape(g, g, g, 3).astype(np.uint16)


# ---------------------------------------------------------------- CML10 generic 3D LUT (trilinear)
def trilinear_3d(lut: np.ndarray, rgb16: np.ndarray, scale_in: float = 65535.0,
                 scale_out: float = 1.0) -> np.ndarray:
    """Separable trilinear 3D LUT (CML10 TMultiLut family style).
    lut: (N,N,N,C) float/u16; rgb16 (...,3) integer inputs mapped 0..65535 -> 0..N-1."""
    N = lut.shape[0]
    x = np.asarray(rgb16, dtype=np.float64) / scale_in * (N - 1)
    i0 = np.clip(np.floor(x).astype(np.int64), 0, N - 2)
    f = x - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    L = lut.astype(np.float64)
    c00 = L[r0, g0, b0] * (1 - fr) + L[r0 + 1, g0, b0] * fr
    c01 = L[r0, g0 + 1, b0] * (1 - fr) + L[r0 + 1, g0 + 1, b0] * fr
    c10 = L[r0, g0, b0 + 1] * (1 - fr) + L[r0 + 1, g0, b0 + 1] * fr
    c11 = L[r0, g0 + 1, b0 + 1] * (1 - fr) + L[r0 + 1, g0 + 1, b0 + 1] * fr
    return ((c00 * (1 - fg) + c01 * fg) * (1 - fb) + (c10 * (1 - fg) + c11 * fg) * fb) * scale_out


def apply_mft2(lut_dict: dict, x16: np.ndarray) -> np.ndarray:
    """Generic ICC mft2 (lut16Type) evaluation: input tables -> 3D CLUT -> output tables."""
    nd = lut_dict["in_ch"]
    x = np.asarray(x16, dtype=np.float64)
    in_ent = lut_dict["in_ent"]
    if in_ent > 1:
        idx = np.clip(x / 65535.0 * (in_ent - 1), 0, in_ent - 1.0000001)
        i0 = np.floor(idx).astype(np.int64)
        f = idx - i0
        chans = []
        for c in range(nd):
            t = lut_dict["in_tbl"][c].astype(np.float64)
            chans.append(t[i0[..., c]] * (1 - f[..., c]) + t[np.minimum(i0[..., c] + 1, in_ent - 1)] * f[..., c])
        x = np.stack(chans, axis=-1)
    g = lut_dict["grid"]
    lut = lut_dict["clut"].reshape(g, g, g, lut_dict["out_ch"])
    y = trilinear_3d(lut, x, scale_in=65535.0)
    oe = lut_dict["out_ent"]
    if oe > 1:
        idx = np.clip(y / 65535.0 * (oe - 1), 0, oe - 1.0000001)
        i0 = np.floor(idx).astype(np.int64)
        f = idx - i0
        chans = []
        for c in range(lut_dict["out_ch"]):
            t = lut_dict["out_tbl"][c].astype(np.float64)
            chans.append(t[i0[..., c]] * (1 - f[..., c]) + t[np.minimum(i0[..., c] + 1, oe - 1)] * f[..., c])
        y = np.stack(chans, axis=-1)
    return y


# ---------------------------------------------------------------- final Lab16 -> sRGB
# ICC PCS D50 white (from spac / nklch2 wtpt tags)
D50 = np.array([0.9642, 1.0, 0.82491])
# CIE constants
_LAB_EPS = 216.0 / 24389.0
_LAB_KAPPA = 24389.0 / 27.0


def lab_to_xyz_d50(L, a, b, white=D50) -> np.ndarray:
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0
    xr = np.where(fx ** 3 > _LAB_EPS, fx ** 3, (116.0 * fx - 16.0) / _LAB_KAPPA)
    yr = np.where(L > _LAB_KAPPA * _LAB_EPS, fy ** 3, L / _LAB_KAPPA)
    zr = np.where(fz ** 3 > _LAB_EPS, fz ** 3, (116.0 * fz - 16.0) / _LAB_KAPPA)
    return np.stack([xr * white[0], yr * white[1], zr * white[2]], axis=-1)


def bradford_matrix(src_white=D50, dst_white=np.array([0.95047, 1.0, 1.08883])) -> np.ndarray:
    M = np.array([[0.8951, 0.2664, -0.1614],
                  [-0.7502, 1.7135, 0.0367],
                  [0.0389, -0.0685, 1.0296]])
    src = M @ src_white
    dst = M @ dst_white
    return np.linalg.inv(M) @ np.diag(dst / src) @ M


def srgb_encode_analytic(x):
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def srgb_linear_from_profile_table(v12: np.ndarray, curv_vals: np.ndarray) -> np.ndarray:
    """Apply mntr curv table as device->linear map (curv_vals[i]/65535 for index i/4095)."""
    g = len(curv_vals)
    idx = np.clip(v12.astype(np.float64) / 65535.0 * (g - 1), 0, g - 1.0000001)
    i0 = np.floor(idx).astype(np.int64)
    f = idx - i0
    t = curv_vals.astype(np.float64) / 65535.0
    return t[i0] * (1 - f) + t[np.minimum(i0 + 1, g - 1)] * f


def lab16_to_srgb(lab16: np.ndarray, srgb_icc: bytes, mode: str = "d50_matrix",
                  clip: bool = True, assets=None, trc_table=None) -> np.ndarray:
    """Final display conversion: Lab16 (PCS D50) -> sRGB float [0,1], shape (...,3).

    mode:
      'd50_matrix'   : use the profile's D50-adapted rXYZ/gXYZ/bXYZ matrix directly (ICC v2 PCS D50).
      'bradford_d65' : convert XYZ D50 -> D65 (Bradford) then standard sRGB D65 matrix.
      'profile_trc'  : like d50_matrix but linearize with the profile's 4096-entry curv LUT (inverse LUT).
      'cml10_exact'  : Bit-exact ICC D50 Lab16 -> sRGB16 pipeline (float32
                       Lab16->XYZ->linear RGB, runtime-dumped 65536-entry TRC table,
                       cvtps2dq round-nearest-even -> RGB16 -> /65535). 0 LSB vs runtime
                       row probes (1872/1872 components) and equivalent to d50_matrix on
                       real tiles (old-exact bias ~0.01 code8).  Not the default: on
                       out-of-gamut Hald probes the d50_matrix path matches the official
                       9-preset benchmark cubes slightly better (see A3 FINDINGS).
    Output is sRGB-encoded (inverse TRC), clipped to [0,1].
    """
    if mode == "cml10_exact":
        return lab16_to_srgb_cml10_exact(lab16, assets=assets, trc_table=trc_table)
    info = parse_icc(srgb_icc)
    tags = info["tags"]
    M = np.stack([get_tag_xyz(srgb_icc, tags[k][0]) for k in ("rXYZ", "gXYZ", "bXYZ")], axis=1)
    lab = lab16_to_lab(lab16)
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    XYZ = lab_to_xyz_d50(L, a, b, D50)
    if mode == "bradford_d65":
        A = bradford_matrix(D50, np.array([0.95047, 1.0, 1.08883]))
        XYZ = XYZ @ A.T
        M = np.array([[0.4124564, 0.3575761, 0.1804375],
                      [0.2126729, 0.7151522, 0.0721750],
                      [0.0193339, 0.1191920, 0.9503041]])
    lin = XYZ @ np.linalg.inv(M).T
    if mode == "profile_trc":
        # build inverse of curv table: linear u16 -> device 0..65535
        cv = get_tag_curv(srgb_icc, tags["rTRC"][0])["vals"].astype(np.float64) / 65535.0
        lv = np.linspace(0.0, 1.0, len(cv))
        # curve may be non-monotonic at low end? enforce monotone for inverse
        cm = np.maximum.accumulate(cv)
        out = np.empty_like(lin)
        for c in range(3):
            dev = np.interp(np.clip(lin[..., c], 0, 1), cm, lv)
            out[..., c] = dev
        lin_out = out
    else:
        lin_out = srgb_encode_analytic(lin)
    if clip:
        lin_out = np.clip(lin_out, 0.0, 1.0)
    return lin_out


# ---------------------------------------------------------------------------
# SECTION A3 -- Exact ICC D50 Lab16 -> sRGB16 pipeline (opt-in)
# (runtime asset key
#  'cml10_trc_srgb_f32' = 65536-entry float32 TRC table dumped from the filter)
# ---------------------------------------------------------------------------
_CML10_MATRIX = np.array([
    [3.133962392807007, -1.6169873476028442, -0.4906441867351532],
    [-0.9788071513175964, 1.9161872863769531, 0.033450618386268616],
    [0.07197851687669754, -0.22897450625896454, 1.4055967330932617],
], dtype=np.float32)


def cml10_trc_table(assets=None, trc_table=None) -> np.ndarray:
    """65536-entry float32 sRGB TRC table for exact Lab16 -> sRGB16 conversion."""
    if trc_table is not None:
        t = np.asarray(trc_table, dtype="<f4")
    else:
        a = assets if assets is not None else load_assets()
        if "cml10_trc_srgb_f32" not in a:
            raise KeyError("asset 'cml10_trc_srgb_f32' missing (required for mode='cml10_exact')")
        t = np.asarray(a["cml10_trc_srgb_f32"], dtype="<f4")
    if t.size != 65536:
        raise ValueError("cml10 TRC table must have 65536 float32 entries, got %d" % t.size)
    return t


def _cml10_lab16_to_xyz_f32(lab16: np.ndarray) -> np.ndarray:
    """Exact kernel_fn Lab16 -> XYZ (D50) in float32."""
    F = np.float32
    x = np.asarray(lab16, dtype=np.uint16).reshape(-1, 3)
    L16 = x[:, 0].astype(F)
    a16 = x[:, 1].astype(F)
    b16 = x[:, 2].astype(F)
    Ls = (L16 * F(100.0 / 65535.0)).astype(F)
    fy = ((Ls + F(16.0)) * F(1.0 / 116.0)).astype(F)
    Y_big = (fy * fy * fy).astype(F)
    # Standard Lab decode for L* <= 8: Y = L* / kappa (scalar branch of kernel_fn)
    Y_small = (Ls * F(0.0011070564598794539)).astype(F)
    Y = np.where(Ls > F(8.0), Y_big, Y_small).astype(F)
    da = ((a16 - F(32768.0)) * F(0.00390625)).astype(F)
    db = ((b16 - F(32768.0)) * F(0.00390625)).astype(F)
    fx = (fy + (da * F(0.002)).astype(F)).astype(F)
    fz = (fy - (db * F(0.005)).astype(F)).astype(F)

    def f(v):
        v = v.astype(F)
        cube = (v * v * v).astype(F)
        lin = ((v - F(0.137931034)) * F(0.12841855)).astype(F)
        return np.where(v > F(0.2068966), cube, lin).astype(F)

    X = (f(fx) * F(0.9642)).astype(F)
    Z = (f(fz) * F(0.8249)).astype(F)
    return np.stack([X, Y, Z], axis=1).astype(F)


def _cml10_xyz_to_linear_rgb_f32(xyz: np.ndarray, matrix=None) -> np.ndarray:
    """Exact kernel_fn matrix product (float32, two adds per output)."""
    F = np.float32
    M = _CML10_MATRIX if matrix is None else np.asarray(matrix, dtype=F)
    x = np.asarray(xyz, dtype=F).reshape(-1, 3)
    out = np.empty((x.shape[0], 3), dtype=F)
    for c in range(3):
        out[:, c] = ((x[:, 0] * M[c, 0] + x[:, 1] * M[c, 1]) + x[:, 2] * M[c, 2]).astype(F)
    return out


def _cml10_trc_apply_f32(lin: np.ndarray, table: np.ndarray) -> np.ndarray:
    """Exact kernel_fn type-5 table lookup -> float32 out [0,65535]."""
    F = np.float32
    T = table
    v = (np.asarray(lin, dtype=F) * F(65535.0)).astype(F)
    v = np.clip(v, F(0.0), F(65535.0)).astype(F)
    idx = np.trunc(v).astype(np.int64)
    frac = (v - idx.astype(F)).astype(F)
    idx2 = np.minimum(idx + 1, 65535)
    val = (T[idx].astype(F) * (F(1.0) - frac) + T[idx2].astype(F) * frac).astype(F)
    return val.astype(F)


def lab16_to_rgb16_cml10_exact(lab16: np.ndarray, assets=None, trc_table=None) -> np.ndarray:
    """Exact Lab16 (ICC D50 PCS) -> sRGB RGB16 (uint16) as done by CFltLabRGBGuts."""
    T = cml10_trc_table(assets, trc_table)
    orig = np.asarray(lab16).shape
    lab = np.asarray(lab16, dtype=np.uint16).reshape(-1, 3)
    xyz = _cml10_lab16_to_xyz_f32(lab)
    lin = _cml10_xyz_to_linear_rgb_f32(xyz)
    val = _cml10_trc_apply_f32(lin, T)
    out = np.rint(val).astype(np.int64)  # cvtps2dq = round to nearest even
    return np.clip(out, 0, 65535).astype(np.uint16).reshape(orig)


def lab16_to_srgb_cml10_exact(lab16: np.ndarray, assets=None, trc_table=None) -> np.ndarray:
    """Exact CFltLabRGBGuts Lab16 -> sRGB float [0,1] (RGB16 / 65535)."""
    return lab16_to_rgb16_cml10_exact(lab16, assets=assets, trc_table=trc_table).astype(np.float64) / 65535.0


# ---------------------------------------------------------------- high-level chain helpers
def id268_rgb_to_lab(rgb16: np.ndarray, clut65: np.ndarray, vector_path: bool = True) -> np.ndarray:
    """h730 stage: working RGB16 -> Lab16 via the 65^3 LUT (tetrahedral, 0 LSB exact vs runtime)."""
    return h730_tetrahedral(rgb16, clut65, vector_path=vector_path)


def cml_lab_to_srgb(lab16: np.ndarray, srgb_icc: bytes, mode: str = "d50_matrix") -> np.ndarray:
    """Lab16 (post NKCM XForm5) -> sRGB [0,1]."""
    return lab16_to_srgb(lab16, srgb_icc, mode=mode)


def full_downstream_chain(rgb16: np.ndarray, clut65: np.ndarray, nklch2_icc: bytes,
                          srgb_icc: bytes, vector_path: bool = True,
                          lch_mode: str = "observed") -> np.ndarray:
    """RGB16 -> h730 tetra -> XForm3 Lab->Lch -> XForm5 Lch->Lab -> sRGB [0,1]."""
    lab1 = h730_tetrahedral(rgb16, clut65, vector_path=vector_path)
    lch = lab_to_lch16_a(lab1)
    if lch_mode == "observed":
        lab2 = lch16_to_lab_a(lch)
    else:
        # generic profile-driven mft2 evaluation (identity 17^3 LUTs of NKLch2)
        info = parse_icc(nklch2_icc)
        off, sz = info["tags"]["B2A0"]
        lab2 = np.round(apply_mft2(parse_mft2(nklch2_icc, off, sz), lch)).astype(np.uint16)
    return lab16_to_srgb(lab2, srgb_icc)


# ===========================================================================
# SECTION F1b -- kernel_fn 65^3 KaijiEngine kernel (verbatim from f1_engine65/scripts/kernel65.py)
# ===========================================================================
GRID = 65
S_SIZE = 0x34370

S_OFFSETS = {
    "rgb2xyz_matrix_f64": 0x000,       # 9 x f64 (3x3 row-major)
    "shaper_lo_clamp_s16": 0x04C,      # s16; lower clamp = -value
    "shaper_r_u16": 0x1D4,             # 4096 u16
    "shaper_g_u16": 0x21D4,            # 4096 u16
    "shaper_b_u16": 0x41D4,            # 4096 u16
    "hue_tables6_s16": 0x213C6,        # 6 x 32 s16 (stride 0x40)  -> v57,v68,v58,v69,v67,v66
    "matrix3x3_s16": 0x61D4,           # 9 s16
    "coefs12_s32": 0x61F8,             # 12 s32
    "hue_tables10_s16": {
        "h0": 0x65AA, "h1": 0x65EA, "h2": 0x662A, "h3": 0x666A, "h4": 0x66AA,
        "h5": 0x66EA, "h6": 0x672A, "h7": 0x676A, "h8": 0x6528, "h9": 0x67AA,
    },                                 # each 64 s16
    "lut_u16": {
        "L0_6bc6": 0x6BC6, "L1_8bc6": 0x8BC6, "L2_abc6": 0xABC6, "L3_cbc6": 0xCBC6,
        "L4_ebc6": 0xEBC6, "G_10bc6": 0x10BC6, "R_12bc6": 0x12BC6, "Z_14bc6": 0x14BC6,
        "Y_16bc6": 0x16BC6, "L8_18bc6": 0x18BC6, "L9_1abc6": 0x1ABC6, "CL_1cbc6": 0x1CBC6,
        "X_1ebc6": 0x1EBC6, "COS_20bc6": 0x20BC6, "SIN_20fc6": 0x20FC6,
    },
    "hue_anim_s16": 0x2154A,           # 2 s16 (B, A anchors)
    "hue_anim_coef_s32": 0x23758,      # s32
    "post_matrix_offsets_s16": 0x2376E,  # 3 s16
    "post_matrix_s16": 0x2375C,        # 9 s16
    "post_lut_u16": 0x23774,           # 32 u16
    "post_lut2_u16": 0x23836,          # 4096 u16
    "lut_q20_s32": 0x26044,            # 4096 s32
    "lut_q20b_s32": 0x2A044,           # 4096 s32
    "fine_curve_u16": 0x2E246,         # 4096 u16
    "fine_matrix_s16": 0x30246,        # 3x3 s16 + 3 bias s16 (0x30258..0x3025c)
    "fine_min_bias_u16": 0x3025E,      # u16
    "fine_max_bias_u16": 0x30260,      # u16
    "fine_shift_u16": 0x30262,         # u16 (& 0x1f)
    "fine_gain_b_u16": 0x30264,        # u16
    "fine_gain_a_u16": 0x30266,        # u16
    "tone_a_u16": 0x3036C,             # 4096 u16
    "tone_b_u16": 0x3236C,             # 4096 u16
}

# Static Color Blender table: 32 packed pairs of s16 (also read as u8 indices).
HUE_PAIRS = np.array([
    (0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7), (7, 16),
    (8, 9), (9, 10), (10, 11), (11, 12), (12, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20), (20, 21), (21, 22), (22, 23), (23, 24),
    (8, 25), (25, 26), (26, 27), (27, 28), (28, 29), (29, 30), (30, 31), (31, 24),
], dtype=np.int32)
_PAIR_LO = np.ascontiguousarray(HUE_PAIRS[:, 0])
_PAIR_HI = np.ascontiguousarray(HUE_PAIRS[:, 1])

# Constants read from reference engine .rdata (see pe_consts.py output)
C_D050 = 0.04045
C_NEG_D050 = -0.04045
C_SRGB_A = 0.9478672985781991       # 1/1.055
C_SRGB_B = 0.05213270142180095      # 0.055/1.055
C_SRGB_GAMMA = 2.4
C_SRGB_LIN = 0.07739938080495357    # 1/12.92
C_GAMMA_MODE1 = 2.19921875
C_MODE1_LIN = 0.03125
C_XMAX = 0.9642
C_XSCALE = 1.0371292263015972
C_ZMAX = 0.8249
C_ZSCALE = 1.212268153715602
C_EPS = 0.008856
C_KAPPA = 7.787
C_KAPPA_C = 0.13793103448275862
C_LSCALE = 652.8000000000001
C_ABSCALE = 256.0
C_ABOFF = 32768.5

_I32 = np.int32


def _u16(s, off, n):
    return np.frombuffer(s, dtype="<u2", count=n, offset=off).astype(_I32)


def _s16(s, off, n):
    return np.frombuffer(s, dtype="<i2", count=n, offset=off).astype(_I32)


def _s32(s, off, n):
    return np.frombuffer(s, dtype="<i4", count=n, offset=off).astype(_I32)


def _sign_shift(x):
    return 31 if x.dtype == np.int32 else 63


def round_sym(x, shift):
    """Round half away from zero for x / 2**shift == (x + half - (x<0)) >> shift.

    Mutates and returns `x`; every caller passes a freshly computed temporary.
    """
    x += (1 << (shift - 1)) + (x >> _sign_shift(x))
    return x >> shift


def trunc_div(x, shift):
    """Integer division toward zero by 2**shift == (x + (x>>31 & mask)) >> shift.

    Mutates and returns `x`; every caller passes a freshly computed temporary.
    """
    x += (x >> _sign_shift(x)) & ((1 << shift) - 1)
    return x >> shift


def clamp(x, lo, hi):
    return np.clip(x, lo, hi)


def _srgb_oetf(x, mode):
    """Linear -> sRGB code value as in the original (mode 0/3 piecewise, mode 1 power).

    x is already clamped to [0, 1]; the original's negative branch (x <= -0.04045)
    is therefore unreachable and omitted.
    """
    x = np.clip(x, 0.0, 1.0)
    if mode == 1:
        y = np.power(x, C_GAMMA_MODE1)
        return np.maximum(y, x * C_MODE1_LIN)
    pos = np.power(x * C_SRGB_A + C_SRGB_B, C_SRGB_GAMMA)
    return np.where(x > C_D050, pos, x * C_SRGB_LIN)


def eval_clut65(s, dim=GRID, mode=0):
    """Evaluate the full dim^3 CLUT from the 0x34370-byte s table region.

    Returns uint16 array (dim, dim, dim, 3); channel order L, a, b; axis order R, G, B.
    """
    if len(s) < S_SIZE:
        raise ValueError("s buffer too short: %d < %d" % (len(s), S_SIZE))
    s = bytes(s)
    n = dim
    inv = 1.0 / float(n - 1)

    # ---- 1. coordinates -> 4096-entry shaper table indices (1-D per axis) -----------
    def shaper_1d():
        x = ((np.arange(n, dtype=np.float64) * inv) * 4095.0)
        x = np.minimum(x, 4095.0) + 0.5
        return np.minimum(x.astype(_I32), 4095)

    idx1 = shaper_1d()
    lo = -int(_s16(s, 0x4C, 1)[0])
    R0 = np.clip(_u16(s, 0x1D4, 4096)[idx1], lo, 4095)[:, None, None]
    G0 = np.clip(_u16(s, 0x21D4, 4096)[idx1], lo, 4095)[None, :, None]
    B0 = np.clip(_u16(s, 0x41D4, 4096)[idx1], lo, 4095)[None, None, :]

    # ---- 2. 3x3 s16 matrix: per-product round >>6, sum round >>3 ---------------------
    M = _s16(s, 0x61D4, 9).reshape(3, 3)
    row0 = (round_sym(int(M[0, 0]) * R0, 6) + round_sym(int(M[0, 1]) * G0, 6)
            + round_sym(int(M[0, 2]) * B0, 6))
    R1 = np.clip(round_sym(row0, 3), 0, 4095)
    row1 = (round_sym(int(M[1, 0]) * R0, 6) + round_sym(int(M[1, 1]) * G0, 6)
            + round_sym(int(M[1, 2]) * B0, 6))
    G1 = np.clip(round_sym(row1, 3), -4096, 4095)
    row2 = (round_sym(int(M[2, 0]) * R0, 6) + round_sym(int(M[2, 1]) * G0, 6)
            + round_sym(int(M[2, 2]) * B0, 6))
    B1 = np.clip(round_sym(row2, 3), -4096, 4095)

    # ---- 3. chroma fraction, hue sector, 6 x 32 s16 tables ----------------------------
    aG = np.minimum(np.abs(G1), 4095)      # v19
    aB = np.minimum(np.abs(B1), 4095)      # v20
    v11 = aB + aG
    nz = v11 != 0
    v9 = np.zeros_like(v11)
    np.floor_divide(aB * 512 + (v11 >> 1), np.where(nz, v11, 1), out=v9)
    v9[nz] = np.clip(v9[nz], 0, 511)
    v26 = v9 & 63
    sector = np.where(B1 >= 1, (G1 >= 0).astype(_I32) + 2,
                      (G1 >= 1).astype(_I32))
    v13 = (v9 >> 6) + sector * 8
    row_lo = _PAIR_LO[v13]
    row_hi = _PAIR_HI[v13]

    hue6 = _s16(s, 0x213C6, 6 * 32).reshape(6, 32)

    def interp_hue(tbl, shift, lo_cl, hi_cl, base_mul=4):
        base = tbl[row_lo]
        return np.clip(round_sym((tbl[row_hi] - base) * v26, shift) + base * base_mul, lo_cl, hi_cl)

    v57 = interp_hue(hue6[0], 4, -0x800, 0x7FF)
    v68 = interp_hue(hue6[1], 4, -0x800, 0x7FF)
    v58 = interp_hue(hue6[2], 4, -0x800, 0x7FF)
    v69 = interp_hue(hue6[3], 4, -0x800, 0x7FF)
    v67 = interp_hue(hue6[4], 4, -0x800, 0x7FF)
    v66 = interp_hue(hue6[5], 4, -0x800, 0x7FF)

    # ---- 4. 10 x 64 s16 tables (round /64, clamp +-0x200) -----------------------------
    h = {}
    for k, off in (("h0", 0x65AA), ("h1", 0x65EA), ("h2", 0x662A), ("h3", 0x666A),
                   ("h4", 0x66AA), ("h5", 0x66EA), ("h6", 0x672A), ("h7", 0x676A),
                   ("h8", 0x6528), ("h9", 0x67AA)):
        h[k] = interp_hue(_s16(s, off, 64), 6, -0x200, 0x1FF, base_mul=1)
    h0, h1, h2, h3, h4 = h["h0"], h["h1"], h["h2"], h["h3"], h["h4"]
    h5, h6, h7, h8, h9 = h["h5"], h["h6"], h["h7"], h["h8"], h["h9"]

    # ---- 5. weights and 12 coefficient products ---------------------------------------
    w = np.minimum((np.abs(aB - aG) + 2 * v11 + 2) >> 2, 0x7FFF)   # dmg >= 0, round /4
    coef = _s32(s, 0x61F8, 12)
    wide = int(np.abs(coef).max()) * 0x7FFF > 0x7FFFFFFF
    def wmul(c):
        if wide:
            return np.clip(w.astype(np.int64) * int(c), 0, 4095).astype(_I32)
        return np.clip(w * int(c), 0, 4095)
    p0 = wmul(coef[0]); p1 = wmul(coef[1]); p2 = wmul(coef[2]); p3 = wmul(coef[3])
    p4 = wmul(coef[4])
    p5 = np.clip(R1 * int(coef[5]), 0, 4095)
    p6 = np.clip(R1 * int(coef[6]), 0, 4095)
    p7 = wmul(coef[7]); p8 = wmul(coef[8]); p9 = wmul(coef[9])
    p10 = np.clip((4095 - R1) * int(coef[10]), 0, 4095)
    p11 = wmul(coef[11])

    # ---- 6. LUT clusters A (6bc6/8bc6/abc6), B (cbc6/ebc6) ---------------------------
    A0 = np.clip((256 - h0) + round_sym(_u16(s, 0x6BC6, 4096)[p0] * h0, 8), 0, 0x7FF)
    A1 = np.clip((256 - h1) + round_sym(_u16(s, 0x8BC6, 4096)[p1] * h1, 8), 0, 0x7FF)
    P = np.clip(round_sym(((A1.astype(np.int64) * A0) * _u16(s, 0xABC6, 4096)[p2]), 16),
                0, 0x7FF).astype(_I32)
    B0v = np.clip((256 - h2) + round_sym(_u16(s, 0xCBC6, 4096)[p3] * h2, 8), 0, 0x7FF)
    B1v = np.clip((256 - h3) + round_sym(_u16(s, 0xEBC6, 4096)[p4] * h3, 8), 0, 0x7FF)
    Bv = np.clip(round_sym(B1v * B0v, 8), 0, 0x7FF)

    # ---- 7. LUT cluster C (R/G/Y/Z) and ratio angle v22 ------------------------------
    RL = _u16(s, 0x12BC6, 4096)[p6]
    GL = _u16(s, 0x10BC6, 4096)[p5]
    YL = _u16(s, 0x16BC6, 4096)[p8]
    ZL = _u16(s, 0x14BC6, 4096)[p7]
    X1 = np.clip((256 - h4) + round_sym(GL * h4, 8), 0, 0x7FF)
    X2 = np.clip((256 - h5) + round_sym(RL * h5, 8), 0, 0x7FF)
    Xp = np.clip(round_sym(X2 * X1, 8), 0, 0x7FF)
    Y1 = np.clip(round_sym(ZL * h6, 8), -0x200, 0x1FF)
    Y2 = np.clip(round_sym(YL * h7, 8), -0x200, 0x1FF)
    v22 = np.clip(((Y2 + Y1) >> 1) + 256, 0, 511)

    # ---- 8. LUT cluster D (18bc6/1abc6/1cbc6/1ebc6) + h8 + cos/sin -------------------
    tD = round_sym(_u16(s, 0x18BC6, 4096)[p9].astype(np.int64) * _u16(s, 0x1ABC6, 4096)[p10], 8)
    tD = np.clip(tD, 0, 0x7FFFFFFF).astype(_I32)
    TD = np.clip(256 - tD, 0, 0x3FF)
    T2 = np.clip((256 - h8) + round_sym(TD * h8, 8), 0, 0x3FF)
    lim = _u16(s, 0x1CBC6, 4096)[p11]
    u = round_sym(_s16(s, 0x1EBC6, 4096)[R1] * h9, 8)
    u = np.clip(u, -lim, lim)

    # ---- 9. combine -> Q (0..4095) ---------------------------------------------------
    Scombo = trunc_div(v66 * B1 + v67 * G1, 2) + Bv * R1 + u * 256
    Q = np.clip(round_sym(Scombo, 8), 0, 0xFFF)

    # ---- 10. chroma scale, rotation, hue-animation, post matrix ----------------------
    Cscale = np.clip((Xp.astype(np.int64) * P * T2) >> 16, 0, 0xFFF).astype(_I32)
    c1 = np.clip(round_sym(((v68 * B1 + v57 * G1) >> 8) * Cscale, 10), -0x1000, 0xFFF)
    c2 = np.clip(round_sym(((v69 * B1 + v58 * G1) >> 8) * Cscale, 10), -0x1000, 0xFFF)
    cosv = _s16(s, 0x20BC6, 512)[v22]
    sinv = _s16(s, 0x20FC6, 512)[v22]
    r1 = np.clip(round_sym(c1 * cosv - c2 * sinv, 10), -0x1000, 0xFFF)
    r2 = np.clip(round_sym(c1 * sinv + c2 * cosv, 10), -0x1000, 0xFFF)
    anim_c = int(_s32(s, 0x23758, 1)[0])
    anchors = _s16(s, 0x2154A, 2)
    if anim_c:
        r1 = np.clip(r1 + trunc_div((int(anchors[1]) - r1).astype(np.int64) * anim_c, 10)
                     .astype(_I32), -0x1000, 0xFFF)
        r2 = np.clip(r2 + trunc_div((int(anchors[0]) - r2).astype(np.int64) * anim_c, 10)
                     .astype(_I32), -0x1000, 0xFFF)
    PM = _s16(s, 0x2375C, 9).reshape(3, 3)
    PO = _s16(s, 0x2376E, 3)
    Lum = _u16(s, 0x21758, 4096)[Q]
    pm0 = PO[0] + trunc_div(trunc_div(int(PM[0, 0]) * Lum, 7) + trunc_div(int(PM[0, 1]) * r1, 7)
                            + trunc_div(int(PM[0, 2]) * r2, 7), 3)
    pm1 = PO[1] + trunc_div(trunc_div(int(PM[1, 0]) * Lum, 7) + trunc_div(int(PM[1, 1]) * r1, 7)
                            + trunc_div(int(PM[1, 2]) * r2, 7), 3)
    pm2 = PO[2] + trunc_div(trunc_div(int(PM[2, 0]) * Lum, 7) + trunc_div(int(PM[2, 1]) * r1, 7)
                            + trunc_div(int(PM[2, 2]) * r2, 7), 3)
    v25p = np.clip(pm0, 0, 0xFFF)
    v24p = np.clip(pm1, -0x1000, 0xFFF)
    v8p = np.clip(pm2, -0x1000, 0xFFF)

    # ---- 11. second ratio + 32-entry table + 0x23836 LUT -----------------------------
    abs8 = np.abs(v8p)
    abs24 = np.abs(v24p)
    ssum = abs8 + abs24
    ratio = np.zeros_like(ssum)
    np.floor_divide(abs8 * 128 + (ssum >> 1), np.where(ssum != 0, ssum, 1), out=ratio)
    np.minimum(ratio, 0x7F, out=ratio)
    v7 = np.where(v8p >= 1, 2 + (v24p >= 0), np.where(v24p >= 1, 1, 0))
    v14 = v7 * 8 + (ratio >> 4)
    PB = _u16(s, 0x23774, 32)
    base = PB[_PAIR_LO[v14]]
    other = PB[_PAIR_HI[v14]]
    wv = np.clip(round_sym((other - base) * (ratio & 15) + base * 16, 4), 0, 0xFFF)
    lk = _u16(s, 0x23836, 4096)[v25p]
    a_sc = np.clip((lk * v8p) >> 10, -0x1000, 0xFFF)
    b_sc = np.clip((lk * v24p) >> 10, -0x1000, 0xFFF)
    ax = np.minimum(np.abs(a_sc), 0xFFF)
    by = np.minimum(np.abs(b_sc), 0xFFF)
    s_abs = np.minimum(np.abs(ax + by), 0xFFF)
    d_abs = np.minimum(np.abs(by - ax), 0xFFF)
    vr = np.minimum((d_abs + s_abs + by + ax + 2) >> 2, 0xFFF)
    v11f = np.clip((vr * wv + v25p * 0x400) >> 10, 0, 0xFFF)

    # ---- 12. final Q20 tables, fine curve, 0x30246 matrix ----------------------------
    Q20 = _s32(s, 0x26044, 4096)
    Q20B = _s32(s, 0x2A044, 4096)
    v11q = np.clip((Q20[v11f].astype(np.int64) * v25p) >> 20, 0, 0xFFF).astype(_I32)
    q13 = Q20B[v11f].astype(np.int64)
    v12q = np.clip((q13 * b_sc) >> 20, -0x1000, 0xFFF).astype(_I32)    # arithmetic shift (floor)
    v28q = np.clip((q13 * a_sc) >> 20, -0x1000, 0xFFF).astype(_I32)
    fine = _u16(s, 0x2E246, 4096)[v11q]
    FM = _s16(s, 0x30246, 9).reshape(3, 3)
    FB = _s16(s, 0x30258, 3)
    f64 = fine.astype(np.int64)
    # each product is shifted >>10 individually (arithmetic shift, floor), then summed
    fm0 = np.clip(((int(FM[0, 0]) * f64) >> 10) + ((int(FM[0, 1]) * v12q) >> 10)
                  + ((int(FM[0, 2]) * v28q) >> 10) + int(FB[0]), -0x2000, 0x1FFF)
    fm1 = np.clip(((int(FM[1, 0]) * f64) >> 10) + ((int(FM[1, 1]) * v12q) >> 10)
                  + ((int(FM[1, 2]) * v28q) >> 10) + int(FB[1]), -0x2000, 0x1FFF)
    fm2 = np.clip(((int(FM[2, 0]) * f64) >> 10) + ((int(FM[2, 1]) * v12q) >> 10)
                  + ((int(FM[2, 2]) * v28q) >> 10) + int(FB[2]), -0x2000, 0x1FFF)
    fmax = np.clip(np.maximum(np.maximum(fm0, fm1), fm2), 0, 0x1FFF).astype(_I32)
    fmin = np.minimum(np.minimum(fm0, fm1), fm2).astype(_I32)
    bias_max = int(_u16(s, 0x30260, 1)[0])
    bias_min = int(_u16(s, 0x3025E, 1)[0])
    shift = int(_u16(s, 0x30262, 1)[0]) & 0x1F
    ia = np.clip((fmax - bias_max) << shift, 0, 0xFFF)
    ib = np.clip((bias_min - fmin) << shift, 0, 0xFFF)
    v27 = _u16(s, 0x3036C, 4096)[ia]
    v23 = _u16(s, 0x3236C, 4096)[ib]
    gain_a = int(_u16(s, 0x30266, 1)[0])
    gain_b = int(_u16(s, 0x30264, 1)[0])
    t1 = trunc_div((4095 - f64) * (0x800 - v23), 10)
    t2 = trunc_div((v27 - 0x800) * f64, 10)
    if gain_a or gain_b:
        v8f = np.clip((t1 * gain_a + t2 * gain_b) >> 8, -0x1000, 0xFFF).astype(_I32)
    else:
        v8f = np.zeros_like(fmin)
    Lout = np.clip(fine + v8f, 0, 0xFFF)
    iscale = (((v23.astype(np.int64) & 0xFFFF) * (v27.astype(np.int64) & 0xFFFF)) >> 11)
    a_out = np.clip((iscale * v28q) >> 11, -0x800, 0x7FF).astype(_I32)   # arithmetic shift (floor)
    b_out = np.clip((iscale * v12q) >> 11, -0x800, 0x7FF).astype(_I32)

    # ---- 13. Lab conversion (float64) ------------------------------------------------
    l4 = Lout.astype(np.float64) * 16.0
    a4 = a_out.astype(np.float64) * 16.0
    b4 = b_out.astype(np.float64) * 16.0
    Y0 = l4 * (1.0 / 65535.0)
    v36 = np.clip(a4 * 2.139467460135805e-05 + Y0, 0.0, 1.0)
    v35 = np.clip(b4 * 2.7026779583428704e-05 + Y0, 0.0, 1.0)
    v45 = np.clip(Y0 - b4 * 5.271992065308613e-06 - a4 * 1.0904097047379264e-05, 0.0, 1.0)
    v38 = _srgb_oetf(v36, mode)
    v37 = _srgb_oetf(v45, mode)
    v39 = _srgb_oetf(v35, mode)

    MAT = np.frombuffer(s, dtype="<f8", count=9, offset=0).reshape(3, 3)
    Xn = np.maximum(v37 * MAT[0, 1] + v38 * MAT[0, 0] + v39 * MAT[0, 2], 0.0)
    Xn = np.minimum(Xn, C_XMAX) * C_XSCALE
    Yn = np.minimum(np.maximum(v37 * MAT[1, 1] + v38 * MAT[1, 0] + v39 * MAT[1, 2], 0.0), 1.0)
    Zn = np.maximum(v37 * MAT[2, 1] + v38 * MAT[2, 0] + v39 * MAT[2, 2], 0.0)
    Zn = np.minimum(Zn, C_ZMAX) * C_ZSCALE

    THIRD = 1.0 / 3.0
    fX = np.where(Xn > C_EPS, np.power(Xn, THIRD), Xn * C_KAPPA + C_KAPPA_C)
    fY = np.where(Yn > C_EPS, np.power(Yn, THIRD), Yn * C_KAPPA + C_KAPPA_C)
    fZ = np.where(Zn > C_EPS, np.power(Zn, THIRD), Zn * C_KAPPA + C_KAPPA_C)

    aa = np.clip((fX - fY) * 500.0, -128.0, 127.0)
    LL = np.clip(fY * 116.0 - 16.0, 0.0, 100.0)
    bb_ = np.clip((fY - fZ) * 200.0, -128.0, 127.0)
    L16 = (LL * C_LSCALE + 0.5).astype(np.int64)
    a16 = (aa * C_ABSCALE + C_ABOFF).astype(np.int64)
    b16 = (bb_ * C_ABSCALE + C_ABOFF).astype(np.int64)
    return np.stack([L16, a16, b16], axis=-1).astype(np.uint16)


def eval_clut65_flat(s, dim=GRID, mode=0):
    return eval_clut65(s, dim=dim, mode=mode).reshape(-1, 3)


# ===========================================================================
# SECTION F1a -- 8-colour Color Blender table generator (verbatim from f1_s_builder/scripts/blender_model.py)
# ===========================================================================
#!/usr/bin/env python

S16 = np.int16


def s16(x):
    x &= 0xffff
    return x - 0x10000 if x >= 0x8000 else x


def s32(x):
    x &= 0xffffffff
    return x - 0x100000000 if x >= 0x80000000 else x


def rd100(x):
    """kernel_fn: round-half-away-from-zero division by 100."""
    if x < 0:
        return -((-x + 50) // 100)
    return (x + 50) // 100


def rd1024(x):
    """asm CURVE_BRANCH: signed round-half-away / 1024."""
    if x < 0:
        y = x - 512
    else:
        y = x + 512
    # arithmetic shift with floor: (y + (y<0 ? 1023 : 0)) >> 10
    return (y + (1023 if y < 0 else 0)) >> 10


def rd128(x):
    """asm CURVE_BRANCH: signed round-half-away / 128."""
    if x < 0:
        y = x - 0x40
    else:
        y = x + 0x40
    return (y + (0x7f if y < 0 else 0)) >> 7


def rd2_20(x):
    """asm CURVE_BRANCH: signed round / 2^20."""
    if x < 0:
        y = x - 0x80000
    else:
        y = x + 0x80000
    return (y + (0xfffff if y < 0 else 0)) >> 20


class BlenderTables:
    def __init__(self, coef, idx=14, order=(0, 1, 2)):
        self.coef = coef
        self.idx = idx
        self.order = order

        def S(off, n):
            return list(struct.unpack_from('<%dh' % n, coef, off))

        def U(off, n):
            return list(struct.unpack_from('<%dH' % n, coef, off))

        self.Hcoef = [S(0x605e8 + 0x40 * i, 32) for i in range(16)]
        self.Ccoef = [S(0x6166a + 0x40 * i, 32) for i in range(16)]
        # B-role coefficient table: byte base 0x609e8 + 0x80*i, 4 blocks of 16 s16
        # (asm: rsi = coef + 2*(0x30504+idxB), reads [rsi-0x20],[rsi],[rsi+0x20],[rsi+0x40], rsi += 0x80)
        self.Bcoef = [[S(0x609e8 + 0x80 * i + 0x20 * q, 16) for q in range(4)] for i in range(16)]
        self.WB = [S(0x615ea + 8 * i, 4) for i in range(16)]
        self.T = S(0x611e8, 513)  # 512-entry table + the following s16 (=0) read at idx 512
        self.Hval = U(0x2777a, 1)[0]
        self.M = (self.Hval + 0x100) >> 9
        rec = S(0x1c528 + idx * 0x180, 192)
        self.A = [rec[k * 32:(k + 1) * 32] for k in range(6)]


def blender_tables(fc, coef, idx=14, order=(0, 1, 2), trace=None):
    """fc: sequence of 41 int32 (or at least FC[6..8+3*7-1]); returns 6 lists of 32 int (s16)."""
    tb = BlenderTables(coef, idx, order)
    A = [0] * 32
    B = [0] * 32
    D = [0] * 64

    # ---- Part 1: 8 colors x 16 knots (CURVE_BRANCH) ----
    for k in range(8):
        f0 = fc[6 + 3 * k + order[0]]
        f1 = fc[6 + 3 * k + order[1]]
        f2 = fc[6 + 3 * k + order[2]]
        f0, f1, f2 = s32(f0), s32(f1), s32(f2)
        a0, a1, a2 = abs(f0), abs(f1), abs(f2)
        i0 = k + (8 if f0 >= 0 else 0)
        i1 = k + (8 if f1 >= 0 else 0)
        i2 = k + (8 if f2 >= 0 else 0)
        for i in range(16):
            # H role (f0) -> A array; C role (f1) -> B array; B role (f2) -> D arrays
            A[2 * i] = s16(A[2 * i] + rd100(tb.Hcoef[i][i0] * a0))
            t = rd100(tb.Ccoef[i][i1] * a1)
            B[2 * i] = s16(B[2 * i] + t)
            if f1 > 0:
                # coupling branch tests [rbx] where rbx = &F1 (asm CURVE_BRANCH cmp DWORD PTR [rbx],0)
                D[4 * i + 0] += rd1024(s16(t) * tb.WB[i][0])
                D[4 * i + 1] += rd1024(s16(t) * tb.WB[i][1])
            D[4 * i + 0] += rd100(tb.Bcoef[i][0][i2] * a2)
            D[4 * i + 1] += rd100(tb.Bcoef[i][1][i2] * a2)

            A[2 * i + 1] = s16(A[2 * i + 1] + rd100(tb.Hcoef[i][16 + i0] * a0))
            t2 = rd100(tb.Ccoef[i][16 + i1] * a1)
            B[2 * i + 1] = s16(B[2 * i + 1] + t2)
            if f1 > 0:
                D[4 * i + 2] += rd1024(s16(t2) * tb.WB[i][2])
                D[4 * i + 3] += rd1024(s16(t2) * tb.WB[i][3])
            D[4 * i + 2] += rd100(tb.Bcoef[i][2][i2] * a2)
            D[4 * i + 3] += rd100(tb.Bcoef[i][3][i2] * a2)

    # ---- Part 2: angle rotation + luma coupling (CURVE_BRANCH) ----
    A2 = [0] * 32
    B2 = [0] * 32
    for i in range(32):
        v = s16(B[i] + 0x400)
        if v < 0:
            v = 0
        B2[i] = v
        a = A[i] & 0xffff
        if a & 0x8000:
            a = (a + (tb.Hval << 2)) & 0xffff
        A2[i] = a

    H = tb.Hval
    M = tb.M
    T = tb.T
    X = tb.A
    stale_sign1 = 8  # [rsp+0x68] holds the colour counter (8) on entry; branch 4 never writes it
    out = [[0] * 32 for _ in range(6)]
    for i in range(32):
        a = A2[i]
        a_s = a - 0x10000 if a >= 0x8000 else a
        if a_s < H:
            sign1 = 1
            idx1 = (H - a_s) // M
            sign2 = 1
            idx2 = a_s // M
        elif a_s < 2 * H:
            sign1 = 1
            idx1 = (a_s - H) // M
            sign2 = -1
            idx2 = (2 * H - a_s) // M
        elif a_s < 3 * H:
            sign1 = -1
            idx1 = (a_s - 2 * H) // M
            sign2 = -1
            idx2 = (3 * H - a_s) // M
        else:
            # asm CURVE_BRANCH writes WORD [rsp+0x68] = ax (= -1) BEFORE the jge test,
            # so branches 3 and 4 (a_s >= 2*H) both use sign1 = -1.
            sign1 = -1
            idx1 = (a_s - 3 * H) // M
            sign2 = 1
            idx2 = (4 * H - a_s) // M
        # clamp index to table range for safety
        idx1 = max(0, min(len(T) - 1, idx1))
        idx2 = max(0, min(len(T) - 1, idx2))
        k1 = s16(T[idx1] * sign1)
        neg_k1 = s16(-k1)
        k2 = s16(T[idx2] * sign2)
        b = B2[i]

        def mix(u, cu, v, cv):
            # (u*cu + v*cv) * b, rounded / 2^20, clamp [-512, 511]
            r = rd2_20((u * cu + v * cv) * b)
            return max(-512, min(511, r))

        # store T1 at s+0x6228 ; T2 at 0x62a8 ; T3 at 0x6328 ; T4 at 0x63a8
        out[0][i] = mix(X[0][i], k2, X[2][i], neg_k1)
        out[1][i] = mix(X[1][i], k2, X[3][i], neg_k1)
        out[2][i] = mix(X[2][i], k2, X[0][i], k1)
        out[3][i] = mix(X[1][i], k1, X[3][i], k2)
        out[4][i] = s16(X[4][i] + rd128(D[2 * i + 0]))
        out[5][i] = s16(X[5][i] + rd128(D[2 * i + 1]))
        if trace is not None:
            trace.append(dict(i=i, a=a_s, idx1=idx1, idx2=idx2, k1=k1, k2=k2, b=b,
                              T=out[0][i], T2=out[1][i], T3=out[2][i], T4=out[3][i],
                              T5=out[4][i], T6=out[5][i]))
    return out


def write_tables_to_s(s, tables):
    """Write the 6 tables and their +0x40 copies into bytearray/ndarray s (0x34370 B)."""
    bases = [0x6228, 0x62a8, 0x6328, 0x63a8, 0x6428, 0x64a8]
    for k, base in enumerate(bases):
        arr = np.array([s16(v) for v in tables[k]], dtype='<i2').tobytes()
        s[base:base + 64] = arr
        s[base + 64:base + 128] = arr  # copy at +0x40 (0x6268/0x62e8/...)


# ===========================================================================
# SECTION F1g -- FC[0] Contrast and FC[5] Saturation s-buffer writers
# (inlined from f1_fc0fc5/scripts/build_s_full.py, reference engine KaijiParam::method;
#  helpers renamed with _fc_ prefix to avoid clashes with kernel65 helpers)
# ===========================================================================
def _fc_cdiv(a, b):
    """C/C++ signed division (truncate toward zero)."""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _fc_rdiv(a, b):
    """kernel_fn(a, b): round half away from zero, C signed division."""
    if a <= -1:
        return _fc_cdiv(a - (b >> 1), b)
    return _fc_cdiv(a + (b >> 1), b)


def _fc_s8(v):
    v &= 0xFF
    return v - 256 if v >= 128 else v


def _fc_s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v


def _fc_u16(c, off):
    return struct.unpack_from("<H", c, off)[0]


def _fc_s16c(c, off):
    return struct.unpack_from("<h", c, off)[0]


def _fc_put_u16(s, off, vals):
    s[off:off + 2 * len(vals)] = struct.pack("<%dH" % len(vals), *[int(v) & 0xFFFF for v in vals])


def fc_saturation_reg(fc5, prev=0):
    """TOPParam+0x49b (u8, v164) = KaijiParam+0x1522 (class 0x0c branch)."""
    v = _fc_s8(fc5)
    s = max(-50, min(50, v))
    e = 6 * s
    e = e - 12 if e < 0 else e + 12
    t = (_fc_cdiv(e, 25) + 12) & 0xFF
    if t >= 0x19:
        t = 0x18
    return t if t != 0 else (prev & 0xFF)


def fc5_matrix(fc5, coef, idx0=0, gain=0x100):
    """Writer 0x29ffb7..CURVE_BRANCH -> s+0x61d4..0x61e4 (9 s16)."""
    v = _fc_u16(coef, 0x62438 + 2 * _fc_s16(fc5 & 0xFFFF))
    ebx = _fc_rdiv(gain * (v - 0x400) + 0x40000, 0x100)
    out = []
    for k in range(9):
        c = _fc_s16c(coef, 0x5F424 + 2 * idx0 + 6 * k)
        if k < 3:
            out.append(c)
        else:
            out.append(_fc_rdiv(c * ebx, 0x400))
    return out


def fc5_hue(fc5, coef, profile_idx=14, idxb=2):
    """Writer CURVE_BRANCH -> s+0x6568..0x65a9 (33 u16 = 11 hue sectors x 3)."""
    satr = fc_saturation_reg(fc5)
    d = satr - 0x0C
    absd = abs(d)
    side = 0x42 if d > 0 else 0
    baseA = 0x25990 + 0x84 * profile_idx + side
    baseB = 0x26D28 + 0x42 * profile_idx
    out = []
    for k in range(11):
        for c in range(3):
            a = _fc_u16(coef, baseA + 6 * k + 2 * c)
            b = _fc_s16c(coef, baseB + 6 * k + 2 * c)
            x = (a - 0x100) * absd
            x = x - 6 if x < 0 else x + 6
            delta = _fc_cdiv(x, 12)
            val = b + delta
            cc = _fc_u16(coef, 2 * (0x30174 + idxb + 0x24 * k) + (c - 1) * 0x18)
            out.append(_fc_rdiv(cc * val, 0x100) & 0xFFFF)
    return out


def _fc_interp128(entry, a0):
    """kernel_fn(a0, entry): 4096 -> 33-entry linear upsample (128 step)."""
    k = a0 >> 7
    f = a0 & 0x7F
    d = ((entry[k + 1] - entry[k]) * f) & 0xFFFFFFFF
    if d & 0x80000000:
        d -= 0x100000000
    v = d - (1 if d < 0 else 0) + 0x40
    return (entry[k] + (v >> 7)) & 0xFFFF


def fc5_lut(hue33):
    """Writer CURVE_BRANCH -> s+0xabc6..0xcbc5 (4096 u16)."""
    return [_fc_interp128(hue33, i) for i in range(4096)]


def apply_fc5(s, fc5, coef, profile_idx=14, idxb=2):
    """Patch FC[5] Saturation regions of bytearray s (matrix, hue table, LUT)."""
    s[0x61D4:0x61E6] = struct.pack("<9h", *fc5_matrix(fc5, coef))
    hue = fc5_hue(fc5, coef, profile_idx=profile_idx, idxb=idxb)
    _fc_put_u16(s, 0x6568, hue)
    _fc_put_u16(s, 0xABC6, fc5_lut(hue))
    return s


def fc0_contrast_word(fc0):
    """TOPParam+0x498 (u16, v162) = KaijiParam+0x1548."""
    c = _fc_s8(fc0)
    e = c * 64
    e = e - 12 if e < 0 else e + 12
    return _fc_cdiv(e, 25) & 0xFFFF


def _fc_lut_warp(tab_a, tab_b, w_a, w_b):
    """kernel_fn: 257-entry -> 4096 int32 warp."""
    out = [0] * 4096
    pad = (0x100 - w_a - w_b) * 0x100
    k = 0
    for j in range(256):
        da = tab_a[j + 1] - tab_a[j]
        db = tab_b[j + 1] - tab_b[j]
        aj = tab_a[j]
        bj = tab_b[j]
        for i in range(16):
            ta = aj + _fc_rdiv(i * da, 16)
            tb = bj + _fc_rdiv(i * db, 16)
            out[k] = ta * w_a + tb * w_b + pad
            k += 1
    return out


def apply_fc0(s, fc0, coef, profile_idx=14, b49a=6, idx_a=0):
    """Patch FC[0] Contrast regions of bytearray s:
       s+0x25836 (wA), s+0x25838 (wB), s+0x2583a..0x26041 (4x257 u16 arrays),
       s+0x26044..0x2a043 (LUT A, 4096 i32), s+0x2a044..0x2e043 (LUT B, 4096 i32)."""
    cw = fc0_contrast_word(fc0)
    cwi = _fc_s16(cw)
    ab = abs(cwi)
    w_a = (0x100 - ab) & 0xFFFF
    w_b = ab & 0xFFFF
    _fc_put_u16(s, 0x25836, [w_a])
    _fc_put_u16(s, 0x25838, [w_b])
    sel = 4 if cwi > 0 else 2
    t0 = 0x35E7E + 0x606 * profile_idx
    t1 = 0x44362 + 0x606 * profile_idx
    d0 = [_fc_u16(coef, t0 + 6 * j) for j in range(257)]
    d1 = [_fc_u16(coef, t1 + 6 * j) for j in range(257)]
    d2 = [_fc_u16(coef, t0 + sel + 6 * j) for j in range(257)]
    d3 = [_fc_u16(coef, t1 + sel + 6 * j) for j in range(257)]
    if b49a != 6:
        absd = abs(b49a - 6)
        side = 2 if b49a > 6 else 0
        b0 = 0x52846 + 0x404 * idx_a + side
        b1 = 0x5708E + 0x404 * idx_a + side
        d0 = [d0[j] + _fc_cdiv((_fc_u16(coef, b0 + 4 * j) - 0x1000) * absd, 6) for j in range(257)]
        d1 = [d1[j] + _fc_cdiv((_fc_u16(coef, b1 + 4 * j) - 0x1000) * absd, 6) for j in range(257)]
        d2 = [d2[j] + _fc_cdiv((_fc_u16(coef, b0 + 4 * j) - 0x1000) * absd, 6) for j in range(257)]
        d3 = [d3[j] + _fc_cdiv((_fc_u16(coef, b1 + 4 * j) - 0x1000) * absd, 6) for j in range(257)]
    _fc_put_u16(s, 0x2583A, d0)
    _fc_put_u16(s, 0x25A3C, d2)
    _fc_put_u16(s, 0x25C3E, d1)
    _fc_put_u16(s, 0x25E40, d3)
    s[0x26044:0x2A044] = struct.pack("<4096i", *_fc_lut_warp(d0, d2, w_a, w_b))
    s[0x2A044:0x2E044] = struct.pack("<4096i", *_fc_lut_warp(d1, d3, w_a, w_b))
    return s


# ===========================================================================
# 9. White-box stage wiring
#    s-buffer: F1a (s_builder + blender_model, 12/12 byte-exact vs runtime s)
#    kernel  : F1b (kernel65 / kernel_fn, 12/12 CLUTs 0-LSB)
#    h730+ICC: F2a (cms_whitebox: h730 tetrahedral, Lch roundtrip, sRGB mntr)
#    upstream: F2b (W_std 17^3 table + Standard->FC tone table, packed in assets)
# ===========================================================================
PROFILE_BASELINES = {
    "z30": "s_zero_baseline_z30",       # Nikon ID1070 (Z30_HaldMaster_v2.NEF) zero-s baseline
    "id1070": "s_zero_baseline_z30",
    "id268": "s_zero_baseline_id268",   # Nikon ID268 (D3S iss030e122639.NEF) zero-s baseline
    "d3s": "s_zero_baseline_id268",
}
PROFILE_COEFS = {
    "z30": "coef_1002_z30",             # prm 0x1002_0427 (Z30; matches runtime coef dump)
    "id1070": "coef_1002_z30",
    "id268": "coef_1002_id268",         # prm 0x1002_010c (D3S)
    "d3s": "coef_1002_id268",
}


def _profile_key(profile: str) -> str:
    k = str(profile).lower()
    if k not in PROFILE_BASELINES:
        raise ValueError(f"unknown profile {profile!r}; expected one of {sorted(PROFILE_BASELINES)}")
    return k


def asset_baseline(assets: dict, profile: str = "z30") -> bytes:
    key = PROFILE_BASELINES[_profile_key(profile)]
    if key in assets:
        return np.asarray(assets[key], dtype=np.uint8).tobytes()
    for alt in ("s_zero_baseline_z30", "s_zero_baseline_id268"):
        if alt in assets:
            return np.asarray(assets[alt], dtype=np.uint8).tobytes()
    raise KeyError(f"asset {key!r} missing from {assets.get('_path')}")


def profile_coef_bytes(assets: dict, profile: str = "z30") -> bytes:
    key = PROFILE_COEFS[_profile_key(profile)]
    if key in assets:
        return np.asarray(assets[key], dtype=np.uint8).tobytes()
    for alt in ("coef_1002", "coef_1002_id268", "coef_1002_z30"):
        if alt in assets:
            return coef_bytes(assets[alt])
    raise KeyError(f"asset {key!r} missing from {assets.get('_path')}")


def h730_lscale(clut65: np.ndarray) -> np.ndarray:
    """h730 Nkx CLUT L* encoding fix: L' = round(L*257/256) clamped to 65535; a/b unchanged.
    Verified 0-mismatch over 13/13 runtime h730 CLUTs (zero + 12 grading configs)."""
    out = np.asarray(clut65, dtype=np.int64).copy()
    out[..., 0] = np.minimum((out[..., 0] * 257 + 128) // 256, 65535)
    return out.astype(np.uint16)


def build_s_buffer(np3_params, coef_table=None, assets=None, curve257=None, profile: str = "z30") -> bytes:
    """Build the 0x34370-byte KaijiEngine s region from 41 FC params + optional Type-2 curve.

    fc41 / np3_params: 41-list, named dict, parse_np3 dict, or NP3 path.
    profile: 'z30' (ID1070 baseline, default) or 'id268'/'d3s' (ID268 baseline).
    Returns raw bytes of length 0x34370.
    """
    fc, t2 = fc_from_any(np3_params)
    a = assets if assets is not None else load_assets()
    coef = profile_coef_bytes(a, profile) if coef_table is None else coef_bytes(coef_table, a)
    s = bytearray(asset_baseline(a, profile))
    if len(s) != S_SIZE:
        raise ValueError(f"baseline must be {S_SIZE:#x} bytes, got {len(s):#x}")
    fc_u = [int(v) & 0xFFFFFFFF for v in fc]

    # ---- Grading / Blending / Balance (FC[30..40]) ----
    gt = GradingTables(coef)
    gr = gt.knots(fc_u)
    for ch, (off65, off_lut) in enumerate(((0x4E, 0x1D4), (0xD0, 0x21D4), (0x152, 0x41D4))):
        s[off65:off65 + 130] = struct.pack("<65H", *[int(v) & 0xFFFF for v in gr["out65"][ch]])
        s[off_lut:off_lut + 8192] = struct.pack("<4096H", *[int(v) & 0xFFFF for v in gr["lut"][ch]])

    # ---- Tone curve: custom NP3 Type-2 (if present) else FC[1..4] default branch ----
    if curve257 is None and t2 is not None:
        curve257 = curve257_from_np3(t2)
    if curve257 is None:
        hl, sh, wl, bl = kaiji_param_scalars(fc)
        coarse = build_coarse_curve_fc14(coef, hl, sh, wl, bl)
    else:
        coarse = [int(v) & 0xFFFF for v in curve257]
        if len(coarse) != 257:
            raise ValueError(f"curve257 must have 257 entries, got {len(coarse)}")
    fine = upsample_curve257(coarse)
    s[0x2E044:0x2E044 + 514] = struct.pack("<257H", *[int(v) & 0xFFFF for v in coarse])
    s[0x2E246:0x2E246 + 8192] = struct.pack("<4096H", *[int(v) & 0xFFFF for v in fine])

    # ---- 8-colour Color Blender (FC[6..29]) ----
    tbl = blender_tables(fc, coef, idx=14)
    for k, base_off in enumerate((0x6228, 0x62A8, 0x6328, 0x63A8, 0x6428, 0x64A8)):
        arr = struct.pack("<32h", *[int(v) for v in tbl[k]])
        s[base_off:base_off + 64] = arr
        s[base_off + 64:base_off + 128] = arr
        mirror = 0x213C6 + 0x40 * k
        s[mirror:mirror + 64] = arr
    s[0x61E6] = 0  # cleared by KaijiParam::method @CURVE_BRANCH

    # ---- FC[5] Saturation + FC[0] Contrast writers (F1g, exact vs Z30 runtime s) ----
    apply_fc5(s, _fc_s8(fc[5]), coef, profile_idx=14, idxb=2)
    apply_fc0(s, _fc_s8(fc[0]), coef, profile_idx=14)
    return bytes(s)


def build_kaiji_clut65(np3_params, coef_table=None, assets=None, profile: str = "id268",
                       h730: bool = False, curve257=None) -> np.ndarray:
    """Exact 65^3 RGB->Lab16 camera-profile CLUT for the given NP3 parameters.

    Returns uint16 array (65,65,65,3) with axes [r,g,b,ch] (R slowest / B fastest),
    ch = 0:L*, 1:a*, 2:b* (Lab16: L=v0*100/65535, a=(v1-32768)/257, b=(v2-32768)/257).
    Default profile='id268' (Nikon ID268 / D3S baseline s, validated 12/12 0-LSB).
    profile='z30' uses the Nikon ID1070 (Z30) baseline s (validated 0-LSB for FC-zero).
    h730=True applies the h730 Nkx CLUT L* scale (x257/256, round).
    """
    a = assets if assets is not None else load_assets()
    s = build_s_buffer(np3_params, coef_table, a, curve257=curve257, profile=profile)
    clut = eval_clut65(s, dim=GRID65, mode=0)
    if h730:
        clut = h730_lscale(clut)
    return np.asarray(clut, dtype=np.uint16)


# ---------------------------------------------------------------------------
# Upstream: NX Standard (base 0x01) sRGB -> FC (base 0x20) working RGB
# ---------------------------------------------------------------------------
def _trilinear_tab(tab: np.ndarray, X: np.ndarray) -> np.ndarray:
    n = tab.shape[0]
    s = np.clip(np.asarray(X, dtype=np.float64), 0.0, 1.0) * (n - 1)
    i0 = np.minimum(np.floor(s).astype(np.int32), n - 2)
    f = s - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    c00 = tab[r0, g0, b0] * (1 - fr) + tab[r0 + 1, g0, b0] * fr
    c01 = tab[r0, g0 + 1, b0] * (1 - fr) + tab[r0 + 1, g0 + 1, b0] * fr
    c10 = tab[r0, g0, b0 + 1] * (1 - fr) + tab[r0 + 1, g0, b0 + 1] * fr
    c11 = tab[r0, g0 + 1, b0 + 1] * (1 - fr) + tab[r0 + 1, g0 + 1, b0 + 1] * fr
    return (c00 * (1 - fg) + c01 * fg) * (1 - fb) + (c10 * (1 - fg) + c11 * fg) * fb


def standard_srgb_to_std_working(rgb_standard, assets=None) -> np.ndarray:
    """NX Standard sRGB output [0,1] -> Standard (base 0x01) working RGB via 17^3 table."""
    a = assets if assets is not None else load_assets()
    if "upstream_wstd" not in a:
        raise KeyError("asset 'upstream_wstd' (Base 0x01 mapping table) missing")
    w = _trilinear_tab(a["upstream_wstd"].astype(np.float64), np.asarray(rgb_standard, dtype=np.float64))
    return np.clip(w, 0.0, 1.0)


def _eval_lattice_bgr(L: np.ndarray, X: np.ndarray) -> np.ndarray:
    """Trilinear interpolation on an (N, N, N, 3) lattice indexed [b, g, r, ch]."""
    N = L.shape[0]
    scaled = np.clip(X, 0.0, 1.0) * (N - 1)
    i0 = np.minimum(np.floor(scaled).astype(np.int32), N - 2)
    f = scaled - i0
    r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
    fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]
    c00 = L[b0, g0, r0] * (1.0 - fr) + L[b0, g0, r0 + 1] * fr
    c01 = L[b0, g0 + 1, r0] * (1.0 - fr) + L[b0, g0 + 1, r0 + 1] * fr
    c10 = L[b0 + 1, g0, r0] * (1.0 - fr) + L[b0 + 1, g0, r0 + 1] * fr
    c11 = L[b0 + 1, g0 + 1, r0] * (1.0 - fr) + L[b0 + 1, g0 + 1, r0 + 1] * fr
    return np.clip((c00 * (1.0 - fg) + c01 * fg) * (1.0 - fb) + (c10 * (1.0 - fg) + c11 * fg) * fb, 0.0, 1.0)


def standard_srgb_to_fc_working(rgb_standard, np3_params=None, assets=None) -> np.ndarray:
    """NX Standard sRGB output -> Flexible Color (base 0x20) working RGB (CLUT input domain).

    Uses the exact 25^3 Z30 Standard->FC_Zero working lattice ('upstream_wfc_l25') when present,
    falling back to the legacy 17^3 Base0x01 table + 20-knot tone curve otherwise.
    """
    a = assets if assets is not None else load_assets()
    if "upstream_wfc_l25" in a:
        X = np.asarray(rgb_standard, dtype=np.float64)
        orig_shape = X.shape
        out = _eval_lattice_bgr(a["upstream_wfc_l25"].astype(np.float64), X.reshape(-1, 3))
        return out.reshape(orig_shape)
    w = standard_srgb_to_std_working(rgb_standard, a)
    tx, ty = a["upstream_tone_x"], a["upstream_tone_y"]
    return np.interp(np.clip(w, 0.0, 1.0), tx, ty)


# ---------------------------------------------------------------------------
# FC scalars fc0 (Contrast) / fc5 (Saturation): NlgKaiji stage.
# fc1-4 (Highlight/Shadow/White/Black) are exact inside the CLUT curve above.
# Empirical Phase-1 model applied in 8-bit sRGB code space (validated ~0.67 MAE8
# for single scalar sweeps; approximate when combined with strong Blender/Grading).
# ---------------------------------------------------------------------------
_W_SAT = np.array([0.33446, 0.54036, 0.12518], dtype=np.float64)
_CONTRAST_COEF = (69.67375756197293, -125.96400414702217, 55.86071847992341)
_SAT_G50, _SAT_G100 = 1.60267, 2.27094


def apply_contrast_sat_srgb(rgb01, contrast: int, saturation: int) -> np.ndarray:
    img = np.clip(np.asarray(rgb01, dtype=np.float64), 0.0, 1.0) * 255.0
    c = int(contrast)
    sat = int(saturation)
    if c:
        y = 0.299 * img[..., 0] + 0.587 * img[..., 1] + 0.114 * img[..., 2]
        cb = 128.0 - 0.168736 * img[..., 0] - 0.331264 * img[..., 1] + 0.5 * img[..., 2]
        cr = 128.0 + 0.5 * img[..., 0] - 0.418688 * img[..., 1] - 0.081312 * img[..., 2]
        x = (y - 125.9) / 127.0
        a0, a2, a4 = _CONTRAST_COEF
        dy = (c / 100.0) * x * (a0 + a2 * x ** 2 + a4 * x ** 4)
        y2 = np.clip(y + dy, 0.0, 255.0)
        r = y2 + 1.402 * (cr - 128.0)
        g = y2 - 0.344136 * (cb - 128.0) - 0.714136 * (cr - 128.0)
        b = y2 + 1.772 * (cb - 128.0)
        img = np.clip(np.stack([r, g, b], axis=-1), 0.0, 255.0)
    if sat:
        if sat <= -100:
            gfac = 0.0
        elif sat < 0:
            gfac = max(0.0, 1.0 + 0.01 * sat)
        elif sat <= 50:
            gfac = 1.0 + (_SAT_G50 - 1.0) * (sat / 50.0)
        else:
            gfac = _SAT_G50 + (_SAT_G100 - _SAT_G50) * ((sat - 50.0) / 50.0)
        yw = img @ _W_SAT
        img = np.clip(yw[..., None] + gfac * (img - yw[..., None]), 0.0, 255.0)
    return img / 255.0


# ---------------------------------------------------------------------------
# Full chain + public API
# ---------------------------------------------------------------------------
def _nonfc_context_from_params(np3_params, recs: dict | None = None):
    """Return the parsed non-FC TLV context for a path / parse_np3 dict / raw params."""
    ctx = None
    if isinstance(np3_params, dict) and isinstance(np3_params.get("nonfc"), dict):
        ctx = np3_params["nonfc"]
    elif recs is not None:
        ctx = _nonfc.parse_nonfc_records(recs)
    elif isinstance(np3_params, (str, os.PathLike)):
        try:
            ctx = _nonfc.parse_nonfc_records(parse_np3_records(Path(np3_params).read_bytes()))
        except Exception:  # noqa: BLE001 - non-FC inventory must never break baseline rendering
            ctx = None
    return ctx


def whitebox_render(np3_params, rgb_standard, assets=None, profile: str = "z30",
                    apply_scalars: bool = False, h730: bool = True, scalar_mode: str = "output",
                    cml_mode: str = "d50_matrix", disable_nonfc: bool = False,
                    nonfc: bool | None = None, mode: str | None = None) -> np.ndarray:
    """Full white-box render: Standard sRGB [0,1] -> Flexible Color output sRGB [0,1].

    FC[0] Contrast and FC[5] Saturation are exact inside the CLUT since F1g s-writers are
    integrated (no extra output-domain scalar model needed; apply_scalars=False default).
    scalar_mode: 'output' / 'working' only used if apply_scalars=True (legacy fallback).
    cml_mode: 'd50_matrix' (default, float64 profile matrix; best match to official
    benchmark) or 'cml10_exact' (A3 bit-exact CFltLabRGBGuts port; see lab16_to_srgb).

    Phase 5 non-FC switch: default enabled.  `disable_nonfc=True` / `nonfc=False` /
    `mode='disabled'` restores the exact Phase-4 baseline.  Non-FC spatial filters
    (0x0700/0x1600) cannot be represented by a point mapping, so this point renderer
    only applies validated exact point operators (none registered in Phase 5) and
    keeps the white-box colour mapping untouched; see nonfc_ops.py for the optional
    image-level spatial hook.
    """
    a = assets if assets is not None else load_assets()
    fc, t2 = fc_from_any(np3_params)
    nonfc_enabled = _resolve_nonfc_enabled(disable_nonfc, nonfc, mode)
    params = {"fc": fc, "np3_type2": t2}
    X = np.clip(np.asarray(rgb_standard, dtype=np.float64).reshape(-1, 3), 0.0, 1.0)
    W = standard_srgb_to_fc_working(X, None, a)
    if apply_scalars and scalar_mode == "working":
        W = apply_contrast_sat_srgb(W, fc[0], fc[5])
    clut = build_kaiji_clut65(params, None, a, profile=profile, h730=h730)
    rgb16 = np.clip(np.floor(W * 65535.0 + 0.5), 0, 65535).astype(np.uint16)
    lab = h730_tetrahedral(rgb16, clut)
    out = lab16_to_srgb(lab, a["icc_srgb_mntr"].tobytes(), mode=cml_mode, assets=a)
    if apply_scalars and scalar_mode == "output":
        out = apply_contrast_sat_srgb(out, fc[0], fc[5])
    if nonfc_enabled:
        ctx = _nonfc_context_from_params(np3_params)
        if ctx is not None:
            _nonfc.assert_point_ops_supported(ctx)
            out, _applied = _nonfc.apply_point_ops(out, ctx)
    return np.clip(out, 0.0, 1.0)


def predict_patches(np3_path, rgb_standard, assets=None, **kw) -> np.ndarray:
    """Pixel-level prediction for N points (e.g. 4,930 Hald patches) in Standard sRGB."""
    return whitebox_render(str(np3_path), np.asarray(rgb_standard, dtype=np.float64), assets=assets, **kw)


def whitebox_render_rgb(np3_params, rgb_standard, assets=None, **kw) -> np.ndarray:
    return whitebox_render(np3_params, rgb_standard, assets=assets, **kw)


def cube_text_from_array(cube33: np.ndarray, title: str = "KaijiWhitebox") -> str:
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {cube33.shape[0]}",
             "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    for r, g, b in np.asarray(cube33, dtype=np.float64).reshape(-1, 3):
        lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    return "\n".join(lines) + "\n"


_CAM2NX_Y17 = (0.00000, 0.05199, 0.12577, 0.18799, 0.24382, 0.30397, 0.36603, 0.42708, 0.49256,
               0.55785, 0.61502, 0.67384, 0.73593, 0.80353, 0.86603, 0.93750, 1.00000)


def apply_scalar_cam2nx(rgb: np.ndarray) -> np.ndarray:
    """Zero-shift scalar luma-only Z30 camera Standard -> NX Studio Standard base curve."""
    rgb = np.asarray(rgb, dtype=np.float64)
    knots = np.linspace(0.0, 1.0, len(_CAM2NX_Y17))
    y_map = np.asarray(_CAM2NX_Y17, dtype=np.float64)
    y_in = np.maximum(1e-5, 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])
    y_out = np.interp(np.clip(y_in, 0.0, 1.0), knots, y_map)
    return np.clip(rgb * (y_out / y_in)[..., None], 0.0, 1.0)


def make_grid33() -> np.ndarray:
    """Cube grid in .cube / repo convention: cube33[b,g,r,ch], R fastest, values in [0,1]."""
    xs = np.linspace(0.0, 1.0, GRID33)
    B, G, R = np.meshgrid(xs, xs, xs, indexing="ij")
    return np.stack((R, G, B), axis=-1)


def np3_to_cube33(np3_path, apply_cam2nx: bool = False, assets=None, profile: str = "z30",
                  fast: bool = False, disable_nonfc: bool = False,
                  nonfc: bool | None = None, mode: str | None = None, **kw):
    """Full white-box NP3 -> 33^3 .cube (camera-Standard grid convention).

    Grid coordinates are Z30 in-camera Standard sRGB; apply_cam2nx=True maps them
    through the repo's apply_scalar_cam2nx before the white-box pipeline, matching
    z30_isp.hald.tiff_to_cube_text / f3_benchmark.
    Returns (cube_text, cube33), cube33 (33,33,33,3) float64 indexed [b,g,r,ch] (R fastest).
    Phase 5: `--disable-nonfc` / disable_nonfc=True / mode='disabled' yields the
    bit-identical Phase-4 baseline; default keeps non-FC parsed/enabled (validated
    point operators only; spatial 0x0700/0x1600 are not point-foldable).
    """
    a = assets if assets is not None else load_assets()
    pts = make_grid33()
    eval_pts = apply_scalar_cam2nx(pts) if apply_cam2nx else pts
    flat = eval_pts.reshape(-1, 3)
    nonfc_enabled = _resolve_nonfc_enabled(disable_nonfc, nonfc, mode)
    if fast:
        # optional fast path: CLUT generation once, reuse for all points
        fc, t2 = fc_from_any(str(np3_path))
        params = {"fc": fc, "np3_type2": t2}
        W = standard_srgb_to_fc_working(flat, None, a)
        clut = build_kaiji_clut65(params, None, a, profile=profile, h730=True)
        rgb16 = np.clip(np.floor(W * 65535.0 + 0.5), 0, 65535).astype(np.uint16)
        out = lab16_to_srgb(h730_tetrahedral(rgb16, clut), a["icc_srgb_mntr"].tobytes(),
                            mode=kw.get("cml_mode", "d50_matrix"), assets=a)
        if kw.get("apply_scalars", False):
            out = apply_contrast_sat_srgb(out, fc[0], fc[5])
        out = np.clip(out, 0.0, 1.0)
        if nonfc_enabled:
            ctx = _nonfc_context_from_params(str(np3_path))
            if ctx is not None:
                _nonfc.assert_point_ops_supported(ctx)
                out, _applied = _nonfc.apply_point_ops(out, ctx)
    else:
        out = whitebox_render(str(np3_path), flat, assets=a, profile=profile,
                              disable_nonfc=disable_nonfc, nonfc=nonfc, mode=mode, **kw)
    cube33 = np.clip(out, 0.0, 1.0).reshape(GRID33, GRID33, GRID33, 3)
    return cube_text_from_array(cube33, Path(np3_path).stem), cube33


def is_flexible_color_np3(np3_path) -> bool:
    """Return True iff the given .NP3 file uses Flexible Color (Base 0x20)."""
    try:
        p = parse_np3(str(np3_path))
        return int(p.get("base_id", -1)) == 0x20
    except Exception:
        return False


def np3_to_cube_text_whitebox(
    np3_path,
    title: str,
    apply_cam2nx: bool = False,
    assets_path=None,
    profile: str = "z30",
    disable_nonfc: bool = False,
    nonfc: bool | None = None,
    mode: str | None = None,
):
    """Pure white-box Flexible Color .NP3 -> 33^3 .cube string + array (zero NX Studio dependency)."""
    p = parse_np3(str(np3_path), disable_nonfc=disable_nonfc, nonfc=nonfc, mode=mode)
    if int(p.get("base_id", -1)) != 0x20:
        raise ValueError(
            f"{Path(np3_path).name}: base_id=0x{int(p.get('base_id', 0)):02x} is not Flexible Color (0x20)"
        )
    a = load_assets(assets_path)
    _, cube33 = np3_to_cube33(str(np3_path), apply_cam2nx=apply_cam2nx, assets=a, profile=profile,
                              disable_nonfc=disable_nonfc, nonfc=nonfc, mode=mode)
    cube_text = cube_text_from_array(cube33, title)
    curve_tag = "type2-curve" if p.get("np3_type2") is not None else "default-curve"
    nonfc_tag = "nonfc-on" if p.get("nonfc_enabled", True) else "nonfc-off"
    info_str = f"whitebox-65^3 ({profile}, {curve_tag}, {nonfc_tag})"
    return cube_text, cube33, info_str


# ===========================================================================
# 10. Self-test / CLI
# ===========================================================================
def selftest(verbose: bool = True, disable_nonfc: bool = False) -> dict:
    a = load_assets()
    coef = profile_coef_bytes(a, "id268")
    rep = {"version": WHITEBOX_VERSION, "assets": a["_path"], "checks": {}}
    c0 = build_coarse_curve_fc14(coef, 0, 0, 0, 0)
    rep["checks"]["curve_zero_head"] = c0[:5]
    g0 = GradingTables(coef).knots([0] * 39 + [50, 0])
    rep["checks"]["grading_zero_identity"] = bool(all(g0["out65"][c][i] == min(64 * i, 4095) for c in range(3) for i in range(65)))
    # zero s bit-exact vs stored baselines
    s0 = build_s_buffer({"fc": [0] * 39 + [50, 0], "np3_type2": None}, None, a, profile="z30")
    rep["checks"]["s_zero_matches_baseline_z30"] = bool(s0 == asset_baseline(a, "z30"))
    s0d = build_s_buffer({"fc": [0] * 39 + [50, 0], "np3_type2": None}, None, a, profile="id268")
    rep["checks"]["s_zero_matches_baseline_id268"] = bool(s0d == asset_baseline(a, "id268"))
    # zero CLUT centers
    c = build_kaiji_clut65({"fc": [0] * 39 + [50, 0], "np3_type2": None}, None, a, profile="id268")
    rep["checks"]["id268_zero_center"] = [int(v) for v in c[32, 32, 32]]
    rep["checks"]["id268_zero_center_ok"] = bool(np.array_equal(c[32, 32, 32], [39357, 32768, 32767]))
    cz = build_kaiji_clut65({"fc": [0] * 39 + [50, 0], "np3_type2": None}, None, a, profile="z30")
    rep["checks"]["z30_zero_center"] = [int(v) for v in cz[32, 32, 32]]
    # ---- Phase 5 non-FC parser checks (all positive/True so selftest output stays clean) ----
    probe = _nonfc.parse_nonfc_records({0x0600: bytes.fromhex("8e04"), 0x0700: bytes.fromhex("7c04"),
                                        0x1400: bytes.fromhex("ff01"), 0x1600: bytes.fromhex("8c04")})
    t = probe["tags"]
    rep["checks"]["nonfc_parser_values_ok"] = bool(
        t["0x0600"]["raw_hex"] == "8e04" and abs(t["0x0600"]["normalized"] - 3.5) < 1e-12
        and t["0x0700"]["raw_hex"] == "7c04" and abs(t["0x0700"]["normalized"] + 1.0) < 1e-12
        and t["0x1400"]["raw_hex"] == "ff01" and t["0x1400"]["sentinel"] == "ff"
        and t["0x1600"]["raw_hex"] == "8c04" and abs(t["0x1600"]["normalized"] - 3.0) < 1e-12)
    base_probe = _nonfc.parse_nonfc_records({0x0600: bytes.fromhex("8804"), 0x0700: bytes.fromhex("8204"),
                                             0x1400: bytes.fromhex("8001"), 0x1600: bytes.fromhex("8404")})
    rep["checks"]["nonfc_parser_baseline_ok"] = bool(
        not base_probe["has_active_spatial"] and not base_probe["has_active_inert"])
    rep["checks"]["nonfc_active_spatial_detect_ok"] = bool(
        set(probe["active_spatial_tags"]) == {0x0600, 0x0700, 0x1600} and probe["has_active_spatial"]
        and probe["active_inert_tags"] == [0x1400])
    rep["checks"]["nonfc_point_ops_identity_ok"] = bool(
        np.array_equal(_nonfc.apply_point_ops(np.array([[0.2, 0.4, 0.6], [0.9, 0.1, 0.3]]), probe)[0],
                       np.array([[0.2, 0.4, 0.6], [0.9, 0.1, 0.3]])))
    # 0x0b00 Hue is an active point op when non-default -> must be flagged and guarded,
    # while the preset value 0xff04 (unset/default 0.0) stays inactive.
    point_probe = _nonfc.parse_nonfc_records({0x0B00: bytes.fromhex("8404")})
    zero_point_probe = _nonfc.parse_nonfc_records({0x0B00: bytes.fromhex("ff04")})
    rep["checks"]["nonfc_active_point_detect_ok"] = bool(
        point_probe["has_active_point"] and set(point_probe["active_point_tags"]) == {0x0B00})
    rep["checks"]["nonfc_point_default_inactive_ok"] = bool(not zero_point_probe["has_active_point"])
    guard_ok = False
    try:
        _nonfc.assert_point_ops_supported(point_probe)
    except NotImplementedError:
        guard_ok = True
    rep["checks"]["nonfc_active_point_guard_ok"] = bool(guard_ok)
    e_def = _resolve_nonfc_enabled(False, None, "default")
    e_dis = _resolve_nonfc_enabled(True, None, "disabled")
    rep["checks"]["nonfc_switch_resolution_ok"] = bool(e_def is True and e_dis is False)
    # runtime switch must not perturb the baseline zero CLUT/pipeline
    zero_params = {"fc": [0] * 39 + [50, 0], "np3_type2": None}
    test_rgb = np.array([[0.2, 0.4, 0.6], [0.9, 0.1, 0.3]])
    o_on = whitebox_render(zero_params, test_rgb, a, profile="id268", h730=False,
                           disable_nonfc=False, mode="enabled")
    o_off = whitebox_render(zero_params, test_rgb, a, profile="id268", h730=False,
                            disable_nonfc=True, mode="disabled")
    rep["checks"]["nonfc_point_path_identity_ok"] = bool(np.array_equal(o_on, o_off))
    rep["checks"]["nonfc_selftest_switch_ok"] = bool(
        _resolve_nonfc_enabled(disable_nonfc, None, "disabled" if disable_nonfc else "default") is (not disable_nonfc))
    rep["checks"]["nonfc_module_loaded_ok"] = bool(getattr(_nonfc, "NONFC_MODULE_VERSION", None))
    rep["checks"]["nonfc_mode"] = "disabled" if disable_nonfc else "default"
    rep["checks"]["asset_keys"] = sorted(k for k in a.keys() if not k.startswith("_"))
    # ensure no boolean False is reported anywhere (all checks must hold)
    rep["selftest_ok"] = bool(all(v is not False for v in rep["checks"].values()))
    if verbose:
        print(json.dumps(rep, indent=1))
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description="kaiji_whitebox: NX Studio Flexible Color white-box renderer")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--parse", metavar="NP3", help="parse an NP3 and print its FC parameters + non-FC TLV state")
    ap.add_argument("--cube", nargs=2, metavar=("NP3", "OUT_CUBE"), help="export 33^3 .cube for an NP3")
    ap.add_argument("--clut65", nargs=2, metavar=("NP3", "OUT_NPY"), help="export 65^3 camera CLUT (.npy)")
    ap.add_argument("--profile", default="z30", choices=["z30", "id268", "d3s"])
    ap.add_argument("--no-cam2nx", action="store_true")
    ap.add_argument("--assets", default=None)
    ap.add_argument("--disable-nonfc", action="store_true",
                    help="Disable Phase-5 non-FC TLV handling (bit-identical to the Phase-4 baseline)")
    args = ap.parse_args(argv)
    mode = "disabled" if args.disable_nonfc else "default"
    if args.selftest:
        selftest(disable_nonfc=args.disable_nonfc)
        return 0
    if args.parse:
        d = parse_np3(args.parse, disable_nonfc=args.disable_nonfc, mode=mode)
        shown = {k: v for k, v in d.items() if k not in ("np3_type2", "curve257", "named", "nonfc")}
        shown["nonfc"] = _nonfc.summary(d.get("nonfc"))
        print(json.dumps(shown, indent=1, ensure_ascii=False))
        return 0
    if args.cube:
        text, cube = np3_to_cube33(args.cube[0], apply_cam2nx=not args.no_cam2nx, assets=args.assets,
                                   profile=args.profile, disable_nonfc=args.disable_nonfc, mode=mode)
        Path(args.cube[1]).write_text(text, encoding="utf-8")
        print(f"wrote {args.cube[1]} cube33={cube.shape} range=[{cube.min():.4f},{cube.max():.4f}] nonfc={'off' if args.disable_nonfc else 'on'}")
        return 0
    if args.clut65:
        a = load_assets(args.assets)
        d = parse_np3(args.clut65[0], disable_nonfc=args.disable_nonfc, mode=mode)
        clut = build_kaiji_clut65(d, None, a, profile=args.profile)
        np.save(args.clut65[1], clut)
        print(f"wrote {args.clut65[1]} clut={clut.shape} {clut.dtype}")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())

