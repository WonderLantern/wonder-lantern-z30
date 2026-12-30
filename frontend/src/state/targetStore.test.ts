// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods } from '../bridge/api';
import type { BuilderBridge } from '../bridge/api';
import type { DriveInfo } from '../bridge/types';
import {
  applyInitial,
  checkSource,
  initialTargetState,
  inspectTarget,
  selectDrive,
  setActivePage,
  setCustomFolder,
  setFirmwareSource,
  setOverride,
  setPageBusy,
  setVersionReady,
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

test('selectDrive 同步三个页面 folder', async () => {
  setMethods(['inspect_card']);
  setBridgeForTesting(bridgeWith(async () => ({ ok: false, status: 'missing', lut_slots: [] })));
  selectDrive('E:\\');
  const st = targetStore.getState();
  expect(st.mode).toBe('drive');
  expect(st.path).toBe('E:\\');
  expect(st.folders).toEqual({ lut: 'E:\\', sound: 'E:\\', np3: 'E:\\' });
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

test('applyInitial：已有选择时保留；无卡回退本地默认；单盘或 loader 盘自动选中', () => {
  // 已有 mode → 只刷新 drives/outputs/source，不动选择
  targetStore.setState(prev => ({ ...prev, mode: 'local', path: 'C:/x' }));
  applyInitial({ drives: [drive('E:\\')], outputs, source: 'C:/src' });
  expect(targetStore.getState().mode).toBe('local');
  expect(targetStore.getState().path).toBe('C:/x');
  expect(targetStore.getState().source).toBe('C:/src');
  // 无卡：空 folder 落到本地默认
  targetStore.setState(() => initialTargetState());
  applyInitial({ drives: [], outputs });
  expect(targetStore.getState().folders).toEqual({ lut: 'C:/o/lut', sound: 'C:/o/sound', np3: 'C:/o/np3' });
  expect(targetStore.getState().mode).toBeNull();
  // 用户先敲过 folder → 保留非空值（旧 onVersionReady 语义）
  targetStore.setState(prev => ({ ...prev, folders: { lut: 'D:/mine', sound: '', np3: '' } }));
  applyInitial({ outputs });
  expect(targetStore.getState().folders.lut).toBe('D:/mine');
  expect(targetStore.getState().folders.sound).toBe('C:/o/sound');
  // 单盘无 loader 信息 → 唯一盘自动选中
  targetStore.setState(() => initialTargetState());
  const solo: DriveInfo = { ...drive('F:\\'), has_loader_info: false };
  applyInitial({ drives: [solo], outputs });
  expect(targetStore.getState().mode).toBe('drive');
  expect(targetStore.getState().path).toBe('F:\\');
  // 多盘皆无 loader → 不自动选；任一 loader 盘优先
  targetStore.setState(() => initialTargetState());
  applyInitial({ drives: [solo, { ...drive('G:\\'), has_loader_info: false }], outputs });
  expect(targetStore.getState().mode).toBeNull();
  targetStore.setState(() => initialTargetState());
  applyInitial({ drives: [{ ...drive('H:\\'), has_loader_info: false }, drive('I:\\')], outputs });
  expect(targetStore.getState().path).toBe('I:\\');
});

test('inspectTarget 分页语义：无 folder 清卡、legacy 回落、错误回复为 unknown、np3 门槛 versionReady', async () => {
  // build 页无 folder → 清空卡片
  await inspectTarget();
  expect(targetStore.getState().card).toBeNull();
  expect(targetStore.getState().cardBusy).toBe(false);
  // build 页只有 folder_state → legacy 状态，不调 inspect_card
  targetStore.setState(prev => ({ ...prev, mode: 'local', path: 'C:/x' }));
  setMethods(['folder_state']);
  setBridgeForTesting(bridgeWith(async () => {
    throw new Error('must not call inspect_card');
  }));
  await inspectTarget();
  expect(targetStore.getState().card).toMatchObject({ ok: true, status: 'legacy' });
  // build 页 inspect_card 拒绝 → unknown 卡
  setMethods(['inspect_card']);
  setBridgeForTesting(bridgeWith(async () => {
    throw new Error('worker gone');
  }));
  await inspectTarget();
  expect(targetStore.getState().card).toEqual({ ok: false, status: 'unknown' });
  // np3 页：versionReady 未就绪时不发检查，卡片保持 unknown 占位
  targetStore.setState(() => ({ ...initialTargetState(), page: 'np3', folders: { lut: '', sound: '', np3: 'E:\\' } }));
  setMethods(['inspect_np3_slots']);
  setBridgeForTesting(bridgeWith(async () => ({ ok: true, np3_slots: [] })));
  await inspectTarget();
  expect(targetStore.getState().card).toEqual({ ok: false, status: 'unknown' });
  // versionReady 就绪后发检查
  setVersionReady(true);
  await inspectTarget();
  expect(targetStore.getState().card).toMatchObject({ ok: true });
  // sound 页不检查卡片
  targetStore.setState(prev => ({ ...prev, page: 'sound', card: null, cardBusy: false }));
  await inspectTarget();
  expect(targetStore.getState().card).toBeNull();
});

test('sound 页不发卡片检查也不残留 cardBusy', async () => {
  setMethods(['inspect_card']);
  setBridgeForTesting(bridgeWith(async () => {
    throw new Error('must not inspect on sound page');
  }));
  targetStore.setState(prev => ({ ...prev, page: 'sound', folders: { lut: 'E:\\', sound: 'E:\\', np3: 'E:\\' } }));
  await inspectTarget();
  expect(targetStore.getState().cardBusy).toBe(false);
  expect(targetStore.getState().card).toBeNull();
});

test('setActivePage：同页不重检；翻页按页语义重检', async () => {
  setMethods(['inspect_card', 'inspect_np3_slots']);
  setBridgeForTesting(bridgeWith(async () => ({ ok: true, status: 'match' })));
  targetStore.setState(prev => ({ ...prev, mode: 'drive', path: 'E:\\', folders: { lut: 'E:\\', sound: 'E:\\', np3: 'E:\\' } }));
  setActivePage('build');
  expect(targetStore.getState().card).toBeNull();
  setActivePage('lut');
  await vi.waitFor(() => expect(targetStore.getState().card?.status).toBe('match'));
  // np3 页有 folder 且就绪 → 检查照发
  setVersionReady(true);
  setActivePage('np3');
  await vi.waitFor(() => expect(targetStore.getState().page).toBe('np3'));
});

test('setCustomFolder：build 走 local，其余页各改各的 folder', () => {
  targetStore.setState(prev => ({ ...prev, mode: 'drive', path: 'E:\\' }));
  setCustomFolder('build', 'C:/local');
  expect(targetStore.getState().mode).toBe('local');
  expect(targetStore.getState().path).toBe('C:/local');
  setCustomFolder('lut', 'D:/l');
  setCustomFolder('np3', 'D:/n');
  setCustomFolder('sound', 'D:/s');
  const st = targetStore.getState();
  expect(st.folders).toEqual({ lut: 'D:/l', sound: 'D:/s', np3: 'D:/n' });
});

test('固件源、覆盖选择与版本就绪 setter', () => {
  setFirmwareSource('C:/f.bin', 'wait');
  expect(targetStore.getState()).toMatchObject({ source: 'C:/f.bin', srcState: 'wait' });
  setOverride('patch');
  expect(targetStore.getState().override).toBe('patch');
  setVersionReady(true);
  expect(targetStore.getState().versionReady).toBe(true);
});

test('checkSource：ok 触发构建页复检；异形回复按 missing；空值不查询', async () => {
  setMethods(['check_source', 'inspect_card']);
  setBridgeForTesting(bridgeWith(async (m, args) => {
    if (m === 'check_source') return (args?.[0] as string) === 'C:/WL/Z_30_0120.bin' ? 'ok' : 'garbage';
    return { ok: true, status: 'match' };
  }));
  await checkSource('   ');
  expect(targetStore.getState().srcState).toBe('empty');
  targetStore.setState(prev => ({ ...prev, mode: 'drive', path: 'E:\\' }));
  await checkSource('C:/WL/Z_30_0120.bin');
  expect(targetStore.getState().srcState).toBe('ok');
  expect(targetStore.getState().source).toBe('C:/WL/Z_30_0120.bin');
  await vi.waitFor(() => expect(targetStore.getState().card?.status).toBe('match'));
  // 非法回复一律 missing
  await checkSource('C:/WL/other.bin');
  expect(targetStore.getState().srcState).toBe('missing');
});

test('checkSource：慢回复期间改值 → 旧回复丢弃', async () => {
  setMethods(['check_source']);
  let resolveSlow: (v: unknown) => void = () => undefined;
  setBridgeForTesting(bridgeWith((m, args) => {
    if ((args?.[0] as string) === 'C:/slow.bin') return new Promise(r => { resolveSlow = r; });
    return Promise.resolve('bad');
  }));
  const slow = checkSource('C:/slow.bin');
  await vi.waitFor(() => expect(targetStore.getState().srcState).toBe('wait'));
  await checkSource('C:/fast.bin');
  expect(targetStore.getState().srcState).toBe('bad');
  resolveSlow('ok');
  await slow;
  expect(targetStore.getState().source).toBe('C:/fast.bin');
  expect(targetStore.getState().srcState).toBe('bad');
});

test('驱动轮询：gate 或方法表关闭时不查询；新盘出现时按页自动选中', async () => {
  setMethods(['list_drives']);
  let calls = 0;
  let reply: unknown = [];
  setBridgeForTesting(bridgeWith(async () => {
    calls += 1;
    return reply;
  }));
  const stopGate = startPollDrives({ gate: () => false });
  expect(calls).toBe(0);
  stopGate();
  setMethods([]);
  const stopNoMethod = startPollDrives();
  expect(calls).toBe(0);
  stopNoMethod();
  // build 页：新盘立即自动选中
  setMethods(['list_drives']);
  reply = [drive('F:\\')];
  const stopFresh = startPollDrives();
  await vi.waitFor(() => expect(targetStore.getState().mode).toBe('drive'));
  expect(targetStore.getState().path).toBe('F:\\');
  stopFresh();
  // lut 页且 isUntouched 为假 → 只记录不选中
  targetStore.setState(() => ({ ...initialTargetState(), page: 'lut' }));
  reply = [drive('G:\\')];
  const stopHeld = startPollDrives({ isUntouched: () => false });
  await vi.waitFor(() => expect(targetStore.getState().drives.length).toBe(1));
  expect(targetStore.getState().mode).toBeNull();
  stopHeld();
});

test('首次轮询与 initial 的卡列表相同时保留写入目标和 drivesEpoch', async () => {
  setMethods(['list_drives']);
  applyInitial({ drives: [drive('S:\\')], outputs });
  const list = vi.fn(async () => [drive('S:\\')]);
  setBridgeForTesting(bridgeWith(list));
  vi.useFakeTimers();
  const stop = startPollDrives();
  try {
    await vi.advanceTimersByTimeAsync(0);
    expect(list).toHaveBeenCalledTimes(1);
    expect(targetStore.getState().folders.sound).toBe('S:\\');
    expect(targetStore.getState().drivesEpoch).toBe(0);
  } finally {
    stop();
    vi.useRealTimers();
  }
});

test('切换固件期间拔卡，initial 先于轮询清除已拔出的盘符，保留自选目录', async () => {
  applyInitial({ drives: [drive('E:\\')], outputs });
  setCustomFolder('lut', 'D:/mine');
  applyInitial({ drives: [], outputs: { ...outputs, sound: 'D:/sound' } });
  setMethods(['list_drives']);
  setBridgeForTesting(bridgeWith(async () => []));
  vi.useFakeTimers();
  const stop = startPollDrives();
  try {
    await vi.advanceTimersByTimeAsync(0);
    expect(targetStore.getState()).toMatchObject({
      mode: null, path: '', card: null, cardBusy: false,
      folders: { lut: 'D:/mine', sound: 'D:/sound', np3: outputs.np3 },
    });
  } finally {
    stop();
    vi.useRealTimers();
  }
});

test('驱动器集变化递增 drivesEpoch（页面据此补跑槽位检查）', async () => {
  setMethods(['list_drives']);
  let reply: unknown = [drive('E:\\')];
  setBridgeForTesting(bridgeWith(async () => reply));
  expect(targetStore.getState().drivesEpoch).toBe(0);
  const stop = startPollDrives();
  await vi.waitFor(() => expect(targetStore.getState().drivesEpoch).toBe(1));
  reply = [drive('E:\\'), drive('F:\\')];
  // 第二次变化要等 2.5s 轮询间隔，默认 1s 超时不够
  await vi.waitFor(() => expect(targetStore.getState().drivesEpoch).toBe(2), { timeout: 4000 });
  stop();
});

test('setPageBusy 记录 LUT/NP3 写入忙旗标（轮询 untouched 数据源）', () => {
  expect(targetStore.getState().lutBusy).toBe(false);
  expect(targetStore.getState().np3Busy).toBe(false);
  setPageBusy('lut', true);
  expect(targetStore.getState().lutBusy).toBe(true);
  setPageBusy('np3', true);
  expect(targetStore.getState().np3Busy).toBe(true);
  setPageBusy('lut', false);
  setPageBusy('np3', false);
  expect(targetStore.getState().lutBusy).toBe(false);
  expect(targetStore.getState().np3Busy).toBe(false);
});
