// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* useSplitDrag 行为测试：按下跳到指针处并夹在上下限内、按住拖动跟随、
   松开后移动无效、方向键 ±16px 从当前渲染宽度起调；宽度经 --pv-w 变量交给 CSS。
   jsdom 无布局——cols 右缘 / 预览卡左缘 / 指针捕获全部打桩（CompareSlider 同款）。 */
import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { useSplitDrag } from './useSplitDrag';

afterEach(cleanup);

function Harness() {
  const split = useSplitDrag();
  return (
    <div className="cols" style={{ width: 800, height: 400, ...split.style }}>
      <div />
      <div
        className="col-drag"
        role="separator"
        tabIndex={0}
        onPointerDown={split.onDown}
        onPointerMove={split.onMove}
        onKeyDown={split.onKey}
      />
      <div />
    </div>
  );
}

function stubLayout(container: HTMLElement, pvLeft: number): void {
  const cols = container.querySelector('.cols') as HTMLElement;
  const drag = container.querySelector('.col-drag') as HTMLElement;
  const pv = drag.nextElementSibling as HTMLElement;
  const rect = (right: number, left: number) => ({
    left, right, width: right - left, top: 0, height: 400, bottom: 400, x: left, y: 0, toJSON: () => ({}),
  });
  cols.getBoundingClientRect = () => rect(800, 0);
  pv.getBoundingClientRect = () => rect(800, pvLeft);
  let captured = false;
  (drag as unknown as { setPointerCapture: unknown }).setPointerCapture = vi.fn(() => { captured = true; });
  (drag as unknown as { hasPointerCapture: unknown }).hasPointerCapture = vi.fn(() => captured);
}

const pvVar = (container: HTMLElement): string =>
  (container.querySelector('.cols') as HTMLElement).style.getPropertyValue('--pv-w');

test('按下即跳到指针处，越过上限时夹到 552', () => {
  const { container } = render(<Harness />);
  stubLayout(container, 420);
  const drag = container.querySelector('.col-drag') as HTMLElement;
  // 800 - 100 = 700 → 上限 552
  fireEvent.pointerDown(drag, { pointerId: 1, clientX: 100 });
  expect(pvVar(container)).toBe('552px');
});

test('按住拖动跟随指针，越过下限时夹到 384；松开后移动无效', () => {
  const { container } = render(<Harness />);
  stubLayout(container, 420);
  const drag = container.querySelector('.col-drag') as HTMLElement;
  fireEvent.pointerDown(drag, { pointerId: 1, clientX: 300 }); // 800-300 = 500
  expect(pvVar(container)).toBe('500px');
  fireEvent.pointerMove(drag, { pointerId: 1, clientX: 700 }); // 800-700 = 100 → 下限 384
  expect(pvVar(container)).toBe('384px');
  // 未按下的移动不改宽度
  (drag as unknown as { hasPointerCapture: (id: number) => boolean }).hasPointerCapture = vi.fn(() => false);
  fireEvent.pointerMove(drag, { pointerId: 1, clientX: 200 });
  expect(pvVar(container)).toBe('384px');
});

test('方向键 ±16px：从当前渲染宽度起调', () => {
  const { container } = render(<Harness />);
  stubLayout(container, 380); // 800 - 380 = 420（未拖过，读当前渲染宽）
  const drag = container.querySelector('.col-drag') as HTMLElement;
  fireEvent.keyDown(drag, { key: 'ArrowRight' });
  expect(pvVar(container)).toBe('436px');
  fireEvent.keyDown(drag, { key: 'ArrowLeft' });
  expect(pvVar(container)).toBe('420px');
});

test('上限随窗口走：宽窗口下最大可拖到窗口宽的一半', () => {
  const prev = window.innerWidth;
  window.innerWidth = 1600; // 一半 = 800，> 保底 552
  try {
    const { container } = render(<Harness />);
    stubLayout(container, 420);
    const drag = container.querySelector('.col-drag') as HTMLElement;
    fireEvent.pointerDown(drag, { pointerId: 1, clientX: 50 }); // 800-50 = 750
    expect(pvVar(container)).toBe('750px');
    fireEvent.pointerMove(drag, { pointerId: 1, clientX: -100 }); // 800-(-100) = 900 → 夹窗口一半
    expect(pvVar(container)).toBe('800px');
  } finally {
    window.innerWidth = prev;
  }
});
