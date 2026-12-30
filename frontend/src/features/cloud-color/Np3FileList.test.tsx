// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import type { PixSrc } from '../preview/pv';
import { Np3FileList, type Np3FileListProps } from './Np3FileList';
import type { Np3File } from './cloudState';

const FILES: Np3File[] = [
  { path: 'C:/a/Alpha.np3', name: 'Alpha.np3', title: 'Alpha', version: '0310', base_name: 'Tester', has_curve: true },
  { path: 'C:/a/Broken.np3', name: 'Broken.np3', title: '', version: '', base_name: '', has_curve: false, error: '坏文件' },
];
const thumb: PixSrc = { w: 4, h: 3, data: new Uint8ClampedArray(4 * 3 * 4) };

function listProps(over: Partial<Np3FileListProps> = {}): Np3FileListProps {
  return {
    files: FILES,
    slotOf: () => -1,
    focusId: '',
    canThumb: false,
    thumbOf: () => null,
    busy: false,
    onPick: vi.fn(),
    onToggle: vi.fn(),
    onFocus: vi.fn(),
    onPreview: vi.fn(),
    onTitleChange: vi.fn(),
    onRemove: vi.fn(),
    ...over,
  };
}

test('空列表显示空态文案；有文件时渲染卡片：文件名、版本行、相机名输入框、移除按钮', () => {
  const view = render(<Np3FileList {...listProps({ files: [] })} />);
  expect(screen.getByText('还没有 .NP3 文件')).toBeTruthy();
  view.unmount();
  render(<Np3FileList {...listProps()} />);
  expect(screen.getByText('Alpha.np3')).toBeTruthy();
  expect(screen.getByText('NP3 0310 · Tester · 257pt')).toBeTruthy();
  const input = screen.getByLabelText('相机里显示的名字：Alpha.np3') as HTMLInputElement;
  expect(input.value).toBe('Alpha');
  expect(input.maxLength).toBe(31);
  expect(screen.getAllByRole('button', { name: '移除' })).toHaveLength(2);
});

test('读取失败的卡片显示原因，没有角标与输入框，移除仍可用', () => {
  render(<Np3FileList {...listProps()} />);
  expect(screen.getByText('无法读取：坏文件')).toBeTruthy();
  expect(document.querySelectorAll('.np3-fcard.bad input, .np3-fcard.bad .np3-badge')).toHaveLength(0);
});

test('入队的卡片加 on 类与槽位角标；预览焦点的卡片加 np3-focus；有缩略图时画 canvas', () => {
  const props = listProps({ slotOf: p => (p === FILES[0]!.path ? 2 : -1), focusId: FILES[0]!.path, canThumb: true, thumbOf: () => thumb });
  const { container } = render(<Np3FileList {...props} />);
  const tile = container.querySelector('.np3-fcard .np3-tile') as HTMLElement;
  expect(tile.className).toBe('np3-tile on np3-focus');
  expect(tile.querySelector('.np3-badge')?.textContent).toBe('02');
  expect(tile.querySelector('canvas')).toBeTruthy();
});

test('左键卡片主体 = onToggle + onFocus；右键 = onPreview + onFocus；输入框与移除按钮不触发切换', () => {
  const props = listProps();
  render(<Np3FileList {...props} />);
  fireEvent.click(screen.getByText('Alpha.np3'));
  expect(props.onToggle).toHaveBeenCalledWith('C:/a/Alpha.np3');
  expect(props.onFocus).toHaveBeenCalledWith('C:/a/Alpha.np3');
  fireEvent.contextMenu(screen.getByText('Alpha.np3'));
  expect(props.onPreview).toHaveBeenCalledWith('C:/a/Alpha.np3');
  expect(props.onToggle).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText('相机里显示的名字：Alpha.np3'), { target: { value: 'Renamed' } });
  expect(props.onTitleChange).toHaveBeenCalledWith('C:/a/Alpha.np3', 'Renamed');
  fireEvent.click(screen.getAllByRole('button', { name: '移除' })[0] as HTMLElement);
  expect(props.onRemove).toHaveBeenCalledWith('C:/a/Alpha.np3');
  expect(props.onToggle).toHaveBeenCalledTimes(1);
});

test('「选择 .NP3 文件…」触发 onPick；busy 时入口与移除按钮禁用', () => {
  render(<Np3FileList {...listProps({ busy: true })} />);
  expect((screen.getByText('选择 .NP3 文件…') as HTMLButtonElement).disabled).toBe(true);
  for (const b of screen.getAllByRole('button', { name: '移除' })) expect((b as HTMLButtonElement).disabled).toBe(true);
  cleanup();
  const idle = listProps();
  render(<Np3FileList {...idle} />);
  fireEvent.click(screen.getByText('选择 .NP3 文件…'));
  expect(idle.onPick).toHaveBeenCalledTimes(1);
});

test('卡片列表在滚动渐隐容器内，类名全部 np3 命名空间（不与照片 LUT 页撞名）', () => {
  const { container } = render(<Np3FileList {...listProps()} />);
  expect(container.querySelector('.np3-scrollwrap > .np3-scroll > .np3-fgrid > .np3-fcard')).toBeTruthy();
  expect(container.querySelectorAll('.np3-scrollwrap > .np3-fade')).toHaveLength(2);
  const leaked = Array.from(container.querySelectorAll('[class]')).flatMap(el => Array.from(el.classList)).filter(c => c.startsWith('lut-') || c.startsWith('ss-'));
  expect(leaked).toEqual([]);
});
