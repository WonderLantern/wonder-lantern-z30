#!/usr/bin/env node
// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/**
 * Capture the old page's JS effect-preview pixels for the bundled sample photos.
 *
 * The page opened from file:// has no backend, and the #mock preview grid is a 2^3
 * toy, so the grid comes from the host chain itself: this script asks
 * tools/frontend_preview_check.py --emit-grid (lut_preview.cube_grid — the same
 * function gui.py's preview_lut serves to the page) and then drives the page's own
 * pvLoadImage / pvAdd / pvApply with it, exactly what renderPreview does.
 *
 * Output: %TEMP%/wlz-fidelity/<sample>-<preset>.json
 *   {width, height, before: [...], after: [...]} — flat Uint8 RGB triplets, before
 *   being the scaled source photo and after the pvApply result.
 *
 * Usage: node frontend/tools/preview-fidelity.mjs [--preset film-look] [--samples flower,temple]
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '..', '..');

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

const preset = arg('preset', 'film-look');
const samples = arg('samples', 'flower,temple').split(',').map(s => s.trim()).filter(Boolean);
const outDir = resolve(tmpdir(), 'wlz-fidelity');
mkdirSync(outDir, { recursive: true });

const checkTool = resolve(repo, 'tools', 'frontend_preview_check.py');
const grid = JSON.parse(execFileSync(process.env.PYTHON || 'python',
  [checkTool, '--emit-grid', '--preset', preset],
  { cwd: repo, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 }));
if (!grid.ok) throw new Error(`emit-grid failed: ${grid.error}`);

const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  await page.goto(pathToFileURL(resolve(repo, 'src', 'wl_builder', 'page.html')).href);
  for (const sample of samples) {
    const jpg = resolve(repo, 'src', 'wl_builder', 'samples', `${sample}.jpg`);
    const dataUrl = 'data:image/jpeg;base64,' + readFileSync(jpg).toString('base64');
    const out = await page.evaluate(async ({ dataUrl, gridB64, gridSize, sample }) => {
      const grid = { size: gridSize, data: Uint8Array.from(atob(gridB64), c => c.charCodeAt(0)) };
      const entry = await pvLoadImage(sample, dataUrl);
      pvAdd(entry);
      const after = pvApply(entry.src, grid);
      const grab = c => c.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, c.width, c.height).data;
      const rgb = d => {          // RGBA -> flat RGB triplets
        const out = new Uint8Array(d.length / 4 * 3);
        for (let i = 0, j = 0; i < d.length; i += 4, j += 3) { out[j] = d[i]; out[j + 1] = d[i + 1]; out[j + 2] = d[i + 2]; }
        return out;
      };
      return { width: entry.src.width, height: entry.src.height, before: rgb(grab(entry.src)), after: rgb(grab(after)) };
    }, { dataUrl, gridB64: grid.grid_b64, gridSize: grid.size, sample });
    const file = resolve(outDir, `${sample}-${preset}.json`);
    writeFileSync(file, JSON.stringify({ width: out.width, height: out.height, before: Array.from(out.before), after: Array.from(out.after) }));
    console.log(`${file}  ${out.width}x${out.height}`);
  }
} finally {
  await browser.close();
}
