// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 删除确认弹窗：标题随 kind、正文随 local 与槽位指称、警示与「不再确认」勾选、
   打开时焦点在「取消」上（Modal.initialFocus）、勾选框每次打开复位。 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { setLang } from '../../i18n/i18n';
import { DeleteSlotConfirm, type DeleteSlotConfirmProps } from './DeleteSlotConfirm';
import type { PendingDelete } from './slotDelete';

const PENDING: PendingDelete = { slot: 3, title: 'Velvia 50', folder: 'E:\\', sig: '3:Velvia 50', wseq: 0 };

function renderDlg(pending: PendingDelete | null, over: Partial<DeleteSlotConfirmProps> = {}) {
  const onConfirm = vi.fn(async () => undefined);
  const onCancel = vi.fn();
  const view = render(<DeleteSlotConfirm pending={pending} kind="lut" local={false} onCancel={onCancel} onConfirm={onConfirm} {...over} />);
  return { ...view, onConfirm, onCancel };
}

test('渲染：标题、正文、警示、默认不勾的复选框、取消与红色删除按钮；打开时焦点在「取消」上', async () => {
  renderDlg(PENDING);
  expect(screen.getByText('删除照片 LUT？')).toBeTruthy();
  expect(screen.getByText('将从存储卡删除LUT03「Velvia 50」。')).toBeTruthy();
  expect(screen.getByText('删除后无法恢复；内置的可以随时重新写入。')).toBeTruthy();
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  expect(screen.getByRole('button', { name: '删除' }).className).toContain('danger');
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: '取消' })));
});

test('kind / local / 无标题：云创标题与 B 前缀、文件夹措辞、只有编号', () => {
  renderDlg({ ...PENDING, slot: 7, title: '' }, { kind: 'np3', local: true });
  expect(screen.getByText('删除云创色彩？')).toBeTruthy();
  expect(screen.getByText('将从文件夹删除B07。')).toBeTruthy();
});

test('英文：语序随模板变化，标题用弯引号', () => {
  setLang('en');
  renderDlg(PENDING);
  expect(screen.getByText('LUT03 “Velvia 50” will be removed from the memory card.')).toBeTruthy();
  setLang('zh');
});

test('勾选 → onConfirm(true)；不勾 → onConfirm(false)；取消与 Esc 只调 onCancel；再打开时勾选框复位', async () => {
  const first = renderDlg(PENDING);
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', { name: '删除' }));
  expect(first.onConfirm).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByRole('button', { name: '取消' }));
  expect(first.onCancel).toHaveBeenCalledOnce();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
  await waitFor(() => expect(first.onCancel).toHaveBeenCalledTimes(2));
  expect(first.onConfirm).toHaveBeenCalledOnce();
  first.unmount();
  const second = renderDlg(PENDING);
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: '删除' }));
  expect(second.onConfirm).toHaveBeenCalledOnce();
  expect(second.onConfirm).toHaveBeenCalledWith(false);
});

test('pending 为 null 不渲染', () => {
  renderDlg(null);
  expect(document.querySelector('.modal-content')).toBeNull();
});
