#!/usr/bin/env node
// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/**
 * Measure window.__wl.applyTrilinear in the built artifact (frontend/dist/page.html#mock).
 *
 * Two dimensions, both on the reference fixture grid (17^3):
 *   1. single frame — the flower sample at its 960-long-side preview size, 5 runs, median;
 *   2. batch — 34 deterministic grid variants (fixed per-channel gain sequence), one
 *      192x128 thumbnail each, total time.
 *
 * Reading guide (spec §8.3 has no hard number): single frame <= 150 ms, batch <= 400 ms.
 *
 * Usage: node frontend/tools/bench.mjs   (build frontend first: npm run build)
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '..', '..');
const fixture = JSON.parse(readFileSync(resolve(repo, 'frontend', 'tests', 'fixtures', 'trilinear-ref.json'), 'utf-8'));
const jpg = resolve(repo, 'src', 'wl_builder', 'samples', 'flower.jpg');
const dataUrl = 'data:image/jpeg;base64,' + readFileSync(jpg).toString('base64');

const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  await page.goto(pathToFileURL(resolve(repo, 'frontend', 'dist', 'page.html')).href + '#mock');
  await page.waitForFunction(() => window.__APP_READY__ === true, undefined, { timeout: 15000 });
  const result = await page.evaluate(async ({ dataUrl, gridArr, n }) => {
    const grid0 = Float32Array.from(gridArr);
    const im = new Image();
    im.src = dataUrl;
    await im.decode();
    const scaled = (w, h) => {
      const c = document.createElement('canvas');
      c.width = w;
      c.height = h;
      const x = c.getContext('2d', { willReadFrequently: true });
      x.fillStyle = '#fff';
      x.fillRect(0, 0, w, h);
      x.drawImage(im, 0, 0, w, h);
      return x.getImageData(0, 0, w, h).data;
    };
    const fw = Math.min(960, im.naturalWidth);
    const fh = Math.round(im.naturalHeight * Math.min(1, 960 / im.naturalWidth));
    const frame = scaled(fw, fh);
    const thumb = scaled(192, 128);
    const times = [];
    for (let t = 0; t < 5; t++) {
      const t0 = performance.now();
      window.__wl.applyTrilinear(frame, grid0, n);
      times.push(performance.now() - t0);
    }
    times.sort((a, b) => a - b);
    let total = 0;
    for (let v = 0; v < 34; v++) {
      const g = grid0.slice();
      const gr = 0.6 + 0.4 * (v / 33);
      const gg = 0.7 + 0.3 * (1 - v / 33);
      const gb = 0.5 + 0.5 * (((v * 7) % 34) / 33);
      for (let i = 0; i < g.length; i += 3) {
        g[i] = Math.min(255, g[i] * gr);
        g[i + 1] = Math.min(255, g[i + 1] * gg);
        g[i + 2] = Math.min(255, g[i + 2] * gb);
      }
      const t0 = performance.now();
      window.__wl.applyTrilinear(thumb, g, n);
      total += performance.now() - t0;
    }
    return { width: fw, height: fh, median: times[2], total };
  }, { dataUrl, gridArr: fixture.grid.flat(), n: fixture.n });
  console.log(`single-frame median (${result.width}x${result.height}, 5 runs): ${result.median.toFixed(1)} ms`);
  console.log(`batch (34 thumbnails 192x128): ${result.total.toFixed(1)} ms`);
} finally {
  await browser.close();
}
