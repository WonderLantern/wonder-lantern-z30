// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting } from './bridge/api';

afterEach(() => {
  setBridgeForTesting(null);
  window.location.hash = '';
});

test('入口在桥就绪前挂起，就绪后渲染 App 并标记 __APP_READY__', async () => {
  document.body.innerHTML = '<div id="app"></div>';
  window.location.hash = '#mock';
  await import('./main');
  // resolveBridge 与渲染各需一个微任务
  await new Promise(r => setTimeout(r, 0));
  expect(window.__APP_READY__).toBe(true);
  expect(document.querySelector('#app')?.firstChild).not.toBeNull();
});

test('找不到 #app 挂载点时报错', async () => {
  vi.resetModules(); // 否则命中最上面的模块缓存，不会重新执行
  document.body.innerHTML = '';
  window.location.hash = '#mock';
  await expect(import('./main')).rejects.toThrow('找不到 #app 挂载点');
});
