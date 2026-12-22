# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mikuder
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# From Miku-Z/z30-direct-isp-tool (see licenses/Z30-Direct-ISP-Tool-MIT.txt).
# https://github.com/WonderLantern/wonder-lantern-z30
"""16-bit TIFF Hald patch extraction, 3D LUT reconstruction, and CIE DE2000 evaluation."""
import struct
from pathlib import Path

import numpy as np
from . import compiler as ic

COLS, ROWS = 85, 58

# Scalar luma-only Z30 in-camera Standard -> NX Studio Standard base alignment (17 knots in [0, 1]).
# Learned strictly from neutral grey pixels (max-min < 0.06) of a reference Z30 NEF vs NX Studio Standard TIFF.
Z30_CAM_TO_NX_Y17 = (
    0.00000, 0.05199, 0.12577, 0.18799, 0.24382, 0.30397, 0.36603, 0.42708, 0.49256,
    0.55785, 0.61502, 0.67384, 0.73593, 0.80353, 0.86603, 0.93750, 1.00000,
)


def apply_scalar_cam2nx(rgb: np.ndarray) -> np.ndarray:
    """Apply scalar luma-only Z30 camera Standard -> NX Studio Standard base curve (zero hue shift)."""
    knots = np.linspace(0.0, 1.0, len(Z30_CAM_TO_NX_Y17))
    y_map = np.asarray(Z30_CAM_TO_NX_Y17, dtype=np.float64)
    y_in = np.maximum(1e-5, 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])
    y_out = np.interp(np.clip(y_in, 0.0, 1.0), knots, y_map)
    return np.clip(rgb * (y_out / y_in)[..., None], 0.0, 1.0)


def read_tiff_rgb(path: Path) -> np.ndarray:
    """Read uncompressed 8-bit or 16-bit RGB TIFF into float64 [0, 1] (H, W, 3)."""
    data = path.read_bytes()
    if data[:2] == b'II':
        endian = '<'
    elif data[:2] == b'MM':
        endian = '>'
    else:
        raise ValueError(f'{path.name}: not a valid TIFF file')
    magic, ifd_off = struct.unpack_from(endian + 'HI', data, 2)
    if magic != 42:
        raise ValueError(f'{path.name}: unsupported TIFF magic {magic}')
    cnt = struct.unpack_from(endian + 'H', data, ifd_off)[0]
    tags = {}
    ts = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}
    for i in range(cnt):
        e = ifd_off + 2 + i * 12
        t, ty, n, vo = struct.unpack_from(endian + 'HHII', data, e)
        tot = ts.get(ty, 1) * n
        raw = data[e + 8:e + 12] if tot <= 4 else data[vo:vo + tot]
        if ty == 3:
            val = list(struct.unpack_from(endian + f'{n}H', raw, 0))
        elif ty == 4:
            val = list(struct.unpack_from(endian + f'{n}I', raw, 0))
        else:
            val = raw
        tags[t] = val
    comp = tags.get(0x0103, [1])[0]
    if comp != 1:
        raise ValueError(f'{path.name}: compressed TIFF (comp={comp}) not supported; export uncompressed 16-bit TIFF')
    w, h = tags[0x0100][0], tags[0x0101][0]
    bps = tags[0x0102][0]
    spp = tags.get(0x0115, [3])[0]
    if spp != 3:
        raise ValueError(f'{path.name}: expected 3-channel RGB TIFF, got {spp} channels')
    offs, cnts = tags[0x0111], tags[0x0117]
    pix = data[offs[0]:offs[0] + cnts[0]] if len(offs) == 1 else b''.join(data[o:o + c] for o, c in zip(offs, cnts))
    dt = np.dtype(endian + ('u2' if bps == 16 else 'u1'))
    arr = np.frombuffer(pix, dtype=dt).reshape(h, w, 3)
    return arr.astype(np.float64) / (65535.0 if bps == 16 else 255.0)


def extract_hald_patches(img: np.ndarray):
    """Auto-register the white alignment frame of Z30_HaldMaster_v2 and sample all 4,930 patches."""
    h, w, _ = img.shape
    luma = 0.299 * img[:, :, 0] + 0.587 * img[:, :, 1] + 0.114 * img[:, :, 2]
    row_m = luma[:, w // 4:3 * w // 4].mean(axis=1)
    col_m = luma[h // 4:3 * h // 4, :].mean(axis=0)
    top_cand = np.where(row_m[:180] > 0.45)[0]
    bot_cand = np.where(row_m[h - 180:] > 0.45)[0]
    left_cand = np.where(col_m[:180] > 0.45)[0]
    right_cand = np.where(col_m[w - 180:] > 0.45)[0]
    if not (len(top_cand) and len(bot_cand) and len(left_cand) and len(right_cand)):
        raise ValueError('Could not locate Z30_HaldMaster_v2 white alignment frame; export without cropping')
    top_edge = int(top_cand[0])
    bot_edge = int(bot_cand[-1]) + (h - 180) + 1
    left_edge = int(left_cand[0])
    right_edge = int(right_cand[-1]) + (w - 180) + 1

    sx = (right_edge - left_edge) / 5496.0
    sy = (bot_edge - top_edge) / 3536.0
    x0 = left_edge + 28.0 * sx
    y0 = top_edge + 28.0 * sy
    pw, ph = 64.0 * sx, 60.0 * sy

    patches = np.zeros((ROWS * COLS, 3), dtype=np.float64)
    sp_std = np.zeros(ROWS * COLS, dtype=np.float64)
    for r in range(ROWS):
        yc = int(round(y0 + (r + 0.5) * ph))
        for c in range(COLS):
            xc = int(round(x0 + (c + 0.5) * pw))
            idx = r * COLS + c
            p = img[yc - 10:yc + 10, xc - 10:xc + 10]
            patches[idx] = p.mean(axis=(0, 1))
            sp_std[idx] = p.std(axis=(0, 1)).max()
    return patches, sp_std


def delta_e2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]
    C1, C2 = np.hypot(a1, b1), np.hypot(a2, b2)
    Cm = 0.5 * (C1 + C2)
    G = 0.5 * (1.0 - np.sqrt(Cm ** 7 / (Cm ** 7 + 25.0 ** 7)))
    a1p, a2p = (1.0 + G) * a1, (1.0 + G) * a2
    C1p, C2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0
    dLp, dCp = L2 - L1, C2p - C1p
    dhp = h2p - h1p
    dhp = np.where(dhp > 180.0, dhp - 360.0, np.where(dhp < -180.0, dhp + 360.0, dhp))
    dhp = np.where(C1p * C2p == 0.0, 0.0, dhp)
    dHp = 2.0 * np.sqrt(C1p * C2p) * np.sin(np.radians(0.5 * dhp))
    Lpm, Cpm = 0.5 * (L1 + L2), 0.5 * (C1p + C2p)
    hsum = h1p + h2p
    hpm = np.where(
        C1p * C2p == 0.0, hsum,
        np.where(np.abs(h1p - h2p) <= 180.0, 0.5 * hsum,
                 np.where(hsum < 360.0, 0.5 * (hsum + 360.0), 0.5 * (hsum - 360.0))),
    )
    T = (1.0 - 0.17 * np.cos(np.radians(hpm - 30.0)) + 0.24 * np.cos(np.radians(2.0 * hpm))
         + 0.32 * np.cos(np.radians(3.0 * hpm + 6.0)) - 0.20 * np.cos(np.radians(4.0 * hpm - 63.0)))
    Sl = 1.0 + 0.015 * (Lpm - 50.0) ** 2 / np.sqrt(20.0 + (Lpm - 50.0) ** 2)
    Sc, Sh = 1.0 + 0.045 * Cpm, 1.0 + 0.015 * Cpm * T
    Rt = -2.0 * np.sqrt(Cpm ** 7 / (Cpm ** 7 + 25.0 ** 7)) * np.sin(np.radians(60.0 * np.exp(-((hpm - 275.0) / 25.0) ** 2)))
    return np.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


def fit_3d_lattice_cg(X, Y, N=25, lam_lap=0.0012, lam_grad=0.00005, max_iter=900, tol=1e-7):
    M = N * N * N
    xs = np.linspace(0.0, 1.0, N)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    ident = np.stack((R, G, B), axis=-1)

    scaled = np.clip(X, 0.0, 1.0) * (N - 1)
    i0 = np.minimum(np.floor(scaled).astype(np.int32), N - 2)
    f = scaled - i0
    r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
    fr, fg, fb = f[:, 0], f[:, 1], f[:, 2]

    corners, weights = [], []
    for db in (0, 1):
        wb = fb if db else (1.0 - fb)
        for dg in (0, 1):
            wg = fg if dg else (1.0 - fg)
            for dr in (0, 1):
                wr = fr if dr else (1.0 - fr)
                corners.append((b0 + db) * (N * N) + (g0 + dg) * N + (r0 + dr))
                weights.append(wb * wg * wr)
    corners = np.stack(corners, axis=1)
    weights = np.stack(weights, axis=1)
    dY = Y - X

    def apply_A(D_flat):
        return np.sum(D_flat[corners] * weights[:, :, None], axis=1)

    def apply_AT(res):
        out = np.zeros((M, 3), dtype=np.float64)
        for c in range(8):
            w_res = res * weights[:, c:c + 1]
            for ch in range(3):
                np.add.at(out[:, ch], corners[:, c], w_res[:, ch])
        return out

    def apply_reg(D_flat):
        D = D_flat.reshape(N, N, N, 3)
        out = np.zeros_like(D)
        if lam_lap > 0:
            for axis in (0, 1, 2):
                d2 = np.diff(D, n=2, axis=axis)
                s0 = [slice(None)] * 4; s0[axis] = slice(0, -2)
                s1 = [slice(None)] * 4; s1[axis] = slice(1, -1)
                s2 = [slice(None)] * 4; s2[axis] = slice(2, None)
                out[tuple(s0)] += lam_lap * d2
                out[tuple(s1)] -= 2.0 * lam_lap * d2
                out[tuple(s2)] += lam_lap * d2
        if lam_grad > 0:
            for axis in (0, 1, 2):
                d1 = np.diff(D, n=1, axis=axis)
                s0 = [slice(None)] * 4; s0[axis] = slice(0, -1)
                s1 = [slice(None)] * 4; s1[axis] = slice(1, None)
                out[tuple(s0)] -= lam_grad * d1
                out[tuple(s1)] += lam_grad * d1
        return out.reshape(M, 3)

    rhs = apply_AT(dY)
    x = np.zeros((M, 3), dtype=np.float64)
    r = rhs - (apply_AT(apply_A(x)) + apply_reg(x))
    p = r.copy()
    rs_old = float(np.sum(r * r))
    for it in range(max_iter):
        Ap = apply_AT(apply_A(p)) + apply_reg(p)
        alpha = rs_old / max(float(np.sum(p * Ap)), 1e-30)
        x += alpha * p
        r -= alpha * Ap
        rs_new = float(np.sum(r * r))
        if np.sqrt(rs_new) < tol:
            break
        p = r + (rs_new / rs_old) * p
        rs_old = rs_new
    return np.clip(ident + x.reshape(N, N, N, 3), 0.0, 1.0), it + 1


def eval_lattice(L, X):
    N = L.shape[0]
    scaled = np.clip(X, 0.0, 1.0) * (N - 1)
    i0 = np.minimum(np.floor(scaled).astype(np.int32), N - 2)
    f = scaled - i0
    r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
    fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]
    c00 = L[b0, g0, r0] * (1 - fr) + L[b0, g0, r0 + 1] * fr
    c01 = L[b0, g0 + 1, r0] * (1 - fr) + L[b0, g0 + 1, r0 + 1] * fr
    c10 = L[b0 + 1, g0, r0] * (1 - fr) + L[b0 + 1, g0, r0 + 1] * fr
    c11 = L[b0 + 1, g0 + 1, r0] * (1 - fr) + L[b0 + 1, g0 + 1, r0 + 1] * fr
    return (c00 * (1 - fg) + c01 * fg) * (1 - fb) + (c10 * (1 - fg) + c11 * fg) * fb


def load_or_build_base(base_npz: Path, base_tif: Path | None):
    if base_tif is not None:
        img = read_tiff_rgb(base_tif)
        X, sp_std = extract_hald_patches(img)
        base_npz.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(base_npz, X=X, sp_std=sp_std)
        print(f'[Base] Cached 4,930 Standard patches -> {base_npz} ({base_npz.stat().st_size:,} B)')
        return X, sp_std
    if not base_npz.exists():
        raise FileNotFoundError(f'Missing Standard reference {base_npz}. Pass --base-tif <v2_std_.TIF> once.')
    d = np.load(base_npz)
    return d['X'], d['sp_std']


def tiff_to_cube_text(src_tif: Path, title: str, base_cache, apply_cam2nx: bool = False):
    """Extract Hald patches from an NX Studio TIFF and fit a 33^3 .cube string.

    The bundled z30_std_v2_base.npz stores the Z30 in-camera Standard baseline, so
    apply_cam2nx defaults to False (set True only when passing an NX Studio Standard cache).
    """
    X_base, std_base = base_cache
    tgt_img = read_tiff_rgb(src_tif)
    Y_tgt, std_tgt = extract_hald_patches(tgt_img)

    # Drop clipped black/white patches and bottom-row extra17 (4913..4929) which sits adjacent
    # to the pure-white alignment frame and picks up spatial halo under negative Clarity.
    unclip = (
        (std_base < 0.01) & (std_tgt < 0.01)
        & (X_base.min(axis=1) > 0.004) & (X_base.max(axis=1) < 0.996)
    )
    unclip[0] = True
    unclip[4912] = True
    unclip[4913:] = False
    Xg, Yg = X_base[unclip], Y_tgt[unclip]

    rng = np.random.default_rng(42)
    perm = rng.permutation(len(Xg))
    vn = len(Xg) // 10
    L_cv, _ = fit_3d_lattice_cg(Xg[perm[vn:]], Yg[perm[vn:]], N=21, max_iter=500)
    de_cv = delta_e2000(ic.srgb_to_lab(eval_lattice(L_cv, Xg[perm[:vn]])), ic.srgb_to_lab(Yg[perm[:vn]]))
    holdout_str = f'mean {de_cv.mean():.2f}, med {np.median(de_cv):.2f}'

    L21, _ = fit_3d_lattice_cg(Xg, Yg, N=21, max_iter=600)

    xs33 = np.linspace(0.0, 1.0, 33)
    B33, G33, R33 = np.meshgrid(xs33, xs33, xs33, indexing='ij')
    pts33 = np.stack((R33, G33, B33), axis=-1).reshape(-1, 3)
    eval_pts = apply_scalar_cam2nx(pts33) if apply_cam2nx else pts33
    L33 = eval_lattice(L21, eval_pts).reshape(33, 33, 33, 3)

    lines = [
        f'TITLE "{title}"',
        'LUT_3D_SIZE 33',
        'DOMAIN_MIN 0.0 0.0 0.0',
        'DOMAIN_MAX 1.0 1.0 1.0',
    ]
    for r, g, b in L33.reshape(-1, 3):
        lines.append(f'{r:.6f} {g:.6f} {b:.6f}')
    return '\n'.join(lines) + '\n', L33, holdout_str


def evaluate_1kb_fit(yf4_path: Path, cube33: np.ndarray):
    raw = yf4_path.read_bytes()
    o_mp, o_hs, o_rg = ic.MIPU_BLOCK_OFFSET, ic.HSL_BLOCK_OFFSET, ic.YF4_HEADER_BYTES
    if raw[o_mp:o_mp + 4] != b'MP01' or raw[o_rg:o_rg + 4] != b'RG01':
        raise ValueError(f'{yf4_path.name}: invalid Direct-ISP block headers')
    cm = struct.unpack_from('<9h', raw, o_mp + 8)
    cmat_6 = [cm[1] / 1024.0, cm[2] / 1024.0, cm[3] / 1024.0,
              cm[5] / 1024.0, cm[6] / 1024.0, cm[7] / 1024.0]
    y2c_5 = [v / 1024.0 for v in struct.unpack_from('<5H', raw, o_mp + 130)]
    hs_flags = struct.unpack_from('<2I', raw, o_hs)[1] if raw[o_hs:o_hs + 4] == b'HS01' else 0
    sv = struct.unpack_from('<128h', raw, o_hs + 8)
    sectors = [sv[i * 4:(i + 1) * 4] for i in range(32)] if (hs_flags & ic.HSL_FLAG_VALID) else None
    c65 = np.stack([
        np.array(struct.unpack_from('<65H', raw, o_rg + 8 + ch * 130), dtype=np.float64) / 4095.0
        for ch in range(3)
    ], axis=0)

    u_s = np.linspace(0.015, 0.985, 13)
    B, G, R = np.meshgrid(u_s, u_s, u_s, indexing='ij')
    st = np.stack((R, G, B), axis=-1).reshape(-1, 3)
    pre_lin = ic.invert_stock_to_pre_lin(st)
    tgt = ic.trilinear_cube_numpy(cube33, st)
    pred = ic.b16_forward_rgb65_hsl(pre_lin, c65, cmat_6, y2c_5, sectors)
    w = ic.photo_weight(st)
    de = delta_e2000(ic.srgb_to_lab(pred), ic.srgb_to_lab(tgt))
    return float(np.average(de, weights=w)), float(np.median(de)), float(np.percentile(de, 95))
