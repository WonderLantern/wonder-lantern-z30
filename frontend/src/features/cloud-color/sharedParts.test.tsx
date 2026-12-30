// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 共享部件在云创模式下的泛化测试（Task 1–4 共用此文件）：两页皮肤底座的
   类名映射、槽位折叠前缀；后续任务在此追加共享组件的云创形态用例。
   照片 LUT 页自身的回归由 photo-lut 目录既有测试保证（本文件不改其断言）。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { PixSrc, PvGrid } from '../preview/pv';
import { LutSlotRack, type LutSlotRackProps } from '../photo-lut/LutSlotRack';
import { LutThumbGrid, type LutThumbGridProps } from '../photo-lut/LutThumbGrid';
import { gridKey, type LutPreviewData, type LutPreviewFocus } from '../photo-lut/useLutPreview';
import { LutPreviewCard } from '../photo-lut/LutPreviewCard';
import { LutZoomModal } from '../photo-lut/LutZoomModal';
import { skinCls } from '../photo-lut/pageSkin';
import { foldSlots } from '../photo-lut/lutState';

test('skinCls：命名空间缺省原样返回（照片 LUT 页 DOM 不变）', () => {
  expect(skinCls(undefined, 'ss-cell new dragging')).toBe('ss-cell new dragging');
  expect(skinCls(undefined, 'panel pv')).toBe('panel pv');
});

test('skinCls：np3 把 lut-* 换 np3-*、ss-* 换 np3-ss-*、预览卡根类换 np3-pv，其余类不动', () => {
  expect(skinCls('np3', 'lut-tile on lut-focus')).toBe('np3-tile on np3-focus');
  expect(skinCls('np3', 'ss-cell new')).toBe('np3-ss-cell new');
  expect(skinCls('np3', 'panel pv')).toBe('panel np3-pv');
  expect(skinCls('np3', 'pv-cwrap btn sm faint mt')).toBe('pv-cwrap btn sm faint mt');
});

test('foldSlots：第三参指定槽位前缀（云创页 B），缺省仍是 LUT', () => {
  expect(foldSlots([1, 3, 4], 'zh', 'B')).toBe('B01、B03–04');
  // 区间右侧不带前缀，与照片 LUT 页现状一致（lutState.test 冻结 LUT01–03 形态）
  expect(foldSlots([1, 2], 'en', 'B')).toBe('B01–02');
  expect(foldSlots([1, 2], 'zh')).toBe('LUT01–02');
});

// ---- LutSlotRack 泛化（Task 2）----

afterEach(() => {
  cleanup();
});

/** 与 LutSlotRack.test.tsx 的 baseProps 同款：空卡、空队列、nameOf 把 p1 映射成 甲。 */
function rackProps(): LutSlotRackProps {
  return {
    slotsInfo: [],
    queue: [],
    canThumb: false,
    thumbOf: (): PixSrc | null => null,
    cardThumbOf: (): PixSrc | null => null,
    nameOf: (id: string): string => (id === 'p1' ? '甲' : id),
    usedCount: 0,
    autoFill: true,
    canCompact: false,
    onCancel: vi.fn(),
    onMove: vi.fn(),
    onAutoFillChange: vi.fn(),
    onCompact: vi.fn(),
  };
}

function cellAt(container: HTMLElement, n: number): HTMLElement {
  return container.querySelectorAll('.ss-cell')[n - 1] as HTMLElement;
}

test('格子是 div[role=button]：黄格 Enter / Space 触发取消，空格落在空槽上不拦截滚动也不取消', () => {
  const props = rackProps();
  props.queue = [{ id: 'p1', slot: 3 }];
  const { container } = render(<LutSlotRack {...props} />);
  const cell = cellAt(container, 3);
  expect(cell.tagName).toBe('DIV');
  expect(cell.getAttribute('role')).toBe('button');
  expect(cell.tabIndex).toBe(0);
  fireEvent.keyDown(cell, { key: 'Enter' });
  expect(props.onCancel).toHaveBeenCalledWith(3);
  fireEvent.keyDown(cell, { key: ' ' });
  expect(props.onCancel).toHaveBeenCalledTimes(2);
  // fireEvent 返回 false = 事件被 preventDefault；空槽上按空格应放行页面滚动
  expect(fireEvent.keyDown(cellAt(container, 5), { key: ' ' })).toBe(true);
  expect(props.onCancel).toHaveBeenCalledTimes(2);
});

test("ns='np3'：皮肤类全部换成 np3 命名空间", () => {
  const props = rackProps();
  props.ns = 'np3';
  props.queue = [{ id: 'p1', slot: 2 }];
  const { container } = render(<LutSlotRack {...props} />);
  expect(container.querySelectorAll('.np3-ss-rack > [data-slot] > .np3-ss-cell')).toHaveLength(16);
  expect(container.querySelectorAll('.np3-ss-cell.new .np3-ss-th, .np3-ss-cell.new .np3-ss-stt')).toHaveLength(2);
  expect(container.querySelector('.ss-cell, .ss-rack, .ss-th')).toBeNull();
});

test("slotPrefix='B'：可访问名用 B 加两位号，卡上无标题的回退同样换前缀", () => {
  const props = rackProps();
  props.slotPrefix = 'B';
  props.queue = [{ id: 'p1', slot: 2 }];
  props.slotsInfo = [{ slot: 1, exists: true, title: 'old' }, { slot: 3, exists: true }];
  const { container } = render(<LutSlotRack {...props} />);
  const aria = (n: number): string | null => cellAt(container, n).getAttribute('aria-label');
  expect(aria(1)).toBe('B01 · 卡上已有：old');
  expect(aria(2)).toBe('B02 · 新写入：甲');
  expect(aria(3)).toBe('B03 · 卡上已有');
  expect(aria(4)).toBe('B04 · 空槽位');
});

test('onDeleteSlot：卡上已有格渲染删除按钮，可访问名 = 删除 + 槽位指称；点击回调槽位号且不触发格子回调；本次写入格与空格没有', () => {
  const props = rackProps();
  props.onDeleteSlot = vi.fn();
  props.slotsInfo = [{ slot: 1, exists: true, title: 'old' }, { slot: 3, exists: true }];
  props.queue = [{ id: 'p1', slot: 3 }]; // 3 号槽按本次写入显示 → 不给删除
  render(<LutSlotRack {...props} />);
  const del = screen.getByRole('button', { name: '删除 LUT01「old」' });
  expect(screen.getAllByRole('button', { name: /^删除 LUT/ })).toHaveLength(1);   // 3 号槽是本次写入 → 没有删除按钮
  expect(del.className).toBe('ss-del');
  expect(del.title).toBe('删除 LUT01「old」');
  fireEvent.click(del);
  expect(props.onDeleteSlot).toHaveBeenCalledWith(1);
  expect(props.onCancel).not.toHaveBeenCalled();
});

test('删除按钮名称：云创前缀 B，无标题的槽位只有编号', () => {
  const props = rackProps();
  props.onDeleteSlot = vi.fn();
  props.slotPrefix = 'B';
  props.slotsInfo = [{ slot: 1, exists: true }, { slot: 7, exists: true, title: 'Cine Teal' }];
  render(<LutSlotRack {...props} />);
  expect(screen.getByRole('button', { name: '删除 B01' })).toBeTruthy();
  expect(screen.getByRole('button', { name: '删除 B07「Cine Teal」' })).toBeTruthy();
});

test('不传 onDeleteSlot：没有删除按钮', () => {
  const props = rackProps();
  props.slotsInfo = [{ slot: 1, exists: true }];
  const { container } = render(<LutSlotRack {...props} />);
  expect(container.querySelector('.ss-del')).toBeNull();
});

test('capNote：cap 行在说明与控件之间多一行居中提示；不传时 DOM 不变', () => {
  const props = rackProps();
  props.capNote = '照片 LUT 和云创色彩在相机里只能开一个。';
  const { container } = render(<LutSlotRack {...props} />);
  const cap = container.querySelector('.ss-cap') as HTMLElement;
  expect(cap.querySelector('.ss-note')?.textContent).toBe('照片 LUT 和云创色彩在相机里只能开一个。');
  expect(cap.querySelectorAll(':scope > .sp')).toHaveLength(2);
  cleanup();
  const { container: c2 } = render(<LutSlotRack {...rackProps()} />);
  expect(c2.querySelector('.ss-note')).toBeNull();
  expect(c2.querySelectorAll('.ss-cap > .sp')).toHaveLength(1);
});

// ---- LutThumbGrid 泛化（Task 3）----

const GRID_ITEMS = [
  { id: 'builtin:filmic', zh: '经典胶片', en: 'Filmic', title: 'Filmic', sub: '创作者：Fabio', keywords: 'Fabio 均衡 日常 balanced' },
  { id: 'builtin:vitality', zh: '活力胶片', en: 'Vitality Film', title: 'Vitality Film' },
];

/** 与 LutThumbGrid.test.tsx 的 baseProps 同款，luts = 云创内置配方条目。 */
function gridProps(): LutThumbGridProps {
  return {
    luts: GRID_ITEMS,
    slotOf: (): number => -1,
    writtenOf: (): number[] => [],
    focusId: '',
    query: '',
    canThumb: false,
    thumbOf: (): PixSrc | null => null,
    onToggle: vi.fn(),
    onFocus: vi.fn(),
    onPreview: vi.fn(),
  };
}

test('条目带 sub 时瓦片名称下多一行；没有 sub 不渲染第二行', () => {
  const { container } = render(<LutThumbGrid {...gridProps()} />);
  const tiles = container.querySelectorAll('.lut-tile');
  expect(tiles[0]?.querySelector('.lut-tn')?.textContent).toBe('经典胶片');
  expect(tiles[0]?.querySelector('.lut-ts')?.textContent).toBe('创作者：Fabio');
  expect(tiles[1]?.querySelector('.lut-ts')).toBeNull();
});

test('搜索除名称外还匹配 keywords（标签）与 sub（创作者）', () => {
  const count = (query: string): number => {
    const view = render(<LutThumbGrid {...gridProps()} query={query} />);
    const n = view.container.querySelectorAll('.lut-tile').length;
    view.unmount();
    return n;
  };
  expect(count('Fabio')).toBe(1);
  expect(count('日常')).toBe(1);
  expect(count('filmic')).toBe(1);
  expect(count('zzz')).toBe(0);
});

test("ns='np3' 与 emptyText：类名换 np3 命名空间，空态文案可替换", () => {
  const props = gridProps();
  props.ns = 'np3';
  props.emptyText = '没有匹配的配方';
  const { container } = render(<LutThumbGrid {...props} query="zzz" />);
  expect(container.querySelector('.np3-scrollwrap > .np3-scroll')).toBeTruthy();
  expect(container.querySelectorAll('.np3-fade')).toHaveLength(2);
  expect(container.querySelector('.lut-scrollwrap, .lut-tile, .lut-fade')).toBeNull();
  expect(screen.getByText('没有匹配的配方')).toBeTruthy();
});

// ---- LutPreviewCard / LutZoomModal 泛化（Task 4）----

const FOCUS: LutPreviewFocus = { kind: 'file', ref: 'builtin:filmic', name: '经典胶片' };
const ITEMS: LutPreviewFocus[] = [
  FOCUS,
  { kind: 'file', ref: 'builtin:vitality', name: '活力胶片' },
];
const photo: PixSrc = { w: 8, h: 6, data: new Uint8ClampedArray(8 * 6 * 4) };
const GRID: PvGrid = { grid: new Float32Array(2 * 2 * 2 * 3).fill(1), n: 2 };

/** 与 LutPreviewCard.test.tsx 的 basePreview 同款。 */
function basePreview(
  overrides?: Partial<LutPreviewData>,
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

test('预览卡：不传 onStrengthChange 时有网格也不渲染强度行；subtitle / note / ns 生效', () => {
  const preview = basePreview({ grids: new Map([[gridKey(FOCUS), GRID]]) });
  const { container } = render(
    <LutPreviewCard
      focus={FOCUS}
      preview={preview}
      ns="np3"
      subtitle="设计效果参考"
      note="相机内为硬件近似"
      onZoom={vi.fn()}
    />,
  );
  expect(container.querySelector('.panel.np3-pv > .pv-cwrap .cmp')).toBeTruthy();
  expect(container.querySelector('.pv-srow')).toBeNull();
  expect(container.querySelector('.panel.np3-pv .np3-ch .note')?.textContent).toBe('设计效果参考');
  expect(container.querySelector('.panel.np3-pv .faint')?.textContent).toContain('相机内为硬件近似');
  expect(container.querySelector('.panel.pv, .lut-ch')).toBeNull();
});

test('放大弹窗：不传 onStrengthChange 时有网格也无强度行，翻对照常', () => {
  const onMove = vi.fn();
  const preview = basePreview({ grids: new Map([[gridKey(FOCUS), GRID]]) });
  render(<LutZoomModal items={ITEMS} focus={FOCUS} preview={preview} onMove={onMove} onClose={vi.fn()} />);
  expect(document.querySelector('.modal-content .cmp')).toBeTruthy();
  expect(document.querySelector('.modal-content .pv-srow')).toBeNull();
  fireEvent.keyDown(document, { key: 'ArrowRight' });
  expect(onMove).toHaveBeenCalledWith(1);
});
