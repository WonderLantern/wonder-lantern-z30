# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""macOS USB PTP transport via native ImageCaptureCore (ICC).

Compiles and caches tools/ptp_icc_bridge.m into a user-private cache directory
using Xcode Command Line Tools `clang`, then speaks a small little-endian binary
protocol over stdin/stdout (documented at the top of ptp_icc_bridge.m).

No USB driver change or extra Python package is required.
"""

import hashlib
import os
import platform
import select
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

BRIDGE_SRC = Path(__file__).resolve().with_name('ptp_icc_bridge.m')
COMPILE_FLAGS = (
    '-O2',
    '-fobjc-arc',
    '-framework',
    'ImageCaptureCore',
    '-framework',
    'Foundation',
)
ERR_OK = 0
ERR_TRANSPORT = 1
ERR_TIMEOUT = 2


def cache_dir() -> Path:
    """Return a user-private cache directory for the compiled bridge helper."""
    if sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Caches' / 'wonder-lantern-z30'
    else:
        xdg = os.environ.get('XDG_CACHE_HOME')
        base = (Path(xdg) if xdg else Path.home() / '.cache') / 'wonder-lantern-z30'
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base


def helper_cache_key(src_bytes: bytes, arch: str | None = None, flags: tuple[str, ...] = COMPILE_FLAGS) -> str:
    """Hash bridge source, CPU architecture, and compile flags into a cache key."""
    h = hashlib.sha256()
    h.update(src_bytes)
    h.update(b'\0')
    h.update((arch or platform.machine()).encode('utf-8'))
    h.update(b'\0')
    h.update('\0'.join(flags).encode('utf-8'))
    return h.hexdigest()[:16]


def ensure_helper(src_path: Path = BRIDGE_SRC, target_dir: Path | None = None) -> Path:
    """Compile ptp_icc_bridge.m if needed and return the cached binary path."""
    if not src_path.is_file():
        raise SystemExit(f'Missing macOS bridge source: {src_path}')
    src_bytes = src_path.read_bytes()
    key = helper_cache_key(src_bytes)
    dest_dir = target_dir if target_dir is not None else cache_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    bin_path = dest_dir / f'ptp_icc_bridge_{key}'
    if bin_path.is_file() and os.access(bin_path, os.X_OK):
        return bin_path

    tmp_bin = dest_dir / f'.ptp_icc_bridge_{key}.{os.getpid()}'
    try:
        subprocess.run(
            ['clang', *COMPILE_FLAGS, str(src_path), '-o', str(tmp_bin)],
            check=True,
            capture_output=True,
            text=True,
        )
        os.chmod(tmp_bin, 0o700)
        os.replace(tmp_bin, bin_path)
    except FileNotFoundError:
        raise SystemExit('clang not found; install Xcode Command Line Tools (xcode-select --install)')
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f'Failed to compile macOS ImageCaptureCore bridge:\n{exc.stderr}')
    finally:
        tmp_bin.unlink(missing_ok=True)
    return bin_path


def _stream_fd(stream) -> int | None:
    if sys.platform == 'win32' or stream is None:
        return None
    try:
        return stream.fileno()
    except (AttributeError, OSError, ValueError):
        return None


class IccClient:
    """macOS USB PTP client backed by native ImageCaptureCore."""

    def __init__(self, match: str = 'Z 30', timeout: float = 30.0):
        self.txid = 1
        self.timeout = float(timeout)
        helper = ensure_helper()
        self.proc = subprocess.Popen(
            [str(helper), match, f'{self.timeout:.3f}'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        try:
            raw_len = self._read_exact(4)
            (nlen,) = struct.unpack('<I', raw_len)
            name = self._read_exact(nlen).decode('utf-8', 'replace')
        except (EOFError, TimeoutError) as exc:
            self._kill_proc()
            err = self._read_stderr()
            raise SystemExit(err or f'No macOS USB camera matching {match!r}: {exc}') from None
        self.name = f'macOS USB ({name})'

    def _read_stderr(self) -> str:
        stderr = getattr(self.proc, 'stderr', None)
        if stderr is None:
            return ''
        try:
            fd = _stream_fd(stderr)
            if fd is not None:
                ready, _, _ = select.select([fd], [], [], 0.05)
                if not ready:
                    return ''
            return stderr.read().decode('utf-8', 'replace').strip()
        except Exception:
            return ''

    def _kill_proc(self):
        proc = getattr(self, 'proc', None)
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        for stream in (getattr(proc, 'stdin', None), getattr(proc, 'stdout', None), getattr(proc, 'stderr', None)):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _read_exact(self, n: int) -> bytes:
        if n == 0:
            return b''
        stdout = self.proc.stdout
        fd = _stream_fd(stdout)
        deadline = time.monotonic() + self.timeout
        buf = bytearray()
        while len(buf) < n:
            if fd is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._kill_proc()
                    raise TimeoutError(f'macOS USB PTP bridge timed out after {self.timeout:.1f}s')
                ready, _, _ = select.select([fd], [], [], remaining)
                if not ready:
                    self._kill_proc()
                    raise TimeoutError(f'macOS USB PTP bridge timed out after {self.timeout:.1f}s')
            chunk = stdout.read(n - len(buf))
            if not chunk:
                err = self._read_stderr()
                self._kill_proc()
                detail = f': {err}' if err else ''
                raise EOFError(f'macOS USB PTP bridge closed unexpectedly (expected {n} bytes, got {len(buf)}){detail}')
            buf.extend(chunk)
        return bytes(buf)

    def _send_ptp(self, opcode: int, params=(), out_data: bytes = b''):
        tid = self.txid
        self.txid += 1
        cmd_len = 12 + 4 * len(params)
        cmd = struct.pack(f'<IHHI{len(params)}I', cmd_len, 1, opcode, tid, *(p & 0xFFFFFFFF for p in params))
        try:
            self.proc.stdin.write(struct.pack('<II', len(cmd), len(out_data)))
            self.proc.stdin.write(cmd)
            if out_data:
                self.proc.stdin.write(out_data)
            self.proc.stdin.flush()
        except OSError as exc:
            err = self._read_stderr()
            self._kill_proc()
            detail = f': {err}' if err else ''
            raise OSError(f'macOS USB PTP bridge write failed for {opcode:#06x}{detail}') from exc

        rhdr = self._read_exact(8)
        status, err_flag, in_len = struct.unpack('<HHI', rhdr)
        in_data = self._read_exact(in_len) if in_len else b''
        if err_flag == ERR_TIMEOUT:
            self._kill_proc()
            raise TimeoutError(f'macOS USB PTP command {opcode:#06x} timed out after {self.timeout:.1f}s')
        if err_flag != ERR_OK:
            raise OSError(f'macOS USB PTP command {opcode:#06x} failed (error={err_flag})')
        return status, in_data

    def no_data(self, opcode: int, params=()) -> int:
        status, _ = self._send_ptp(opcode, params)
        return status

    def read_data(self, opcode: int, params=()) -> tuple[int, bytes]:
        return self._send_ptp(opcode, params)

    def write_data(self, opcode: int, params, payload: bytes) -> int:
        status, _ = self._send_ptp(opcode, params, payload)
        return status

    def is_alive(self) -> bool:
        proc = getattr(self, 'proc', None)
        return proc is not None and proc.poll() is None

    def close(self):
        proc = getattr(self, 'proc', None)
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.stdin.write(struct.pack('<II', 0, 0))
                proc.stdin.flush()
                proc.wait(timeout=2.0)
            except Exception:
                self._kill_proc()
                return
        for stream in (getattr(proc, 'stdin', None), getattr(proc, 'stdout', None), getattr(proc, 'stderr', None)):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        self.close()


OP_GET_DEVICE_INFO = 0x1001
PTP_OK = 0x2001


class IccPrewarmer:
    """macOS-only background session prewarmer for the local Web GUI.

    Listens for a matching Z30 camera while the GUI server is running, opens a
    single ImageCaptureCore session, and completes one read-only GetDeviceInfo
    (0x1001) query so initial catalog setup finishes before the user clicks
    Connect. Never uploads files, loads TEST.PAT, or injects keys.
    """

    def __init__(self, match: str = 'Z 30', *, client_factory=None, retry_delay: float = 0.5):
        self.match = match
        self._client_factory = client_factory or (lambda m: IccClient(m, timeout=15.0))
        self._retry_delay = retry_delay
        self._cond = threading.Condition()
        self._state = 'idle'  # idle | warming | ready | paused
        self._client = None
        self._in_use = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        with self._cond:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run, name='Z30IccPrewarmer', daemon=True)
            self._thread.start()

    def stop(self):
        self._stop_event.set()
        with self._cond:
            client, self._client = self._client, None
            self._state = 'idle'
            self._cond.notify_all()
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def pause(self):
        """Release any prewarmed session and pause auto-prewarm until resume()."""
        with self._cond:
            client, self._client = self._client, None
            self._in_use = False
            self._state = 'paused'
            self._cond.notify_all()
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def resume(self):
        with self._cond:
            if self._state == 'paused':
                self._state = 'idle'
                self._cond.notify_all()

    def notify_disconnected(self):
        with self._cond:
            self._in_use = False
            if self._state != 'paused':
                self._state = 'idle'
            self._cond.notify_all()

    def state(self) -> str:
        with self._cond:
            if self._client is not None and not self._client.is_alive():
                self._client = None
                if self._state == 'ready':
                    self._state = 'idle'
            return 'idle' if self._state == 'paused' else self._state

    def take_client(self, wait_timeout: float = 5.0):
        """Hand off the prewarmed IccClient to RemoteSession (sharing one bridge)."""
        deadline = time.monotonic() + wait_timeout
        with self._cond:
            # Only the worker opens a bridge, including after a timeout.
            while True:
                if self._stop_event.is_set() or self._state == 'paused':
                    raise RuntimeError('USB prewarm is stopped or paused')
                if self._in_use:
                    raise RuntimeError('USB session already in use')
                if self._client is not None:
                    client, self._client = self._client, None
                    self._state = 'idle'
                    if client.is_alive():
                        self._in_use = True
                        return client
                    self._cond.notify_all()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('USB prewarm timed out. Wait for the camera and reconnect.')
                self._cond.wait(timeout=remaining)

    def _run(self):
        while not self._stop_event.is_set():
            with self._cond:
                if self._client is not None and not self._client.is_alive():
                    self._client = None
                    if self._state == 'ready':
                        self._state = 'idle'
                if self._in_use or self._state in ('paused', 'ready'):
                    self._cond.wait(timeout=self._retry_delay)
                    continue
                self._state = 'warming'
                self._cond.notify_all()

            client = None
            try:
                client = self._client_factory(self.match)
                if self._stop_event.is_set():
                    client.close()
                    return
                code, _ = client.read_data(OP_GET_DEVICE_INFO, ())
                if code != PTP_OK:
                    raise OSError(f'GetDeviceInfo returned {code:#06x}')
            except (SystemExit, Exception):
                if client is not None:
                    try:
                        client.close()
                    except Exception:
                        pass
                with self._cond:
                    if self._state == 'warming':
                        self._state = 'idle'
                    self._cond.notify_all()
                self._stop_event.wait(self._retry_delay)
                continue

            with self._cond:
                if self._stop_event.is_set() or self._state == 'paused' or self._in_use:
                    drop = client
                else:
                    self._client = client
                    self._state = 'ready'
                    drop = None
                self._cond.notify_all()
            if drop is not None:
                try:
                    drop.close()
                except Exception:
                    pass
