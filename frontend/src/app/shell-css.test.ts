// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// 视觉对齐第一步的 CSS 原文门禁：直接断言 tokens.css / shared.css 源文件里的
// 样张值与退化写法，防视觉回归漏过行为型测试（设计文档 §验收）。
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test } from 'vitest';

// vitest 的 jsdom 环境下 import.meta.url 非 file://，用 cwd（恒为 frontend/）拼路径。
const tokensCss = (): string => readFileSync(resolve(process.cwd(), 'src/app/tokens.css'), 'utf8');
const sharedCss = (): string => readFileSync(resolve(process.cwd(), 'src/shared/shared.css'), 'utf8');

test('tokens.css 三态齐全的玻璃/琥珀/ok token', () => {
  const css = tokensCss();
  for (const v of [
    '--glass: rgba(255, 255, 255, 0.72)',
    '--glass-modal: rgba(250, 250, 252, 0.78)',
    '--glass-hairline: rgba(0, 0, 0, 0.08)',
    '--amber-press: #e2a21f',
    '--ok: #2aa25f',
    '--pv-ink: #ececee',
    '--pv-sub: #9c9ca2',
  ]) expect(css).toContain(v);
  // 深色值在两个深色块都出现：整个文件至少出现两次
  for (const v of [
    '--glass: rgba(28, 28, 30, 0.72)',
    '--glass-modal: rgba(36, 36, 39, 0.72)',
    '--glass-hairline: rgba(255, 255, 255, 0.10)',
    '--amber-press: #f5b83d',
    '--ok: #3ccf7a',
  ]) expect(css.split(v).length - 1).toBeGreaterThanOrEqual(2);
});

test('玻璃只在 @supports 内启用，默认实底退化', () => {
  const css = sharedCss();
  expect(css).toMatch(/@supports \(\(backdrop-filter:\s*blur\(1px\)\) or \(-webkit-backdrop-filter/);
  // 退化底：玻璃栏默认背景是 var(--panel)，玻璃底在 @supports 块内
  expect(css).toMatch(/\.tabs\s*\{[^}]*background:\s*var\(--panel\)/s);
});

test('Modal 玻璃：radius 18 + glass-modal + 双前缀 + @supports 实底退化', () => {
  const css = sharedCss();
  expect(css).toContain('.modal-content');
  expect(css).toMatch(/\.modal-content\s*\{[^}]*border-radius:\s*18px/s);
  // 默认实底（panel），玻璃底只在 @supports 内
  expect(css).toMatch(/\.modal-content\s*\{[^}]*background:\s*var\(--panel\)/s);
  expect(css).toMatch(/\.modal-content\s*\{[^}]*background:\s*var\(--glass-modal\)/s);
  expect(css).toMatch(/-webkit-backdrop-filter:\s*blur\(24px\)\s*saturate\(1\.4\)/);
  expect(css).toMatch(/\.modal-overlay\s*\{[^}]*rgba\(10, 10, 12, 0\.45\)/s);
});

test('LUT 布局 CSS：899px 断点 + sticky 玻璃写入条', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-cols\s*\{[^}]*grid-template-columns:\s*5fr\s+6fr/s);
  expect(css).toMatch(/@media \(max-width:\s*899px\)[\s\S]*\.lut-cols\s*\{[^}]*grid-template-columns:\s*1fr/);
  expect(css).toMatch(/\.build-bar\s*\{[^}]*position:\s*sticky/s);
  // 写入条退化底与玻璃底分层（与头部同一 @supports 块结构）
  expect(css).toMatch(/\.lut-page \.build-bar\s*\{[^}]*background:\s*var\(--panel\)/s);
});

test('LUT 左栏皮肤：面板/预设行/主按钮/工具类', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.panel\s*\{[^}]*border-radius:\s*11px/s);
  expect(css).toMatch(/\.lut-page \.lp\.on\s*\{[^}]*border-color:\s*var\(--accent\)/s);
  expect(css).toMatch(/\.lut-page \.lp\.on\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
  expect(css).toMatch(/\.lut-page \.go\s*\{[^}]*background:\s*var\(--accent\)/s);
  expect(css).toMatch(/\.lut-page \.go:hover\s*\{[^}]*background:\s*var\(--amber-press\)/s);
  // 冻结类原文仍在：云创页复用的 .slot-cell 与全局 .btn 不被误改
  expect(css).toMatch(/\.btn\s*\{[^}]*height:\s*34px/s);
  expect(css).toContain('.slot-cell.filled');
});

test('槽位瓷片 CSS：radius 8 + 填充琥珀 + 旧类原文保留', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.stile\s*\{[^}]*border-radius:\s*8px/s);
  expect(css).toMatch(/\.stile\.filled\s*\{[^}]*border-color:\s*var\(--accent\)/s);
  expect(css).toMatch(/\.stile\.filled\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
  // 云创页独占的旧规则逐字还在
  expect(css).toMatch(/\.slots-grid\s*\{[^}]*minmax\(88px/s);
  expect(css).toContain('.slot-cell.filled');
});

test('pv 皮肤作用域与固定色', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.panel\.pv\s*\{[^}]*background:\s*var\(--pv-bg\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv\s*\{[^}]*border-color:\s*var\(--pv-line\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.th\.on\s*\{[^}]*outline[^}]*var\(--accent\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.cmp-handle\s*\{/s);
});

test('LUT 布局对齐：blk-head 统计头、写入条统计、pv 名签化 select', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.blk-head\s*\{[^}]*justify-content:\s*space-between/s);
  expect(css).toMatch(/\.lut-page \.blk-head \.t\s*\{/s);
  expect(css).toMatch(/\.lut-page \.blk-head \.stat\s*\{/s);
  expect(css).toMatch(/\.lut-page \.build-bar \.bar-stat\s*\{/s);
  // pv 头部下拉名签化：透明底（样张右侧名签观感，功能保留）
  expect(css).toMatch(/\.lut-page \.panel\.pv \.sel\s*\{[^}]*background:\s*transparent/s);
});
