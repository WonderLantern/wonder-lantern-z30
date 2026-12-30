// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预览像素管线（Task 12，旧 page.html pvApply/pvChart/pvLoadImage/pvAdd 的
   语义替代）：PV_MAX 缩放、合成色卡、缩略图中心裁切、网格解码与
   三线性套用。像素函数保持纯函数（可测、无 canvas 依赖）；照片解码
   走浏览器 canvas —— 与旧页同一条缩放路径，不引入新色差来源。 */
import { applyTrilinear } from '../photo-lut/trilinear';
import { b64ToArrayBuffer } from '../shutter-sound/pcm';

/** 用户照片预览的最长边（旧 PV_MAX）。 */
const PV_MAX = 960;

/** 预览像素源：RGBA，每像素 4 字节。 */
export interface PixSrc {
  w: number;
  h: number;
  data: Uint8ClampedArray;
}

/** preview_lut 取回的网格：RGB 字节（0..255），红最快，与
 *  applyTrilinear(pixels, grid, n) 的输入契约一致。 */
export interface PvGrid {
  grid: Float32Array;
  n: number;
}

/** grid_b64 + size → 三线性网格。字节值 0..255 原样进 Float32Array。 */
export function decodeGrid(gridB64: string, size: number): PvGrid {
  const bytes = new Uint8Array(b64ToArrayBuffer(gridB64));
  return { grid: Float32Array.from(bytes), n: size };
}

/** 原图层 / LUT 层像素：无网格时返回原图副本（旧 pvAfter=null 画原图）。
    strength ∈ [0,1]（默认 1）：输出 = 原图 + (全强度结果 − 原图) × strength，
    让预览能看同一滤镜的不同强度（缩略图恒用默认全强度）。 */
export function applyLutToPixels(src: PixSrc, grid: PvGrid | null, strength = 1): Uint8ClampedArray {
  if (!grid) return new Uint8ClampedArray(src.data);
  const out = applyTrilinear(src.data, grid.grid, grid.n);
  const k = Math.max(0, Math.min(1, strength));
  if (k >= 1) return out;
  const mixed = new Uint8ClampedArray(out.length);
  for (let i = 0; i < out.length; i++) {
    mixed[i] = src.data[i] + (out[i] - src.data[i]) * k;
  }
  return mixed;
}

/** 缩略图：照片中心 cover 裁切缩到 192×128（旧 pvAdd 的 canvas cover-crop）。
 *  盒式面积平均（源像素覆盖率加权）—— 缩小时数学上正确的抗混叠重采样，
 *  放大侧自然退化为双线性。取代最初重构用的最近邻：5:1 抽点把高频细节
 *  混叠成噪点，观感如同关掉抗锯齿。窗口按 clamp 后的实际覆盖归一。 */
export function cropSmall(src: PixSrc, tw = 192, th = 128): PixSrc {
  const s = Math.max(tw / src.w, th / src.h);
  const data = new Uint8ClampedArray(tw * th * 4);
  // 中心窗起点换算到源像素：目标侧裁掉量 ÷ 缩放系数
  const ox = (src.w - tw / s) / 2;
  const oy = (src.h - th / s) / 2;
  for (let y = 0; y < th; y++) {
    const wy0 = oy + y / s;
    const wy1 = oy + (y + 1) / s;
    const syA = Math.max(0, Math.floor(wy0));
    const syB = Math.min(src.h, Math.ceil(wy1));
    for (let x = 0; x < tw; x++) {
      const wx0 = ox + x / s;
      const wx1 = ox + (x + 1) / s;
      const sxA = Math.max(0, Math.floor(wx0));
      const sxB = Math.min(src.w, Math.ceil(wx1));
      let r = 0;
      let g = 0;
      let b = 0;
      let wsum = 0;
      for (let sy = syA; sy < syB; sy++) {
        const fy = Math.min(wy1, sy + 1) - Math.max(wy0, sy);
        if (fy <= 0) continue;
        const row = sy * src.w;
        for (let sx = sxA; sx < sxB; sx++) {
          const fx = Math.min(wx1, sx + 1) - Math.max(wx0, sx);
          if (fx <= 0) continue;
          const wgt = fx * fy;
          const p = (row + sx) * 4;
          r += src.data[p] * wgt;
          g += src.data[p + 1] * wgt;
          b += src.data[p + 2] * wgt;
          wsum += wgt;
        }
      }
      const o = (y * tw + x) * 4;
      data[o] = r / wsum;
      data[o + 1] = g / wsum;
      data[o + 2] = b / wsum;
      data[o + 3] = 255;
    }
  }
  return { w: tw, h: th, data };
}

/** 旧 pvChart 的纯像素复刻（640×427）：肤色条、色卡条、色相渐变、
 *  灰阶渐变、11 级灰阶条。渐变按 canvas 语义在 sRGB 内逐像素线性插值。 */
export function chartPixels(): PixSrc {
  const w = 640;
  const h = 427;
  const data = new Uint8ClampedArray(w * h * 4);
  const fill = (colors: readonly (readonly [number, number, number])[], y: number, rowH: number): void => {
    for (let i = 0; i < colors.length; i++) {
      const a = Math.round((i * w) / colors.length);
      const b = Math.round(((i + 1) * w) / colors.length);
      for (let yy = y; yy < y + rowH; yy++) {
        for (let xx = a; xx < b; xx++) {
          const o = (yy * w + xx) * 4;
          data[o] = colors[i][0];
          data[o + 1] = colors[i][1];
          data[o + 2] = colors[i][2];
          data[o + 3] = 255;
        }
      }
    }
  };
  fill([
    [246, 221, 204], [235, 194, 165], [217, 165, 131], [194, 138, 102],
    [156, 104, 71], [116, 73, 47], [74, 45, 31],
  ], 0, 120);
  fill([
    [178, 58, 52], [216, 116, 58], [227, 181, 45], [143, 174, 62],
    [63, 143, 76], [47, 156, 152], [59, 127, 196], [61, 79, 159],
    [123, 74, 156], [187, 79, 134],
  ], 120, 100);
  // 色相带 220..307：13 个 hsl(i*30 75% 55%) 端点，sRGB 线性插值
  const hue = (deg: number): readonly [number, number, number] => hslToRgb(deg / 360, 0.75, 0.55);
  for (let yy = 220; yy < 307; yy++) {
    for (let xx = 0; xx < w; xx++) {
      const seg = ((xx + 0.5) / w) * 12;
      const i = Math.min(11, Math.floor(seg));
      const f = seg - i;
      const c0 = hue(i * 30);
      const c1 = hue((i + 1) * 30);
      const o = (yy * w + xx) * 4;
      data[o] = c0[0] + (c1[0] - c0[0]) * f;
      data[o + 1] = c0[1] + (c1[1] - c0[1]) * f;
      data[o + 2] = c0[2] + (c1[2] - c0[2]) * f;
      data[o + 3] = 255;
    }
  }
  // 灰阶渐变 307..367
  for (let yy = 307; yy < 367; yy++) {
    for (let xx = 0; xx < w; xx++) {
      const v = Math.round(255 * ((xx + 0.5) / w));
      const o = (yy * w + xx) * 4;
      data[o] = v;
      data[o + 1] = v;
      data[o + 2] = v;
      data[o + 3] = 255;
    }
  }
  fill(Array.from({ length: 11 }, (_, i): readonly [number, number, number] => {
    const v = Math.round(i * 25.5);
    return [v, v, v];
  }), 367, 60);
  return { w, h, data };
}

function hslToRgb(h: number, s: number, l: number): readonly [number, number, number] {
  const hue2 = (p: number, q: number, t: number): number => {
    let tt = t;
    if (tt < 0) tt += 1;
    if (tt > 1) tt -= 1;
    if (tt < 1 / 6) return p + (q - p) * 6 * tt;
    if (tt < 1 / 2) return q;
    if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
    return p;
  };
  if (s === 0) {
    const v = Math.round(l * 255);
    return [v, v, v];
  }
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  return [
    Math.round(hue2(p, q, h + 1 / 3) * 255),
    Math.round(hue2(p, q, h) * 255),
    Math.round(hue2(p, q, h - 1 / 3) * 255),
  ];
}

function pixFromCanvas(w: number, h: number, draw: (ctx: CanvasRenderingContext2D) => void): PixSrc {
  const cv = document.createElement('canvas');
  cv.width = w;
  cv.height = h;
  const ctx = cv.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('Canvas 2D unavailable');
  draw(ctx);
  const img = ctx.getImageData(0, 0, w, h);
  return { w, h, data: img.data };
}

/** 载入一张照片并缩放到 PV_MAX（旧 pvLoadImage：白底 + 等比缩放）。 */
export async function loadPhotoPixels(id: string, url: string): Promise<{ id: string; src: PixSrc; small: PixSrc }> {
  const im = new Image();
  im.src = url;
  await im.decode();
  const s = Math.min(1, PV_MAX / Math.max(im.naturalWidth, im.naturalHeight));
  const w = Math.max(1, Math.round(im.naturalWidth * s));
  const h = Math.max(1, Math.round(im.naturalHeight * s));
  const src = pixFromCanvas(w, h, x => {
    x.fillStyle = '#fff';
    x.fillRect(0, 0, w, h);
    x.drawImage(im, 0, 0, w, h);
  });
  return { id, src, small: cropSmall(src) };
}

/** 把像素画上 canvas（无 2d 上下文的环境如 jsdom 静默跳过）。 */
export function paintPix(cv: HTMLCanvasElement | null, pix: PixSrc | null): void {
  if (!cv || !pix) return;
  if (cv.width !== pix.w) cv.width = pix.w;
  if (cv.height !== pix.h) cv.height = pix.h;
  const ctx = cv.getContext('2d');
  if (!ctx || typeof ImageData === 'undefined') return;
  ctx.putImageData(new ImageData(pix.data, pix.w, pix.h), 0, 0);
}
