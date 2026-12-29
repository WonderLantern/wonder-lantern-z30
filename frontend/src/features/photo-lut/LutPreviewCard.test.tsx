// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutPreviewCard 行为测试（原型 lut-layout-v2 的预览卡）：卡片头行（标题 +
   说明 + 带图标的放大按钮）、对比视图（3:2 帧，左 = 滤镜效果、右 = 原图 +
   角标互换；滤镜名只在图上角标）、强度档位并入元信息行（25/50/75/100，回调
   传小数）、无网格时的单图帧、空态、换照片 file input、ownBad 提示。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setLang } from '../../i18n/i18n';
import type { PixSrc, PvGrid } from '../preview/pv';
import { gridKey } from './useLutPreview';
import type { LutPreviewData, LutPreviewFocus } from './useLutPreview';
import { LutPreviewCard, type LutPreviewCardProps } from './LutPreviewCard';

const FOCUS: LutPreviewFocus = { kind: 'builtin', ref: 'p1', name: '预设1' };
const photo: PixSrc = { w: 8, h: 6, data: new Uint8ClampedArray(8 * 6 * 4) };
const GRID: PvGrid = { grid: new Float32Array(2 * 2 * 2 * 3).fill(1), n: 2 };

function basePreview(
  overrides?: Partial<LutPreviewData & { loadOwn: (file: File) => void; pickSample: (id: string, url: string) => void }>,
): LutPreviewData & { loadOwn: (file: File) => void; pickSample: (id: string, url: string) => void } {
  return {
    photo,
    small: { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) },
    ownBad: false,
    grids: new Map(),
    samples: [],
    photoSource: null,
    gridKey,
    loadOwn: vi.fn(),
    pickSample: vi.fn(),
    ...overrides,
  };
}

function renderCard(overrides: Partial<LutPreviewCardProps> = {}): ReturnType<typeof render<LutPreviewCardProps>> {
  return render(
    <LutPreviewCard
      focus={FOCUS}
      preview={basePreview()}
      onZoom={vi.fn()}
      strength={1}
      onStrengthChange={vi.fn()}
      {...overrides}
    />,
  );
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('头行是卡片头（标题 + 说明 + 带图标的放大按钮），不再是浏览器默认 h2', () => {
  const { container } = renderCard();
  const head = container.querySelector('.panel.pv .lut-ch');
  expect(head).toBeTruthy();
  expect(head?.querySelector('b')?.textContent).toBe('效果预览');
  expect(head?.querySelector('.note')?.textContent).toBe('成片效果');
  const zoom = head?.querySelector('button.btn.sm');
  expect(zoom?.textContent).toBe('放大');
  // 目检三轮：放大按钮文本前要有图标（放大镜 SVG，currentColor 随按钮色）
  expect(zoom?.querySelector('svg')).not.toBeNull();
  expect(container.querySelector('h2')).toBeNull();
});

test('有网格时：对比滑条左滤镜右原片（角标左名称右原图）；元信息行 = 档位 + 换照片链接', () => {
  const preview = basePreview({ grids: new Map([[gridKey(FOCUS), GRID]]) });
  const { container } = renderCard({ preview });
  expect(screen.getByText('放大')).toBeTruthy();
  // 对比滑条在 3:2 帧里：左右两层画布；角标是滑条的直接子元素（不被右层裁切）
  expect(container.querySelectorAll('.cmp')).toHaveLength(1);
  expect(container.querySelectorAll('.cmp-left canvas, .cmp-right canvas')).toHaveLength(2);
  // 滑条包在居中区里（.pv-cwrap 吃掉卡内剩余高度，帧在其中保持 3:2 居中）
  expect(container.querySelectorAll('.panel.pv > .pv-cwrap')).toHaveLength(1);
  expect(container.querySelector('.pv-cwrap > .cmp')).not.toBeNull();
  // 目检三轮：滤镜在左、原图在右 —— 左角标是效果名、右角标是「原图」
  expect(container.querySelector('.cmp > .cmp-tag.l')?.textContent).toBe('预设1');
  expect(container.querySelector('.cmp > .cmp-tag.r')?.textContent).toBe('原图');
  // 有对比滑条时不再出现单图帧，「选择后显示效果」空态文案不显示
  expect(container.querySelector('.pv-frame')).toBeNull();
  expect(screen.queryByText('选择后显示效果')).toBeNull();
  // 元信息行（原型 .wl-pmeta）：档位靠左、「换照片 ›」链接靠右，不单占一行按钮
  //（预览卡要和选 LUT 卡等高，真机视口只有 761px 高，多一行按钮整页就放不下）
  const meta = container.querySelector('.pv-pmeta') as HTMLElement;
  expect(meta.querySelector('b')).toBeNull(); // 滤镜名只在图上角标，底行不重复
  expect(meta.querySelector('button.pv-own')?.textContent).toBe('换照片 ›');
  expect(container.querySelector('.panel.pv .pv-prow')).toBeNull();
  // 渲染说明不挤进元信息行，并入卡片底部的说明行
  expect(meta.textContent).not.toContain('近似相机成片');
  expect(container.querySelector('.panel.pv .faint')?.textContent).toContain('近似相机成片');
});

test('强度档位：25/50/75/100 四档靠左，默认 100% 选中，点击回传小数', () => {
  const onStrengthChange = vi.fn();
  const preview = basePreview({ grids: new Map([[gridKey(FOCUS), GRID]]) });
  const { container } = renderCard({ preview, onStrengthChange });
  // 档位组在元信息行内（不占独立行高），前置可见标签与放大弹窗同款
  const group = container.querySelector('.pv-pmeta .seg-row') as HTMLElement;
  expect(group).toBeTruthy();
  expect(group.getAttribute('role')).toBe('group');
  expect(group.getAttribute('aria-label')).toBe('滤镜强度');
  const lbl = container.querySelector('.pv-pmeta .lbl') as HTMLElement;
  expect(lbl.textContent).toBe('滤镜强度');
  expect(container.querySelector('.panel.pv > .pv-srow')).toBeNull();
  const segs = [...group.querySelectorAll('button.seg')];
  expect(segs.map(s => s.textContent)).toEqual(['25%', '50%', '75%', '100%']);
  expect(segs[3]?.classList.contains('on')).toBe(true);
  fireEvent.click(segs[1] as HTMLElement);
  expect(onStrengthChange).toHaveBeenCalledTimes(1);
  expect(onStrengthChange).toHaveBeenCalledWith(0.5);
  // 换照片链接与档位同一行（靠右），底行不再有滤镜名
  const meta = container.querySelector('.pv-pmeta') as HTMLElement;
  expect(meta.querySelector('b')).toBeNull();
  expect(meta.querySelector('button.pv-own')?.textContent).toBe('换照片 ›');
});

test('strength=0.5 时 50% 档选中（放大弹窗与卡片共享同一状态）', () => {
  const preview = basePreview({ grids: new Map([[gridKey(FOCUS), GRID]]) });
  const { container } = renderCard({ preview, strength: 0.5 });
  const segs = [...container.querySelectorAll('.pv-pmeta button.seg')];
  expect(segs[1]?.classList.contains('on')).toBe(true);
  expect(segs[3]?.classList.contains('on')).toBe(false);
});

test('点「换照片」打开文件选择；选中图片后交给 loadOwn', () => {
  const preview = basePreview();
  const { container } = renderCard({ preview });
  const input = document.querySelector('.panel.pv input[type="file"]') as HTMLInputElement;
  expect(input.hidden).toBe(true);
  const openPicker = vi.spyOn(input, 'click');
  fireEvent.click(container.querySelector('.pv-own') as HTMLElement);
  expect(openPicker).toHaveBeenCalledTimes(1);
  expect(preview.loadOwn).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { files: [new File(['x'], 'a.jpg', { type: 'image/jpeg' })] } });
  expect(preview.loadOwn).toHaveBeenCalledTimes(1);
});

test('无网格时：单图帧显示原片，没有对比滑条、角标与强度档位', () => {
  const { container } = renderCard();
  expect(container.querySelector('.pv-frame > canvas')).toBeTruthy();
  expect(container.querySelectorAll('.cmp')).toHaveLength(0);
  expect(container.querySelectorAll('.cmp-tag')).toHaveLength(0);
  expect(container.querySelector('.pv-pmeta .seg-row')).toBeNull();
  expect(screen.getByText('选择后显示效果')).toBeTruthy();
});

test('无焦点时显示空态文案且不显示名称', () => {
  const preview = basePreview();
  const { container } = renderCard({ focus: null, preview });
  expect(screen.getByText('选择后显示效果')).toBeTruthy();
  expect(container.querySelector('.pv-pmeta b')).toBeNull();
  expect(container.querySelectorAll('.cmp')).toHaveLength(0);
  expect(container.querySelector('.pv-frame canvas')).toBeTruthy();
});

test('放大按钮触发 onZoom；隐藏 file input 存在且接受图片', () => {
  const preview = basePreview();
  const onZoom = vi.fn();
  renderCard({ preview, onZoom });
  fireEvent.click(screen.getByText('放大'));
  expect(onZoom).toHaveBeenCalledTimes(1);
  const input = document.querySelector('input[type="file"]');
  expect(input?.getAttribute('accept')).toBe('image/*');
  expect(preview.loadOwn).not.toHaveBeenCalled();
});

test('ownBad 时显示无法打开这张照片且预览保留', () => {
  const preview = basePreview({ ownBad: true });
  const { container } = renderCard({ preview });
  expect(screen.getByText('无法打开这张照片')).toBeTruthy();
  expect(container.querySelector('canvas')).toBeTruthy();
});

const IMG_1 = 'data:image/jpeg;base64,AAAA1';
const IMG_2 = 'data:image/jpeg;base64,AAAA2';
const SAMPLES = [
  { id: '1', url: IMG_1 },
  { id: '2', url: IMG_2 },
  { id: '3', url: 'data:image/jpeg;base64,AAAA3' },
  { id: '4', url: 'data:image/jpeg;base64,AAAA4' },
];

test('样图缩略图条：帧下、强度行上一行四枚小图，点击切换、当前来源高亮', () => {
  const pickSample = vi.fn();
  const preview = basePreview({ samples: SAMPLES, photoSource: '1', pickSample });
  const { container } = renderCard({ preview });
  const strip = container.querySelector('.pv-thumbs') as HTMLElement;
  expect(strip).toBeTruthy();
  expect(strip.getAttribute('aria-label')).toBe('切换内置样图');
  // 位置契约：紧跟帧居中区之后、元信息行（强度/换照片）之前——贴底部功能区，
  // 帧区上下留空时不漂移
  const kids = [...(container.querySelector('.panel.pv') as HTMLElement).children].map(c => c.className);
  expect(kids.indexOf('pv-thumbs')).toBe(kids.indexOf('pv-cwrap') + 1);
  expect(kids[kids.indexOf('pv-thumbs') + 1]).toContain('pv-pmeta');
  const thumbs = [...strip.querySelectorAll('button.pv-thumb')];
  expect(thumbs).toHaveLength(4);
  expect(thumbs.map(b => b.querySelector('img')?.getAttribute('src'))).toEqual(SAMPLES.map(s => s.url));
  expect(thumbs[0]?.getAttribute('aria-label')).toBe('样图 1');
  // 当前底图来源高亮，其余熄灭
  expect(thumbs[0]?.classList.contains('on')).toBe(true);
  expect(thumbs[1]?.classList.contains('on')).toBe(false);
  // 点击交给 hook 的 pickSample（id + url）
  fireEvent.click(thumbs[1] as HTMLElement);
  expect(pickSample).toHaveBeenCalledTimes(1);
  expect(pickSample).toHaveBeenCalledWith('2', IMG_2);
});

test('上传自己照片后四枚缩略图全熄灭；无样图（mock/失败）时整条不渲染', () => {
  const dim = renderCard({ preview: basePreview({ samples: SAMPLES, photoSource: null }) });
  expect(dim.container.querySelectorAll('.pv-thumb.on')).toHaveLength(0);
  expect(dim.container.querySelectorAll('.pv-thumb')).toHaveLength(4);
  const none = renderCard({ preview: basePreview({ samples: [], photoSource: null }) });
  expect(none.container.querySelector('.pv-thumbs')).toBeNull();
});

test('帧比例跟随照片位图：竖屏照片传 --photo-r（单图帧与对比滑条同款），无照片回落 CSS 默认', () => {
  const tall: PixSrc = { w: 8, h: 12, data: new Uint8ClampedArray(8 * 12 * 4) };
  // 单图帧（无网格）
  const single = renderCard({ preview: basePreview({ photo: tall }) });
  const frame = single.container.querySelector('.pv-frame') as HTMLElement;
  expect(frame.style.getPropertyValue('--photo-r')).toBe(String(8 / 12));
  // 对比滑条（有网格）
  const cmpd = renderCard({ preview: basePreview({ photo: tall, grids: new Map([[gridKey(FOCUS), GRID]]) }) });
  const cmp = cmpd.container.querySelector('.cmp') as HTMLElement;
  expect(cmp.style.getPropertyValue('--photo-r')).toBe(String(8 / 12));
  // 无照片：不设变量，帧走 CSS 默认 3:2
  const empty = renderCard({ preview: basePreview({ photo: null }) });
  const bare = empty.container.querySelector('.pv-frame') as HTMLElement;
  expect(bare.style.getPropertyValue('--photo-r')).toBe('');
});
