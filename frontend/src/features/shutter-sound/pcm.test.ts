// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 采样管线纯函数测试（Task 11，旧 renderPcm/resampleFallback/autoTrimSelection
   语义替代）：jsdom 无 OfflineAudioContext，renderPcm 走窗口 sinc 重采样
   fallback 路径。 */
import { afterEach, expect, test, vi, type Mock } from 'vitest';
import { autoTrimSelection, b64ToArrayBuffer, bytesToB64, renderPcm, resampleFallback } from './pcm';

test('autoTrimSelection 在静音头尾处收界', () => {
  const rate = 8000;
  const samples = new Float32Array(rate); // 1 s，默认全零为静音
  const first = 1600;
  const last = 4000;
  for (let i = first; i <= last; i++) samples[i] = 0.5;
  const out = autoTrimSelection(samples, rate);
  // 阈值 = 峰值 0.5 × 0.025，首尾各扩 5 ms / 25 ms，落在边界 ±1 采样内
  expect(Math.abs(out.start - (first / rate - 0.005))).toBeLessThanOrEqual(1 / rate);
  expect(Math.abs(out.end - (last / rate + 0.025))).toBeLessThanOrEqual(1 / rate);
});

test('resampleFallback 把 16k 采样的 1.08 s 重采样为 8640 点', () => {
  expect(resampleFallback(new Float32Array(17280), 16000, 8000).length).toBe(8640);
});

function fakeBuffer(ch: Float32Array, rate: number): AudioBuffer {
  return {
    length: ch.length,
    numberOfChannels: 1,
    sampleRate: rate,
    duration: ch.length / rate,
    getChannelData: () => ch,
  } as unknown as AudioBuffer;
}

test('renderPcm fallback：增益 +6 dB 抬高幅度且超出 ±1 计削波', async () => {
  const buf = fakeBuffer(new Float32Array(8000).fill(0.6), 8000); // 1 s @ 8 kHz 恒定 0.6
  const base = await renderPcm(buf, { normalize: false, fade: false, gainDb: 0, selStart: 0, selEnd: 1 });
  expect(base.clipped).toBe(0);
  expect(base.int16[0]).toBe(Math.round(0.6 * 32767));
  const boosted = await renderPcm(buf, { normalize: false, fade: false, gainDb: 6, selStart: 0, selEnd: 1 });
  // 0.6 × 10^(6/20) ≈ 1.197 > 1：全部样本计削波并钳到满幅
  expect(boosted.clipped).toBe(8000);
  expect(boosted.int16[0]).toBe(32767);
});

/* ---- base64 编解码（导出/示例载入路径）与 OfflineAudioContext 渲染 ---- */

/** 离线渲染假上下文：可选 startRendering 失败以覆盖回退分支。 */
class FakeOfflineCtx {
  static fail = false;
  static lastStart: Mock | null = null;
  length: number;
  rate: number;
  destination = {};
  constructor(_channels: number, length: number, rate: number) {
    this.length = length;
    this.rate = rate;
  }
  createBufferSource(): { buffer: AudioBuffer | null; connect: () => void; start: Mock } {
    const start: Mock = vi.fn();
    FakeOfflineCtx.lastStart = start;
    return { buffer: null, connect: () => undefined, start };
  }
  startRendering(): Promise<AudioBuffer> {
    if (FakeOfflineCtx.fail) return Promise.reject(new Error('offline boom'));
    const len = this.length;
    const rate = this.rate;
    return Promise.resolve({
      length: len,
      numberOfChannels: 1,
      sampleRate: rate,
      duration: len / rate,
      getChannelData: () => new Float32Array(len).fill(0.25),
    } as unknown as AudioBuffer);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  FakeOfflineCtx.fail = false;
});

test('bytesToB64 与 b64ToArrayBuffer 往返一致且支持 0x8000 分块', () => {
  const bytes = new Uint8Array(0x8000 + 7);
  for (let i = 0; i < bytes.length; i++) bytes[i] = i % 251;
  const back = new Uint8Array(b64ToArrayBuffer(bytesToB64(bytes)));
  expect(back.length).toBe(bytes.length);
  expect(Array.from(back)).toEqual(Array.from(bytes));
});

test('renderPcm 优先 OfflineAudioContext 渲染并在失败时回退重采样', async () => {
  vi.stubGlobal('OfflineAudioContext', FakeOfflineCtx);
  const buf = fakeBuffer(new Float32Array(8000).fill(0.5), 8000);
  // 选区 0.25–1 s @ 8 kHz → segDur 0.75 s → 6000 点；离线渲染取 0.25 恒值
  const ok = await renderPcm(buf, { normalize: false, fade: false, gainDb: 0, selStart: 0.25, selEnd: 1 });
  expect(ok.int16.length).toBe(6000);
  expect(FakeOfflineCtx.lastStart).toHaveBeenCalledWith(0, 0.25, 0.75);
  expect(ok.int16[0]).toBe(Math.round(0.25 * 32767));
  FakeOfflineCtx.fail = true;
  const fb = await renderPcm(buf, { normalize: false, fade: false, gainDb: 0, selStart: 0.25, selEnd: 1 });
  expect(fb.int16.length).toBe(6000);
  // 回退重采样从原样本 0.5 区域取值（≠ 离线渲染的 0.25）
  expect(fb.int16[0]).toBeGreaterThan(15000);
});

test('renderPcm 归一化抬峰到 0.89125 且防爆音首尾归零', async () => {
  const buf = fakeBuffer(new Float32Array(8000).fill(0.25), 8000);
  const r = await renderPcm(buf, { normalize: true, fade: true, gainDb: 0, selStart: 0, selEnd: 1 });
  expect(r.clipped).toBe(0);
  const peak = Math.max(...Array.from(r.int16)) / 32767;
  expect(peak).toBeCloseTo(0.89125, 4);
  expect(r.int16[0]).toBe(0);
  expect(r.int16[7999]).toBe(0);
});
