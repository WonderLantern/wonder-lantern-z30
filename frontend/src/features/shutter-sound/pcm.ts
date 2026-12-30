// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音采样管线（Task 11，旧 page.html 1696–1766 语义替代）：混单声道、
   自动修剪选区、窗口 sinc 重采样与 8 kHz int16 PCM 渲染，全部纯函数。
   OfflineAudioContext 可用时优先离线渲染，缺席或失败时回退重采样。
   base64 编解码仅服务声音导出/示例载入路径，一并放这里。 */

/** 快门声音最长时长（秒）与目标采样参数 —— 旧 MAX_SND_DUR/SND_RATE/MAX_SND_SAMPLES。 */
export const MAX_SND_DUR = 1.08;
const SND_RATE = 8000;
const MAX_SND_SAMPLES = 8640;

const SHOT_SLOTS = ['root', '1', '2', '3', '4'] as const;
const SOUND_SLOTS = [...SHOT_SLOTS, 'half'] as const;
export type SoundSlotId = typeof SOUND_SLOTS[number];

/** 老版本只认识五个全按位置。 */
export function soundSlots(half = false): readonly SoundSlotId[] {
  return half ? SOUND_SLOTS : SHOT_SLOTS;
}

/** 相对路径由固定位置决定，不能用后端返回的任意路径。 */
export function sndRel(slot: SoundSlotId): string {
  if (slot === 'half') return 'SHUTTER/HALF.WAV';
  return slot === 'root' ? 'SHUTTER.WAV' : `SHUTTER/${slot}.WAV`;
}

/** 多声道混为单声道（旧 mixToMono）：逐样本取各声道均值。 */
export function mixToMono(buffer: AudioBuffer): Float32Array {
  const len = buffer.length;
  const ch = buffer.numberOfChannels;
  const mono = new Float32Array(len);
  for (let c = 0; c < ch; c++) {
    const d = buffer.getChannelData(c);
    for (let i = 0; i < len; i++) mono[i] += d[i] / ch;
  }
  return mono;
}

export interface Selection {
  start: number;
  end: number;
}

/** 自动修剪选区（旧 autoTrimSelection 的纯函数层）：以峰值 2.5% 为阈值找
 *  首个/末个有声样本，前后各留 5 ms / 25 ms；限制在 1.08 s 内，过窄时补到
 *  50 ms。全静音时选区取开头 1.08 s。时长由样本数/采样率推导。 */
export function autoTrimSelection(samples: Float32Array, rate: number): Selection {
  const dur = samples.length / rate;
  let peak = 0;
  for (let i = 0; i < samples.length; i++) {
    const a = Math.abs(samples[i]);
    if (a > peak) peak = a;
  }
  if (peak < 1e-6) return { start: 0, end: Math.min(dur, MAX_SND_DUR) };
  const thr = peak * 0.025;
  let first = 0;
  let last = samples.length - 1;
  while (first < samples.length && Math.abs(samples[first]) < thr) first++;
  while (last > first && Math.abs(samples[last]) < thr) last--;
  const start = Math.max(0, first / rate - 0.005);
  let end = Math.min(dur, last / rate + 0.025);
  if (end - start > MAX_SND_DUR) end = start + MAX_SND_DUR;
  if (end - start < 0.01) end = Math.min(dur, start + 0.05);
  return { start, end };
}

/** 窗口 sinc 重采样 fallback（旧 resampleFallback；Hamming 窗 0.54/0.46，
 *  截止 0.45）：从 startSec 起按 to 采样率取 targetLen 点。缺省时长由
 *  输入长度推导 —— 与旧 4 参调用等价，renderPcm 显式传 targetLen 保持
 *  选区裁剪语义。 */
export function resampleFallback(
  samples: Float32Array,
  from: number,
  to: number,
  startSec = 0,
  targetLen = Math.max(1, Math.round((samples.length / from - startSec) * to)),
): Float32Array {
  const out = new Float32Array(targetLen);
  const ratio = from / to;
  const cutoff = Math.min(0.45, 0.45 / Math.max(1, ratio));
  const half = ratio > 1 ? Math.min(32, Math.ceil(8 * ratio)) : 8;
  for (let i = 0; i < targetLen; i++) {
    const center = (startSec + i / to) * from;
    const cInt = Math.floor(center);
    let acc = 0;
    let wsum = 0;
    for (let k = -half; k <= half; k++) {
      const idx = cInt + k;
      if (idx < 0 || idx >= samples.length) continue;
      const x = idx - center;
      const w = 0.54 + 0.46 * Math.cos((Math.PI * x) / (half + 1));
      const c = w * (x === 0 ? 2 * cutoff : Math.sin(2 * Math.PI * cutoff * x) / (Math.PI * x));
      acc += samples[idx] * c;
      wsum += c;
    }
    out[i] = wsum > 1e-8 ? acc / wsum : 0;
  }
  return out;
}

interface RenderPcmOpts {
  normalize: boolean;
  fade: boolean;
  gainDb: number;
  selStart: number;
  selEnd: number;
}

interface PcmResult {
  int16: Int16Array;
  clipped: number;
}

/** 渲染 8 kHz int16 PCM（旧 renderPcm 的纯函数层）：选区时长钳到 1.08 s、
 *  点数钳到 8640；优先 OfflineAudioContext 渲染选区，回退窗口 sinc 重采样；
 *  随后归一化（峰值抬到 0.89125）、增益（dB）、防爆音淡入淡出（入 16 点 /
 *  出 40 点，各 ÷4），换 int16 并计削波样本数。就地改写本函数创建的缓冲。 */
export async function renderPcm(buffer: AudioBuffer, opts: RenderPcmOpts): Promise<PcmResult> {
  const segDur = Math.min(MAX_SND_DUR, Math.max(1 / SND_RATE, opts.selEnd - opts.selStart));
  const targetLen = Math.min(MAX_SND_SAMPLES, Math.max(1, Math.round(segDur * SND_RATE)));
  let samples: Float32Array;
  const Offline = typeof window !== 'undefined' ? window.OfflineAudioContext : undefined;
  if (Offline) {
    try {
      const off = new Offline(1, targetLen, SND_RATE);
      const src = off.createBufferSource();
      src.buffer = buffer;
      src.connect(off.destination);
      src.start(0, opts.selStart, segDur);
      samples = new Float32Array((await off.startRendering()).getChannelData(0));
    } catch {
      samples = resampleFallback(mixToMono(buffer), buffer.sampleRate, SND_RATE, opts.selStart, targetLen);
    }
  } else {
    samples = resampleFallback(mixToMono(buffer), buffer.sampleRate, SND_RATE, opts.selStart, targetLen);
  }
  if (opts.normalize) {
    let peak = 0;
    for (let i = 0; i < samples.length; i++) peak = Math.max(peak, Math.abs(samples[i]));
    if (peak > 1e-6) {
      const k = 0.89125 / peak;
      for (let i = 0; i < samples.length; i++) samples[i] *= k;
    }
  }
  if (opts.gainDb) {
    const g = Math.pow(10, opts.gainDb / 20);
    for (let i = 0; i < samples.length; i++) samples[i] *= g;
  }
  if (opts.fade && samples.length > 4) {
    const fi = Math.min(16, Math.floor(samples.length / 4));
    const fo = Math.min(40, Math.floor(samples.length / 4));
    for (let i = 0; i < fi; i++) samples[i] *= i / fi;
    for (let i = 0; i < fo; i++) samples[samples.length - 1 - i] *= i / fo;
  }
  const int16 = new Int16Array(samples.length);
  let clipped = 0;
  for (let i = 0; i < samples.length; i++) {
    let v = samples[i];
    if (v > 1 || v < -1) {
      clipped++;
      v = Math.max(-1, Math.min(1, v));
    }
    int16[i] = Math.max(-32768, Math.min(32767, Math.round(v * 32767)));
  }
  return { int16, clipped };
}

/** 字节 → base64（旧 bytesToB64，0x8000 分块避免 apply 参数上限）。 */
export function bytesToB64(bytes: Uint8Array): string {
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000) as unknown as number[]);
  }
  return btoa(bin);
}

/** base64 → ArrayBuffer（旧 b64ToArrayBuffer，示例音频的 data_b64 载入）。 */
export function b64ToArrayBuffer(b64: string): ArrayBuffer {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}
