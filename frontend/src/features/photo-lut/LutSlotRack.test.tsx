// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutSlotRack 行为测试（原型 slot-assignment 的 2×8 槽位架，目检五轮改队列绑定
   模型）：16 格、空槽位 / 卡上已有 / 本次写入三种状态（槽位号 + 状态标签 + 名称 +
   缩略图）；黄格点击 = 取消该滤镜、其余格子无反应；黄格可拖拽（拖起记录来源槽位，
   落到黄格/空格 = onMove，卡上已有格不接拖拽）；cap 行 = 说明 + 自动补位勾选 +
   整理按钮 + 已有计数。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { LutSlot } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import type { PixSrc } from '../preview/pv';
import { LutSlotRack, type LutSlotRackProps } from './LutSlotRack';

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

function cellAt(container: HTMLElement, n: number): HTMLElement {
  return container.querySelectorAll('.ss-cell')[n - 1] as HTMLElement;
}

test('渲染 2×8 槽位架共 16 格，空卡空队列时全部为空槽位', () => {
  const { container } = render(<LutSlotRack {...baseProps()} />);
  expect(container.querySelector('.ss-rack')).toBeTruthy();
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells).toHaveLength(16);
  expect(container.querySelectorAll('.ss-cell.empty')).toHaveLength(16);
  // 空槽位：槽位号 + 「空槽位」，没有状态标签
  expect(cellAt(container, 5).querySelector('.ss-num')?.textContent).toBe('05');
  expect(cellAt(container, 5).querySelector('.ss-name')?.textContent).toBe('空槽位');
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
  expect(cellAt(container, 3).classList.contains('new')).toBe(true);
  expect(cellAt(container, 5).classList.contains('new')).toBe(true);
  expect(cellAt(container, 2).classList.contains('new')).toBe(false);
  expect(cellAt(container, 3).querySelector('.ss-num')?.textContent).toBe('03');
  expect(cellAt(container, 3).querySelector('.ss-stt')?.textContent).toBe('新写入');
  expect(cellAt(container, 3).querySelector('.ss-name')?.textContent).toBe('甲');
  // 缩略图按队列成员 id 取；取不到（p2 无网格）时留占位底，不画 canvas
  expect(props.thumbOf).toHaveBeenCalledWith('p1');
  expect(cellAt(container, 3).querySelector('canvas')).toBeTruthy();
  expect(cellAt(container, 5).querySelector('canvas')).toBeNull();
  expect(container.querySelectorAll('.ss-cell.new')).toHaveLength(2);
});

test('cube 文件成员（inert）：显示卷名，不画缩略图；不可点不可拖，提示为写入说明', () => {
  const props = baseProps();
  props.queue = [{ id: 'cube', slot: 5, inert: true }];
  props.nameOf = () => 'MyCube';
  props.canThumb = true;
  const { container } = render(<LutSlotRack {...props} />);
  const cell = cellAt(container, 5);
  expect(cell.classList.contains('new')).toBe(true);
  expect(cell.querySelector('.ss-name')?.textContent).toBe('MyCube');
  expect(cell.querySelector('canvas')).toBeNull();
  // 惰性：不可拖拽，点击/拖放都不触发回调
  expect(cell.draggable).toBe(false);
  fireEvent.click(cell);
  expect(props.onCancel).not.toHaveBeenCalled();
  fireEvent.drop(cell, { dataTransfer: { getData: () => '5' } });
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
  const has1 = cellAt(container, 1);
  expect(has1.classList.contains('has')).toBe(true);
  expect(has1.querySelector('.ss-stt')?.textContent).toBe('卡上已有');
  expect(has1.querySelector('.ss-name')?.textContent).toBe('T1');
  expect(props.cardThumbOf).toHaveBeenCalledWith('film');
  expect(cellAt(container, 2).querySelector('canvas')).toBeTruthy();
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
  const cell = cellAt(container, 3);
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
  fireEvent.dragStart(cellAt(container, 3), { dataTransfer: { setData } });
  expect(setData).toHaveBeenCalledWith('text/plain', '3');
  const getData = vi.fn(() => '3');
  fireEvent.drop(cellAt(container, 9), { dataTransfer: { getData } });
  expect(props.onMove).toHaveBeenCalledWith(3, 9);
  // 落到另一黄格同样触发（插入挤占语义由父层裁决）
  const getData2 = vi.fn(() => '3');
  fireEvent.drop(cellAt(container, 7), { dataTransfer: { getData: getData2 } });
  expect(props.onMove).toHaveBeenCalledWith(3, 7);
});

test('卡上已有格不接拖拽（滤镜不覆盖卡上已有内容）', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(2)];
  props.queue = [{ id: 'p1', slot: 3 }];
  const { container } = render(<LutSlotRack {...props} />);
  fireEvent.drop(cellAt(container, 2), { dataTransfer: { getData: () => '3' } });
  expect(props.onMove).not.toHaveBeenCalled();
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
