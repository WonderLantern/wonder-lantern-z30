// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* LutSlotStrip 行为测试：16 格渲染、写入范围徽章与缩略图、卡上已有徽章、
   点格子改起始位置、越界截断、降级占位。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { LutSlot } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import type { PixSrc } from '../preview/pv';
import { LutSlotStrip } from './LutSlotStrip';

const SLOT = (n: number): LutSlot => ({ slot: n, exists: true, title: `T${n}` });
const thumb: PixSrc = { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) };

function baseProps() {
  return {
    slotsInfo: [] as readonly LutSlot[],
    startSlot: 1,
    count: 0,
    pickedIds: [] as readonly string[],
    canThumb: false,
    thumbOf: (): PixSrc | null => null,
    usedCount: 0,
    onPick: vi.fn(),
  };
}

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('渲染 16 个格子，空卡时全部为占位且无徽章', () => {
  const { container } = render(<LutSlotStrip {...baseProps()} />);
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells).toHaveLength(16);
  expect(container.querySelectorAll('.ss-cell.new')).toHaveLength(0);
  expect(container.querySelectorAll('.ss-cell em')).toHaveLength(0);
  expect(screen.getByText('卡上的 16 个槽位 · 黄色 = 本次写入 · 点击槽位可改位置')).toBeTruthy();
  expect(screen.getByText('已有 0 个')).toBeTruthy();
});

test('写入范围内的格子加 new 类、徽章显示「新」、有缩略图时是 canvas', () => {
  const props = baseProps();
  props.startSlot = 3;
  props.count = 2;
  props.pickedIds = ['p1', 'p2'];
  props.canThumb = true;
  props.thumbOf = () => thumb;
  const { container } = render(<LutSlotStrip {...props} />);
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells[2].classList.contains('new')).toBe(true);
  expect(cells[3].classList.contains('new')).toBe(true);
  expect(cells[1].classList.contains('new')).toBe(false);
  expect(cells[2].querySelector('em')?.textContent).toBe('新');
  expect(cells[2].querySelector('canvas')).toBeTruthy();
  expect(cells[1].querySelector('canvas')).toBeNull();
});

test('卡上已有的格子（范围外）徽章显示槽位号', () => {
  const props = baseProps();
  props.slotsInfo = [SLOT(1)];
  props.startSlot = 3;
  props.usedCount = 1;
  const { container } = render(<LutSlotStrip {...props} />);
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells[0].querySelector('em')?.textContent).toBe('01');
  expect(cells[0].classList.contains('new')).toBe(false);
  expect(screen.getByText('已有 1 个')).toBeTruthy();
});

test('点击格子触发 onPick 传槽位号', () => {
  const props = baseProps();
  render(<LutSlotStrip {...props} />);
  fireEvent.click(screen.getByRole('button', { name: 'LUT07' }));
  expect(props.onPick).toHaveBeenCalledWith(7);
});

test('写入范围越过 LUT16 时越界项不标新', () => {
  const props = baseProps();
  props.startSlot = 16;
  props.count = 2;
  const { container } = render(<LutSlotStrip {...props} />);
  const cells = container.querySelectorAll('.ss-cell');
  expect(cells[15].classList.contains('new')).toBe(true);
  expect(container.querySelectorAll('.ss-cell.new')).toHaveLength(1);
});

test('canThumb=false 或缩略图缺失时写入格显示占位底不加 canvas', () => {
  const props = baseProps();
  props.startSlot = 3;
  props.count = 2;
  props.pickedIds = ['p1', 'p2'];
  const { container } = render(<LutSlotStrip {...props} />);
  expect(container.querySelectorAll('.ss-cell canvas')).toHaveLength(0);
  expect(container.querySelectorAll('.ss-cell.new .ss-th')).toHaveLength(2);
});
