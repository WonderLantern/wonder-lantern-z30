// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* SndSlotTiles 的被测语义：五个位置一行的大格子（div[role=button]，试听按钮
   需要嵌套所以格子不能是 <button>）——标题、卡上路径、状态行；Enter/Space
   触发选中且空格不滚动页面，busy 时点击无效；canRead 且卡上已有的格子底部
   有试听按钮（stopPropagation 不触发选中，播放中变「停止」）；类名全部
   snd 命名空间，不与照片 LUT / 云创页撞名。 */

import { afterEach, expect, test, vi } from 'vitest';
import { cleanup, fireEvent, render } from '@testing-library/react';
import { setLang } from '../../i18n/i18n';
import { SndSlotTiles, type SndSlotTilesProps } from './SndSlotTiles';
import type { SoundSlotInfo } from './soundState';

afterEach(() => {
  cleanup();
  setLang('zh');
});

const FILL: SoundSlotInfo[] = [
  { slot: 'root', exists: true, duration_ms: 900 }, { slot: '1', exists: true, duration_ms: 1000 },
  { slot: '2', exists: false }, { slot: '3', exists: false }, { slot: '4', exists: true },
];
const base = (over: Partial<SndSlotTilesProps> = {}): SndSlotTilesProps => ({ selected: 'root', busy: false, onSelect: vi.fn(), ...over });
const tile = (c: HTMLElement, id: string): HTMLElement => c.querySelector(`[data-testid="snd-tile-${id}"]`) as HTMLElement;

test('五个位置一行：标题、卡上路径、状态文案；不传位置表时状态行为空', () => {
  const { container, unmount } = render(<SndSlotTiles {...base()} />);
  expect(container.querySelectorAll('.snd-tiles > .snd-tile')).toHaveLength(5);
  expect(tile(container, 'root').textContent).toContain('主快门声');
  expect(tile(container, 'root').querySelector('code')?.textContent).toBe('SHUTTER.WAV');
  expect(tile(container, '3').querySelector('code')?.textContent).toBe('SHUTTER/3.WAV');
  expect(tile(container, '3').querySelector('.note')?.textContent).toBe('');
  unmount();
  const view = render(<SndSlotTiles {...base({ slots: FILL })} />);
  expect(tile(view.container, 'root').querySelector('.note')?.textContent).toBe('本次写入（替换原有的 0.9 s）');
  expect(tile(view.container, '1').querySelector('.note')?.textContent).toBe('已有 · 1.0 s');
  expect(tile(view.container, '3').querySelector('.note')?.textContent).toBe('空');
  expect(tile(view.container, '4').querySelector('.note')?.textContent).toBe('已有');
});

test('选中格 on 类 + aria-pressed；点击与 Enter / Space 触发选中，空格不滚动页面；busy 时点击无效', () => {
  const onSelect = vi.fn();
  const props = base({ onSelect });
  const { container } = render(<SndSlotTiles {...props} />);
  expect(tile(container, 'root').className).toBe('snd-tile on');
  expect(tile(container, 'root').getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(tile(container, '2'));
  fireEvent.keyDown(tile(container, '3'), { key: 'Enter' });
  expect(fireEvent.keyDown(tile(container, '4'), { key: ' ' })).toBe(false);
  expect(onSelect.mock.calls).toEqual([['2'], ['3'], ['4']]);
  fireEvent.keyDown(tile(container, '4'), { key: 'a' });
  expect(onSelect).toHaveBeenCalledTimes(3);
  cleanup();
  const busy = base({ busy: true });
  const b = render(<SndSlotTiles {...busy} />);
  expect(tile(b.container, 'root').getAttribute('aria-disabled')).toBe('true');
  fireEvent.click(tile(b.container, '1'));
  expect(busy.onSelect).not.toHaveBeenCalled();
});

test('canRead 且卡上已有：格子底部有试听按钮，点击不触发选中；播放中标签变「停止」；空位置与未知状态没有', () => {
  const props = base({ slots: FILL, canRead: true, playing: '1', onPlay: vi.fn() });
  const { container } = render(<SndSlotTiles {...props} />);
  const listen = (id: string): HTMLElement | null => tile(container, id).querySelector('.snd-try');
  expect(container.querySelectorAll('.snd-try')).toHaveLength(3);          // root / 1 / 4
  expect(listen('2')).toBeNull();
  expect(listen('1')?.textContent).toBe('停止');
  expect(listen('root')?.textContent).toBe('▶ 试听');
  expect(listen('root')?.getAttribute('aria-label')).toBe('试听卡上的「主快门声」');
  fireEvent.click(listen('root') as HTMLElement);
  expect(props.onPlay).toHaveBeenCalledWith('root');
  expect(props.onSelect).not.toHaveBeenCalled();
  cleanup();
  const none = render(<SndSlotTiles {...base({ slots: FILL })} />);
  expect(none.container.querySelector('.snd-try')).toBeNull();
});

test('类名全部 snd 命名空间（不与照片 LUT / 云创页撞名）', () => {
  const { container } = render(<SndSlotTiles {...base({ slots: FILL, canRead: true })} />);
  const leaked = Array.from(container.querySelectorAll('[class]')).flatMap(el => Array.from(el.classList))
    .filter(c => c.startsWith('lut-') || c.startsWith('ss-') || c.startsWith('np3-') || c === 'pv');
  expect(leaked).toEqual([]);
});
