// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test } from 'vitest';
import type { Settings } from '../bridge/types';
import { appStore, confirmDeleteOn, initialAppState, setConfirmDelete } from './appStore';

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
  expect(s.settings).toEqual({ mirror: '', custom_prefix: '', advanced: false, language: 'auto', theme: 'auto', confirm_delete: true });
});

test('confirmDeleteOn / setConfirmDelete：缺键按开启；更新不改动原对象', () => {
  appStore.setState(s => ({ ...s, settings: { ...s.settings, confirm_delete: undefined } as unknown as Settings }));
  expect(confirmDeleteOn()).toBe(true);
  setConfirmDelete(true);
  const before = appStore.getState().settings;
  setConfirmDelete(false);
  expect(confirmDeleteOn()).toBe(false);
  expect(appStore.getState().settings).not.toBe(before);
  expect(before.confirm_delete).toBe(true);
});
