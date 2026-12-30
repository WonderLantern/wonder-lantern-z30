// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// Radix Select 的单测操作 helper（2026-12-25 原生 select 标签退役轮）：
// 打开下拉用 pointerdown（Trigger 的展开钩子），选项用 click（Item 的选择钩子）。
// 原生 <select> 时代的 fireEvent.change 对非原生控件无效。
import { fireEvent } from '@testing-library/react';

/** 打开一个 Radix Select 下拉（点 Trigger）。jsdom 的 button 没有 pointer
 *  capture API，Radix 展开时要调，先补桩。 */
export function openSelect(trigger: HTMLElement): void {
  const el = trigger as HTMLElement & {
    hasPointerCapture?: (id: number) => boolean;
    setPointerCapture?: (id: number) => void;
    releasePointerCapture?: (id: number) => void;
  };
  el.hasPointerCapture ??= () => false;
  el.setPointerCapture ??= () => undefined;
  el.releasePointerCapture ??= () => undefined;
  fireEvent.pointerDown(trigger, { button: 0, pointerType: 'mouse', ctrlKey: false });
}

/** 按 data-testid 点开下拉并选中目标项。testid 可能含盘符反斜杠（E:\），
 *  进 CSS 属性选择器前要转义。 */
export function pickSelectOption(trigger: HTMLElement, optionTestId: string): void {
  openSelect(trigger);
  const esc = typeof CSS !== 'undefined' && CSS.escape
    ? CSS.escape(optionTestId)
    : optionTestId.replace(/[\\"]/g, '\\$&');
  const item = document.querySelector<HTMLElement>(`[data-testid="${esc}"]`);
  if (!item) throw new Error(`select option not found: ${optionTestId}（下拉是否已展开？）`);
  fireEvent.click(item);
}
