#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-MIT-NC
# Copyright (c) 2026 Miku-Z. See licenses/Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt.
"""Non-Flexible-Color (non-FC) NP3 TLV parsing and optional operators.

Phase 5 scope
-------------
NP3 v3.10 files carry, in addition to the 41 Flexible Color parameters and the
optional Type-2 curve, a set of non-FC TLV records (0x0600, 0x0700, 0x1400,
0x1500, 0x1600, ...).  They encode the legacy Picture Control settings that
coexist with Flexible Color (standard legacy Picture Control TLV layout and
two-byte signed scaling decoder):

    0x0600  SHARPENING          PCParamSet   (b0-128)/b1, 0x8804 = 2.0
    0x0700  CLARITY             PCParamSet   (b0-128)/b1, 0x8204 = 0.5
    0x0800  CONTRAST            PCParamSet   (0xff04 unset in FC presets)
    0x0900  BRIGHTNESS          PCParamSet
    0x0a00  SATURATION          PCParamSet
    0x0b00  HUE                 PCParamSet
    0x0c00  FILTER              PCParamSet   (1-byte b-128)
    0x0d00  TONING              PCParamSet   (1-byte b-128)
    0x0e00  TONING SATURATION   PCParamSet
    0x1400  QUICK SHARP / legacy register (0x8001 = 0.0, 0x8101 = +1.0, 0xff01 unset;
            register propagation gated on v>=8 + stock sharpening/clarity; zero effect on FC Hald)
    0x1500  APPLY LEVEL         PCParamSet   (0xff0a unset; FC base 0x20 forces no-op)
    0x1600  MIDDLE-RANGE SHARP  PCParamSet   (b0-128)/b1, 0x8404 = +1.0 default
    0x1700  HIGHLIGHT           PCParamSet
    0x1800  SHADOW              PCParamSet
    0x0f00..0x1300              unset/sentinel records in all observed FC presets

Payload scale (TLV format confirmed): two bytes [raw, scale];
value = (raw - 128) / scale.  raw == 0xff means unset/skip (table default);
raw == 0x00 selects the per-base default / auto flag; otherwise the signed
value above is used.  The module keeps raw bytes so every interpretation is
auditable.

Measured behaviour on the Hald colour target (Hald benchmark):
    0x0600 SHARPENING and 0x1400 QUICK SHARP: 0.0000 ΔE00 / 0-bit change on all
            4,930 patches (both Hidamari and FC_Zero bases; all presets) — small
            radius sharpening leaves uniform 20x20 patch centres untouched.
    0x0700 CLARITY: strong effect (ΔE00 0.56–1.69 mean on presets; intra-patch
            spatial std ratio 0.58–1.34x); large-radius HighPass filter.
    0x1600 MIDDLE-RANGE SHARP: moderate effect (ΔE00 0.05–0.21; spatial std
            ratio 0.57–2.13x); USM-like spatial filter traced by R3b.
    0x0b00 HUE: the ONLY active point-colour non-FC record on FC base 0x20
            (changes internal tone buffer + 65^3 CLUT; Hald
            ΔE00 ≈0.98 per +1.0 slider, 94% pixels changed).  ALL 11 observed
            FC presets + FC_Zero carry 0x0b00 = 0xff04 (unset -> default 0.0),
            so it contributes 0 to every preset/benchmark.  For arbitrary NP3s
            with a non-default Hue, the exact GetHue->TOPRegister/KaijiParam
            bridge is NOT implemented here: parse flags it explicitly
            (`active_point_tags` / `has_active_point` / `unsupported_point`)
            and the enabled point render raises NotImplementedError instead of
            silently ignoring it (use --disable-nonfc for the old baseline).

Separation contract for whitebox_fc.py
--------------------------------------
* **Point colour path** (65^3 CLUT / 33^3 .cube / YF4): pure point mapping.
  0x0600 / 0x1400 / 0x1500 measured 0.0000 delta on the 4,930 Hald patches of
  both Hidamari and FC_Zero bases (Hald benchmark).  0x0700 / 0x1600 change the
  intra-patch spatial std (0.58x..2.13x) and patch means only through spatial
  neighbourhood/edge effects, so they are NOT foldable into a 33^3/65^3 point
  cube.  No validated non-FC point-colour operator exists in Phase 5; the
  default cube path therefore stays on the exact Phase-4 white-box mapping
  while parsing and reporting non-FC state.
* **Optional spatial image path**: an image-level hook is exposed for any
  future exact spatial operator (USM/clarity).  When no operator is registered
  the hook is an explicit identity and reports applied=False.  No approximate
  model is silently mixed into the colour pipeline.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

NONFC_MODULE_VERSION = "0.1.0-phase5"

# Tags stored in NP3 that are not part of the 41 Flexible Color parameters.
# (0x0100/0x0200/0x0300/0x0400/0x0500 are header/name/base fields; 0x1900..0x2000
# are FC scalars/blender/grading; 0x0002 is the optional Type-2 curve.)
NONFC_TAGS = (
    0x0600, 0x0700, 0x0800, 0x0900, 0x0A00, 0x0B00, 0x0C00, 0x0D00,
    0x0E00, 0x0F00, 0x1000, 0x1100, 0x1200, 0x1300, 0x1400, 0x1500,
    0x1600, 0x1700, 0x1800,
)

# Descriptive metadata.  `kind` is deliberately conservative:
#   spatial  = measured/known spatial neighbourhood filter (not a point op)
#   inert    = measured 0.0000 effect on Hald colour patches; retained verbatim
#   point    = active point-colour operator on FC base 0x20 (0x0b00 Hue only);
#              inactive when unset/default 0.0, flagged + rejected when active
#   legacy   = sentinel-only (0xff) in every observed FC preset; static decoder
#              maps it to legacy PC fields that base 0x20 shields in stock
#              presets; R3c empirical battery measured 0 diff for 0x0400/
#              0x0500/0x0800/0x0900/0x0a00/0x0c00-0x0e00/0x0f00-0x1300/0x1500/
#              0x1700/0x1800.  Kept verbatim; not applied to the FC point path.
# `provisional_name` follows the Picture Control role inferred from the
# parser/converter layout (R3d/R3a/R3b); raw bytes remain the source of truth.
TAG_INFO = {
    0x0600: {"name": "sharpening", "kind": "spatial", "quarter_step": True, "baseline": "8804"},
    0x0700: {"name": "clarity", "kind": "spatial", "quarter_step": True, "baseline": "8204"},
    0x0800: {"name": "contrast", "kind": "legacy", "quarter_step": True, "baseline": "ff04"},
    0x0900: {"name": "brightness", "kind": "legacy", "quarter_step": True, "baseline": "ff04"},
    0x0A00: {"name": "saturation", "kind": "legacy", "quarter_step": True, "baseline": "ff04"},
    0x0B00: {"name": "hue", "kind": "point", "quarter_step": True, "baseline": "ff04"},
    0x0C00: {"name": "filter", "kind": "legacy", "quarter_step": False, "baseline": "ff00"},
    0x0D00: {"name": "toning", "kind": "legacy", "quarter_step": False, "baseline": "ff00"},
    0x0E00: {"name": "toning_saturation", "kind": "legacy", "quarter_step": True, "baseline": "ff04"},
    0x0F00: {"name": "alt_0f00", "kind": "legacy", "quarter_step": True, "baseline": "ff01"},
    0x1000: {"name": "alt_1000", "kind": "legacy", "quarter_step": True, "baseline": "ff01"},
    0x1100: {"name": "field_1100", "kind": "legacy", "quarter_step": True, "baseline": "ff01"},
    0x1200: {"name": "alt_1200", "kind": "legacy", "quarter_step": True, "baseline": "ff01"},
    0x1300: {"name": "alt_1300", "kind": "legacy", "quarter_step": True, "baseline": "ff01"},
    0x1400: {"name": "quick_sharp", "kind": "inert", "quarter_step": True, "baseline": "8001"},
    0x1500: {"name": "apply_level", "kind": "legacy", "quarter_step": True, "baseline": "ff0a"},
    0x1600: {"name": "middle_range_sharp", "kind": "spatial", "quarter_step": True, "baseline": "8404"},
    0x1700: {"name": "highlight", "kind": "legacy", "quarter_step": True, "baseline": "ff04"},
    0x1800: {"name": "shadow", "kind": "legacy", "quarter_step": True, "baseline": "ff04"},
}

# Baseline non-FC bytes shared by FC_Zero / Hidamari and used by R6 as the
# "neutralized" non-FC reference for the FC path.
FC_NEUTRAL_BYTES = {0x0600: "8804", 0x0700: "8204", 0x1400: "8001", 0x1600: "8404"}

# Tags whose variation changes rendered Hald patches (spatial filters).
SPATIAL_TAGS = tuple(t for t, v in TAG_INFO.items() if v["kind"] == "spatial")
# Tags that were measured to have exactly zero effect on Hald patches.
INERT_TAGS = tuple(t for t, v in TAG_INFO.items() if v["kind"] == "inert")
# Active point-colour non-FC tags on FC base 0x20 (0x0b00 Hue; inactive at unset/0.0).
POINT_TAGS = tuple(t for t, v in TAG_INFO.items() if v["kind"] == "point")


def _is_active_point(dec: dict) -> bool:
    """True iff a point-tag record carries a non-zero effective slider value."""
    if not dec:
        return False
    if dec.get("sentinel") in ("ff", "00"):
        return False
    v = dec.get("normalized")
    return v is not None and abs(float(v)) > 1e-12


def _tag_hex(tag: int) -> str:
    return f"0x{int(tag):04x}"


def decode_two_byte(payload: bytes) -> dict:
    """Decode a raw NP3 TLV payload (as stored in the file) without guessing endianness."""
    p = bytes(payload)
    out = {"raw_hex": p.hex(), "length": len(p)}
    if len(p) >= 2:
        b0, b1 = int(p[0]), int(p[1])
        out["b0"], out["b1"] = b0, b1
        out["u16_le"] = b0 | (b1 << 8)
        out["u16_be"] = (b0 << 8) | b1
        out["sentinel"] = None
        # Standard two-byte decoder: b0 == 0xff -> unset/skip (keep
        # table default); b0 == 0x00 -> per-base default / auto flag; else value =
        # (b0 - 128) / b1 (signed quarter-step for b1 == 4; b0 == 0x80 is zero).
        if b0 == 0xFF:
            out["sentinel"] = "ff"
            out["normalized"] = None
        elif b0 == 0x00:
            out["sentinel"] = "00"
            out["normalized"] = None
        elif b1:
            out["normalized"] = (b0 - 128) / float(b1)
        else:
            out["normalized"] = None
    return out


def parse_nonfc_records(recs: dict) -> dict:
    """Parse all non-FC TLV records from the raw `tag -> payload` dict of an NP3.

    Always succeeds for any NP3; unknown non-FC tags are preserved under
    `extra_records`.  The returned dict is JSON-serialisable except for the
    `active_spatial_tags` tuple (converted to names in summary()).
    """
    tags = {}
    extra = {}
    for tag, payload in recs.items():
        if tag in TAG_INFO:
            info = TAG_INFO[tag]
            dec = decode_two_byte(payload)
            dec["name"] = info["name"]
            dec["kind"] = info["kind"]
            dec["quarter_step"] = bool(info["quarter_step"])
            dec["baseline_hex"] = info["baseline"]
            dec["is_fc_baseline"] = bool(dec.get("raw_hex") == info["baseline"])
            tags[_tag_hex(tag)] = dec
        elif tag in (0x0100, 0x0200, 0x0300, 0x0400, 0x0500, 0x0002, 0x0000) or 0x1900 <= tag <= 0x2000:
            continue
        else:
            extra[_tag_hex(tag)] = {"raw_hex": bytes(payload).hex(), "length": len(payload)}
    active_spatial = []
    active_inert = []
    active_point = []
    for tag in SPATIAL_TAGS:
        k = _tag_hex(tag)
        if k in tags and not tags[k]["is_fc_baseline"]:
            active_spatial.append(tag)
    for tag in INERT_TAGS:
        k = _tag_hex(tag)
        if k in tags and not tags[k]["is_fc_baseline"]:
            active_inert.append(tag)
    for tag in POINT_TAGS:
        k = _tag_hex(tag)
        if k in tags and _is_active_point(tags[k]):
            active_point.append(tag)
    return {
        "version": NONFC_MODULE_VERSION,
        "tags": tags,
        "extra_records": extra,
        "active_spatial_tags": active_spatial,
        "active_inert_tags": active_inert,
        "active_point_tags": active_point,
        "has_active_spatial": bool(active_spatial),
        "has_active_inert": bool(active_inert),
        "has_active_point": bool(active_point),
        "point_model_implemented": False,
        "unsupported_point": bool(active_point),
        "point_ops": [],
        "spatial_model": spatial_model_status(),
    }


def get_tag_value(nonfc: dict | None, tag: int, key: str = "raw_hex"):
    """Return a decoded field for `tag` from a parse_nonfc_records() dict (or None)."""
    if not nonfc:
        return None
    ent = nonfc.get("tags", {}).get(_tag_hex(tag))
    return None if ent is None else ent.get(key)


def field_value(nonfc: dict | None, tag: int):
    """Normalized quarter-step value for a tag, or None if unset/absent."""
    return get_tag_value(nonfc, tag, "normalized")


def describe_nonfc(nonfc: dict | None) -> str:
    """Short human-readable summary for CLI/logs (never raises)."""
    if not nonfc:
        return "nonfc=none"
    tags = nonfc.get("tags", {})
    keys = ("0x0600", "0x0700", "0x0b00", "0x1400", "0x1500", "0x1600")
    body = " ".join(f"{k}={tags[k]['raw_hex']}" for k in keys if k in tags)
    sp = ",".join(_tag_hex(t) for t in nonfc.get("active_spatial_tags", ())) or "-"
    pt = ",".join(_tag_hex(t) for t in nonfc.get("active_point_tags", ())) or "-"
    return f"nonfc[{body}] active_spatial={sp} active_point={pt}"


def summary(nonfc: dict | None) -> dict:
    """JSON-friendly summary of the non-FC state for manifests."""
    if not nonfc:
        return {"present": False}
    return {
        "present": True,
        "version": nonfc.get("version"),
        "active_spatial_tags": [_tag_hex(t) for t in nonfc.get("active_spatial_tags", ())],
        "active_inert_tags": [_tag_hex(t) for t in nonfc.get("active_inert_tags", ())],
        "active_point_tags": [_tag_hex(t) for t in nonfc.get("active_point_tags", ())],
        "has_active_spatial": bool(nonfc.get("has_active_spatial")),
        "has_active_inert": bool(nonfc.get("has_active_inert")),
        "has_active_point": bool(nonfc.get("has_active_point")),
        "point_model_implemented": bool(nonfc.get("point_model_implemented", False)),
        "unsupported_point": bool(nonfc.get("unsupported_point", False)),
        "point_ops": list(nonfc.get("point_ops", [])),
        "spatial_model": nonfc.get("spatial_model", spatial_model_status()),
        "fields": {
            k: {"name": v.get("name"), "kind": v.get("kind"), "raw_hex": v.get("raw_hex"),
                "normalized": v.get("normalized"), "sentinel": v.get("sentinel"),
                "is_fc_baseline": v.get("is_fc_baseline")}
            for k, v in nonfc.get("tags", {}).items()
        },
    }


# ---------------------------------------------------------------------------
# Point-colour operator registry
# ---------------------------------------------------------------------------
# A point operator transforms RGB (N,3 in [0,1]) using only that pixel's colour
# and the decoded non-FC parameters.  Exact operators only: no approximate
# spatial behaviour may be registered here.
POINT_OPS: list = []


def register_point_op(name: str, fn, *, description: str = "") -> None:
    """Register an exact point RGB operator: fn(rgb01, nonfc) -> rgb01."""
    POINT_OPS.append({"name": str(name), "fn": fn, "description": description})


def list_point_ops() -> list[str]:
    return [op["name"] for op in POINT_OPS]


def assert_point_ops_supported(nonfc: dict | None) -> None:
    """Raise NotImplementedError if an active non-FC point tag has no implemented operator.

    0x0b00 Hue is an active point-colour operator on FC base 0x20 (R3c runtime
    GDB: it changes KaijiParam s + ID1070 65^3 CLUT).  All observed presets use
    the unset default 0xff04 (slider 0.0), so this guard never fires on them;
    for custom NP3s carrying a non-default Hue it prevents silently wrong output.
    """
    if not nonfc:
        return
    active = nonfc.get("active_point_tags") or ()
    if active and not POINT_OPS and not nonfc.get("point_model_implemented"):
        names = ", ".join(f"{_tag_hex(t)} {TAG_INFO.get(t, {}).get('name', '?')}="
                          f"{nonfc['tags'][_tag_hex(t)].get('raw_hex')}"
                          f" ({nonfc['tags'][_tag_hex(t)].get('normalized')})" for t in active)
        raise NotImplementedError(
            "non-FC active point-colour record(s) not implemented in whitebox_fc: " + names +
            ".  The 0x0b00 Hue GetHue->TOPRegister/KaijiParam bridge is required for arbitrary NP3s; "
            "all observed FC presets use 0xff04 (unset).  Pass disable_nonfc=True / --disable-nonfc "
            "to render the Phase-4 baseline ignoring non-FC records, or omit the active point tag."
        )


def apply_point_ops(rgb: np.ndarray, nonfc: dict | None) -> tuple[np.ndarray, list[str]]:
    """Apply all registered exact point ops in order.  Identity when none registered."""
    out = np.asarray(rgb, dtype=np.float64)
    applied = []
    for op in POINT_OPS:
        out = np.asarray(op["fn"](out, nonfc), dtype=np.float64)
        applied.append(op["name"])
    return np.clip(out, 0.0, 1.0), applied


# ---------------------------------------------------------------------------
# Optional spatial image-path hook
# ---------------------------------------------------------------------------
def _external_spatial_module():
    """Wonder Lantern change: upstream loads an external module here; we never run outside code."""
    return None


def spatial_model_status() -> dict:
    mod = _external_spatial_module()
    if mod is None:
        return {"available": False, "name": None,
                "reason": "no exact non-FC spatial model delivered/validated (0x0700/0x1600 are spatial filters)"}
    return {"available": True, "name": getattr(mod, "MODEL_NAME", getattr(mod, "__name__", "external")),
            "description": getattr(mod, "MODEL_DESCRIPTION", "")}


def apply_spatial_rgb(rgb: np.ndarray, nonfc: dict | None, **kw) -> tuple[np.ndarray, dict]:
    """Optional image-level spatial path (H x W x 3 float RGB in [0,1]).

    Returns (rgb_out, info).  When no exact spatial model is available this is
    an explicit identity with info['applied']=False; callers must NOT present
    it as a non-FC-corrected result.
    """
    arr = np.asarray(rgb, dtype=np.float64)
    mod = _external_spatial_module()
    if mod is None:
        return arr, {"applied": False, "reason": "no exact spatial model registered",
                     "active_spatial_tags": [_tag_hex(t) for t in (nonfc or {}).get("active_spatial_tags", ())]}
    out = mod.apply_spatial_rgb(arr, nonfc, **kw)
    return out, {"applied": True, "model": getattr(mod, "MODEL_NAME", getattr(mod, "__name__", "external"))}
