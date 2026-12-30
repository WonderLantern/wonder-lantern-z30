// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* CompareSlider 行为测试（原型 wl-cmp）：左右两层 + 分割线 + 原片/效果角标
   （DOM 胶囊，不随位图缩放变小）、键盘微调、指针拖动。 */
import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { CompareSlider } from './CompareSlider';

afterEach(cleanup);

test('渲染左右两层与分割线；角标是滑条直接子元素且不拦截指针', () => {
  const { container } = render(
    <CompareSlider left={<canvas />} right={<canvas />} labelLeft="原图" labelRight="预设1" />,
  );
  const cmp = container.querySelector('.cmp') as HTMLElement;
  expect(cmp.querySelector('.cmp-left canvas')).toBeTruthy();
  expect(cmp.querySelector('.cmp-right canvas')).toBeTruthy();
  expect(cmp.querySelector('.cmp-handle')).toBeTruthy();
  // 角标在两层之上（不在被裁切的右层里），否则右角标会随分割线被裁掉
  const left = cmp.querySelector(':scope > .cmp-tag.l');
  const right = cmp.querySelector(':scope > .cmp-tag.r');
  expect(left?.textContent).toBe('原图');
  expect(right?.textContent).toBe('预设1');
  expect(left?.getAttribute('aria-hidden')).toBe('true');
  expect(right?.getAttribute('aria-hidden')).toBe('true');
});

test('不传角标时不渲染角标节点', () => {
  const { container } = render(<CompareSlider left={<canvas />} right={<canvas />} />);
  expect(container.querySelectorAll('.cmp-tag')).toHaveLength(0);
});

test('分割线初始 50%，方向键左右各移 2%', () => {
  const { container } = render(<CompareSlider left={<canvas />} right={<canvas />} />);
  const handle = container.querySelector('.cmp-handle') as HTMLElement;
  expect(handle.getAttribute('aria-valuenow')).toBe('50');
  fireEvent.keyDown(handle, { key: 'ArrowLeft' });
  expect(handle.getAttribute('aria-valuenow')).toBe('48');
  fireEvent.keyDown(handle, { key: 'ArrowRight' });
  fireEvent.keyDown(handle, { key: 'ArrowRight' });
  expect(handle.getAttribute('aria-valuenow')).toBe('52');
});

test('指针按下并拖动：分割线跟随指针在滑条内的横向位置', () => {
  const { container } = render(<CompareSlider left={<canvas />} right={<canvas />} />);
  const cmp = container.querySelector('.cmp') as HTMLElement;
  const handle = container.querySelector('.cmp-handle') as HTMLElement;
  let captured = false;
  cmp.setPointerCapture = vi.fn(() => { captured = true; });
  cmp.hasPointerCapture = vi.fn(() => captured);
  cmp.getBoundingClientRect = () => ({ left: 100, width: 400, right: 500, top: 0, height: 300, bottom: 300, x: 100, y: 0, toJSON: () => ({}) });
  fireEvent.pointerDown(handle, { pointerId: 1, clientX: 200 });
  expect(handle.getAttribute('aria-valuenow')).toBe('25');
  fireEvent.pointerMove(cmp, { pointerId: 1, clientX: 100 });
  expect(handle.getAttribute('aria-valuenow')).toBe('0');
  // 未按下的移动不改分割线
  captured = false;
  fireEvent.pointerMove(cmp, { pointerId: 1, clientX: 500 });
  expect(handle.getAttribute('aria-valuenow')).toBe('0');
});

test('点击图片任意位置：分割线跳到点击处，按住可直接继续拖动', () => {
  const { container } = render(<CompareSlider left={<canvas />} right={<canvas />} />);
  const cmp = container.querySelector('.cmp') as HTMLElement;
  const handle = container.querySelector('.cmp-handle') as HTMLElement;
  let captured = false;
  cmp.setPointerCapture = vi.fn(() => { captured = true; });
  cmp.hasPointerCapture = vi.fn(() => captured);
  cmp.getBoundingClientRect = () => ({ left: 100, width: 400, right: 500, top: 0, height: 300, bottom: 300, x: 100, y: 0, toJSON: () => ({}) });
  // 点击右半区 75% 处（不经滑条）
  fireEvent.pointerDown(cmp, { pointerId: 1, clientX: 400 });
  expect(handle.getAttribute('aria-valuenow')).toBe('75');
  expect(captured).toBe(true);
  // 按住不放，接着拖
  fireEvent.pointerMove(cmp, { pointerId: 1, clientX: 300 });
  expect(handle.getAttribute('aria-valuenow')).toBe('50');
});
