// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音页皮肤的结构守卫（写法同 cloudSkin-css.test.ts）：通用件（卡片 /
   行 / 主按钮四态 / 结果面板五条 / 辅助色 / 加载圈）以「块首加 .snd-page 选择
   器」并入既有规则块，声明不复制；专属件（两栏 / 头行 / 拖入区 / 波形 / 试听
   卡 / 写入卡头行 / 五格一行 / 选中态 / 试听按钮）是文件尾部独立一段，规格值
   （366px 两栏、92px 波形、五格 minmax、琥珀选中、虚线拖入区）逐条钉住；窄
   窗口两栏收单栏；声音页选择器不落在照片 LUT / 云创页的命名空间。 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test } from 'vitest';

const css = (): string => readFileSync(resolve(process.cwd(), 'src/shared/shared.css'), 'utf8');
const rule = (sel: string): RegExp => new RegExp(`(?:^|\\n)${sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\s*[,\\{]`, 'm');

test('通用件：卡片 / 行 / 主按钮四态 / 结果面板 / 辅助色 / 加载圈在声音页作用域下有规则（并入既有规则块）', () => {
  const text = css();
  for (const sel of ['.snd-page .panel', '.snd-page .row', '.snd-page .spin', '.snd-page .faint', '.snd-page .mt', '.snd-page .mono',
    '.snd-page .badc', '.snd-page .go', '.snd-page .go:hover', '.snd-page .go:active', '.snd-page .go:disabled',
    '.snd-page .result', '.snd-page .result.ok', '.snd-page .result.bad', '.snd-page .result h3', '.snd-page .result details']) {
    expect(rule(sel).test(text), sel).toBe(true);
  }
});

test('专属件：两栏 / 头行 / 拖入区 / 波形 / 试听卡 / 写入卡头行 / 五格一行 / 选中态 / 试听按钮', () => {
  const text = css();
  const block = (sel: string): string => { const at = text.indexOf(`${sel} {`); return at < 0 ? '' : text.slice(at, text.indexOf('}', at)); };
  for (const sel of ['.snd-page', '.snd-cols', '.snd-page .snd-ch', '.snd-page .note', '.snd-page .snd-drop', '.snd-page .snd-drop.drag',
    '.snd-page .snd-wave', '.snd-page .snd-wave canvas', '.snd-page .snd-wave .we', '.snd-page .snd-gain', '.snd-page .snd-hint',
    '.snd-page .btn.snd-play', '.snd-page .snd-hr', '.snd-page .snd-kv', '.snd-page .snd-len', '.snd-page .snd-trow', '.snd-page .snd-trow .lab',
    '.snd-page .snd-path', '.snd-page .snd-tiles', '.snd-page .snd-tile', '.snd-page .snd-tile.on', '.snd-page .snd-tile b',
    '.snd-page .snd-tile code', '.snd-page .snd-tile .note', '.snd-page .snd-try']) {
    expect(block(sel), sel).not.toBe('');
  }
  expect(block('.snd-cols')).toContain('366px');
  expect(block('.snd-cols')).not.toContain('align-items: start');
  // 页面外壳的内边距（原型 .wl-body 的 padding），与照片 LUT / 云创页同一圈留白：
  // 漏掉它整页卡片会贴着窗口左右边缘和页签栏
  expect(block('.snd-page')).toContain('padding: 8px 16px 12px');
  expect(block('.snd-page .snd-wave')).toContain('height: 92px');
  expect(block('.snd-page .snd-tiles')).toContain('repeat(5, minmax(0, 1fr))');
  expect(block('.snd-page .snd-tile')).toContain('cursor: pointer');
  expect(block('.snd-page .snd-tile.on')).toContain('var(--accent)');
  expect(block('.snd-page .snd-drop')).toContain('dashed');
  expect(block('.snd-page .snd-gain input[type="range"]')).toContain('accent-color: var(--accent)');
});

test('窄窗口两栏收成单栏；声音页规则不落在照片 LUT / 云创页的命名空间', () => {
  const text = css();
  expect(text).toMatch(/@media \(max-width:\s*899px\)[\s\S]*?\.snd-cols\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
  const sndSelectors = text.split('\n').filter(line => /^\.snd-/.test(line)).map(line => line.replace(/\s*[,{]\s*$/, ''));
  expect(sndSelectors.length).toBeGreaterThan(25);
  for (const sel of sndSelectors) expect(/\.lut-|\.ss-|\.np3-|\.(lut|np3)-page/.test(sel), sel).toBe(false);
});
