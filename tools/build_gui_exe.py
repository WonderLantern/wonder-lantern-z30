# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the GUI program for this platform into dist/; firmware is never bundled.

usage: python tools/build_gui_exe.py [--version TEXT] [--builder-version X.Y.Z]

Windows, Linux and macOS each build their own program (PyInstaller cannot
cross-build); the release workflow runs this once per platform:

  Windows  dist/WonderLanternZ30-windows-x64.zip     WonderLanternZ30/WonderLanternZ30.exe
  Linux    dist/WonderLanternZ30-linux-x64.tar.gz    WonderLanternZ30/WonderLanternZ30
  macOS    dist/WonderLanternZ30-macos-arm64.zip     WonderLanternZ30/WonderLanternZ30.app

The window is pywebview: WebView2 (WinForms, pythonnet) on Windows, WebKit
(Cocoa, PyObjC) on macOS and Qt WebEngine (PySide6, LGPL) on Linux. The macOS
program is Apple silicon native (arm64), using a libkeystone.dylib compiled from
Keystone 0.9.2 source. dist/build.json names the program and the archive for the
workflow.

Two versions are stamped in, and they are independent:

--version is the version of the z30_extensions bundled with the program (the
firmware code; shown on the card status page of a WL.PATCH it builds). The
release workflow passes the firmware tag the code is at (e.g. v0.9.0), else the
checkout's short commit ('+' when tracked files changed) is used.

--builder-version is the builder program's own version, X.Y.Z, released as
builder-vX.Y.Z; it defaults to wl_builder.VERSION, with '+<commit>' appended
for a local build. The builder checks for updates against builder releases only.

The window (src/wl_builder) normally builds with the newest release tag's
code, downloaded at run time, in a worker process started from this same
program (--wl-worker). The bundled z30_extensions is the offline fallback and
supplies the modules (NumPy, Keystone, standard library) that code imports.
"""
import argparse
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

import keystone
import numpy
import PyInstaller
import webview

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / 'src' / 'z30_extensions'
NAME = 'WonderLanternZ30'
DIST = ROOT / 'dist'
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.card import VERSION_FILE, source_version  # noqa: E402
from wl_builder import VERSION as BUILDER_VERSION  # noqa: E402
from wl_builder.app import BUILDER_VERSION_FILE, CODE_VERSION_FILE  # noqa: E402

# Standard library modules a downloaded version of z30_extensions may import even
# though the bundled one (whose imports PyInstaller follows) does not.
STDLIB_FOR_DOWNLOADS = ('array', 'bisect', 'bz2', 'calendar', 'colorsys', 'copy', 'csv', 'dataclasses', 'decimal',
                        'difflib', 'enum', 'fnmatch', 'fractions', 'functools', 'gzip', 'heapq', 'hmac', 'html',
                        'importlib.metadata', 'importlib.resources', 'inspect', 'itertools', 'math', 'operator',
                        'pickle', 'pprint', 'queue', 'random', 'secrets', 'shlex', 'shutil', 'statistics', 'string',
                        'tarfile', 'textwrap', 'typing', 'uuid', 'wave', 'xml.etree.ElementTree', 'zipfile', 'zlib')

SYSTEM = {'win32': 'windows', 'darwin': 'macos'}.get(sys.platform, 'linux')
ARCH = {'amd64': 'x64', 'x86_64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64'}.get(platform.machine().lower(),
                                                                                    platform.machine().lower())


def dist_info_file(module, pattern, name):
    """A licence file from the installed distribution that provides module."""
    found = glob.glob(str(Path(module.__file__).parent.parent / pattern / '**' / name), recursive=True)
    found = sorted((f for f in found if Path(f).is_file()), key=lambda f: (len(Path(f).parts), f))
    if not found:
        raise SystemExit(f'{name} not found for {module.__name__}')
    return Path(found[0])


def python_licence():
    base = Path(sys.base_prefix)
    found = [base / 'LICENSE.txt', *sorted(base.glob('lib/python3*/LICENSE.txt')),
             *sorted(base.glob('Resources/LICENSE.txt'))]
    for path in found:
        if path.is_file():
            return path
    raise SystemExit(f'Python LICENSE.txt not found under {base}')


def backend():
    """PyInstaller switches and bundled licences for this platform's pywebview backend."""
    if SYSTEM == 'windows':
        import pythonnet
        return (['--hidden-import', 'clr'],
                [(dist_info_file(pythonnet, 'pythonnet-*.dist-info', 'LICENSE*'), 'pythonnet-LICENSE.txt')])
    if SYSTEM == 'macos':
        return (['--hidden-import', 'objc', '--hidden-import', 'Foundation', '--hidden-import', 'AppKit',
                 '--hidden-import', 'WebKit', '--hidden-import', 'Quartz', '--hidden-import', 'UniformTypeIdentifiers',
                 '--osx-bundle-identifier', 'io.github.wonderlantern.z30'],
                # PyObjC wheels carry no licence file; licenses/PyObjC-MIT.txt is pyobjc-core/License.txt.
                [(ROOT / 'licenses' / 'PyObjC-MIT.txt', 'PyObjC-LICENSE.txt')])
    import qtpy
    return (['--hidden-import', 'qtpy', '--hidden-import', 'PySide6.QtWebEngineWidgets',
             '--hidden-import', 'PySide6.QtWebEngineCore', '--hidden-import', 'PySide6.QtWebChannel',
             '--exclude-module', 'PyQt5', '--exclude-module', 'PyQt6'],
            # PySide6 wheels carry no licence file: Qt and PySide6 are used under the LGPL-3.0.
            [(ROOT / 'licenses' / 'LGPL-3.0.txt', 'PySide6-Qt-LGPL-3.0.txt'),
             (ROOT / 'licenses' / 'GPL-3.0.txt', 'GPL-3.0.txt'),
             (dist_info_file(qtpy, 'QtPy-*.dist-info', 'LICENSE*'), 'QtPy-LICENSE.txt')])


def package(folder, licences):
    """Add licence texts for everything bundled, then archive the program folder."""
    notices = folder / 'licenses'
    notices.mkdir(exist_ok=True)
    for source, name in ((ROOT / 'LICENSE', 'LICENSE'),
                         (ROOT / 'NOTICE', 'NOTICE'),
                         (ROOT / 'licenses' / 'Wonder-Lantern-Z30-MIT.txt', 'Wonder-Lantern-Z30-MIT.txt'),
                         (ROOT / 'licenses' / 'Wonder-Lantern.txt', 'Wonder-Lantern.txt'),
                         (ROOT / 'licenses' / 'LUT-Studio-MIT.txt', 'LUT-Studio-MIT.txt'),
                         (ROOT / 'licenses' / 'Z5-Extensions-MIT.txt', 'Z5-Extensions-MIT.txt'),
                         (ROOT / 'licenses' / 'OFL-Noto-CJK.txt', 'OFL-Noto-CJK.txt'),
                         (ROOT / 'licenses' / 'Z7II-Extensions-MIT.txt', 'Z7II-Extensions-MIT.txt'),
                         (ROOT / 'licenses' / 'Z30-Direct-ISP-Tool-MIT.txt', 'Z30-Direct-ISP-Tool-MIT.txt'),
                         (ROOT / 'licenses' / 'Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt',
                          'Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt'),
                         (ROOT / 'licenses' / 'Frontend-Third-Party.txt', 'Frontend-Third-Party.txt'),
                         (ROOT / 'THIRD_PARTY_NOTICES.md', 'THIRD_PARTY_NOTICES.md'),
                         (python_licence(), 'Python-LICENSE.txt'),
                         (dist_info_file(PyInstaller, 'pyinstaller-*.dist-info', 'COPYING.txt'),
                          'PyInstaller-COPYING.txt'),
                         (dist_info_file(keystone, 'keystone_engine-*.dist-info', 'LICENSE.TXT'),
                          'Keystone-LICENSE.txt'),
                         (dist_info_file(numpy, 'numpy-*.dist-info', 'LICENSE.txt'),
                          'NumPy-LICENSE.txt'),
                         (dist_info_file(webview, 'pywebview-*.dist-info', 'LICENSE*'), 'pywebview-LICENSE.txt'),
                         *licences):
        shutil.copyfile(source, notices / name)
    stem = DIST / f'{NAME}-{SYSTEM}-{ARCH}'
    if SYSTEM == 'windows':
        return Path(shutil.make_archive(str(stem), 'zip', folder.parent, folder.name))
    if SYSTEM == 'macos':
        # ditto keeps the symlinks and permissions inside the .app; a plain zip breaks the bundle.
        archive = stem.with_suffix('.zip')
        archive.unlink(missing_ok=True)
        subprocess.run(['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', str(folder), str(archive)],
                       check=True)
        return archive
    archive = stem.with_name(stem.name + '.tar.gz')
    subprocess.run(['tar', '-czf', str(archive), '-C', str(folder.parent), folder.name], check=True)
    return archive


def version_file(version, builder_version):
    """The stamped versions, in the build folder; plain ASCII so the status page can draw them.

    Returns (z30_extensions' build_version.txt, wl_builder's builder_version.txt,
    wl_builder's code_version.txt)."""
    for flag, value in (('--version', version), ('--builder-version', builder_version)):
        if not re.fullmatch(r'[0-9A-Za-z.+_-]{1,16}', value):
            raise SystemExit(f'{flag} must be 1-16 characters of 0-9 A-Z a-z . + _ -: {value!r}')
    path = ROOT / 'build' / 'pyinstaller' / VERSION_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(version + '\n', encoding='utf-8')
    builder = path.with_name(BUILDER_VERSION_FILE)
    builder.write_text(builder_version + '\n', encoding='utf-8')
    code = path.with_name(CODE_VERSION_FILE)
    code.write_text(version + '\n', encoding='utf-8')
    return path, builder, code


# NSS loads its crypto modules (libsoftokn3, libfreebl3) at run time from its own
# folder; a bundled libnss3 without them breaks Qt WebEngine, so the system's NSS
# is used instead, as browsers on Linux do.
SYSTEM_NSS = ('libnss', 'libnspr4.', 'libplc4.', 'libplds4.', 'libsmime3.', 'libssl3.',
              'libsoftokn3.', 'libfreebl')


def drop_system_nss(folder):
    for path in folder.rglob('lib*'):
        if path.name.startswith(SYSTEM_NSS) and path.is_file():
            print(f'Using the system copy of {path.name}')
            path.unlink()


def keystone_library():
    """The library keystone.py loads first: keystone.dll, libkeystone.so or libkeystone.dylib.

    The macOS wheel also has libkeystone.0.dylib, which keystone.py never loads."""
    folder = Path(keystone.__file__).parent
    for name in ('keystone.dll', 'libkeystone.so', 'libkeystone.dylib'):
        if (folder / name).is_file():
            return folder / name
    raise SystemExit(f'No Keystone library next to {keystone.__file__}')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--version', help='Version of the bundled firmware code, shown on the card status page '
                                          '(default: the git commit)')
    parser.add_argument('--builder-version', help=f'The builder program\'s own X.Y.Z (default: {BUILDER_VERSION}'
                                                  '+<commit>)')
    args = parser.parse_args()
    version = args.version or source_version() or 'app'
    builder_version = args.builder_version or (
        f'{BUILDER_VERSION}+{source_version().rstrip("+")}' if source_version() else BUILDER_VERSION)
    print(f'Builder version: {builder_version}, bundled code: {version} ({SYSTEM}-{ARCH})')
    # Every data file in platform/ that build.py reads at run time.
    platform_data = [arg for path in sorted((PACKAGE / 'platform').glob('*'))
                     if path.suffix in ('.json', '.png')
                     for arg in ('--add-data', f'{path}{os.pathsep}z30_extensions/platform')]
    whitebox_assets = PACKAGE / 'host' / 'cloud_np3' / 'assets' / 'kaiji_fc_assets.npz'
    if not whitebox_assets.is_file():
        raise SystemExit(f'Missing Cloud Color asset: {whitebox_assets}')
    flower_preview = PACKAGE / 'host' / 'color_preview_flower.rgb'
    if not flower_preview.is_file():
        raise SystemExit(f'Missing five-tile flower sample: {flower_preview}')
    cloud_np3_data = ['--add-data', f'{whitebox_assets}{os.pathsep}z30_extensions/host/cloud_np3/assets',
                      '--add-data', f'{PACKAGE / "host" / "cloud_np3" / "presets"}{os.pathsep}'
                                    'z30_extensions/host/cloud_np3/presets',
                      '--add-data', f'{flower_preview}{os.pathsep}z30_extensions/host']
    switches, licences = backend()
    package_version, builder_stamp, code_stamp = version_file(version, builder_version)
    # PyInstaller writes the onedir program to dist/NAME (and dist/NAME.app on macOS);
    # the archive holds one folder, NAME, with the program and its licences.
    for old in (DIST / NAME, DIST / f'{NAME}.app', DIST / 'macos'):
        shutil.rmtree(old, ignore_errors=True)
    work = ROOT / 'build' / 'pyinstaller'
    spec_args = [
        # One-folder mode: a one-file program must unpack to a temp directory at
        # startup and refuses to run when it cannot create one.
        '--onedir', '--windowed',
        '--name', NAME, '--paths', str(ROOT / 'src'),
        # Keystone ships inside the program and assembles at build time, so
        # asm_cache.gz is not bundled. keystone.py loads its library from its
        # own folder, so the library goes next to the module.
        '--hidden-import', 'keystone',
        '--hidden-import', 'lzma',
        '--hidden-import', 'numpy',
        '--add-binary', f'{keystone_library()}{os.pathsep}keystone',
        # build.py imports features lazily. Data paths are explicit because
        # --collect-data may read an older pip-installed copy instead of src/.
        '--collect-submodules', 'z30_extensions',
        '--collect-submodules', 'wl_builder',
        *[arg for name in STDLIB_FOR_DOWNLOADS for arg in ('--hidden-import', name)],
        '--add-data', f'{ROOT / "src" / "wl_builder" / "page.html"}{os.pathsep}wl_builder',
        '--add-data', f'{ROOT / "src" / "wl_builder" / "samples"}{os.pathsep}wl_builder/samples',
        '--add-data', f'{builder_stamp}{os.pathsep}wl_builder',
        '--add-data', f'{code_stamp}{os.pathsep}wl_builder',
        '--add-data', f'{PACKAGE / "builtin_luts.zip"}{os.pathsep}z30_extensions',
        '--add-data', f'{package_version}{os.pathsep}z30_extensions',
        # pywebview picks its backend at run time.
        '--collect-all', 'webview',
        '--exclude-module', 'tkinter',
        *switches,
        *platform_data,
        *cloud_np3_data,
        '--specpath', str(work),
        str(ROOT / 'patch_gui.py'),
    ]
    if SYSTEM == 'macos':
        # BUNDLE merges info_plist before signing. Editing the built .app would
        # invalidate the signature used by macOS to identify the requesting app.
        subprocess.run([sys.executable, '-m', 'PyInstaller.utils.cliutils.makespec', *spec_args],
                       cwd=ROOT, check=True)
        spec = work / f'{NAME}.spec'
        text = spec.read_text(encoding='utf-8')
        if text.count('bundle_identifier=') != 1:
            raise SystemExit('Missing or ambiguous macOS bundle identifier in the PyInstaller spec')
        plist = {'NSRemovableVolumesUsageDescription':
                 '检查存储卡并写入加载器、补丁、LUT 和声音。 / Check the card and write the loader, patch, LUTs and sounds.'}
        text = text.replace('bundle_identifier=', f'info_plist={plist!r},\n    bundle_identifier=')
        spec.write_text(text, encoding='utf-8')
        spec_args = [str(spec)]
    status = subprocess.call([
        sys.executable, '-m', 'PyInstaller', '--noconfirm',
        '--distpath', str(DIST if SYSTEM != 'macos' else DIST / 'macos'), '--workpath', str(work),
        *spec_args,
    ], cwd=ROOT)
    if status:
        raise SystemExit(status)
    folder = DIST / NAME
    if SYSTEM == 'macos':
        folder.mkdir()
        shutil.move(str(DIST / 'macos' / f'{NAME}.app'), str(folder / f'{NAME}.app'))
        shutil.rmtree(DIST / 'macos')
        program = folder / f'{NAME}.app' / 'Contents' / 'MacOS' / NAME
    else:
        program = folder / (f'{NAME}.exe' if SYSTEM == 'windows' else NAME)
    if SYSTEM == 'windows':
        # Allow .NET Framework (pythonnet) to load bundled assemblies even when
        # Windows tags extracted zip files with Mark of the Web in a read-only folder.
        (folder / f'{NAME}.exe.config').write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<configuration>\n'
            '  <runtime>\n'
            '    <loadFromRemoteSources enabled="true"/>\n'
            '  </runtime>\n'
            '</configuration>\n',
            encoding='utf-8',
        )
    if SYSTEM == 'linux':
        drop_system_nss(folder)
    archive = package(folder, licences)
    (DIST / 'build.json').write_text(json.dumps(dict(
        system=SYSTEM, arch=ARCH, version=version, builder_version=builder_version,
        program=str(program.relative_to(ROOT)),
        archive=str(archive.relative_to(ROOT))), indent=2) + '\n', encoding='utf-8')
    print(archive)


if __name__ == '__main__':
    main()
