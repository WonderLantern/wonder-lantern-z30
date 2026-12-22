// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 采样管线纯函数测试（Task 11，旧 renderPcm/resampleFallback/autoTrimSelection
   语义替代）：jsdom 无 OfflineAudioContext，renderPcm 走窗口 sinc 重采样
   fallback 路径。 */
import { expect, test } from 'vitest';
import { autoTrimSelection, renderPcm, resampleFallback } from './pcm';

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
