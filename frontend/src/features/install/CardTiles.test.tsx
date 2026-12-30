// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 存储卡磁贴：每张卡一个 radio 磁贴加「本地文件夹…」入口，选中的带 on、
   aria-checked 与校验标记（✓ / !），busy 全禁用，没有任何卡时不渲染。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { DriveInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { CardTiles } from './CardTiles';

const drives: DriveInfo[] = [
  { path: 'E:\\', name: 'E: (NIKON Z 30)', has_dcim: true, has_z30: true, has_loader_info: true, has_patch: false },
  { path: 'D:\\', name: 'D: (SDXC)', has_dcim: true, has_z30: false, has_loader_info: false, has_patch: false },
];
const noop = { onSelectDrive: () => undefined, onPickLocal: () => undefined };

afterEach(() => {
  cleanup();
  setLang('zh');
});

test('磁贴：每张卡一个磁贴加「本地文件夹…」，选中的带 on 与 aria-checked 和对勾', () => {
  setLang('zh');
  const { container } = render(<CardTiles drives={drives} selected={'E:\\'} local={false} mark="ok" busy={false} {...noop} />);
  const radios = screen.getAllByRole('radio');
  expect(radios.map(r => r.textContent)).toEqual(['E: (NIKON Z 30)✓', 'D: (SDXC)', '本地文件夹…']);
  expect(radios.map(r => r.getAttribute('aria-checked'))).toEqual(['true', 'false', 'false']);
  expect(container.querySelectorAll('.wl-dtile.on')).toHaveLength(1);
});

test('磁贴：点卡回调路径、点本地文件夹回调 onPickLocal；版本不符带警示叹号', () => {
  setLang('zh');
  const onSelectDrive = vi.fn();
  const onPickLocal = vi.fn();
  render(<CardTiles drives={drives} selected={'E:\\'} local={false} mark="warn" busy={false} onSelectDrive={onSelectDrive} onPickLocal={onPickLocal} />);
  fireEvent.click(screen.getByRole('radio', { name: 'E: (NIKON Z 30)!' }));
  expect(onSelectDrive).toHaveBeenCalledWith('E:\\');
  fireEvent.click(screen.getByRole('radio', { name: 'D: (SDXC)' }));
  expect(onSelectDrive).toHaveBeenCalledWith('D:\\');
  fireEvent.click(screen.getByRole('radio', { name: '本地文件夹…' }));
  expect(onPickLocal).toHaveBeenCalledTimes(1);
});

test('磁贴：busy 时全部禁用；没有插入任何卡时不渲染', () => {
  setLang('zh');
  const { container, rerender } = render(<CardTiles drives={drives} selected={null} local mark={null} busy {...noop} />);
  expect(screen.getAllByRole('radio').every(r => (r as HTMLButtonElement).disabled)).toBe(true);
  expect(screen.getByRole('radio', { name: '本地文件夹…' }).getAttribute('aria-checked')).toBe('true');
  rerender(<CardTiles drives={[]} selected={null} local mark={null} busy {...noop} />);
  expect(container.firstChild).toBeNull();
});

test('方向键在磁贴间移动焦点与选中（roving tabindex）', () => {
  setLang('zh');
  const onSelectDrive = vi.fn();
  const onPickLocal = vi.fn();
  render(<CardTiles drives={drives} selected={'E:\\'} local={false} mark={null} busy={false} onSelectDrive={onSelectDrive} onPickLocal={onPickLocal} />);
  const radios = screen.getAllByRole('radio') as HTMLButtonElement[];
  const tile = (i: number): HTMLButtonElement => radios[i]!;
  expect(radios.map(r => r.tabIndex)).toEqual([0, -1, -1]);
  fireEvent.keyDown(tile(0), { key: 'ArrowDown' });
  expect(onSelectDrive).toHaveBeenCalledWith('D:\\');
  expect(document.activeElement).toBe(tile(1));
  fireEvent.keyDown(tile(1), { key: 'ArrowDown' });
  expect(onPickLocal).toHaveBeenCalledTimes(1);
  expect(document.activeElement).toBe(tile(2));
  fireEvent.keyDown(tile(2), { key: 'ArrowUp' });
  expect(onSelectDrive).toHaveBeenLastCalledWith('D:\\');
  expect(document.activeElement).toBe(tile(1));
});
