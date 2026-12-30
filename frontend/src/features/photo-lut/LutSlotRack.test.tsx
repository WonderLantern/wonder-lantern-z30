// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutSlotRack 行为测试（原型 slot-assignment 的 2×8 槽位架，目检五轮改队列绑定
   模型）：16 格、空槽位 / 卡上已有 / 本次写入三种状态（槽位号 + 状态标签 + 名称 +
   缩略图）；黄格点击 = 取消该滤镜、其余格子无反应；黄格可拖拽（拖起记录来源槽位，
   落到黄格/空格 = onMove，卡上已有格未接 canSwap 时不接拖拽，接入后可拖、落卡上
   格/空格走 onSwap）；cap 行 = 说明 + 自动补位勾选 +
   整理按钮 + 已有计数。每格两层：壳（无类名 div[data-slot]，命中与拖拽事件层，
   永不 transform、永不重挂）内含视觉格（.ss-cell：role=button 所在层，成员格与
   卡上已有格另带 data-mid）——壳与成员视觉格是布局测量锚点（DOM 契约）。拖拽腾空期间壳里另垫
   空槽内衬（同带 .ss-cell 类但带 aria-hidden，与真实视觉格以 aria 区分）。另有一组
   拖拽实时让位预览流（useSlotPreview）：预览不改状态、不重挂节点——render 后注入
   offset 即可真实断言 transform（transform 落在视觉格上）。 */
import { cleanup, createEvent, fireEvent, render, screen, type RenderResult } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { RefObject } from 'react';
import type { LutSlot } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import type { PixSrc } from '../preview/pv';
import { LutSlotRack, type LutSlotRackProps } from './LutSlotRack';

/* ── swapRef 观测（卡上源换槽表的集成断言用）：vi.mock 只把 useSlotFlip 换成捕获
   第四参的 no-op。组件内部的 preview 不外露，noteSwap 写出的换槽表只能在模块边界
   捕获；且 drop 处理器同步触发的重渲染里真 FLIP 的 layout effect 会立刻消费置
   null（fireEvent 即 act），no-op 化让 drop 后表仍在场、形状可断言。消费即清契约
   已由 useSlotShift.test.tsx 的「表读到即清」用例钉死，此处不重复。本文件没有任何
   FLIP 写入断言，no-op 化对既有用例零影响。 ── */
let capturedSwapRef: RefObject<ReadonlyMap<string, string> | null> | null = null;
vi.mock('./useSlotShift', async importOriginal => {
  const actual = await importOriginal<typeof import('./useSlotShift')>();
  return {
    ...actual,
    useSlotFlip: (...args: Parameters<typeof actual.useSlotFlip>): void => {
      capturedSwapRef = args[3] ?? null;
    },
  };
});

const SLOT = (n: number, title = `T${n}`): LutSlot => ({ slot: n, exists: true, title });
const thumb: PixSrc = { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) };

function baseProps(): LutSlotRackProps {
  return {
    slotsInfo: [],
    queue: [],
    canThumb: false,
    thumbOf: vi.fn((): PixSrc | null => null),
    cardThumbOf: vi.fn((): PixSrc | null => null),
    nameOf: (id: string): string =>
      ({ p1: '甲', p2: '乙' } as Readonly<Record<string, string>>)[id] ?? id,
    usedCount: 0,
    autoFill: true,
    canCompact: false,
    onCancel: vi.fn(),
    onMove: vi.fn(),
    onAutoFillChange: vi.fn(),
    onCompact: vi.fn(),
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

/** 壳（data-slot 命中与拖拽层）：按槽位号取——父层 key=String(n)，永不重挂。 */
function shellAt(container: HTMLElement, n: number): HTMLElement {
  return container.querySelectorAll('[data-slot]')[n - 1] as HTMLElement;
}

/** 视觉格（.ss-cell，role=button 所在层）：按槽位号取（与壳同序）。拖拽腾空期间
    壳里垫着内衬——同带 .ss-cell 类但带 aria-hidden，真实视觉格（role=button）从不
    带 aria-hidden，以 :not([aria-hidden]) 排除，内衬在场时索引仍与槽位号对齐。 */
function faceAt(container: HTMLElement, n: number): HTMLElement {
  return container.querySelectorAll('.ss-cell:not([aria-hidden])')[n - 1] as HTMLElement;
}

/** 壳内衬（拖拽腾空位垫在视觉格底下的空槽虚线框）：壳内 aria-hidden 的 .ss-cell。 */
function underlayIn(shell: HTMLElement): HTMLElement | null {
  return shell.querySelector('.ss-cell[aria-hidden="true"]');
}

test('渲染 2×8 槽位架共 16 格，空卡空队列时全部为空槽位', () => {
  const { container } = render(<LutSlotRack {...baseProps()} />);
  expect(container.querySelector('.ss-rack')).toBeTruthy();
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells).toHaveLength(16);
  expect(container.querySelectorAll('.ss-cell.empty')).toHaveLength(16);
  // 空槽位：槽位号 + 「空槽位」，没有状态标签
  expect(faceAt(container, 5).querySelector('.ss-num')?.textContent).toBe('05');
  expect(faceAt(container, 5).querySelector('.ss-name')?.textContent).toBe('空槽位');
  expect(container.querySelectorAll('.ss-stt')).toHaveLength(0);
  expect(screen.getByText('写入后卡上的 16 个槽位 · 黄色 = 本次写入')).toBeTruthy();
  expect(screen.getByText('已有 0 个')).toBeTruthy();
});

test('cap 行有自动补位勾选（默认勾上）与整理按钮', () => {
  const props = baseProps();
  render(<LutSlotRack {...props} />);
  const box = screen.getByRole('checkbox') as HTMLInputElement;
  expect(box.checked).toBe(true);
  const tidy = screen.getByRole('button', { name: '整理' }) as HTMLButtonElement;
  // 队列为空时整理不可用
  expect(tidy.disabled).toBe(true);
  fireEvent.click(box);
  expect(props.onAutoFillChange).toHaveBeenCalledWith(false);
});

test('队列成员格标 new：槽位号 + 新写入标签 + 名称 + 真缩略图', () => {
  const props = baseProps();
  props.queue = [{ id: 'p1', slot: 3 }, { id: 'p2', slot: 5 }];
  props.canThumb = true;
  props.thumbOf = vi.fn((id: string) => (id === 'p1' ? thumb : null));
  const { container } = render(<LutSlotRack {...props} />);
  expect(faceAt(container, 3).classList.contains('new')).toBe(true);
  expect(faceAt(container, 5).classList.contains('new')).toBe(true);
  expect(faceAt(container, 2).classList.contains('new')).toBe(false);
  expect(faceAt(container, 3).querySelector('.ss-num')?.textContent).toBe('03');
  expect(faceAt(container, 3).querySelector('.ss-stt')?.textContent).toBe('新写入');
  expect(faceAt(container, 3).querySelector('.ss-name')?.textContent).toBe('甲');
  // 缩略图按队列成员 id 取；取不到（p2 无网格）时留占位底，不画 canvas
  expect(props.thumbOf).toHaveBeenCalledWith('p1');
  expect(faceAt(container, 3).querySelector('canvas')).toBeTruthy();
  expect(faceAt(container, 5).querySelector('canvas')).toBeNull();
  expect(container.querySelectorAll('.ss-cell.new')).toHaveLength(2);
});

test('cube 文件成员（inert）：显示卷名，不画缩略图；不可点不可拖，提示为写入说明', () => {
  const props = baseProps();
  props.queue = [{ id: 'cube', slot: 5, inert: true }];
  props.nameOf = () => 'MyCube';
  props.canThumb = true;
  const { container } = render(<LutSlotRack {...props} />);
  const cell = faceAt(container, 5);
  expect(cell.classList.contains('new')).toBe(true);
  expect(cell.querySelector('.ss-name')?.textContent).toBe('MyCube');
  expect(cell.querySelector('canvas')).toBeNull();
  // 惰性：壳不可拖拽（draggable=false），点击/拖放都不触发回调
  expect(shellAt(container, 5).draggable).toBe(false);
  fireEvent.click(cell);
  expect(props.onCancel).not.toHaveBeenCalled();
  fireEvent.drop(shellAt(container, 5), { dataTransfer: { getData: () => '5' } });
  expect(props.onMove).not.toHaveBeenCalled();
  // 提示与可访问名说明这是将要写入的 cube 文件，而非「点击取消 · 拖拽可移动」教学
  expect(cell.title).toBe('将写入 cube 文件');
  expect(cell.getAttribute('aria-label')).toBe('LUT05 · 将写入 cube 文件：MyCube');
});

test('卡上已有的格子标 has：卡上已有标签 + 卡上标题，缩略图按标题向父层要', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(1), SLOT(2, 'film')];
  props.usedCount = 2;
  props.canThumb = true;
  props.cardThumbOf = vi.fn((title: string) => (title === 'film' ? thumb : null));
  const { container } = render(<LutSlotRack {...props} />);
  const has1 = faceAt(container, 1);
  expect(has1.classList.contains('has')).toBe(true);
  expect(has1.querySelector('.ss-stt')?.textContent).toBe('卡上已有');
  expect(has1.querySelector('.ss-name')?.textContent).toBe('T1');
  expect(props.cardThumbOf).toHaveBeenCalledWith('film');
  expect(faceAt(container, 2).querySelector('canvas')).toBeTruthy();
  // canThumb 关闭（无预览接口）时不问也不画
  cleanup();
  const props2 = baseProps();
  props2.slotsInfo = [SLOT(2, 'film')];
  const { container: c2 } = render(<LutSlotRack {...props2} />);
  expect(props2.cardThumbOf).not.toHaveBeenCalled();
  expect(c2.querySelector('.ss-cell canvas')).toBeNull();
});

test('队列槽位与卡上槽位重合时，该格按本次写入显示（写入覆盖旧内容）', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(3, '旧内容')];
  props.queue = [{ id: 'p1', slot: 3 }];
  const { container } = render(<LutSlotRack {...props} />);
  const cell = faceAt(container, 3);
  expect(cell.classList.contains('new')).toBe(true);
  expect(cell.classList.contains('has')).toBe(false);
  expect(cell.querySelector('.ss-name')?.textContent).toBe('甲');
});

test('点击黄格 = 取消该滤镜；卡上已有格与空格点击无反应', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(1)];
  props.queue = [{ id: 'p1', slot: 3 }];
  render(<LutSlotRack {...props} />);
  fireEvent.click(screen.getByRole('button', { name: 'LUT03 · 新写入：甲' }));
  expect(props.onCancel).toHaveBeenCalledWith(3);
  fireEvent.click(screen.getByRole('button', { name: 'LUT01 · 卡上已有：T1' }));
  fireEvent.click(screen.getByRole('button', { name: 'LUT02 · 空槽位' }));
  expect(props.onCancel).not.toHaveBeenCalledTimes(2);
});

test('黄格可拖拽：dragStart 记录来源槽位，落到空格/黄格触发 onMove', () => {
  const props = baseProps();
  props.queue = [{ id: 'p1', slot: 3 }, { id: 'p2', slot: 7 }];
  const { container } = render(<LutSlotRack {...props} />);
  const setData = vi.fn();
  fireEvent.dragStart(shellAt(container, 3), { dataTransfer: { setData } });
  expect(setData).toHaveBeenCalledWith('text/plain', '3');
  const getData = vi.fn(() => '3');
  fireEvent.drop(shellAt(container, 9), { dataTransfer: { getData } });
  expect(props.onMove).toHaveBeenCalledWith(3, 9);
  // 落到另一黄格同样触发（插入挤占语义由父层裁决）
  const getData2 = vi.fn(() => '3');
  fireEvent.drop(shellAt(container, 7), { dataTransfer: { getData: getData2 } });
  expect(props.onMove).toHaveBeenCalledWith(3, 7);
});

test('卡上已有格不接拖拽（滤镜不覆盖卡上已有内容）', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(2)];
  props.queue = [{ id: 'p1', slot: 3 }];
  const { container } = render(<LutSlotRack {...props} />);
  fireEvent.drop(shellAt(container, 2), { dataTransfer: { getData: () => '3' } });
  expect(props.onMove).not.toHaveBeenCalled();
});

test('canSwap：卡上已有格可拖（壳 draggable、视觉格 data-mid=c:<n>、类 movable、title 为拖动提示）；不传时外观与现在一致', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(3), SLOT(5)];
  const first = render(<LutSlotRack {...props} />);
  expect(shellAt(first.container, 3).getAttribute('draggable')).toBe('false');
  expect(faceAt(first.container, 3).getAttribute('title')).toBe('LUT03 · 卡上已有：T3');
  expect(faceAt(first.container, 3).className).not.toContain('movable');
  first.unmount();
  props.canSwap = true;
  props.onSwap = vi.fn();
  const { container } = render(<LutSlotRack {...props} />);
  expect(shellAt(container, 3).getAttribute('draggable')).toBe('true');
  expect(faceAt(container, 3).getAttribute('data-mid')).toBe('c:3');
  expect(faceAt(container, 3).className).toContain('movable');
  expect(faceAt(container, 3).getAttribute('title')).toBe('拖动可调整位置：拖到其他「卡上已有」槽位互换，拖到空槽位移动');
  expect(faceAt(container, 3).getAttribute('aria-label')).toBe('LUT03 · 卡上已有：T3');
  expect(shellAt(container, 4).getAttribute('draggable')).toBe('false');   // 空格仍不可拖
});

test('卡上源拖到卡上已有格：落点高亮、onSwap(源, 目标)、不调 onMove；拖到空格同样走 onSwap', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(3), SLOT(5)];
  props.canSwap = true;
  props.onSwap = vi.fn();
  const { container } = render(<LutSlotRack {...props} />);
  fireEvent.dragStart(shellAt(container, 3), { dataTransfer: dragTransfer('3') });
  const over = createEvent.dragOver(shellAt(container, 5), { dataTransfer: dragTransfer('3') });
  fireEvent(shellAt(container, 5), over);
  expect(over.defaultPrevented).toBe(true);
  expect(faceAt(container, 5).className).toContain('drop-ok');
  fireEvent.drop(shellAt(container, 5), { dataTransfer: dragTransfer('3') });
  expect(props.onSwap).toHaveBeenLastCalledWith(3, 5);
  fireEvent.dragStart(shellAt(container, 3), { dataTransfer: dragTransfer('3') });
  fireEvent.drop(shellAt(container, 8), { dataTransfer: dragTransfer('3') });
  expect(props.onSwap).toHaveBeenLastCalledWith(3, 8);
  expect(props.onMove).not.toHaveBeenCalled();
});

test('卡上源拖到黄格：不 preventDefault、不高亮，drop 也不调任何回调', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(3)];
  props.queue = [{ id: 'p1', slot: 5 }];
  props.canSwap = true;
  props.onSwap = vi.fn();
  const { container } = render(<LutSlotRack {...props} />);
  fireEvent.dragStart(shellAt(container, 3), { dataTransfer: dragTransfer('3') });
  const over = createEvent.dragOver(shellAt(container, 5), { dataTransfer: dragTransfer('3') });
  fireEvent(shellAt(container, 5), over);
  expect(over.defaultPrevented).toBe(false);
  expect(faceAt(container, 5).className).not.toContain('drop-ok');
  fireEvent.drop(shellAt(container, 5), { dataTransfer: dragTransfer('3') });
  expect(props.onSwap).not.toHaveBeenCalled();
  expect(props.onMove).not.toHaveBeenCalled();
});

test('卡上源落位写换槽表（swapRef 捕获）：互换 = 双射两键，移到空格 = 单键', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(3), SLOT(5)];
  props.canSwap = true;
  props.onSwap = vi.fn();
  const { container } = render(<LutSlotRack {...props} />);
  // 互换：拖槽3 落槽5 → { c:dst→c:src, c:src→c:dst }（noteSwap(src, dst, swapped=true)）
  fireEvent.dragStart(shellAt(container, 3), { dataTransfer: dragTransfer('3') });
  fireEvent.dragOver(shellAt(container, 5), { dataTransfer: dragTransfer('3') });
  fireEvent.drop(shellAt(container, 5), { dataTransfer: dragTransfer('3') });
  expect(props.onSwap).toHaveBeenLastCalledWith(3, 5);
  expect(capturedSwapRef?.current).toEqual(new Map([['c:5', 'c:3'], ['c:3', 'c:5']]));
  // 移空格：拖槽5 落槽8 → 单键 { c:dst→c:src }（覆盖上一张未被消费的表）
  fireEvent.dragStart(shellAt(container, 5), { dataTransfer: dragTransfer('5') });
  fireEvent.drop(shellAt(container, 8), { dataTransfer: dragTransfer('5') });
  expect(props.onSwap).toHaveBeenLastCalledWith(5, 8);
  expect(capturedSwapRef?.current).toEqual(new Map([['c:8', 'c:5']]));
});

test('有队列成员时整理按钮可用并触发 onCompact', () => {
  const props = baseProps();
  props.queue = [{ id: 'p1', slot: 2 }];
  props.canCompact = true;
  render(<LutSlotRack {...props} />);
  const tidy = screen.getByRole('button', { name: '整理' }) as HTMLButtonElement;
  expect(tidy.disabled).toBe(false);
  fireEvent.click(tidy);
  expect(props.onCompact).toHaveBeenCalledTimes(1);
});

test('DOM 契约（过渡层测量锚点）：16 个壳全部带 data-slot 按 1..16 顺序，队列成员视觉格另带 data-mid', () => {
  const props = baseProps();
  props.queue = [{ id: 'p1', slot: 2 }];
  const { container } = render(<LutSlotRack {...props} />);
  expect(container.querySelectorAll('[data-slot]')).toHaveLength(16);
  for (let n = 1; n <= 16; n++) {
    expect(shellAt(container, n).getAttribute('data-slot')).toBe(String(n));
  }
  expect(faceAt(container, 2).getAttribute('data-mid')).toBe('p1');
});

test('DOM 契约：data-slot 只在壳上（视觉格不带），data-mid 在队列成员视觉格与卡上已有视觉格上（空格不带）', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(1)];
  const { container } = render(<LutSlotRack {...props} />);
  expect(shellAt(container, 1).getAttribute('data-slot')).toBe('1');
  expect(shellAt(container, 3).getAttribute('data-slot')).toBe('3');
  expect(faceAt(container, 1).getAttribute('data-slot')).toBeNull();
  expect(faceAt(container, 3).getAttribute('data-slot')).toBeNull();
  expect(faceAt(container, 1).getAttribute('data-mid')).toBe('c:1');
  expect(faceAt(container, 3).hasAttribute('data-mid')).toBe(false);
});

test('把格子拆成静态命中壳与可动视觉格', () => {
  const props = baseProps();
  props.queue = [{ id: 'p1', slot: 1 }, { id: 'p2', slot: 2 }];
  props.slotsInfo = [SLOT(3)];
  const { container } = render(<LutSlotRack {...props} />);
  const shell = shellAt(container, 1);
  expect(shell.tagName).toBe('DIV');
  expect(shell.className).toBe('');            // 壳无类名
  expect(shell.getAttribute('draggable')).toBe('true');
  expect(shell.style.transform).toBe('');      // 壳永不 transform
  const face = shell.firstElementChild as HTMLElement;
  expect(face.className).toContain('ss-cell');
  expect(face.className).toContain('new');
  expect(face.getAttribute('role')).toBe('button');
  expect(face.getAttribute('data-mid')).toBe('p1');
  expect(face.getAttribute('data-slot')).toBeNull();  // data-slot 只在壳上
  expect(shell.querySelector('[role="button"]')).toBe(face);
  // 卡上已有格：壳 draggable="false"（React 对布尔 attr 渲染 "false"），视觉格 aria-disabled="true"
  expect(shellAt(container, 3).getAttribute('draggable')).toBe('false');
  expect(faceAt(container, 3).getAttribute('aria-disabled')).toBe('true');
  // 空格：壳 draggable="false"，视觉格含 'ss-cell empty' 且 data-mid 为 null
  expect(shellAt(container, 4).getAttribute('draggable')).toBe('false');
  expect(faceAt(container, 4).className).toContain('ss-cell empty');
  expect(faceAt(container, 4).getAttribute('data-mid')).toBeNull();
});

test('拖拽事件在壳上、点击与键盘在视觉格上，dragend 复位不依赖重挂', () => {
  const props = baseProps();
  props.queue = [{ id: 'p1', slot: 1 }, { id: 'p2', slot: 2 }];
  props.slotsInfo = [SLOT(3)];
  const { container } = render(<LutSlotRack {...props} />);
  // dragstart 派发在壳节点上：dataTransfer 记录来源槽位，源格视觉格标 dragging
  const setData = vi.fn();
  const sourceShell = shellAt(container, 1);
  fireEvent.dragStart(sourceShell, { dataTransfer: { setData } });
  expect(setData).toHaveBeenCalledWith('text/plain', '1');
  expect(faceAt(container, 1).className).toContain('dragging');
  // 全程同一壳实例（dragStart 前后两次取壳比对 identical）——壳不重挂是 dragend 必达的前提
  expect(shellAt(container, 1)).toBe(sourceShell);
  // dragOver 派发在目标壳节点上：可落 → 目标视觉格标 drop-ok
  fireEvent.dragOver(shellAt(container, 2), { dataTransfer: {} });
  expect(faceAt(container, 2).className).toContain('drop-ok');
  // dragEnd 派发在壳节点上：源视觉格不再 dragging（复位靠事件，不靠实例重挂）
  fireEvent.dragEnd(sourceShell);
  expect(faceAt(container, 1).className).not.toContain('dragging');
  expect(shellAt(container, 1)).toBe(sourceShell);
  // click / keyDown('Enter') 派发在视觉格上：黄格 onCancel 被调
  fireEvent.click(faceAt(container, 1));
  fireEvent.keyDown(faceAt(container, 1), { key: 'Enter' });
  expect(props.onCancel).toHaveBeenCalledTimes(2);
  // 卡上格视觉格上的 click 不冒泡触发 onCancel（两层都无 handler）
  fireEvent.click(faceAt(container, 3));
  expect(props.onCancel).toHaveBeenCalledTimes(2);
});

/* ── 拖拽实时让位预览（useSlotPreview）：预览不改状态、不重挂节点——render 后
   注入 offset 即可真实断言 transform。queue a@2,b@3,c@4 悬停槽4 = 插入挤占，
   c 被挤到槽5；悬停空格 / 卡上格 / 自槽 = 假想落位无效，让位复位。 ── */

const QUEUE_ABC: readonly { id: string; slot: number }[] = [
  { id: 'a', slot: 2 },
  { id: 'b', slot: 3 },
  { id: 'c', slot: 4 },
];

/** 按槽位号找 rack 内壳并注入布局位置（jsdom 无布局；preview 层读
    offsetLeft/offsetTop，configurable 才能二次改值）。视觉格填满壳、offset 与壳
    一致（真实 DOM 语义），两层都注入。 */
function setOffsets(rack: Element, offsets: Readonly<Record<number, readonly [number, number]>>): void {
  for (const [slot, xy] of Object.entries(offsets)) {
    const shell = rack.querySelector(`[data-slot="${slot}"]`) as HTMLElement;
    for (const el of [shell, shell.firstElementChild as HTMLElement]) {
      Object.defineProperty(el, 'offsetLeft', { value: xy[0], configurable: true });
      Object.defineProperty(el, 'offsetTop', { value: xy[1], configurable: true });
    }
  }
}

/** 预览流公共台架：渲染 → 注入槽 2..5 的 offset（链尾 436 − 槽4 324 = 112）
    → 同 props 空重渲染一次让 FLIP 基线吃进注入值（否则首个预览提交会带上
    从零基线的伪位移，把预览 transform 冲掉——render 时 offset 还是 0）。 */
function setupRack(props: LutSlotRackProps): RenderResult {
  const view = render(<LutSlotRack {...props} />);
  setOffsets(view.container.querySelector('.ss-rack') as HTMLElement, {
    2: [100, 0],
    3: [212, 0],
    4: [324, 0],
    5: [436, 0],
  });
  view.rerender(<LutSlotRack {...props} />);
  return view;
}

/** dataTransfer 桩：jsdom 事件对象无 dataTransfer，普通对象吸收 handler 写入
    （dragStart 的 setData/effectAllowed、dragOver 的 dropEffect）；from 供
    drop 的 getData 读回来源槽位串。 */
function dragTransfer(from = ''): {
  setData: () => void;
  effectAllowed: string;
  dropEffect: string;
  getData: () => string;
} {
  return { setData: (): void => undefined, effectAllowed: '', dropEffect: '', getData: (): string => from };
}

test('预览 A：插入挤占——悬停槽4实时把 c 平移到槽5位置，槽2/槽3不动', () => {
  const props = baseProps();
  props.queue = QUEUE_ABC;
  const { container } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 2), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  // 槽5 offset 436 − 槽4 offset 324 = 112。本机 jsdom cssstyle 实测：写入
  // translate(112px, 0px) 折叠存储为 translate(112px)（y=0 分量折叠，负分量保留），
  // 断言按实际存储形（与 useSlotShift.test.tsx 头注释同款）。transform 落在视觉格上。
  expect(faceAt(container, 4).style.transform).toBe('translate(112px)');
  expect(faceAt(container, 2).style.transform).toBe('');
  expect(faceAt(container, 3).style.transform).toBe('');
});

test('预览 B：移到空格让位复位，移回黄格重新应用（去重按悬停目标）', () => {
  const props = baseProps();
  props.queue = QUEUE_ABC;
  const { container } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 2), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('translate(112px)');
  fireEvent.dragOver(shellAt(container, 5), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('');
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('translate(112px)');
});

test('预览 C：悬停卡上已有格与自槽都让位复位', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(1)];
  props.queue = QUEUE_ABC;
  const { container } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 2), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('translate(112px)');
  fireEvent.dragOver(shellAt(container, 1), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('');
  fireEvent.dragOver(shellAt(container, 2), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('');
});

test('预览 D：dragEnd 取消——让位复位无残留', () => {
  const props = baseProps();
  props.queue = QUEUE_ABC;
  const { container } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 2), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('translate(112px)');
  fireEvent.dragEnd(shellAt(container, 2));
  expect(faceAt(container, 4).style.transform).toBe('');
  expect(faceAt(container, 2).style.transform).toBe('');
});

test('预览 E：drop 落位 onMove 照常触发，被预览节点随 key 重挂样式消失', () => {
  const props = baseProps();
  props.queue = QUEUE_ABC;
  const { container, rerender } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 2), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('translate(112px)');
  fireEvent.drop(shellAt(container, 4), { dataTransfer: dragTransfer('2') });
  expect(props.onMove).toHaveBeenCalledWith(2, 4);
  // 幂等：真实浏览器 drop 后仍可能派发 dragend——第二次 onDragDone 纯 no-op
  fireEvent.dragEnd(shellAt(container, 2));
  expect(props.onMove).toHaveBeenCalledTimes(1);
  // 落位重渲染（a@4,b@3,c@5）：旧槽4节点（data-mid=c，带预览样式）随 key 重挂消失
  props.queue = [
    { id: 'a', slot: 4 },
    { id: 'b', slot: 3 },
    { id: 'c', slot: 5 },
  ];
  rerender(<LutSlotRack {...props} />);
  expect(faceAt(container, 4).getAttribute('data-mid')).toBe('a');
  expect(faceAt(container, 4).style.transform).toBe('');
  expect(faceAt(container, 5).getAttribute('data-mid')).toBe('c');
  expect(faceAt(container, 5).style.transform).toBe('');
});

test('预览 F：未 dragStart 直接 dragOver（外来拖拽）——预览层全程 no-op', () => {
  const props = baseProps();
  props.queue = QUEUE_ABC;
  const { container } = setupRack(props);
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 2), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('');
  expect(faceAt(container, 2).style.transform).toBe('');
  expect(faceAt(container, 3).style.transform).toBe('');
});

test('预览 G：cube 单例队列——inert 格不可拖，dragOver 任意格无让位', () => {
  const props = baseProps();
  props.queue = [{ id: 'cube', slot: 5, inert: true }];
  const { container } = setupRack(props);
  fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 5), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 4).style.transform).toBe('');
  expect(faceAt(container, 5).style.transform).toBe('');
});

test('预览 H：reduced motion——悬停有效落点零 transform（布局照旧）', () => {
  const props = baseProps();
  props.queue = QUEUE_ABC;
  const { container } = setupRack(props);
  const w = window as unknown as { matchMedia?: unknown };
  w.matchMedia = vi.fn(() => ({
    matches: true,
    addEventListener: (): void => undefined,
    removeEventListener: (): void => undefined,
  }));
  try {
    fireEvent.dragStart(shellAt(container, 2), { dataTransfer: dragTransfer() });
    fireEvent.dragOver(shellAt(container, 4), { dataTransfer: dragTransfer() });
    expect(faceAt(container, 4).style.transform).toBe('');
  } finally {
    delete w.matchMedia; // 恢复 jsdom 自带（App.test.tsx:408 同款）
  }
});

/* ── 源格隐藏（P2）+ 空槽内衬（P3）：渲染式通道。transform 仍是命令式（预览层
   落在视觉格上），opacity 与内衬显隐走 React 渲染（hook 暴露 hiddenSource/vacated），
   两条通道互不越界。断言队列 A@1 B@2 C@3（占位目标链短、可断链中格无内衬）。 ── */

test('悬停占位目标：源格视觉格透明、来源与目标壳出现内衬，链中格无内衬', () => {
  const props = baseProps();
  props.queue = [{ id: 'a', slot: 1 }, { id: 'b', slot: 2 }, { id: 'c', slot: 3 }];
  const { container } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 1), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 2), { dataTransfer: dragTransfer() });
  // 源格透明（P2）：opacity 走 React 渲染通道（face 的内联 style）
  expect(faceAt(container, 1).style.opacity).toBe('0');
  // 来源壳与目标壳各一个内衬（vacated = {来源, 目标}）：与真实空格视觉格同构同款
  // ——同 .ss-cell empty 类、含槽位号与名称行；aria-hidden、无 role/tabIndex（不进 a11y 树）
  const u1 = underlayIn(shellAt(container, 1));
  const u2 = underlayIn(shellAt(container, 2));
  expect(u1).toBeTruthy();
  expect(u2).toBeTruthy();
  for (const u of [u1, u2] as HTMLElement[]) {
    expect(u.getAttribute('aria-hidden')).toBe('true');
    expect(u.className).toContain('ss-cell');
    expect(u.className).toContain('empty');
    expect(u.querySelector('.ss-name')?.textContent).toBe('空槽位');
    expect(u.getAttribute('role')).toBeNull();
    expect(u.hasAttribute('tabindex')).toBe(false);
  }
  expect((u1 as HTMLElement).querySelector('.ss-num')?.textContent).toBe('01');
  expect((u2 as HTMLElement).querySelector('.ss-num')?.textContent).toBe('02');
  // 链中格（壳3）：无内衬——b、c 的视觉格实时滑向到达位（壳3 的 face 带非空预览 transform）
  expect(underlayIn(shellAt(container, 3))).toBeNull();
  expect(faceAt(container, 3).style.transform).toContain('translate');
});

test('悬停空槽：源格透明 + 来源壳内衬；目标空格无内衬（真空格本身即虚线框）', () => {
  const props = baseProps();
  props.queue = [{ id: 'a', slot: 1 }, { id: 'b', slot: 2 }];
  const { container } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 1), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 3), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 1).style.opacity).toBe('0');
  expect(underlayIn(shellAt(container, 1))).toBeTruthy();
  // 目标空格：vacated 仅 {来源}（hook 状态机已钉）——真空格本身即虚线框，不叠内衬
  expect(underlayIn(shellAt(container, 3))).toBeNull();
  expect(faceAt(container, 3).style.transform).toBe('');
  expect(faceAt(container, 3).style.opacity).toBe('');
});

test('dragEnd / drop 后恢复：opacity 清除、内衬消失', () => {
  const props = baseProps();
  props.queue = [{ id: 'a', slot: 1 }, { id: 'b', slot: 2 }, { id: 'c', slot: 3 }];
  const { container } = setupRack(props);
  // dragEnd（取消路径）：onDragDone 双清 → 透明清除、内衬消失
  fireEvent.dragStart(shellAt(container, 1), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 2), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 1).style.opacity).toBe('0');
  expect(underlayIn(shellAt(container, 1))).toBeTruthy();
  fireEvent.dragEnd(shellAt(container, 1));
  expect(faceAt(container, 1).style.opacity).toBe('');
  expect(underlayIn(shellAt(container, 1))).toBeNull();
  expect(underlayIn(shellAt(container, 2))).toBeNull();
  // drop（落位路径）：同样恢复
  fireEvent.dragStart(shellAt(container, 1), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 2), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 1).style.opacity).toBe('0');
  fireEvent.drop(shellAt(container, 2), { dataTransfer: dragTransfer('1') });
  expect(faceAt(container, 1).style.opacity).toBe('');
  expect(underlayIn(shellAt(container, 1))).toBeNull();
  expect(underlayIn(shellAt(container, 2))).toBeNull();
});

test('重渲染不清命令式 transform（两条通道互不越界）', () => {
  const props = baseProps();
  props.queue = [{ id: 'a', slot: 1 }, { id: 'b', slot: 2 }, { id: 'c', slot: 3 }];
  const { container, rerender } = setupRack(props);
  fireEvent.dragStart(shellAt(container, 1), { dataTransfer: dragTransfer() });
  fireEvent.dragOver(shellAt(container, 2), { dataTransfer: dragTransfer() });
  expect(faceAt(container, 3).style.transform).toContain('translate');
  // 触发一次父层状态变化（重渲染）：命令式 transform 不被清——React 只 diff 自己
  // 声明的样式属性（face 只声明 opacity 与叠放位，从不声明 transform/transition）
  props.autoFill = false;
  rerender(<LutSlotRack {...props} />);
  expect(faceAt(container, 3).style.transform).toContain('translate');
  // 渲染式通道照常在场：源格透明保持、内衬保持（单一事实来源，随状态而非随渲染）
  expect(faceAt(container, 1).style.opacity).toBe('0');
  expect(underlayIn(shellAt(container, 1))).toBeTruthy();
});
