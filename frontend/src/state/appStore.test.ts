// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test } from 'vitest';
import { initialAppState } from './appStore';

test('initialAppState 的默认表', () => {
  const s = initialAppState();
  expect(s).toMatchObject({
    booted: false,
    bootError: null,
    tab: 'build',
    frozen: false,
    lang: 'zh',
    theme: 'auto',
    vstat: { state: 'idle' },
    states: { full: true },
    verModalOpen: false,
    updateBanner: null,
  });
  expect(s.settings).toEqual({ mirror: '', custom_prefix: '', advanced: false, language: 'auto', theme: 'auto' });
});
