# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Optional WSL baseline using the native tinyasr file API and the zh-Hans model."""

import ctypes as c
import json
from pathlib import Path

import numpy as np

from .data import COMMANDS, NEGATIVE_HINTS, RATE

PHRASES = ' '.join([*COMMANDS, *NEGATIVE_HINTS]).encode('utf-8')


def trim_silence(pcm):
    hop = 160
    frames = pcm[: len(pcm) // hop * hop].astype(np.float32).reshape(-1, hop)
    if len(frames) < 17:
        return pcm
    energy = (frames * frames).mean(axis=1)
    active = np.flatnonzero(energy > energy.max() / 4000)
    return pcm[: (active[-1] + 17) * hop] if len(active) else pcm


class TinyASR:
    def __init__(self, runtime: Path, threads=1):
        self.lib = lib = c.CDLL(str((runtime / 'libtinyasr.so').resolve()))
        ptr, text, size, u32 = c.c_void_p, c.c_char_p, c.c_size_t, c.c_uint32

        def bind(name, result, *args):
            func = getattr(lib, 'tinyasr_' + name)
            func.restype = result
            func.argtypes = args
            return func

        if bind('version', u32)() != 10:
            raise ValueError('expected TinyASR C API version 10')
        load = bind('load_file', ptr, text, text, text, size)
        configure = bind('set_threads', None, ptr, u32)
        self._free = bind('free', None, ptr)
        self._new = bind('file_new', ptr, ptr, text, u32, text, size)
        self._context = bind('file_set_context', None, ptr, text, text, text, c.c_float)
        self._push = bind('file_push', None, ptr, c.POINTER(c.c_float), size)
        self._next = bind('file_next', text, ptr)
        self._finish = bind('file_finish', None, ptr)
        self._release = bind('file_free', None, ptr)
        err = c.create_string_buffer(512)
        self.model = load(bytes(runtime / 'zh.tzf'), bytes(runtime / 'silero_vad.onnx'), err, len(err))
        if not self.model:
            raise ValueError(err.value.decode())
        configure(self.model, threads)

    def transcribe(self, pcm: np.ndarray, *, hints=False) -> str:
        if not self.model or pcm.dtype != np.int16 or pcm.ndim != 1 or not 0 < len(pcm) <= 4 * RATE:
            raise ValueError('expected an open recognizer and 16 kHz mono PCM16')
        err = c.create_string_buffer(512)
        session = self._new(self.model, b'zh-Hans', 4, err, len(err))
        if not session:
            raise ValueError(err.value.decode())
        words = []

        def drain():
            while fragment := self._next(session):
                words.extend(word['text'] for word in json.loads(fragment))

        try:
            if hints:
                self._context(session, PHRASES, None, None, 1.5)
            pcm = trim_silence(pcm)
            for offset in range(0, len(pcm), 1600):
                chunk = pcm[offset : offset + 1600].astype(np.float32) / np.float32(32768)
                self._push(session, chunk.ctypes.data_as(c.POINTER(c.c_float)), len(chunk))
                drain()
            self._finish(session)
            drain()
            return ''.join(words)
        finally:
            self._release(session)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.model:
            self._free(self.model)
            self.model = None
