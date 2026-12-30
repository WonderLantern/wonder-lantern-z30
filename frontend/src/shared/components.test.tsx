// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useRef, type JSX } from 'react';
import { expect, test, vi } from 'vitest';
import type { DriveInfo } from '../bridge/types';
import { pickSelectOption } from '../test-select';
import { AccessCallout } from './AccessCallout';
import { CompareSlider } from './CompareSlider';
import { Modal } from './Modal';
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

test('CompareSlider 指针拖动：按下捕获后跟随 clientX，未捕获的移动被忽略', () => {
  const { container } = render(<CompareSlider left={<div>原图</div>} right={<div>效果</div>} />);
  const box = container.querySelector('.cmp') as HTMLElement;
  const slider = screen.getByRole('slider');
  expect(slider.getAttribute('aria-valuenow')).toBe('50');
  // jsdom 没有 pointer capture —— 按元素补齐，模拟浏览器“按下即捕获”的语义
  const captured = new Set<number>();
  const rect = { left: 100, top: 0, width: 200, height: 40, right: 300, bottom: 40, x: 100, y: 0 } as DOMRect;
  box.getBoundingClientRect = () => rect;
  box.setPointerCapture = (id: number) => { captured.add(id); };
  box.hasPointerCapture = (id: number) => captured.has(id);
  // 没有任何按下的 move 必须被忽略（拖动处理只认已捕获的 pointerId）
  fireEvent.pointerMove(box, { pointerId: 9, clientX: 300 });
  expect(slider.getAttribute('aria-valuenow')).toBe('50');
  // 按下手柄：clientX 150 → (150-100)/200 = 25%，且该指针被捕获
  fireEvent.pointerDown(slider, { pointerId: 7, clientX: 150 });
  expect(slider.getAttribute('aria-valuenow')).toBe('25');
  expect(captured.has(7)).toBe(true);
  // 按住拖到容器右缘：clientX 300 → 100%
  fireEvent.pointerMove(box, { pointerId: 7, clientX: 300 });
  expect(slider.getAttribute('aria-valuenow')).toBe('100');
  // 其他 pointerId 的 move 依旧被忽略
  fireEvent.pointerMove(box, { pointerId: 8, clientX: 150 });
  expect(slider.getAttribute('aria-valuenow')).toBe('100');
});

test('TargetCard 选中卡隐藏浏览按钮，本地目录只显示按钮不显示输入框', async () => {
  const onSelectDrive = vi.fn();
  const onBrowse = vi.fn();
  const base = { page: 'build' as const, drives, onSelectDrive, onBrowse };
  const { rerender } = render(<TargetCard {...base} out={'E:\\'} />);
  const trigger = screen.getByTestId('build-drive-select');
  // Radix Select：触发器文本 = 选中驱动名；浏览按钮隐藏
  expect(trigger.textContent).toBe('E: (NIKON Z 30)');
  expect(screen.queryByRole('button', { name: '选择文件夹…' })).toBeNull();
  // 点开下拉选中「自定义文件夹」→ 空路径回传（fireEvent.change 对非原生控件无效）
  pickSelectOption(trigger, 'build-drive-opt-custom');
  await waitFor(() => expect(onSelectDrive).toHaveBeenCalledWith(''));
  // 真实页面对 '' 的处理是把 out 换成本地默认输出 —— 浏览按钮随之出现
  rerender(<TargetCard {...base} out={'C:/WL/output/patch'} />);
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  expect(onBrowse).toHaveBeenCalledOnce();
  // 卷名逐字：路径修剪后等于驱动器路径 → 下拉吸收该卷名并隐藏按钮（旧页行为）
  rerender(<TargetCard {...base} out={'  E:\\  '} />);
  expect(screen.getByTestId('build-drive-select').textContent).toBe('E: (NIKON Z 30)');
  expect(screen.queryByRole('button', { name: '选择文件夹…' })).toBeNull();
  // 无驱动器：只有浏览按钮，没有输入框
  rerender(<TargetCard page="lut" drives={[]} out="C:/o/lut" onSelectDrive={onSelectDrive} onBrowse={onBrowse} />);
  expect(screen.queryByTestId('lut-drive-select')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.getByRole('button', { name: '选择文件夹…' })).toBeTruthy();
});

test('Modal open 时显示标题，onClose 回调生效', () => {
  const onClose = vi.fn();
  render(<Modal open title="设置" onClose={onClose}><p>内容</p></Modal>);
  expect(screen.getByText('设置')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '✕' }));
  expect(onClose).toHaveBeenCalledOnce();
});

test('Modal 的 className 追加到内容根节点', () => {
  render(<Modal open title="设置" className="wl-dlg" onClose={() => undefined}><p>内容</p></Modal>);
  expect(document.querySelector('.modal-content.wl-dlg')).toBeTruthy();
});

test('Modal initialFocus：打开时焦点落在指定元素，而不是默认的第一个可聚焦元素', async () => {
  function Host(): JSX.Element {
    const ref = useRef<HTMLButtonElement>(null);
    return (<Modal open title="设置" initialFocus={ref} onClose={() => undefined}><button type="button" ref={ref}>自定义焦点</button></Modal>);
  }
  render(<Host />);
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: '自定义焦点' })));
});
