// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods } from '../bridge/api';
import type { BuilderBridge } from '../bridge/api';
import type { DriveInfo } from '../bridge/types';
import {
  applyInitial,
  initialTargetState,
  inspectTarget,
  selectDrive,
  startPollDrives,
  targetStore,
} from './targetStore';
import { cardStatusOf } from './target';

function bridgeWith(call: (m: string, args?: unknown[], ra?: boolean) => Promise<unknown>): BuilderBridge {
  return { call } as unknown as BuilderBridge;
}

const drive = (path: string): DriveInfo => ({ path, name: path, has_dcim: true, has_z30: true, has_loader_info: true, has_patch: true });
const outputs = { patch: 'C:/o/card', loader: 'C:/o/card', lut: 'C:/o/lut', sound: 'C:/o/sound', np3: 'C:/o/np3' };

afterEach(() => {
  setBridgeForTesting(null);
  setMethods([]);
  targetStore.setState(() => initialTargetState());
});

test('selectDrive 同步三个页面 folder 并复位自动槽位', async () => {
  setMethods(['inspect_card']);
  setBridgeForTesting(bridgeWith(async () => ({ ok: false, status: 'missing', lut_slots: [] })));
  selectDrive('E:\\');
  const st = targetStore.getState();
  expect(st.mode).toBe('drive');
  expect(st.path).toBe('E:\\');
  expect(st.folders).toEqual({ lut: 'E:\\', sound: 'E:\\', np3: 'E:\\' });
  expect(st.lutSlotAuto).toBe(true);
  expect(st.np3SlotAuto).toBe(true);
  await vi.waitFor(() => expect(targetStore.getState().card).not.toBeNull());
  expect(targetStore.getState().cardBusy).toBe(false);
});

test('票据守卫：迟到的旧回复不覆盖新状态', async () => {
  setMethods(['inspect_card']);
  let resolveSlow: (v: unknown) => void = () => undefined;
  setBridgeForTesting(bridgeWith((m, args) => {
    if ((args?.[0] as string) === 'E:\\slow') {
      return new Promise(resolve => { resolveSlow = resolve; });
    }
    return Promise.resolve({ ok: true, status: 'match' });
  }));
  targetStore.setState(prev => ({ ...prev, mode: 'drive', path: 'E:\\slow' }));
  const first = inspectTarget();
  await vi.waitFor(() => expect(targetStore.getState().cardBusy).toBe(true));
  targetStore.setState(prev => ({ ...prev, path: 'E:\\fast' }));
  await inspectTarget();
  await vi.waitFor(() => expect(targetStore.getState().card?.status).toBe('match'));
  resolveSlow({ ok: true, status: 'present' });
  await first;
  expect(targetStore.getState().card?.status).toBe('match');
});

test('卡拔出：目标清空且 folders 回退本地默认', async () => {
  setMethods(['list_drives']);
  applyInitial({ drives: [drive('E:\\')], outputs, source: 'C:/WL/Z_30_0120.bin' });
  selectDrive('E:\\');
  setBridgeForTesting(bridgeWith(async () => []));
  const stop = startPollDrives();
  try {
    await vi.waitFor(() => expect(targetStore.getState().folders.lut).toBe('C:/o/lut'));
    expect(targetStore.getState().folders.sound).toBe('C:/o/sound');
    expect(targetStore.getState().folders.np3).toBe('C:/o/np3');
    expect(targetStore.getState().mode).toBeNull();
    expect(targetStore.getState().path).toBe('');
    expect(targetStore.getState().card).toBeNull();
  } finally {
    stop();
  }
});

test('access 回复进入共享卡状态且 status 为 access', async () => {
  setMethods(['inspect_card']);
  setBridgeForTesting(bridgeWith(async () => ({ ok: false, status: 'access', key: 'card_access', detail: 'E:\\', lut_slots: [], np3_slots: [] })));
  targetStore.setState(prev => ({ ...prev, mode: 'drive', path: 'E:\\' }));
  await inspectTarget(true);
  expect(targetStore.getState().card).toMatchObject({ ok: false, status: 'access', key: 'card_access' });
  expect(cardStatusOf(targetStore.getState().card)).toBe('access');
});
