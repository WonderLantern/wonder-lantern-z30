// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import type { DriveInfo } from '../bridge/types';
import { AccessCallout } from './AccessCallout';
import { CompareSlider } from './CompareSlider';
import { Modal } from './Modal';
import { SlotsGrid } from './SlotsGrid';
import { TargetCard } from './TargetCard';

const drives: DriveInfo[] = [
  { path: 'E:\\', name: 'E: (NIKON Z 30)', has_dcim: true, has_z30: true, has_loader_info: true, has_patch: true },
  { path: '/Volumes/NIKON Z 30 ', name: '/Volumes/NIKON Z 30', has_dcim: true, has_z30: true, has_loader_info: true, has_patch: false },
];

test('AccessCallout 显示错误文案与允许访问按钮', () => {
  const onRetry = vi.fn();
  render(<AccessCallout result={{ ok: false, status: 'access', key: 'card_access', detail: 'E:\\' }} onRetry={onRetry} />);
  expect(screen.getByText('请在 macOS 窗口中确认存储卡，才能检查并写入文件。')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '允许访问…' }));
  expect(onRetry).toHaveBeenCalledOnce();
  const { container } = render(<AccessCallout result={null} onRetry={onRetry} />);
  expect(container.querySelector('.verdict')).toBeNull();
});

test('CompareSlider 初始 50%，ArrowLeft 后变为 48%', () => {
  render(<CompareSlider left={<div>原图</div>} right={<div>效果</div>} />);
  const slider = screen.getByRole('slider');
  expect(slider.getAttribute('aria-valuemin')).toBe('0');
  expect(slider.getAttribute('aria-valuemax')).toBe('100');
  expect(slider.getAttribute('aria-valuenow')).toBe('50');
  fireEvent.keyDown(slider, { key: 'ArrowLeft' });
  expect(slider.getAttribute('aria-valuenow')).toBe('48');
  fireEvent.keyDown(slider, { key: 'ArrowRight' });
  expect(slider.getAttribute('aria-valuenow')).toBe('50');
});

test('TargetCard 有驱动器时选择卡隐藏自定义输入', () => {
  const onSelectDrive = vi.fn();
  const onCustomChange = vi.fn();
  const base = { page: 'build' as const, drives, onSelectDrive, onBrowse: () => undefined, onCustomChange };
  const { rerender } = render(<TargetCard {...base} out={'E:\\'} />);
  const select = screen.getByRole('combobox') as HTMLSelectElement;
  expect(select.value).toBe('E:\\');
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.change(select, { target: { value: '' } });
  expect(onSelectDrive).toHaveBeenCalledWith('');
  // 真实页面对 '' 的处理是把 out 换成本地默认输出 —— 输入框随之出现
  rerender(<TargetCard {...base} out={'C:/WL/output/patch'} />);
  const input = screen.getByRole('textbox') as HTMLInputElement;
  expect(input.value).toBe('C:/WL/output/patch');
  expect(select.value).toBe('');
  fireEvent.change(input, { target: { value: '  E:\\  ' } });
  expect(onCustomChange).toHaveBeenCalledWith('  E:\\  ');
  // 输入的路径修剪后等于驱动器路径 → 下拉吸收该卷名并隐藏输入框（旧页行为）
  rerender(<TargetCard {...base} out={'  E:\\  '} />);
  expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe('E:\\');
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.change(select, { target: { value: 'E:\\' } });
  expect(onSelectDrive).toHaveBeenCalledWith('E:\\');
  // 无驱动器：只有输入框和浏览按钮
  rerender(<TargetCard page="lut" drives={[]} out="C:/o/lut" onSelectDrive={onSelectDrive} onBrowse={() => undefined} onCustomChange={onCustomChange} />);
  expect(screen.queryByRole('combobox')).toBeNull();
  expect((screen.getByRole('textbox') as HTMLInputElement).value).toBe('C:/o/lut');
  expect(screen.getByRole('button', { name: '浏览…' })).toBeTruthy();
});

test('SlotsGrid 渲染槽位与标题', () => {
  const onPick = vi.fn();
  const items = [
    { slot: 1, exists: true, title: 'Film' },
    { slot: 2, exists: false, title: '' },
  ];
  render(<SlotsGrid items={items} labelOf={it => it.title || String(it.slot)} onPick={onPick} />);
  const filled = screen.getByRole('listitem', { name: 'Film' });
  expect(filled.className).toContain('filled');
  expect(screen.getByRole('listitem', { name: '2' })).toBeTruthy();
  fireEvent.click(filled);
  expect(onPick).toHaveBeenCalledWith(1);
});

test('Modal open 时显示标题，onClose 回调生效', () => {
  const onClose = vi.fn();
  render(<Modal open title="设置" onClose={onClose}><p>内容</p></Modal>);
  expect(screen.getByText('设置')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '✕' }));
  expect(onClose).toHaveBeenCalledOnce();
});
