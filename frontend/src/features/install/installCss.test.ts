// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 安装页与弹窗皮肤的 CSS 源码门禁（设计文档 §9）：几何值和「颜色只取 token」
   是行为型测试量不出来的，直接断言 shared.css 源文件。 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test } from 'vitest';

const css = (): string => readFileSync(resolve(process.cwd(), 'src/shared/shared.css'), 'utf8');

/** 「安装页与弹窗皮肤」段：从标记注释到文件末尾。 */
const skin = (): string => {
  const text = css();
  const at = text.indexOf('安装页与弹窗皮肤');
  return at < 0 ? '' : text.slice(at);
};

test('安装页外壳：左步骤、右 282px 面板的两栏网格，内边距同照片 LUT 页', () => {
  const s = skin();
  expect(s).toMatch(/\.install\s*\{[^}]*display:\s*grid/s);
  expect(s).toMatch(/\.install\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\) 282px/s);
  expect(s).toMatch(/\.install\s*\{[^}]*gap:\s*12px/s);
  expect(s).toMatch(/\.install\s*\{[^}]*padding:\s*8px 16px 12px/s);
  // 左列是纵向栅格，步骤卡与高级设置间距 10px（原型 .wl-main）
  expect(s).toMatch(/\.install-main\s*\{[^}]*display:\s*grid/s);
  expect(s).toMatch(/\.install-main\s*\{[^}]*gap:\s*10px/s);
});

test('窄于 900px 变单栏：面板回到文档流，排在步骤之后', () => {
  const s = skin();
  expect(s).toMatch(/@media \(max-width:\s*899px\)\s*\{\s*\.install\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\);?\s*\}/s);
  expect(s).toMatch(/@media \(max-width:\s*899px\)[\s\S]*?\.install \.ap\s*\{[^}]*position:\s*static/s);
});

test('面板吸顶：停在吸顶头部下方，左列比视口高时主按钮仍可见', () => {
  const s = skin();
  expect(s).toMatch(/\.install \.ap\s*\{[^}]*position:\s*sticky/s);
  expect(s).toMatch(/\.install \.ap\s*\{[^}]*top:\s*66px/s);
});

test('安装页与弹窗皮肤只用 token：没有十六进制与 rgb 字面量颜色（阴影除外）', () => {
  const s = skin().replace(/box-shadow:[^;]*;/g, '');
  expect(s.length).toBeGreaterThan(200);
  expect(s).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  expect(s).not.toMatch(/\brgba?\(/);
});

test('右栏面板：卡片底、带圆点的进度列表、琥珀提示、完成横幅、通栏主按钮', () => {
  const s = skin();
  expect(s).toMatch(/\.install \.ap\s*\{[^}]*border:\s*1px solid var\(--hairline\)/s);
  expect(s).toMatch(/\.install \.ap\s*\{[^}]*border-radius:\s*11px/s);
  expect(s).toMatch(/\.install \.ap\s*\{[^}]*padding:\s*12px 14px/s);
  expect(s).toMatch(/\.wl-vs\.cur i\s*\{[^}]*background:\s*var\(--accent\)/s);
  expect(s).toMatch(/\.wl-vs\.done i\s*\{[^}]*background:\s*var\(--ok-soft\)/s);
  expect(s).toMatch(/\.wl-callout\.amber\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
  expect(s).toMatch(/\.wl-ok\s*\{[^}]*background:\s*var\(--ok-soft\)/s);
  expect(s).toMatch(/\.wl-ok\s*\{[^}]*color:\s*var\(--ok\)/s);
  expect(s).toMatch(/\.wl-full\s*\{[^}]*width:\s*100%/s);
  expect(s).toMatch(/\.wl-kv em\s*\{[^}]*color:\s*var\(--ok\)/s);
  expect(s).toMatch(/\.wl-kv em\.warn\s*\{[^}]*color:\s*var\(--accent-text\)/s);
});

test('步骤卡：标题行是折叠按钮、序号圆点三态、收起才显示摘要、状态胶囊三种色调、步骤体缩进到标题下', () => {
  const s = skin();
  expect(s).toMatch(/\.step-h\s*\{[^}]*cursor:\s*pointer/s);
  expect(s).toMatch(/\.step \.num\s*\{[^}]*background:\s*var\(--accent\)/s);
  expect(s).toMatch(/\.step\.locked \.num\s*\{[^}]*background:\s*var\(--elev\)/s);
  expect(s).toMatch(/\.step\.done \.num\s*\{[^}]*background:\s*var\(--ok-soft\)/s);
  expect(s).toMatch(/\.step-s\s*\{[^}]*text-overflow:\s*ellipsis/s);
  expect(s).toMatch(/\.wl-badge\s*\{[^}]*color:\s*var\(--ok\)/s);
  expect(s).toMatch(/\.wl-badge\.warn\s*\{[^}]*color:\s*var\(--accent-text\)/s);
  expect(s).toMatch(/\.wl-badge\.busy\s*\{[^}]*color:\s*var\(--ink-2\)/s);
  expect(s).toMatch(/\.step-b\s*\{[^}]*padding:\s*0 14px 12px 48px/s);
  expect(s).toMatch(/@media \(max-width:\s*899px\)[\s\S]*?\.step-b\s*\{[^}]*padding-left:\s*14px/s);
});

test('存储卡磁贴与状态说明：选中琥珀描边，说明块中性 / 琥珀两种底', () => {
  const s = skin();
  expect(s).toMatch(/\.wl-dtile\.on\s*\{[^}]*border-color:\s*var\(--accent\)/s);
  expect(s).toMatch(/\.wl-dtile\.on\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
  expect(s).toMatch(/\.step-b \.verdict\s*\{[^}]*background:\s*var\(--elev\)/s);
  expect(s).toMatch(/\.step-b \.verdict\.amber,\s*\n\.step-b \.verdict\.warn\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
});

test('选择功能：分段开关轨道底、说明面板琥珀左边线；旧的全选行样式已退役', () => {
  const s = skin();
  expect(s).toMatch(/\.wl-seg\s*\{[^}]*background:\s*var\(--elev\)/s);
  // 2026-12-25 滑动选中：底色挪到 .seg-thumb 滑块层，切档时滑过去，.seg.on 只留字重
  expect(s).toMatch(/\.wl-seg \.seg\.on\s*\{[^}]*background:\s*none/s);
  expect(s).toMatch(/\.wl-desc\s*\{[^}]*border-left:\s*3px solid var\(--accent\)/s);
  expect(s).toMatch(/\.wl-fchip\.on\s*\{[^}]*border-color:\s*var\(--accent\)/s);
  expect(s).not.toContain('.feat-desc');
});

test('设置窗口：570px 窄版弹窗（边框算进宽度）、70px 标签列的表单网格、30×18 开关', () => {
  const s = skin();
  expect(s).toMatch(/\.modal-content\.wl-dlg\s*\{[^}]*box-sizing:\s*border-box/s);
  expect(s).toMatch(/\.modal-content\.wl-dlg\s*\{[^}]*width:\s*min\(570px,\s*100%\)/s);
  expect(s).toMatch(/\.wl-form\s*\{[^}]*grid-template-columns:\s*70px minmax\(0, 1fr\)/s);
  expect(s).toMatch(/\.wl-form\s*\{[^}]*gap:\s*12px 10px/s);
  expect(s).toMatch(/\.wl-tgl input\s*\{[^}]*width:\s*30px;[^}]*height:\s*18px/s);
});

test('版本选择弹窗：分组标题与版本行有皮（只换皮，结构不动）', () => {
  const s = skin();
  expect(s).toMatch(/\.wl-vers \.vitem\s*\{[^}]*border:\s*1px solid var\(--hairline\)/s);
  expect(s).toMatch(/\.wl-vers \.vitem\.on\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
  expect(s).toMatch(/\.wl-vers \.vgroup\s*\{[^}]*font-weight:\s*600/s);
});
