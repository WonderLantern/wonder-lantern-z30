"""High-level Cloud Color (.NP3 -> 1 KiB Direct-ISP .YF4) conversion service."""
import hashlib
import os
import shutil
import struct
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

NP3_SLOTS = 16
HALD_NEF_NAME = 'Z30_HaldMaster_v2.NEF'
# One pinned release asset. Every release from v0.1.0 to v6.0 carries the same file; GitHub reports
# its digest in the release API. A file that does not match is never used from the cache.
HALD_NEF_URL = 'https://github.com/Miku-Z/z30-direct-isp-tool/releases/download/v6.0/Z30_HaldMaster_v2.NEF'
HALD_NEF_SHA256 = 'f70137901e93dc92773e1f7fb8fd95824a9aa099c3094cb2e0b9cf0965e40037'
HALD_NEF_BYTES = 38380160
HALD_NEF_MIN_BYTES = 10 * 1024 * 1024
_verified = {}   # (path, size, mtime_ns) of files whose SHA-256 matched


def bundled_assets_dir():
    """Directory holding the bundled .nksc template and Standard reference .npz."""
    return Path(__file__).resolve().parent / 'assets'


def default_cache_dir():
    """Per-user cache folder for the downloaded Z30_HaldMaster_v2.NEF."""
    try:
        from z30_extensions.gui import app_folder
        base = Path(app_folder())
    except (ImportError, OSError, ValueError, RuntimeError):
        base = Path.home() / '.wonder-lantern-z30'
    return base / 'cloud_np3_cache'


def _nx_from_registry():
    if sys.platform != 'win32':
        return ''
    try:
        import winreg
    except ImportError:
        return ''
    keys = (
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Nikon\NX Studio'),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Nikon\NX Studio'),
        (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Nikon\NX Studio'),
    )
    for hive, subkey in keys:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[1]
                for i in range(count):
                    try:
                        _, value, _ = winreg.EnumValue(key, i)
                    except OSError:
                        continue
                    if not isinstance(value, str) or not value.strip():
                        continue
                    raw = value.strip().strip('"')
                    p = Path(raw)
                    if p.is_file() and p.name.lower() == 'nxstudio.exe':
                        return str(p)
                    if p.is_dir():
                        cand = p / 'NXStudio.exe'
                        if cand.is_file():
                            return str(cand)
        except OSError:
            continue
    return ''


def _resolve_nx_in_dir(path_str) -> tuple[str, str]:
    """Return (nx_exe, saveprocess_exe) inside a custom folder or exe path."""
    raw = (path_str or '').strip()
    if not raw:
        return '', ''
    p = Path(raw)
    try:
        if p.is_file():
            folder = p.parent
        elif p.is_dir():
            folder = p
        else:
            return '', ''
        nx = folder / ('NX Studio.app' if sys.platform == 'darwin' else 'NXStudio.exe')
        sp = folder / 'SaveProcess.exe'
        if not sp.is_file() and sys.platform == 'darwin':
            mac_sp = folder / 'Contents' / 'MacOS' / 'SaveProcess'
            if mac_sp.is_file():
                sp = mac_sp
        return (str(nx) if nx.exists() else ''), (str(sp) if sp.is_file() else '')
    except OSError:
        return '', ''


def find_nx_studio(custom_dir='') -> str:
    """Locate Nikon NX Studio (custom folder first, then standard paths/registry), or ''."""
    if custom_dir:
        nx, sp = _resolve_nx_in_dir(custom_dir)
        return nx or sp
    if sys.platform == 'win32':
        for cand in (
            r'C:\Program Files\Nikon\NXStudio\NXStudio.exe',
            r'C:\Program Files\Nikon\NX Studio\NXStudio.exe',
            r'C:\Program Files (x86)\Nikon\NXStudio\NXStudio.exe',
            r'C:\Program Files (x86)\Nikon\NX Studio\NXStudio.exe',
        ):
            if Path(cand).is_file():
                return cand
        which = shutil.which('NXStudio.exe')
        if which:
            return which
        reg = _nx_from_registry()
        if reg:
            return reg
    elif sys.platform == 'darwin':
        app = Path('/Applications/Nikon Software/NX Studio/NX Studio.app')
        if app.exists():
            return str(app)
    return ''


def bundled_hald_nef_paths():
    """Where a packaged builder carries the NEF: next to this module, or in the program itself when the
    worker runs a downloaded version (its src/ has no NEF; git never carries it)."""
    paths = [bundled_assets_dir() / HALD_NEF_NAME]
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        paths.append(Path(meipass) / 'z30_extensions' / 'host' / 'cloud_np3' / 'assets' / HALD_NEF_NAME)
    return paths


def find_hald_nef(custom_path='') -> str:
    """Return a usable Z30_HaldMaster_v2.NEF path (custom only if specified, else the one the program
    carries, else the cache), or ''."""
    if custom_path:
        p = Path(custom_path)
        try:
            if p.is_file() and p.stat().st_size >= HALD_NEF_MIN_BYTES:
                return str(p)
        except OSError:
            pass
        return ''
    for candidate in (*bundled_hald_nef_paths(), default_cache_dir() / HALD_NEF_NAME):
        try:
            if candidate.is_file() and is_genuine_hald_nef(candidate):
                return str(candidate)
        except OSError:
            pass
    return ''


def is_genuine_hald_nef(path) -> bool:
    """True if PATH is the pinned master Hald NEF (size and SHA-256). A match is remembered per
    size and mtime so the page does not hash 38 MB on every refresh; a mismatch is checked again."""
    path = Path(path)
    st = path.stat()
    if st.st_size != HALD_NEF_BYTES:
        return False
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    if key in _verified:
        return True
    digest = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    if digest.hexdigest() != HALD_NEF_SHA256:
        return False
    _verified[key] = True
    return True


def download_hald_nef(dest_dir=None, timeout=180, dest_path=None) -> Path:
    """Download Z30_HaldMaster_v2.NEF atomically into DEST_DIR (default: the cache), or to DEST_PATH.

    The file is kept only if its size and SHA-256 match the pinned release asset."""
    if dest_path is not None:
        final = Path(dest_path)
        dest = final.parent
    else:
        dest = Path(dest_dir) if dest_dir is not None else default_cache_dir()
        final = dest / HALD_NEF_NAME
    dest.mkdir(parents=True, exist_ok=True)
    part = final.with_name(final.name + '.part')
    try:
        digest, size = hashlib.sha256(), 0
        with urllib.request.urlopen(HALD_NEF_URL, timeout=timeout) as resp, part.open('wb') as fh:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        if size != HALD_NEF_BYTES:
            raise ValueError(f'Downloaded {HALD_NEF_NAME} has {size} bytes, expected {HALD_NEF_BYTES}')
        if digest.hexdigest() != HALD_NEF_SHA256:
            raise ValueError(f'Downloaded {HALD_NEF_NAME} does not match its SHA-256 ({digest.hexdigest()})')
        part.replace(final)
        return final
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise


def detect_environment(custom_hald_nef='', custom_nx_dir='') -> dict:
    """Report NX Studio and Hald NEF availability for the builder page."""
    nx = find_nx_studio(custom_nx_dir)
    sp = _find_saveprocess(nx, custom_nx_dir)
    resolved = str(sp) if sp else nx
    nx_dir = str(Path(resolved).parent) if resolved else ''
    nef = find_hald_nef(custom_hald_nef)
    return dict(
        ok=True,
        nx_available=bool(sp),
        nx_path=resolved,
        nx_dir=nx_dir,
        hald_nef_ready=bool(nef),
        hald_nef_path=nef,
        hald_nef_url=HALD_NEF_URL,
        cache_dir=str(default_cache_dir()),
    )


def _clean_title(title, fallback='CloudNP3') -> str:
    raw = str(title or '').strip()
    clean = ''.join(ch for ch in raw if 32 <= ord(ch) <= 126).strip()
    if not clean and fallback and fallback != title:
        clean = ''.join(ch for ch in str(fallback).strip() if 32 <= ord(ch) <= 126).strip()
    return (clean or 'CloudNP3')[:31]


def _pack_rgb65_yf4(mipu, hs01, rg01, title) -> bytes:
    from . import compiler
    mipu = dict(mipu, flags=int(mipu['flags']) | compiler.MIPU_FLAG_DIRECT_ISP | compiler.MIPU_FLAG_RGB65)
    mipu_blob = compiler.pack_mipu_block(mipu)
    hs_blob = compiler.pack_hs01_block(hs01)
    rg_blob = compiler.pack_rg01_block(rg01)
    digest = hashlib.sha256(mipu_blob + hs_blob + rg_blob).digest()
    label = title.encode('ascii', 'replace')[:31].ljust(32, b'\0')
    header = bytearray(compiler.RGB65_FILE_BYTES)
    struct.pack_into('<4I', header, 0, compiler.YF4_MAGIC, 1, compiler.YF4_HEADER_BYTES, 0)
    header[16:48] = digest
    header[48:80] = label
    header[compiler.MIPU_BLOCK_OFFSET:compiler.MIPU_BLOCK_OFFSET + compiler.MIPU_BLOCK_BYTES] = mipu_blob
    header[compiler.HSL_BLOCK_OFFSET:compiler.HSL_BLOCK_OFFSET + compiler.HSL_BLOCK_BYTES] = hs_blob
    header[compiler.YF4_HEADER_BYTES:compiler.YF4_HEADER_BYTES + compiler.RGB65_BLOCK_BYTES] = rg_blob
    return bytes(header)


def _find_saveprocess(nx_exe='', custom_dir=''):
    if custom_dir:
        _nx, sp = _resolve_nx_in_dir(custom_dir)
        return Path(sp) if sp else None
    from . import nx_sidecar
    try:
        saveprocess = nx_sidecar.find_nx_saveprocess()
    except OSError:
        saveprocess = None
    if saveprocess is not None:
        return saveprocess
    if nx_exe:
        p = Path(nx_exe)
        for cand in (p.with_name('SaveProcess.exe'), p.parent / 'SaveProcess.exe'):
            if cand.is_file():
                return cand
    return None


def _render_grid65_via_nx(np3_path: Path, hald_nef: Path, title: str, custom_nx_dir: str = ''):
    from . import compiler, hald, nx_sidecar
    assets = bundled_assets_dir()
    nksc_tpl = assets / 'z30_hald_v2_template.nksc'
    base_npz = assets / 'z30_std_v2_base.npz'
    nx_exe = find_nx_studio(custom_nx_dir)
    saveprocess = _find_saveprocess(nx_exe, custom_nx_dir)
    if saveprocess is None:
        raise ValueError('NX Studio SaveProcess.exe was not found; check NX Studio folder or use the math fallback')
    with tempfile.TemporaryDirectory(prefix='z30_np3_') as tmp:
        tif_path = Path(tmp) / 'hald.TIF'
        nx_sidecar.render_np3_hald_headless(np3_path, tif_path, hald_nef, nksc_tpl, saveprocess)
        base_cache = hald.load_or_build_base(base_npz, None)
        cube_text, _cube33, _holdout = hald.tiff_to_cube_text(tif_path, title, base_cache, apply_cam2nx=False)
    size, rows = compiler.parse_cube_text(cube_text)
    return compiler.resample_to_65_u16(size, rows)


def convert_np3_to_yf4(np3_path, out_path, title='', engine='auto', hald_nef_path='', nx_dir='') -> dict:
    """Convert a Nikon .NP3 recipe into a 1,024-byte Direct-ISP RGB65 .YF4 file."""
    from .. import np3
    from . import compiler
    started = time.time()
    np3_path = Path(np3_path)
    out_path = Path(out_path)
    engine = (engine or 'auto').strip().lower()
    if engine not in ('auto', 'nx', 'math'):
        raise ValueError(f'Unknown Cloud NP3 engine: {engine}')
    requested = engine
    nx_error = ''
    if engine == 'auto':
        nx_exe = find_nx_studio(nx_dir)
        used = 'nx' if (_find_saveprocess(nx_exe, nx_dir) and find_hald_nef(hald_nef_path)) else 'math'
    else:
        used = engine
    recipe = np3.read_np3(np3_path)
    if str(recipe.get('version') or '').startswith('031'):
        # NX Studio 1.11 will not put a Flexible Color (0310) recipe on the Z30 master NEF: SaveProcess
        # answers ERROR_NotSupported. Those recipes go through the same NX Studio-calibrated 60-control
        # EXPEED 6 basis as Photo LUT's .NP3 import (host/np3_basis.py); the few it cannot take
        # (monochrome, legacy Picture Control sliders) use the math engine's 65^3 grid.
        no_nx = 'NX Studio cannot apply a Flexible Color (.NP3 0310) recipe to the Z30 master NEF'
        if requested == 'nx':
            raise ValueError(no_nx + '; use auto or the math engine')
        from .. import np3_basis
        if np3_basis.can_compile_flexible_basis(recipe):
            used, nx_error = 'flexible_basis', ''
        elif used == 'nx':
            used, nx_error = 'math', no_nx
    fallback_name = recipe.get('name') or np3_path.stem
    clean_title = _clean_title((title or '').strip() or fallback_name, fallback=fallback_name)

    if used == 'nx':
        nx_exe = find_nx_studio(nx_dir)
        if not _find_saveprocess(nx_exe, nx_dir):
            raise ValueError('NX Studio SaveProcess.exe was not found; check NX Studio folder or use the math fallback')
        nef = find_hald_nef(hald_nef_path)
        if not nef:
            raise ValueError('Missing Z30_HaldMaster_v2.NEF; download or select it first')
        try:
            grid65_u16 = _render_grid65_via_nx(np3_path, Path(nef), clean_title, custom_nx_dir=nx_dir)
        except Exception as error:
            # 'auto' must still produce a file when NX Studio refuses the render (e.g. SaveProcess
            # answering ERROR_NotSupported): fall back to the math engine and say why.
            if requested != 'auto':
                raise
            nx_error = str(error) or type(error).__name__
            used = 'math'
    if used == 'flexible_basis':
        from .. import np3_basis
        mipu, hs01, rg01 = np3_basis.compile_np3_flexible_to_isp(recipe)
    else:
        if used == 'math':
            grid65_u16 = np3.evaluate_np3_grid65(recipe)
        mipu, hs01, rg01 = compiler.compile_grid65_to_rgb65_isp(grid65_u16)
    blob = _pack_rgb65_yf4(mipu, hs01, rg01, clean_title)
    if len(blob) != compiler.RGB65_FILE_BYTES:
        raise ValueError(f'Compiled .YF4 has {len(blob)} bytes, expected {compiler.RGB65_FILE_BYTES}')

    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + '.part')
    try:
        part.write_bytes(blob)
        if part.stat().st_size != compiler.RGB65_FILE_BYTES:
            raise ValueError(f'Written .YF4 is {part.stat().st_size} bytes, expected {compiler.RGB65_FILE_BYTES}')
        os.replace(part, out_path)
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise
    elapsed = time.time() - started
    return dict(
        bytes=len(blob),
        title=clean_title,
        engine_used=used,
        nx_error=nx_error,
        elapsed_s=round(elapsed, 2),
        file=str(out_path),
    )
