// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test } from 'vitest';
import { initialAppState, readStoredTheme } from './appStore';

afterEach(() => {
  localStorage.removeItem('theme');
});

test('readStoredTheme 只认 light/dark，其余回落 auto', () => {
  expect(readStoredTheme()).toBe('auto');
  localStorage.setItem('theme', 'light');
  expect(readStoredTheme()).toBe('light');
  localStorage.setItem('theme', 'dark');
  expect(readStoredTheme()).toBe('dark');
  localStorage.setItem('theme', 'junk');
  expect(readStoredTheme()).toBe('auto');
});

test('initialAppState 的默认表', () => {
  const s = initialAppState();
  expect(s).toMatchObject({
    booted: false,
    bootError: null,
    tab: 'build',
    frozen: false,
    lang: 'zh',
    vstat: { state: 'idle' },
    states: { full: true },
    verModalOpen: false,
    updateBanner: null,
  });
  expect(s.settings).toEqual({ mirror: '', custom_prefix: '', advanced: false });
});
