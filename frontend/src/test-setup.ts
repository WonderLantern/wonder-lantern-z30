// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// vitest 全局 setup（vite.config.ts test.setupFiles）。jsdom 缺 Radix Select
// 依赖的浏览器 API：PointerEvent（Trigger 用 pointerdown 展开下拉）与
// ResizeObserver（popper 定位测量）。补最小桩，只在缺失时注入。
class FakePointerEvent extends MouseEvent {
  pointerId: number;
  pointerType: string;
  isPrimary: boolean;
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init);
    this.pointerId = init.pointerId ?? 1;
    this.pointerType = init.pointerType ?? '';
    this.isPrimary = init.isPrimary ?? true;
  }
}
if (typeof window !== 'undefined' && !window.PointerEvent) {
  (window as unknown as Record<string, unknown>).PointerEvent = FakePointerEvent;
}
if (typeof window !== 'undefined' && !window.ResizeObserver) {
  (window as unknown as Record<string, unknown>).ResizeObserver = class {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  };
}
