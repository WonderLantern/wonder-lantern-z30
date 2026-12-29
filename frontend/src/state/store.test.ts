// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test } from 'vitest';
import { act, createElement } from 'react';
import { render } from '@testing-library/react';
import { createStore, useStoreValue } from './store';

test('setState 用不可变更新并通知订阅者', () => {
  const s = createStore({ n: 1 });
  const seen: number[] = [];
  s.subscribe(() => seen.push(s.getState().n));
  s.setState(p => ({ n: p.n + 1 }));
  expect(seen).toEqual([2]);
});

test('useStoreValue 只在选中值变化时重渲染', () => {
  const s = createStore({ n: 1, m: 'a' });
  let renders = 0;
  function C() {
    renders++;
    useStoreValue(s, v => v.n);
    return null;
  }
  render(createElement(C));
  act(() => {
    s.setState(p => ({ ...p, m: 'b' }));
  });
  expect(renders).toBe(1);
  act(() => {
    s.setState(p => ({ ...p, n: 2 }));
  });
  expect(renders).toBe(2);
});

test('subscribe 返回的退订函数生效', () => {
  const s = createStore({ n: 0 });
  const seen: number[] = [];
  const off = s.subscribe(() => seen.push(s.getState().n));
  s.setState(p => ({ n: p.n + 1 }));
  off();
  s.setState(p => ({ n: p.n + 1 }));
  expect(seen).toEqual([1]);
});
