# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Canonical 8 kHz mono 16-bit PCM WAV helpers for the Z30 shutter sound."""
import math
import random
import struct
from pathlib import Path

SAMPLE_RATE = 8000
CHANNELS = 1
SAMPLE_WIDTH = 2
HEADER_SIZE = 44
MAX_DATA_BYTES = 17280
MAX_SAMPLES = MAX_DATA_BYTES // SAMPLE_WIDTH
MAX_FILE_BYTES = HEADER_SIZE + MAX_DATA_BYTES

# The indices of the five original slots are stored in WLS1. The half-press
# file is appended to the firmware's path table, outside those indices.
SHOT_SLOTS = ('root', '1', '2', '3', '4')
SOUND_SLOTS = {
    'root': Path('SHUTTER.WAV'),
    '1': Path('SHUTTER') / '1.WAV',
    '2': Path('SHUTTER') / '2.WAV',
    '3': Path('SHUTTER') / '3.WAV',
    '4': Path('SHUTTER') / '4.WAV',
    'half': Path('SHUTTER') / 'HALF.WAV',
}


def encode_canonical_wav(pcm_bytes):
    """Wrap signed 16-bit little-endian 8 kHz mono PCM bytes in a 44-byte WAV header."""
    if not isinstance(pcm_bytes, (bytes, bytearray, memoryview)):
        raise ValueError('PCM payload must be bytes')
    data = bytes(pcm_bytes)
    size = len(data)
    if size == 0:
        raise ValueError('Audio selection is empty')
    if size % SAMPLE_WIDTH != 0:
        raise ValueError('PCM byte length must be even')
    if size > MAX_DATA_BYTES:
        raise ValueError(f'Audio exceeds 1.08 s limit ({size} > {MAX_DATA_BYTES} bytes)')
    header = struct.pack(
        '<4sI4s4sIHHIIHH4sI',
        b'RIFF',
        size + 36,
        b'WAVE',
        b'fmt ',
        16,
        1,
        CHANNELS,
        SAMPLE_RATE,
        SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH,
        CHANNELS * SAMPLE_WIDTH,
        SAMPLE_WIDTH * 8,
        b'data',
        size,
    )
    return header + data


def validate_canonical_wav(wav_bytes):
    """Verify exact camera WAV header and bounds (matches firmware audio.py validate)."""
    size = len(wav_bytes)
    if size < HEADER_SIZE + SAMPLE_WIDTH or size > MAX_FILE_BYTES:
        raise ValueError('WAV file size out of camera bounds (46..17324 bytes)')
    fields = struct.unpack_from('<4sI4s4sIHHIIHH4sI', wav_bytes, 0)
    (riff, riff_size, wave_id, fmt_id, fmt_size, audio_fmt, channels,
     rate, byte_rate, block_align, bits, data_id, data_size) = fields
    if riff != b'RIFF' or riff_size + 8 != size or wave_id != b'WAVE':
        raise ValueError('Invalid RIFF/WAVE header')
    if fmt_id != b'fmt ' or fmt_size != 16 or audio_fmt != 1:
        raise ValueError('WAV must be uncompressed PCM with a 16-byte fmt chunk')
    if (channels, rate, byte_rate, block_align, bits) != (1, 8000, 16000, 2, 16):
        raise ValueError('WAV must be 8000 Hz, mono, 16-bit signed PCM')
    if data_id != b'data' or data_size == 0 or data_size % 2 != 0:
        raise ValueError('Invalid or empty WAV data chunk')
    if data_size > MAX_DATA_BYTES or data_size + HEADER_SIZE != size:
        raise ValueError('WAV data chunk length mismatch or exceeds 1.08 s')
    return data_size


def slot_path(output_folder, slot):
    """Resolve the destination WAV path for SLOT inside OUTPUT_FOLDER."""
    if slot not in SOUND_SLOTS:
        raise ValueError(f'Unknown sound slot: {slot}')
    return Path(output_folder) / SOUND_SLOTS[slot]


MAX_READ_BYTES = 1 << 20        # on-page preview read limit; canonical files max 17,324 bytes
MAX_SANE_DURATION_MS = 60_000   # camera sounds max ~1.1 s; anything longer means a corrupt header


def _plausible_chunk_id(raw):
    """Chunk ids are always 4 printable ASCII bytes; guards the pad-byte probe below."""
    return len(raw) == 4 and all(0x20 <= c <= 0x7E for c in raw)


def wav_duration_ms(wav_bytes):
    """Whole-millisecond duration of a RIFF/WAVE file, or None when the chunks
    cannot be read. Walks the chunk list instead of assuming the canonical
    44-byte header, so WAVs written by other tools still get a duration."""
    data = bytes(wav_bytes or b'')
    if len(data) < 12 or data[0:4] != b'RIFF' or data[8:12] != b'WAVE':
        return None
    byte_rate = None
    data_size = None
    pos = 12
    while pos + 8 <= len(data):
        chunk_id = data[pos:pos + 4]
        size = struct.unpack_from('<I', data, pos + 4)[0]
        body = pos + 8
        if chunk_id == b'fmt ' and size >= 16 and body + 12 <= len(data):
            byte_rate = struct.unpack_from('<I', data, body + 8)[0]
        elif chunk_id == b'data' and data_size is None:
            data_size = min(size, len(data) - body)
        nxt = body + size + (size & 1)                 # odd chunks carry a pad byte
        if (size & 1 and not _plausible_chunk_id(data[nxt:nxt + 4])
                and _plausible_chunk_id(data[nxt - 1:nxt + 3])):
            nxt -= 1                                   # ...unless the writer skipped it
        pos = nxt
    if not byte_rate or data_size is None:
        return None
    ms = round(data_size * 1000 / byte_rate)
    return ms if ms <= MAX_SANE_DURATION_MS else None  # absurd values mean a corrupt header


def read_slot(output_folder, slot, max_bytes=MAX_READ_BYTES):
    """(wav bytes, duration in ms or None) for SLOT inside OUTPUT_FOLDER.
    Raises FileNotFoundError when the slot is empty and ValueError when SLOT is
    outside the whitelist or the file exceeds MAX_BYTES."""
    path = slot_path(output_folder, slot)
    limit = f'Sound file exceeds the {max_bytes} byte read limit'
    if path.stat().st_size > max_bytes:            # check the size first: never slurp an
        raise ValueError(limit)                    # untrusted multi-GB card file into memory
    data = path.read_bytes()
    if len(data) > max_bytes:                      # the file may have grown between stat and read
        raise ValueError(limit)
    return data, wav_duration_ms(data)


def save_canonical_wav(output_folder, slot, wav_bytes, overwrite=False):
    """Validate and write a canonical WAV to the chosen slot inside OUTPUT_FOLDER."""
    validate_canonical_wav(wav_bytes)
    target = slot_path(output_folder, slot)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = 'wb' if overwrite else 'xb'
    with target.open(mode) as handle:
        handle.write(wav_bytes)
    return target


def example_wav(slot):
    """Generate one of the four original, procedurally synthesized example clicks."""
    if slot not in (1, 2, 3, 4):
        raise ValueError('Example slot must be 1..4')
    rng = random.Random(530 + slot)
    duration = (0.12, 0.19, 0.14, 0.16)[slot - 1]
    samples = []
    for i in range(round(duration * SAMPLE_RATE)):
        t = i / SAMPLE_RATE
        noise = rng.uniform(-1, 1)
        if slot == 4:
            value = math.sin(2 * math.pi * 1100 * t) * math.exp(-t / 0.025)
        else:
            decay = 0.009 if slot == 1 else 0.014
            value = (0.55 * noise + 0.3 * math.sin(2 * math.pi * 680 * t)
                     + 0.15 * math.sin(2 * math.pi * 1730 * t)) * math.exp(-t / decay)
            if slot == 2 and t >= 0.065:
                value += 0.7 * (noise + math.sin(2 * math.pi * 900 * t)) * 0.5 * math.exp(-(t - 0.065) / 0.014)
            if slot == 3:
                value *= 0.5
        value *= min(1, i / 4) * min(1, (duration - t) * 400)
        samples.append(round(max(-1, min(1, value)) * 10000))
    pcm = struct.pack('<' + 'h' * len(samples), *samples)
    return encode_canonical_wav(pcm)
