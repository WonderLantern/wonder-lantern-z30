"""Optional high-accuracy Nikon .NP3 compiler via local NX Studio SaveProcess.exe + Hald v5.

Bundles no Nikon binaries: detects a user's locally installed Nikon NX Studio (Windows default
paths or Uninstall registry), renders the 4,930-patch Z30_HaldMaster_v2.NEF headlessly to a
temporary 16-bit uncompressed TIFF, reconstructs a clean 33^3 -> 65^3 3D LUT with scalar
camera-to-NX base luma alignment, and hands it to photo_lut.compile_grid65_to_rgb65_isp().

Originally developed in Miku-Z/z30-direct-isp-tool (MIT).
"""
import base64
import os
import re
import struct
import subprocess
import tempfile
import urllib.request
from pathlib import Path

import numpy as np

COLS, ROWS = 85, 58

DATA_DIR = Path(__file__).resolve().parent / 'data'
DEFAULT_BASE_NPZ = DATA_DIR / 'z30_std_v2_base.npz'
DEFAULT_NKSC_TPL = DATA_DIR / 'z30_hald_v2_template.nksc'

HALD_NEF_NAME = 'Z30_HaldMaster_v2.NEF'
HALD_NEF_URL = (
    'https://github.com/Miku-Z/z30-direct-isp-tool/releases/latest/download/Z30_HaldMaster_v2.NEF'
)

DEFAULT_SAVEPROCESS_PATHS = (
    Path(r'C:\Program Files\Nikon\NXStudio\SaveProcess.exe'),
    Path(r'C:\Program Files\Nikon\NX Studio\SaveProcess.exe'),
    Path(r'C:\Program Files (x86)\Nikon\NXStudio\SaveProcess.exe'),
)

# Scalar luma-only Z30 in-camera Standard -> NX Studio Standard base alignment (17 knots in [0, 1]).
Z30_CAM_TO_NX_Y17 = (
    0.00000, 0.05199, 0.12577, 0.18799, 0.24382, 0.30397, 0.36603, 0.42708, 0.49256,
    0.55785, 0.61502, 0.67384, 0.73593, 0.80353, 0.86603, 0.93750, 1.00000,
)


def _find_saveprocess_via_registry():
    if os.name != 'nt':
        return None
    try:
        import winreg
    except ImportError:
        return None
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'),
        (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
    )
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as entry:
                            loc, _ = winreg.QueryValueEx(entry, 'InstallLocation')
                            if loc:
                                cand = Path(loc) / 'SaveProcess.exe'
                                if cand.is_file():
                                    return cand
                    except OSError:
                        continue
        except OSError:
            continue
    return None


def find_nx_saveprocess(explicit_path=None):
    """Locate Nikon NX Studio's SaveProcess.exe on the local machine, or return None."""
    if explicit_path is not None:
        p = Path(explicit_path)
        return p if p.is_file() else None
    env_p = os.environ.get('NXSTUDIO_SAVEPROCESS')
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    for cand in DEFAULT_SAVEPROCESS_PATHS:
        if cand.is_file():
            return cand
    return _find_saveprocess_via_registry()


def default_hald_cache_path():
    base = os.environ.get('LOCALAPPDATA')
    if base:
        return Path(base) / 'WonderLanternZ30' / 'cache' / HALD_NEF_NAME
    return Path.home() / '.cache' / 'wonder-lantern-z30' / HALD_NEF_NAME


def ensure_hald_master_nef(hald_nef=None, auto_download=True):
    """Locate Z30_HaldMaster_v2.NEF locally, or download once into user cache."""
    if hald_nef is not None:
        p = Path(hald_nef)
        if p.is_file():
            return p
        raise FileNotFoundError(f'Missing master Hald NEF: {p}')
    env_p = os.environ.get('Z30_HALD_NEF')
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    cache_p = default_hald_cache_path()
    if cache_p.is_file() and cache_p.stat().st_size > 10_000_000:
        return cache_p
    if not auto_download:
        raise FileNotFoundError(f'Master Hald NEF not cached at {cache_p}')
    cache_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = cache_p.with_suffix('.NEF.part')
    urllib.request.urlretrieve(HALD_NEF_URL, tmp_p)
    tmp_p.replace(cache_p)
    return cache_p


def inject_np3_into_nksc(template_xml, np3_bytes):
    if len(np3_bytes) < 24 or np3_bytes[:3] not in (b'NCP', b'NP3'):
        raise ValueError('Not a valid Nikon .NP3 / NCP Picture Control file')
    b64_raw = base64.b64encode(np3_bytes).decode('ascii')
    lines = [b64_raw[i:i + 60] for i in range(0, len(b64_raw), 60)]
    unescaped_size = sum(len(line) + 1 for line in lines)
    escaped_b64 = ''.join(line + '&#xA;' for line in lines)
    out, n1 = re.subn(
        r'&lt;ExportData&gt;.*?&lt;/ExportData&gt;&lt;ExportDataSize&gt;\d+&lt;/ExportDataSize&gt;',
        f'&lt;ExportData&gt;{escaped_b64}&lt;/ExportData&gt;&lt;ExportDataSize&gt;{unescaped_size}&lt;/ExportDataSize&gt;',
        template_xml, count=1, flags=re.S,
    )
    out, n2 = re.subn(
        r'&lt;CustomData&gt;.*?&lt;/CustomData&gt;&lt;CustomDataSize&gt;\d+&lt;/CustomDataSize&gt;',
        f'&lt;CustomData&gt;{escaped_b64}&lt;/CustomData&gt;&lt;CustomDataSize&gt;{unescaped_size}&lt;/CustomDataSize&gt;',
        out, count=1, flags=re.S,
    )
    if n1 != 1 or n2 != 1:
        raise ValueError('Invalid .nksc template: missing ExportData/CustomData blocks')
    return out


def render_np3_hald_headless(np3_path, out_tif, hald_nef, saveprocess_exe, nksc_tpl=DEFAULT_NKSC_TPL, timeout=180):
    tpl_xml = Path(nksc_tpl).read_text(encoding='utf-8')
    nksc_xml = inject_np3_into_nksc(tpl_xml, Path(np3_path).read_bytes())
    out_tif = Path(out_tif).resolve()
    out_tif.parent.mkdir(parents=True, exist_ok=True)
    if out_tif.exists():
        out_tif.unlink()

    with tempfile.TemporaryDirectory(prefix='wl_nx_') as tmp:
        tmp_dir = Path(tmp)
        nksc_path = tmp_dir / 'job.NEF.nksc'
        hyd_path = tmp_dir / 'job.hyd'
        nksc_path.write_text(nksc_xml, encoding='utf-8')
        hyd_path.write_text(
            f'InputFile={Path(hald_nef).resolve()}\n'
            f'OutputFile={out_tif}\n'
            f'SidecarFile={nksc_path}\n'
            'Format=FileType_TIFF\n'
            'TiffOption=ColorType_RGB16\n'
            'DevelopColorMode=1\n'
            'ConvertTosRGB=1\n',
            encoding='utf-8',
        )
        proc = subprocess.run(
            [str(saveprocess_exe), 'TCJ', str(hyd_path)],
            input=b'', capture_output=True, timeout=timeout,
            cwd=str(Path(saveprocess_exe).parent),
        )
        stdout = proc.stdout.decode('utf-8', 'replace').strip()
        if 'FINISH ERROR_NONE' not in stdout or not out_tif.is_file() or out_tif.stat().st_size < 1_000_000:
            last = stdout.splitlines()[-1] if stdout else f'rc={proc.returncode}'
            raise RuntimeError(f'NX Studio headless export failed: {last}')
    return out_tif


def read_tiff_rgb(path):
    data = Path(path).read_bytes()
    endian = '<' if data[:2] == b'II' else ('>' if data[:2] == b'MM' else '')
    if not endian:
        raise ValueError(f'{Path(path).name}: not a valid TIFF file')
    magic, ifd_off = struct.unpack_from(endian + 'HI', data, 2)
    if magic != 42:
        raise ValueError(f'{Path(path).name}: unsupported TIFF magic {magic}')
    cnt = struct.unpack_from(endian + 'H', data, ifd_off)[0]
    tags, ts = {}, {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}
    for i in range(cnt):
        e = ifd_off + 2 + i * 12
        t, ty, n, vo = struct.unpack_from(endian + 'HHII', data, e)
        tot = ts.get(ty, 1) * n
        raw = data[e + 8:e + 12] if tot <= 4 else data[vo:vo + tot]
        if ty == 3:
            tags[t] = list(struct.unpack_from(endian + f'{n}H', raw, 0))
        elif ty == 4:
            tags[t] = list(struct.unpack_from(endian + f'{n}I', raw, 0))
        else:
            tags[t] = raw
    if tags.get(0x0103, [1])[0] != 1:
        raise ValueError('Compressed TIFF not supported')
    w, h, bps = tags[0x0100][0], tags[0x0101][0], tags[0x0102][0]
    offs, cnts = tags[0x0111], tags[0x0117]
    pix = data[offs[0]:offs[0] + cnts[0]] if len(offs) == 1 else b''.join(data[o:o + c] for o, c in zip(offs, cnts))
    arr = np.frombuffer(pix, dtype=np.dtype(endian + ('u2' if bps == 16 else 'u1'))).reshape(h, w, 3)
    return arr.astype(np.float64) / (65535.0 if bps == 16 else 255.0)


def extract_hald_patches(img):
    h, w, _ = img.shape
    luma = 0.299 * img[:, :, 0] + 0.587 * img[:, :, 1] + 0.114 * img[:, :, 2]
    row_m = luma[:, w // 4:3 * w // 4].mean(axis=1)
    col_m = luma[h // 4:3 * h // 4, :].mean(axis=0)
    top_edge = int(np.where(row_m[:180] > 0.45)[0][0])
    bot_edge = int(np.where(row_m[h - 180:] > 0.45)[0][-1]) + (h - 180) + 1
    left_edge = int(np.where(col_m[:180] > 0.45)[0][0])
    right_edge = int(np.where(col_m[w - 180:] > 0.45)[0][-1]) + (w - 180) + 1
    sx, sy = (right_edge - left_edge) / 5496.0, (bot_edge - top_edge) / 3536.0
    x0, y0, pw, ph = left_edge + 28.0 * sx, top_edge + 28.0 * sy, 64.0 * sx, 60.0 * sy
    patches = np.zeros((ROWS * COLS, 3), dtype=np.float64)
    sp_std = np.zeros(ROWS * COLS, dtype=np.float64)
    for r in range(ROWS):
        yc = int(round(y0 + (r + 0.5) * ph))
        for c in range(COLS):
            xc = int(round(x0 + (c + 0.5) * pw))
            p = img[yc - 10:yc + 10, xc - 10:xc + 10]
            patches[r * COLS + c] = p.mean(axis=(0, 1))
            sp_std[r * COLS + c] = p.std(axis=(0, 1)).max()
    return patches, sp_std


def fit_3d_lattice_cg(X, Y, N=21, lam_lap=0.0012, lam_grad=0.00005, max_iter=600, tol=1e-7):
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
        for axis in (0, 1, 2):
            d2 = np.diff(D, n=2, axis=axis)
            s0, s1, s2 = [slice(None)] * 4, [slice(None)] * 4, [slice(None)] * 4
            s0[axis], s1[axis], s2[axis] = slice(0, -2), slice(1, -1), slice(2, None)
            out[tuple(s0)] += lam_lap * d2
            out[tuple(s1)] -= 2.0 * lam_lap * d2
            out[tuple(s2)] += lam_lap * d2
            d1 = np.diff(D, n=1, axis=axis)
            g0s, g1s = [slice(None)] * 4, [slice(None)] * 4
            g0s[axis], g1s[axis] = slice(0, -1), slice(1, None)
            out[tuple(g0s)] -= lam_grad * d1
            out[tuple(g1s)] += lam_grad * d1
        return out.reshape(M, 3)

    rhs = apply_AT(dY)
    x = np.zeros((M, 3), dtype=np.float64)
    r = rhs - (apply_AT(apply_A(x)) + apply_reg(x))
    p = r.copy()
    rs_old = float(np.sum(r * r))
    for _ in range(max_iter):
        Ap = apply_AT(apply_A(p)) + apply_reg(p)
        alpha = rs_old / max(float(np.sum(p * Ap)), 1e-30)
        x += alpha * p
        r -= alpha * Ap
        rs_new = float(np.sum(r * r))
        if np.sqrt(rs_new) < tol:
            break
        p = r + (rs_new / rs_old) * p
        rs_old = rs_new
    return np.clip(ident + x.reshape(N, N, N, 3), 0.0, 1.0)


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


def apply_scalar_cam2nx(rgb):
    knots = np.linspace(0.0, 1.0, len(Z30_CAM_TO_NX_Y17))
    y_map = np.asarray(Z30_CAM_TO_NX_Y17, dtype=np.float64)
    y_in = np.maximum(1e-5, 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])
    y_out = np.interp(np.clip(y_in, 0.0, 1.0), knots, y_map)
    return np.clip(rgb * (y_out / y_in)[..., None], 0.0, 1.0)


def evaluate_np3_nx_hald_grid65(np3_path, saveprocess_exe=None, hald_nef=None, auto_download=True):
    """Render .NP3 via local NX Studio SaveProcess.exe and return a (65, 65, 65, 3) uint16 LUT."""
    from . import photo_lut
    sp_exe = find_nx_saveprocess(saveprocess_exe)
    if sp_exe is None:
        raise RuntimeError('Nikon NX Studio SaveProcess.exe not found on this machine')
    nef_path = ensure_hald_master_nef(hald_nef=hald_nef, auto_download=auto_download)
    base = np.load(DEFAULT_BASE_NPZ)
    X_base, std_base = base['X'], base['sp_std']

    with tempfile.TemporaryDirectory(prefix='wl_tif_') as tmp:
        tif_path = Path(tmp) / 'hald.TIF'
        render_np3_hald_headless(np3_path, tif_path, nef_path, sp_exe)
        Y_tgt, std_tgt = extract_hald_patches(read_tiff_rgb(tif_path))

    unclip = (
        (std_base < 0.01) & (std_tgt < 0.01)
        & (X_base.min(axis=1) > 0.004) & (X_base.max(axis=1) < 0.996)
    )
    unclip[0] = True
    unclip[4912] = True
    unclip[4913:] = False
    L21 = fit_3d_lattice_cg(X_base[unclip], Y_tgt[unclip], N=21, max_iter=600)

    xs33 = np.linspace(0.0, 1.0, 33)
    B33, G33, R33 = np.meshgrid(xs33, xs33, xs33, indexing='ij')
    pts33 = np.stack((R33, G33, B33), axis=-1).reshape(-1, 3)
    L33 = eval_lattice(L21, apply_scalar_cam2nx(pts33))
    return photo_lut.resample_to_65_u16(33, L33)
