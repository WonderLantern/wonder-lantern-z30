// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
    '--ok-soft: rgba(42, 162, 95, 0.12)',
    '--bad: #e05252',
    '--focus: #3d7dc8',
    '--pv-ink: #ececee',
    '--pv-sub: #9c9ca2',
    // 动效 token（2026-12-25 动效轮）：只放浅色 :root，深色块继承
    '--dur-fast: 120ms',
    '--dur-med: 180ms',
    '--ease-out: cubic-bezier(0.2, 0.7, 0.3, 1)',
  ]) expect(css).toContain(v);
  // 深色值在两个深色块都出现：整个文件至少出现两次
  for (const v of [
    '--glass: rgba(28, 28, 30, 0.72)',
    '--glass-modal: rgba(36, 36, 39, 0.72)',
    '--glass-hairline: rgba(255, 255, 255, 0.10)',
    '--amber-press: #f5b83d',
    '--ok: #3ccf7a',
    '--ok-soft: rgba(60, 207, 122, 0.16)',
    '--bad: #ff7b7b',
    '--focus: #6aa9e9',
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
  // 弹窗要盖住 sticky 头部：.tabs 是 z-index:5，遮罩与内容都要在其上
  expect(css).toMatch(/\.modal-overlay\s*\{[^}]*z-index:\s*20/s);
  expect(css).toMatch(/\.modal-content\s*\{[^}]*z-index:\s*20/s);
  // 入场动画（2026-12-25 动效轮）：Radix data-state 钩子；content 的居中定位靠
  // transform，keyframes 必须把 translate(-50%,-50%) 带上，否则动画期间跑位
  expect(css).toMatch(/\.modal-overlay\[data-state='open'\]\s*\{[^}]*animation:\s*modal-overlay-in/s);
  expect(css).toMatch(/\.modal-content\[data-state='open'\]\s*\{[^}]*animation:\s*modal-content-in/s);
  expect(css).toMatch(/@keyframes modal-content-in\s*\{[^}]*translate\(-50%,\s*-50%\)/s);
});

test('交互反馈层（2026-12-25 动效轮）：按钮 hover/按压、瓦片悬浮描边、页面入场、checkbox 自绘', () => {
  const css = sharedCss();
  // .btn：悬浮沿 hairline 灰阶（浅色变深/深色变亮）+ 按压轻缩；过渡时长走动效 token
  expect(css).toMatch(/\.btn\s*\{[^}]*transition:[^}]*var\(--dur-fast\)/s);
  expect(css).toMatch(/\.btn:hover:not\(:disabled\)\s*\{[^}]*background:\s*var\(--hairline\)/s);
  expect(css).toMatch(/\.btn:active:not\(:disabled\)\s*\{[^}]*transform:\s*scale\(0\.98\)/s);
  // 主按钮/链接按钮的 hover 全局化（原安装页限定版已删）
  expect(css).toMatch(/\.btn\.pri:hover:not\(:disabled\)\s*\{[^}]*background:\s*var\(--amber-press\)/s);
  expect(css).toMatch(/\.btn\.link:hover:not\(:disabled\)\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
  expect(css).not.toContain('.install .ap .btn.pri:hover');
  // 档位悬浮字色加深；pv 深色卡内走 pv 皮肤（白系）
  expect(css).toMatch(/\.seg:hover\s*\{[^}]*color:\s*var\(--ink\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.seg:hover\s*\{[^}]*color:\s*var\(--pv-ink\)/s);
  // 瓦片悬浮描边：未选中未聚焦未已写入才生效（:not 顺序无关，不覆盖琥珀/绿/蓝描边）
  expect(css).toMatch(/\.lut-page \.lut-tile:not\(\.on\):not\(\.lut-focus\):not\(\.written\):hover \.lut-th\s*\{[^}]*border-color:\s*var\(--ink-3\)/s);
  // 页面切换入场：display 切换重启动画
  expect(css).toMatch(/\.page-slot:not\(\[hidden\]\)\s*\{[^}]*animation:\s*page-in/s);
  // 滑动选中层（2026-12-25）：页签胶囊与档位底色都在滑块层上滑动；按钮自身透明
  expect(css).toMatch(/\.tab-thumb\s*\{[^}]*background:\s*var\(--elev\)/s);
  expect(css).toMatch(/\.tab-thumb\s*\{[^}]*transition:\s*transform/s);
  expect(css).toMatch(/\.tab\.on\s*\{[^}]*background:\s*none/s);
  expect(css).toMatch(/\.wl-seg \.seg\.on\s*\{[^}]*background:\s*none/s);
  expect(css).toMatch(/\.wl-seg\s*\{[^}]*position:\s*relative/s);
  // checkbox 自绘：全局皮肤 + 琥珀勾号（背景 SVG，不占伪元素避开 .wl-tgl 开关）
  expect(css).toMatch(/input\[type='checkbox'\]\s*\{[^}]*appearance:\s*none/s);
  expect(css).toMatch(/input\[type='checkbox'\]:checked\s*\{[^}]*background:\s*var\(--accent\)/s);
  expect(css).toMatch(/input\[type='checkbox'\]:checked\s*\{[^}]*data:image\/svg\+xml/s);
  // 主题切换短过渡铺在最外层（tokens.css 的 body），不全局铺
  expect(tokensCss()).toMatch(/body\s*\{[^}]*transition:\s*background-color\s*var\(--dur-med\)/s);
});

test('排版基线（主题样张 body/.app）：body 无外边距 + 系统字体栈，应用 13.5px/1.5', () => {
  // 样张：body margin 0、系统字体栈；.app font-size 13.5px。缺了它们，窗口四周会露出
  // 浏览器默认的 8px 白边，按钮与输入框落到浏览器默认的 16px 字。
  const tokens = tokensCss();
  expect(tokens).toMatch(/\bbody\s*\{[^}]*margin:\s*0/s);
  expect(tokens).toMatch(/\bbody\s*\{[^}]*font:\s*14px\/1\.5 -apple-system/s);
  expect(tokens).toContain('"Segoe UI"');
  expect(tokens).toContain('"PingFang SC"');
  expect(tokens).toContain('"Microsoft YaHei UI"');
  const css = sharedCss();
  expect(css).toMatch(/\n\.app\s*\{[^}]*font-size:\s*13\.5px/s);
  expect(css).toMatch(/\n\.app\s*\{[^}]*line-height:\s*1\.5/s);
});

test('LUT 布局 CSS：右栏自适应轨（下限 384、上限 50% 窗宽保底 552）+ 中间分隔拖把轨 + 两卡随窗口扩高 + 899px 断点', () => {
  const css = sharedCss();
  // 预览轨不再是定值 366px（目检反馈：预览偏窄）——默认窗取 40%（≈421px，比例 ≈1.47:1），
  // 窄窗不小于 384px，宽窗封顶 552px（全屏下高度配额允许的 3:2 极限宽 + 卡内边距）；
  // 2026-12-25 起可拖：--pv-w 由 useSplitDrag 钉住像素值，未拖时走 min(40%, 552px) 默认；
  // 2026-12-25 用户裁定上限随窗口走：max(552px, 50%)，至少能拖到程序窗口一半宽
  expect(css).toMatch(/\.lut-cols\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\) 12px clamp\(384px, var\(--pv-w, min\(40%, 552px\)\), max\(552px, 50%\)\)/s);
  // 分隔拖把：悬停显淡色、窄窗单栏隐藏
  expect(css).toMatch(/\.lut-cols \.col-drag\s*\{[^}]*cursor:\s*col-resize/s);
  expect(css).toMatch(/\.lut-cols \.col-drag:hover\s*\{[^}]*background:\s*var\(--accent-soft\)/s);
  // 把手短竖线（2026-12-25 用户裁定）：中央 2×32 圆角常驻（边框色，安静可见），
  // 悬停/键盘聚焦变 accent——平时就能看出「这是个可拖的控件」，不加 title
  expect(css).toMatch(/\.lut-cols \.col-drag::before \{ content: ''; width: 2px; height: 32px; border-radius: 1px; background: var\(--hairline\);/);
  expect(css).toMatch(/\.lut-cols \.col-drag:focus-visible::before \{ background: var\(--accent\); \}/);
  expect(css).toMatch(/\.np3-cols \.col-drag,\s*\n\s*\.lut-cols \.col-drag \{ display: none; \}/);
  // 高度跟随窗口：.lut-page 是纵向弹性容器，.lut-cols 必须吃掉剩余高度（够则扩、紧则缩）
  expect(css).toMatch(/\.lut-cols\s*\{[^}]*flex:\s*1 1 auto/s);
  // 两卡等高：网格取默认 stretch，.lut-cols 不许再写 align-items: start
  //（那会让选 LUT 卡只包住自身内容，比预览卡矮一大截）
  expect(css).not.toMatch(/\.lut-cols\s*\{[^}]*align-items:\s*start/s);
  // 选 LUT 卡是纵向弹性容器：头行 / 缩略图区（吃掉剩余高度）/ 脚注
  expect(css).toMatch(/\.lut-page \.panel\.lut-pick\s*\{[^}]*flex-direction:\s*column/s);
  // 预览卡同样是纵向弹性容器：头行 / 帧居中区 / 元信息行 / 说明
  expect(css).toMatch(/\.lut-page \.panel\.pv\s*\{[^}]*flex-direction:\s*column/s);
  // 帧居中区吃掉卡内剩余高度：窗口拉高时帧上下的空当均匀分布（3:2 位图不变形体）。
  // flex-basis 必须是定值 200px 而非 auto——auto 的 min-content 会继承帧按宽度推出的
  // 3:2 高度（~260px），.lut-cols 就永远缩不进默认窗口（目检修复轮实测）
  expect(css).toMatch(/\.lut-page \.pv-cwrap\s*\{[^}]*flex:\s*1 1 200px/s);
  expect(css).toMatch(/\.lut-page \.pv-cwrap\s*\{[^}]*min-height:\s*0/s);
  expect(css).toMatch(/\.lut-page \.pv-cwrap\s*\{[^}]*align-items:\s*center/s);
  expect(css).toMatch(/\.lut-page \.pv-cwrap \.cmp,\s*\n\.lut-page \.pv-cwrap \.pv-frame\s*\{[^}]*max-height:\s*100cqh/s);
  expect(css).toMatch(/\.lut-page \.lut-scrollwrap\s*\{[^}]*position:\s*relative/s);
  // 滚动容器绝对定位撑满外层：不参与卡片自身的高度计算，卡片高度由预览卡决定
  expect(css).toMatch(/\.lut-page \.lut-scroll\s*\{[^}]*position:\s*absolute/s);
  expect(css).toMatch(/\.lut-page \.lut-scroll\s*\{[^}]*inset:\s*-2px/s);
  expect(css).toMatch(/@media \(max-width:\s*899px\)\s*\{\s*\.lut-cols\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\);?\s*\}/s);
  // 单栏时没有预览卡定高，缩略图区给定高度（原型 .wl-grid 的 max-height 300px）
  expect(css).toMatch(/@media \(max-width:\s*899px\)[\s\S]*?\.lut-page \.lut-scrollwrap\s*\{[^}]*height:\s*300px/s);
  // 单栏也没有「随窗口扩高」的容器——帧居中区回到内容高（帧保持完整 3:2 高度）
  expect(css).toMatch(/@media \(max-width:\s*899px\)[\s\S]*?\.lut-page \.pv-cwrap\s*\{[^}]*flex:\s*none/s);
});

test('缩略图区 CSS：无滚动条 + 渐隐提示 + 瓦片不横向溢出', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.lut-scroll\s*\{[^}]*overflow-y:\s*auto/s);
  expect(css).toMatch(/\.lut-page \.lut-scroll\s*\{[^}]*overflow-x:\s*hidden/s);
  // 滚动条隐藏（Chromium 121+ 的标准属性 + 旧 WebKit 伪元素），滚轮与键盘仍可滚
  expect(css).toMatch(/\.lut-page \.lut-scroll\s*\{[^}]*scrollbar-width:\s*none/s);
  expect(css).toMatch(/\.lut-page \.lut-scroll::-webkit-scrollbar\s*\{[^}]*display:\s*none/s);
  // 渐隐层：不拦截指针；只在对应方向还有未显示内容时出现；颜色收到卡片底。
  // 目检五轮：层外扩 -2px 对齐 .lut-scroll 的 inset（否则衔接处露 1–2px 缝），
  // 高度收到 28px，出现/消失带 .18s 透明度过渡；渐变两端留全透明/全实底
  // 持平段，斜坡不顶到层边缘（视觉更柔和）
  expect(css).toMatch(/\.lut-page \.lut-fade\s*\{[^}]*pointer-events:\s*none/s);
  expect(css).toMatch(/\.lut-page \.lut-scrollwrap\[data-more-bottom='1'\]\s*>\s*\.lut-fade\.b\s*\{[^}]*opacity:\s*1/s);
  expect(css).toMatch(/\.lut-page \.lut-scrollwrap\[data-more-top='1'\]\s*>\s*\.lut-fade\.t\s*\{[^}]*opacity:\s*1/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\s*\{[^}]*height:\s*28px/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\s*\{[^}]*left:\s*-2px/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\s*\{[^}]*right:\s*-2px/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\s*\{[^}]*transition:\s*opacity\s*\.18s/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\.t\s*\{[^}]*top:\s*-2px/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\.t\s*\{[^}]*linear-gradient\(var\(--panel\) 25%,\s*transparent 90%\)/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\.b\s*\{[^}]*bottom:\s*-2px/s);
  expect(css).toMatch(/\.lut-page \.lut-fade\.b\s*\{[^}]*linear-gradient\(transparent 10%,\s*var\(--panel\) 75%\)/s);
  // 轨道 auto-fill（最小 105px）：瓦片宽度封顶在默认窗口 5 列的 ~112px，窗口再宽
  // 只加列数不再放大单格（全屏 ~260px 的大瓦片用不上）；缩略图边框算进宽度——
  // 前端没有全局 box-sizing reset，content-box 下 width:100% + 2px 边框会让每格
  // 向右溢出 4px（横向滚动条的来源）
  expect(css).toMatch(/\.lut-page \.lut-grid\s*\{[^}]*repeat\(auto-fill,\s*minmax\(105px,\s*1fr\)\)/s);
  expect(css).toMatch(/\.lut-page \.lut-th\s*\{[^}]*box-sizing:\s*border-box/s);
  expect(css).toMatch(/\.lut-page \.lut-th\s*\{[^}]*border:\s*2px solid transparent/s);
});

test('卡片头行 CSS：标题 14px、切换按钮带轨道底、搜索框靠右', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.lut-ch\s*\{[^}]*display:\s*flex/s);
  expect(css).toMatch(/\.lut-page \.lut-ch b\s*\{[^}]*font-size:\s*14px/s);
  // 原型 .wl-seg：轨道底 + 发丝线。seg 同时给弹窗里的强度行用（portal 到 body，
  // 不在 .lut-page 作用域内）。2026-12-25 滑动选中：底色/阴影挪到 .seg-thumb 滑块层，
  // .seg.on 只留字重——切档时滑块 180ms 滑到新选中项
  expect(css).toMatch(/\.lut-page \.seg-row,\s*\n\.pv-srow \.seg-row\s*\{[^}]*background:\s*var\(--elev\)/s);
  expect(css).toMatch(/\.lut-page \.seg-row,\s*\n\.pv-srow \.seg-row\s*\{[^}]*border:\s*1px solid var\(--hairline\)/s);
  expect(css).toMatch(/\.lut-page \.seg,\s*\n\.pv-srow \.seg\s*\{/s);
  expect(css).toMatch(/\.seg-thumb\s*\{[^}]*background:\s*var\(--panel\)/s);
  expect(css).toMatch(/\.seg-thumb\s*\{[^}]*box-shadow:/s);
  expect(css).toMatch(/\.seg-thumb\s*\{[^}]*transition:\s*transform/s);
  expect(css).toMatch(/\.lut-page \.seg\.on,\s*\n\.pv-srow \.seg\.on\s*\{[^}]*background:\s*none/s);
  // 搜索框靠头行右端，宽度算进边框
  expect(css).toMatch(/\.lut-page \.lut-search\s*\{[^}]*margin-left:\s*auto/s);
  expect(css).toMatch(/\.lut-page \.lut-search\s*\{[^}]*box-sizing:\s*border-box/s);
});

test('LUT 左栏皮肤：面板/缩略图瓦片选中态/主按钮/工具类', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.panel\s*\{[^}]*border-radius:\s*11px/s);
  // 缩略图瓦片选中态：3:2 底板 + 2px 边框（原型 .wl-tile/.wl-th 值）
  expect(css).toMatch(/\.lut-page \.lut-th\s*\{[^}]*aspect-ratio:\s*3\s*\/\s*2/s);
  expect(css).toMatch(/\.lut-page \.lut-tile\.on \.lut-th\s*\{[^}]*border-color:\s*var\(--accent\)/s);
  // 已写入瓦片 = 绿描边（--ok-tag，与右上角「已写入」tag 同色）
  expect(css).toMatch(/\.lut-page \.lut-tile\.written \.lut-th\s*\{[^}]*border-color:\s*var\(--ok-tag\)/s);
  // 右键预览焦点 = 蓝色描边，优先级最高（2026-12-28 用户裁定：覆盖勾选琥珀与已写入绿）
  expect(css).toMatch(/\.lut-page \.lut-tile\.lut-focus \.lut-th\s*\{[^}]*border-color:\s*var\(--focus\)/s);
  expect(css).toMatch(/\.lut-page \.go\s*\{[^}]*background:\s*var\(--accent\)/s);
  expect(css).toMatch(/\.lut-page \.go:hover\s*\{[^}]*background:\s*var\(--amber-press\)/s);
  // 云创页的旧槽位网格规则已随其重构退役（全局 .btn 不被误改）
  expect(css).toMatch(/\.btn\s*\{[^}]*height:\s*34px/s);
  expect(css).not.toContain('.slot-cell');
});

test('槽位架 CSS：2 行 × 8 + 新写入琥珀描边 + 空槽虚线 + 状态标签', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.ss-rack\s*\{[^}]*grid-template-columns:\s*repeat\(8,\s*minmax\(0, 1fr\)\)/s);
  expect(css).toMatch(/\.lut-page \.ss-th\s*\{[^}]*aspect-ratio:\s*3\s*\/\s*2/s);
  expect(css).toMatch(/\.lut-page \.ss-th\s*\{[^}]*box-sizing:\s*border-box/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\.new \.ss-th\s*\{[^}]*inset 0 0 0 2px var\(--accent\)/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\.empty \.ss-th\s*\{[^}]*dashed/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\.new \.ss-stt\s*\{[^}]*background:\s*var\(--accent\)/s);
  // 名称行截断；旧的单行 16 列槽位条退役
  expect(css).toMatch(/\.lut-page \.ss-name\s*\{[^}]*text-overflow:\s*ellipsis/s);
  // 目检三轮：全屏时格子封顶 150px 宽（3:2 高 ~100px），架子不再随窗口变高
  expect(css).toMatch(/\.lut-page \.ss-rack\s*\{[^}]*justify-items:\s*center/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\s*\{[^}]*width:\s*100%/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\s*\{[^}]*max-width:\s*150px/s);
  // 目检五轮：空格/卡上格不可点（cursor 回 default），只有黄格可抓取（grab）；
  // 拖拽中半透明、落点高亮（琥珀内描边 + accent-soft 底）
  expect(css).toMatch(/\.lut-page \.ss-cell\s*\{[^}]*cursor:\s*default/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\.new\s*\{[^}]*cursor:\s*grab/s);
  // 终审 Minor 2：cube 静态黄格不显示抓取光标
  expect(css).toMatch(/\.lut-page \.ss-cell\.new\.inert\s*\{[^}]*cursor:\s*default/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\.dragging\s*\{[^}]*opacity:\s*0\.55/s);
  expect(css).toMatch(/\.lut-page \.ss-cell\.drop-ok \.ss-th\s*\{[^}]*var\(--accent-soft\)/s);
  // cap 行新增控件：自动补位勾选标签（inline-flex 对齐）；勾选框皮肤全局自绘
  expect(css).toMatch(/\.lut-page \.ss-auto\s*\{[^}]*align-items:\s*center/s);
  expect(css).not.toMatch(/accent-color:/);
  expect(css).not.toContain('.slotstrip');
  // 云创页独占的旧规则也已退役
  expect(css).not.toContain('.slots-grid');
  expect(css).not.toContain('.slot-cell');
});

test('预览帧 CSS：帧随照片比例（--photo-r，缺省 3:2）+ 画布填满并等比收纳（不按位图固有尺寸撑破卡片）', () => {
  const css = sharedCss();
  // 2026-12-25 用户反馈竖屏照片被锁死在横屏 3:2 框：比例改为变量跟随照片位图，
  // 无照片时回落 3/2（默认模拟图即 3:2，行为不变）
  expect(css).toMatch(/\.cmp,\s*\n\.pv-frame\s*\{[^}]*aspect-ratio:\s*var\(--photo-r, 3 \/ 2\)/s);
  expect(css).toMatch(/\.cmp,\s*\n\.pv-frame\s*\{[^}]*overflow:\s*hidden/s);
  expect(css).toMatch(/\.cmp-left,\s*\n\.cmp-right\s*\{[^}]*position:\s*absolute/s);
  expect(css).toMatch(/\.cmp-left canvas,\s*\n\.cmp-right canvas,\s*\n\.pv-frame > canvas\s*\{[^}]*object-fit:\s*contain/s);
  // 帧尺寸 = 可用宽与「可用高 × 照片比例」取小（cqw/cqh 相对 .pv-cwrap size 容器）：
  // 竖屏照高度吃满、宽度按比例收窄居中；横屏照与 3:2 模拟图行为不变（且矮窗口下
  // 原来的 max-height 比例漂移消失）
  expect(css).toMatch(/\.np3-page \.pv-cwrap,\s*\n\.lut-page \.pv-cwrap\s*\{[^}]*container-type:\s*size/s);
  expect(css).toMatch(/\.np3-page \.pv-cwrap \.cmp,\s*\n\.np3-page \.pv-cwrap \.pv-frame,\s*\n\.lut-page \.pv-cwrap \.cmp,\s*\n\.lut-page \.pv-cwrap \.pv-frame\s*\{\s*width:\s*min\(100cqw, calc\(100cqh \* var\(--photo-r, 1\.5\)\)\);\s*max-height:\s*100cqh;\s*margin-inline:\s*auto;\s*\}/);
  // 放大弹窗（block 流，无 size 容器）：同一公式用 86vh-140px（与 wide 宽度公式同源）
  expect(css).toMatch(/\.modal-content \.cmp,\s*\n\.modal-content \.pv-frame\s*\{\s*width:\s*min\(100%, calc\(\(86vh - 140px\) \* var\(--photo-r, 1\.5\)\)\);\s*margin-inline:\s*auto;\s*\}/);
  // 翻页统计：等宽数字（当前序号 / 总数随翻看跳宽不抖动）
  expect(css).toMatch(/\.modal-head \.pv-page\s*\{[^}]*font-variant-numeric:\s*tabular-nums/s);
  // 窄窗单栏：cwrap 退回普通容器（size containment 会把 auto 高塌 0），帧宽用视口高换算
  expect(css).toMatch(/\.np3-page \.pv-cwrap,\s*\n\s*\.lut-page \.pv-cwrap\s*\{\s*container-type:\s*normal;\s*flex:\s*none;\s*\}/);
  expect(css).toMatch(/\.np3-page \.pv-cwrap \.cmp,\s*\n\s*\.np3-page \.pv-cwrap \.pv-frame,\s*\n\s*\.lut-page \.pv-cwrap \.cmp,\s*\n\s*\.lut-page \.pv-cwrap \.pv-frame\s*\{\s*width:\s*min\(100%, calc\(72vh \* var\(--photo-r, 1\.5\)\)\);\s*max-height:\s*none;\s*\}/);
  // 对比角标是 DOM 胶囊（画布内绘制的标签在卡片尺寸下只有 ~7.5px），不拦截指针
  expect(css).toMatch(/\.cmp-tag\s*\{[^}]*pointer-events:\s*none/s);
  expect(css).toMatch(/\.cmp-tag\.l\s*\{[^}]*left:\s*8px/s);
  expect(css).toMatch(/\.cmp-tag\.r\s*\{[^}]*right:\s*8px/s);
});

test('样图缩略图条 CSS：统一小框居中裁切，当前来源 accent 描边高亮（2026-12-25 用户裁定贴底部功能区）', () => {
  const css = sharedCss();
  // 条本身：横向排列、与帧区留出间距
  expect(css).toMatch(/\.pv-thumbs\s*\{[^}]*display:\s*flex/s);
  expect(css).toMatch(/\.pv-thumbs\s*\{[^}]*margin:\s*10px 0 0/s);
  // 枚：统一小框 + 圆角裁切 + <img> cover（四张比例不同也整齐）
  expect(css).toMatch(/\.pv-thumb\s*\{[^}]*width:\s*44px[^}]*height:\s*30px/s);
  expect(css).toMatch(/\.pv-thumb\s*\{[^}]*overflow:\s*hidden/s);
  expect(css).toMatch(/\.pv-thumb img\s*\{[^}]*object-fit:\s*cover/s);
  // 选中态：accent 描边、不透明度回升；未选中弱化
  expect(css).toMatch(/\.pv-thumb\.on\s*\{[^}]*opacity:\s*1/s);
  expect(css).toMatch(/\.pv-thumb\.on\s*\{[^}]*border-color:\s*var\(--accent\)/s);
  expect(css).toMatch(/\.pv-thumb\s*\{[^}]*opacity:\s*\.75/s);
});

test('pv 皮肤作用域与固定色', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.lut-page \.panel\.pv\s*\{[^}]*background:\s*var\(--pv-bg\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv\s*\{[^}]*border-color:\s*var\(--pv-line\)/s);
  // 预览卡头行与元信息行走 pv 深色皮肤，弹窗（body 层）走全局规则
  expect(css).toMatch(/\.lut-page \.panel\.pv \.lut-ch b\s*\{[^}]*color:\s*var\(--pv-ink\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.lut-ch \.note\s*\{[^}]*color:\s*var\(--pv-sub\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.pv-pmeta\s*\{[^}]*color:\s*var\(--pv-sub\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.faint\s*\{[^}]*color:\s*var\(--pv-sub\)/s);
  // 「换照片」是元信息行里的文字链接（原型 .wl-pmeta span），不是一整行按钮
  expect(css).toMatch(/\n\.pv-own\s*\{[^}]*background:\s*none/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.pv-own\s*\{[^}]*color:\s*var\(--pv-sub\)/s);
  // 预览卡头行是卡片头（.lut-ch），不再是没有任何布局规则的裸 <h2>
  expect(css).not.toMatch(/\.panel\.pv h2/);
  // 元信息行：原型 .wl-pmeta（基线对齐）；滤镜名只在图上角标，底行不重复
  expect(css).toMatch(/\.pv-pmeta\s*\{[^}]*display:\s*flex/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.cmp-handle\s*\{/s);
});

test('LUT 布局对齐：写入卡、弹窗主按钮；旧版页面的作用域死规则已清', () => {
  const css = sharedCss();
  // 写入卡：sticky 底栏退役，改为槽位架所在的独立卡片（纵向弹性容器）
  expect(css).toMatch(/\.lut-page \.lut-target\s*\{[^}]*flex-direction:\s*column/s);
  expect(css).toMatch(/\.lut-page \.lut-target-row\s*\{/s);
  expect(css).toMatch(/\.lut-page \.lut-path\s*\{[^}]*ui-monospace/s);
  // 弹窗主按钮：强调底色（.btn.pri，LutZoomModal 用）
  expect(css).toMatch(/\.btn\.pri\s*\{[^}]*background:\s*var\(--accent\)/s);
});

test('危险按钮与删除确认弹窗：颜色取 token', () => {
  const css = sharedCss();
  expect(css).toMatch(/\.btn\.danger\s*\{[^}]*background:\s*var\(--bad\)[^}]*color:\s*var\(--accent-ink\)/s);
  expect(css).toMatch(/\.btn\.danger:hover:not\(:disabled\)\s*\{/);
  expect(css).toMatch(/\.del-body\s*\{[^}]*font-size:\s*13px/s);
  expect(css).toMatch(/\.wl-foot\s*\{[^}]*gap:\s*8px/s);
});

test('目检三轮 CSS：弹窗随视口加宽、强度行、按钮内联布局（图标与文本同行）', () => {
  const css = sharedCss();
  // 弹窗随视口加宽（.modal-content.wide，LutZoomModal 用）：上限 920px，
  // 小窗时受高度约束 —— 宽 ≤ (86vh − 140px) × 1.5，保证 3:2 帧加头尾行不超高
  expect(css).toMatch(/\.modal-content\.wide\s*\{[^}]*width:\s*min\(920px,\s*92vw,\s*calc\(\(86vh\s*-\s*140px\)\s*\*\s*1\.5\)\)/s);
  expect(css).toMatch(/\.modal-content\.wide\s*\{[^}]*max-height:\s*86vh/s);
  // 强度行：全局作用域（弹窗 portal 到 body），标签 600 字重
  expect(css).toMatch(/\.pv-srow\s*\{[^}]*display:\s*flex/s);
  expect(css).toMatch(/\.pv-srow \.lbl\s*\{[^}]*font-weight:\s*600/s);
  // 按钮改内联弹性布局：放大镜图标与文本同行居中，不再依赖基线对齐
  expect(css).toMatch(/\.btn\s*\{[^}]*display:\s*inline-flex/s);
  expect(css).toMatch(/\.btn\s*\{[^}]*align-items:\s*center/s);
  expect(css).toMatch(/\.btn\s*\{[^}]*gap:\s*6px/s);
  // pv 深色皮肤下的强度行：轨道与选中段用半透明白，不刺眼
  expect(css).toMatch(/\.lut-page \.panel\.pv \.seg-row\s*\{[^}]*background:\s*rgba\(255, 255, 255, 0\.08\)/s);
  expect(css).toMatch(/\.lut-page \.panel\.pv \.seg\.on\s*\{[^}]*color:\s*var\(--pv-ink\)/s);
});
