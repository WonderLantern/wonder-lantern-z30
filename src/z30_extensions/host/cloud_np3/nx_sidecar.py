# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mikuder
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# From Miku-Z/z30-direct-isp-tool (see licenses/Z30-Direct-ISP-Tool-MIT.txt).
# https://github.com/WonderLantern/wonder-lantern-z30
"""NX Studio .nksc sidecar generation and headless SaveProcess.exe rendering."""
import base64
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

DEFAULT_SAVEPROCESS_PATHS = (
    Path(r'C:\Program Files\Nikon\NXStudio\SaveProcess.exe'),
    Path(r'C:\Program Files\Nikon\NX Studio\SaveProcess.exe'),
    Path(r'C:\Program Files (x86)\Nikon\NXStudio\SaveProcess.exe'),
)


def ensure_hald_master_nef(hald_nef: Path) -> Path:
    """Ensure Z30_HaldMaster_v2.NEF exists locally, downloading the pinned, SHA-256-checked release if missing."""
    from . import service
    hald_nef = Path(hald_nef)
    if hald_nef.is_file() and hald_nef.stat().st_size >= service.HALD_NEF_MIN_BYTES:
        return hald_nef
    try:
        return service.download_hald_nef(dest_path=hald_nef)
    except Exception as exc:
        raise FileNotFoundError(
            f'Missing master Hald NEF: {hald_nef} (auto-download failed: {exc}). '
            f'Please download {service.HALD_NEF_NAME} from {service.HALD_NEF_URL} and select it.'
        ) from exc


def _find_saveprocess_via_registry() -> Path | None:
    """Query Windows Uninstall registry keys to locate a custom-path Nikon NX Studio install."""
    if os.name != 'nt':
        return None
    try:
        import winreg
    except ImportError:
        return None
    uninstall_roots = (
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'),
        (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
    )
    for hive, subkey in uninstall_roots:
        try:
            with winreg.OpenKey(hive, subkey) as root:
                count = winreg.QueryInfoKey(root)[0]
                for i in range(count):
                    try:
                        name = winreg.EnumKey(root, i)
                        with winreg.OpenKey(root, name) as entry:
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


def find_nx_saveprocess(explicit_path: Path | None = None) -> Path | None:
    """Locate Nikon NX Studio's headless SaveProcess.exe worker on the local machine."""
    if explicit_path is not None:
        p = Path(explicit_path)
        if not p.is_file():
            raise FileNotFoundError(f'Specified SaveProcess.exe not found: {p}')
        return p
    env_p = os.environ.get('NXSTUDIO_SAVEPROCESS')
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    for cand in DEFAULT_SAVEPROCESS_PATHS:
        if cand.is_file():
            return cand
    return _find_saveprocess_via_registry()


def render_np3_hald_headless(
    np3_path: Path,
    out_tif: Path,
    hald_nef: Path,
    nksc_tpl: Path,
    saveprocess_exe: Path,
    timeout: int = 180,
) -> Path:
    """Render master Hald NEF with an .NP3 sidecar to 16-bit uncompressed TIFF via NX Studio SaveProcess.exe."""
    hald_nef = ensure_hald_master_nef(hald_nef)
    if not nksc_tpl.is_file():
        raise FileNotFoundError(f'Missing .nksc template: {nksc_tpl}')

    tpl_xml = nksc_tpl.read_text(encoding='utf-8')
    nksc_xml = inject_np3_into_nksc(tpl_xml, np3_path.read_bytes())
    out_tif = Path(out_tif).resolve()
    out_tif.parent.mkdir(parents=True, exist_ok=True)
    if out_tif.exists():
        out_tif.unlink()

    with tempfile.TemporaryDirectory(prefix='z30_nx_') as tmp:
        tmp_dir = Path(tmp)
        nksc_path = tmp_dir / 'job.NEF.nksc'
        hyd_path = tmp_dir / 'job.hyd'
        nksc_path.write_text(nksc_xml, encoding='utf-8')
        hyd_payload = (
            f'InputFile={hald_nef.resolve()}\n'
            f'OutputFile={out_tif}\n'
            f'SidecarFile={nksc_path}\n'
            'Format=FileType_TIFF\n'
            'TiffOption=ColorType_RGB16\n'
            'DevelopColorMode=1\n'
            'ConvertTosRGB=1\n'
        )
        hyd_path.write_text(hyd_payload, encoding='utf-8')

        proc = subprocess.run(
            [str(saveprocess_exe), 'TCJ', str(hyd_path)],
            input=b'',
            capture_output=True,
            timeout=timeout,
            cwd=str(saveprocess_exe.parent),
        )
        stdout = proc.stdout.decode('utf-8', 'replace').strip()
        if 'FINISH ERROR_NONE' not in stdout or not out_tif.is_file() or out_tif.stat().st_size < 1_000_000:
            last = stdout.splitlines()[-1] if stdout else f'rc={proc.returncode}'
            raise RuntimeError(f'NX Studio headless export failed for {np3_path.name}: {last}')
    return out_tif


def sanitize_title(stem: str, prefix: str = '') -> str:
    """Clean filename stem into an ASCII Z30 HUD title (<= 31 chars)."""
    clean = re.sub(r'_+$', '', stem)
    clean = re.sub(r'^\d{2}_(?=.)', '', clean)
    clean = re.sub(r'[^A-Za-z0-9_\-\. ]+', '', clean).strip()
    if not clean:
        clean = 'DirectISP'
    if prefix:
        clean = f'{prefix}{clean}'
    return clean[:31]


# Flexible Color (.NP3 0310) sharpening, clarity and mid-range sharpening may be left at 0xFF ("auto").
# SaveProcess answers ERROR_NotSupported for such a recipe on the Z30 master NEF; NX Studio's own editor
# writes these explicit values into the sidecar when it applies the recipe, and renders the same image.
FLEXIBLE_AUTO_SHARPNESS = {0x00000600: 128 + 8, 0x00000700: 128 + 0, 0x00001600: 128 + 4}


def resolve_auto_sharpness(np3_bytes: bytes) -> bytes:
    """Give a 0310 recipe the explicit sharpness values NX Studio picks for 'auto'; other recipes pass unchanged."""
    out = bytearray(np3_bytes)
    version, auto = b'', []
    i = 4
    while i + 8 <= len(out):
        tag, n = struct.unpack_from('>II', out, i)
        if i + 8 + n > len(out):
            break
        if tag == 0x00000100:
            version = bytes(out[i + 8:i + 8 + n]).split(b'\0', 1)[0]
        elif n and tag in FLEXIBLE_AUTO_SHARPNESS and out[i + 8] == 0xFF:
            auto.append((i + 8, FLEXIBLE_AUTO_SHARPNESS[tag]))
        i += 8 + n
    if version != b'0310':
        return np3_bytes
    for at, value in auto:
        out[at] = value
    return bytes(out)


def inject_np3_into_nksc(template_xml: str, np3_bytes: bytes) -> str:
    """Inject raw .NP3 bytes into an NX Studio .nksc sidecar template."""
    if len(np3_bytes) < 24 or np3_bytes[:3] not in (b'NCP', b'NP3'):
        raise ValueError('Not a valid Nikon .NP3 / NCP Picture Control file')
    np3_bytes = resolve_auto_sharpness(np3_bytes)
    b64_raw = base64.b64encode(np3_bytes).decode('ascii')
    lines = [b64_raw[i:i + 60] for i in range(0, len(b64_raw), 60)]
    unescaped_size = sum(len(line) + 1 for line in lines)
    escaped_b64 = ''.join(line + '&#xA;' for line in lines)

    out, n1 = re.subn(
        r'&lt;ExportData&gt;.*?&lt;/ExportData&gt;&lt;ExportDataSize&gt;\d+&lt;/ExportDataSize&gt;',
        f'&lt;ExportData&gt;{escaped_b64}&lt;/ExportData&gt;&lt;ExportDataSize&gt;{unescaped_size}&lt;/ExportDataSize&gt;',
        template_xml,
        count=1,
        flags=re.S,
    )
    out, n2 = re.subn(
        r'&lt;CustomData&gt;.*?&lt;/CustomData&gt;&lt;CustomDataSize&gt;\d+&lt;/CustomDataSize&gt;',
        f'&lt;CustomData&gt;{escaped_b64}&lt;/CustomData&gt;&lt;CustomDataSize&gt;{unescaped_size}&lt;/CustomDataSize&gt;',
        out,
        count=1,
        flags=re.S,
    )
    if n1 != 1 or n2 != 1:
        raise ValueError('Invalid .nksc template: missing ExportData/CustomData blocks')
    return out


def prepare_nx_export_folder(np3_files: list[Path], export_dir: Path, hald_nef: Path, nksc_tpl: Path):
    """Copy master Hald NEF + generate pre-applied .nksc sidecars into export_dir."""
    hald_nef = ensure_hald_master_nef(hald_nef)
    if not nksc_tpl.is_file():
        raise FileNotFoundError(f'Missing .nksc template: {nksc_tpl}')

    tpl_xml = nksc_tpl.read_text(encoding='utf-8')
    nksc_dir = export_dir / 'NKSC_PARAM'
    nksc_dir.mkdir(parents=True, exist_ok=True)

    # Clear stale .NEF / .nksc from previous runs so NX Studio only shows current batch
    for old_nef in export_dir.glob('*.NEF'):
        old_nef.unlink()
    for old_nksc in nksc_dir.glob('*.nksc'):
        old_nksc.unlink()

    for idx, np3_path in enumerate(np3_files, 1):
        np3_bytes = np3_path.read_bytes()
        safe_stem = sanitize_title(np3_path.stem).replace(' ', '_')
        nef_name = f'{idx:02d}_{safe_stem}.NEF'
        shutil.copy2(hald_nef, export_dir / nef_name)
        nksc_xml = inject_np3_into_nksc(tpl_xml, np3_bytes)
        (nksc_dir / f'{nef_name}.nksc').write_text(nksc_xml, encoding='utf-8')
        print(f'  [{idx:02d}] {np3_path.name} -> {nef_name}')

    print(f'\n[Ready] Prepared {len(np3_files)} recipes in: {export_dir}')
    print('Next step:')
    print(f'  1. Open {export_dir} in NX Studio')
    print('  2. Ctrl+A -> Ctrl+E -> 16-bit uncompressed TIFF into the same folder')
    print('  3. Run convert.py / run.bat again to generate LUT01..LUT16.YF4 in output_yf4/')
