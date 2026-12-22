// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { InitialInfo, VersionSel, VersionStatus, VersionsInfo } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { appStore, initialAppState } from '../../state/appStore';
import { initialTargetState, targetStore } from '../../state/targetStore';
import {
  applyBuilderUpdate,
  availableUpdate,
  chooseVersion,
  cmpVer,
  isLatest,
  landInitial,
  loadVersions,
  pickInstantSelection,
  refreshVersionsBg,
  runBoot2,
  stopVersionPoll,
  verLabel,
} from './versionFlow';

/** 命名方法桩：versionFlow 直接调用 bridge.versions()/select_version() 等，
 *  仅 landInitial 的 callApi('initial') 走模块级桥的 call。 */
function bridgeWith(dispatch: Record<string, (arg?: unknown) => unknown>): BuilderBridge {
  const b = {
    versions: (refresh?: boolean) => Promise.resolve(dispatch.versions?.(refresh ?? false)),
    select_version: (sel: VersionSel) => Promise.resolve(dispatch.select_version?.(sel)),
    version_status: () => Promise.resolve(dispatch.version_status?.()),
    builder_update: () => Promise.resolve(dispatch.builder_update?.()),
    call: (m: string, args?: unknown[]) => Promise.resolve(dispatch[m]?.(args)),
  };
  return b as unknown as BuilderBridge;
}

const versInfo = (over: Partial<VersionsInfo> = {}): VersionsInfo => ({
  online: true,
  error: '',
  mirror: '',
  checked_at: 0,
  stale: false,
  latest: { name: 'v0.7.0', sha: 'abc1234def' },
  releases: [],
  tags: [],
  branches: [],
  downloaded: [],
  builtin: { label: 'v0.7.0', is_latest: true },
  ...over,
});

const initialReply: InitialInfo = {
  drives: [],
  builtin_luts: [],
  outputs: { patch: 'C:/o/card', loader: 'C:/o/card', lut: 'C:/o/lut', sound: 'C:/o/sound', np3: 'C:/o/np3' },
  source: 'C:/WL/Z_30_0120.bin',
  presets: ['p1', 'p2'],
  full: ['f1'],
  lut_precise: true,
};

const relSel: VersionSel = { kind: 'release', name: 'v0.6.8', sha: 'rel068' };

beforeEach(() => {
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
  setBridgeForTesting(null);
  setMethods([]);
  stopVersionPoll();
});

afterEach(() => {
  stopVersionPoll();
  vi.useRealTimers();
  setBridgeForTesting(null);
  setMethods([]);
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
});

describe('cmpVer / verLabel / isLatest', () => {
  test('cmpVer 按段比较，缺段按 0', () => {
    expect(cmpVer('v0.10.0', 'v0.9.0')).toBeGreaterThan(0);
    expect(cmpVer('v0.6.8', 'v0.6.9')).toBeLessThan(0);
    expect(cmpVer('v1.0', 'v1.0.0')).toBe(0);
  });

  test('verLabel：builtin 带版本、local/branch/commit 各自形态', () => {
    appStore.setState(s => ({ ...s, vers: versInfo() }));
    expect(verLabel(null)).toBe('');
    expect(verLabel({ kind: 'builtin', name: '' })).toBe(`${t('builtin')} v0.7.0`);
    appStore.setState(s => ({ ...s, vers: versInfo({ builtin: { label: 'local', is_latest: false } }) }));
    expect(verLabel({ kind: 'builtin', name: '' })).toBe(t('builtin'));
    expect(verLabel({ kind: 'local' })).toBe(t('local_src'));
    expect(verLabel({ kind: 'branch', name: 'main', sha: 'abc1234def5678' })).toBe('main @ abc1234');
    expect(verLabel({ kind: 'commit', sha: 'abc1234def5678' })).toBe('abc1234');
    expect(verLabel({ kind: 'release', name: 'v0.6.8' })).toBe('v0.6.8');
  });

  test('isLatest：sha 相等、builtin.is_latest、release 段比较三种判定', () => {
    appStore.setState(s => ({ ...s, vers: versInfo() }));
    expect(isLatest(null)).toBe(false);
    expect(isLatest({ kind: 'release', name: 'v0.9.0', sha: 'abc1234def' })).toBe(true);
    expect(isLatest({ kind: 'builtin', name: '' })).toBe(true);
    expect(isLatest({ kind: 'release', name: 'v0.7.0', sha: 'other' })).toBe(true);
    expect(isLatest({ kind: 'release', name: 'v0.6.1', sha: 'other' })).toBe(false);
    expect(isLatest({ kind: 'branch', name: 'main' })).toBe(false);
    // 没有 latest 信息时一律不算最新
    appStore.setState(s => ({ ...s, vers: versInfo({ latest: null }) }));
    expect(isLatest({ kind: 'builtin', name: '' })).toBe(false);
  });
});

describe('availableUpdate', () => {
  test('ready 且选中旧 release → 给出最新 release；其余情形不给', () => {
    const older = versInfo({ latest: { name: 'v0.7.0', sha: 'abc1234def' } });
    appStore.setState(s => ({ ...s, vers: older, vstat: { state: 'ready', sel: relSel } }));
    expect(availableUpdate()).toEqual({ name: 'v0.7.0', sha: 'abc1234def' });
    // 未就绪不给
    appStore.setState(s => ({ ...s, vstat: { state: 'downloading', sel: relSel } }));
    expect(availableUpdate()).toBeNull();
    // 已是最新不给
    appStore.setState(s => ({ ...s, vstat: { state: 'ready', sel: { kind: 'release', name: 'v0.7.0', sha: 'x' } } }));
    expect(availableUpdate()).toBeNull();
    // builtin 非冻结不给（冻结才提示换版本）
    appStore.setState(s => ({
      ...s,
      vstat: { state: 'ready', sel: { kind: 'builtin', name: '' } },
      frozen: false,
      vers: versInfo({ builtin: { label: 'v0.7.0', is_latest: false } }),
    }));
    expect(availableUpdate()).toBeNull();
    appStore.setState(s => ({ ...s, frozen: true }));
    expect(availableUpdate()).toEqual({ name: 'v0.7.0', sha: 'abc1234def' });
    // local/branch/commit 不给
    appStore.setState(s => ({ ...s, frozen: false, vstat: { state: 'ready', sel: { kind: 'local' } } }));
    expect(availableUpdate()).toBeNull();
    appStore.setState(s => ({ ...s, vstat: { state: 'ready', sel: { kind: 'branch', name: 'main' } } }));
    expect(availableUpdate()).toBeNull();
  });
});

describe('pickInstantSelection', () => {
  test('默认与冻结/高级各分支', () => {
    // 无任何信息 → builtin
    expect(pickInstantSelection()).toEqual({ kind: 'builtin', name: '' });
    // 冻结且已下载新 release（builtin 无版本号）→ 选该 release
    appStore.setState(s => ({
      ...s,
      frozen: true,
      vers: versInfo({ downloaded: [{ sha: 'rel068', label: 'v0.6.8' }], builtin: { label: 'local', is_latest: false } }),
    }));
    expect(pickInstantSelection()).toEqual({ kind: 'release', name: 'v0.6.8', sha: 'rel068' });
    // 非冻结即便有下载也回 builtin
    appStore.setState(s => ({ ...s, frozen: false }));
    expect(pickInstantSelection()).toEqual({ kind: 'builtin', name: '' });
    // 冻结但 builtin 更新 → builtin
    appStore.setState(s => ({
      ...s,
      frozen: true,
      vers: versInfo({ downloaded: [{ sha: 'rel068', label: 'v0.6.8' }], builtin: { label: 'v0.7.0', is_latest: false } }),
    }));
    expect(pickInstantSelection()).toEqual({ kind: 'builtin', name: '' });
    // 高级模式且上次选择仍缓存 → 沿用
    const cached: VersionSel = { kind: 'commit', sha: 'cached1' };
    appStore.setState(s => ({
      ...s,
      frozen: false,
      settings: { mirror: '', custom_prefix: '', advanced: true },
      selection: cached,
      vers: versInfo({ downloaded: [{ sha: 'cached1', label: 'abc' }] }),
    }));
    expect(pickInstantSelection()).toEqual(cached);
    // 高级模式但缓存已清 → builtin
    appStore.setState(s => ({ ...s, vers: versInfo() }));
    expect(pickInstantSelection()).toEqual({ kind: 'builtin', name: '' });
    // builtin/local 选择总是可沿用
    appStore.setState(s => ({ ...s, selection: { kind: 'local' } }));
    expect(pickInstantSelection()).toEqual({ kind: 'local' });
  });
});

describe('loadVersions / applyBuilderUpdate / refreshVersionsBg', () => {
  test('loadVersions 记录列表并翻转 checkingVers', async () => {
    let resolveVers: (v: VersionsInfo) => void = () => undefined;
    const b = bridgeWith({
      versions: () => new Promise<VersionsInfo>(r => { resolveVers = r; }),
    });
    const p = loadVersions(b, true);
    await new Promise(r => setTimeout(r, 0));
    expect(appStore.getState().checkingVers).toBe(true);
    resolveVers(versInfo());
    await p;
    expect(appStore.getState().vers).toEqual(versInfo());
    expect(appStore.getState().checkingVers).toBe(false);
  });

  test('loadVersions 非对象回复 → vers 置 null', async () => {
    const b = bridgeWith({ versions: () => 'garbage' });
    await loadVersions(b, false);
    expect(appStore.getState().vers).toBeNull();
    expect(appStore.getState().checkingVers).toBe(false);
  });

  test('applyBuilderUpdate 只在 ok+newer 时出横幅', () => {
    applyBuilderUpdate({ ok: true, newer: false });
    expect(appStore.getState().updateBanner).toBeNull();
    applyBuilderUpdate('nope');
    expect(appStore.getState().updateBanner).toBeNull();
    applyBuilderUpdate({ ok: true, newer: true, latest: 'builder-v1.2.3', url: 'u1', mirror_url: 'm1' });
    expect(appStore.getState().updateBanner).toEqual({ latest: '1.2.3', url: 'u1', mirrorUrl: 'm1' });
    applyBuilderUpdate({ ok: true, newer: true, latest: 'builder-v2.0.0', url: 'u2' });
    expect(appStore.getState().updateBanner).toEqual({ latest: '2.0.0', url: 'u2', mirrorUrl: 'u2' });
  });

  test('refreshVersionsBg：成功刷新、失败保旧表、冻结时带 builder_update', async () => {
    appStore.setState(s => ({ ...s, vers: versInfo({ checked_at: 1 }) }));
    const called: string[] = [];
    const b = bridgeWith({
      versions: () => {
        called.push('versions');
        return Promise.reject(new Error('offline'));
      },
      builder_update: () => {
        called.push('builder_update');
        return { ok: true, newer: true, latest: 'builder-v9.9.9', url: 'u' };
      },
    });
    appStore.setState(s => ({ ...s, frozen: true }));
    await refreshVersionsBg(b);
    expect(appStore.getState().vers?.checked_at).toBe(1);
    expect(appStore.getState().checkingVers).toBe(false);
    expect(appStore.getState().updateBanner).toMatchObject({ latest: '9.9.9' });
    expect(called).toEqual(['versions', 'builder_update']);
  });

  test('refreshVersionsBg：checkingVers 进行中直接跳过', async () => {
    appStore.setState(s => ({ ...s, checkingVers: true }));
    const b = bridgeWith({
      versions: () => {
        throw new Error('must not call');
      },
    });
    await refreshVersionsBg(b);
    expect(appStore.getState().checkingVers).toBe(true);
  });

  test('refreshVersionsBg：成功更新 vers', async () => {
    const b = bridgeWith({ versions: () => versInfo({ checked_at: 42 }) });
    await refreshVersionsBg(b);
    expect(appStore.getState().vers?.checked_at).toBe(42);
  });
});

describe('chooseVersion / pollVersion / landInitial', () => {
  test('chooseVersion 失败回复 → vstat error 带 key，不轮询', async () => {
    const b = bridgeWith({ select_version: () => ({ ok: false, key: 'nope' }) });
    await chooseVersion(b, relSel);
    expect(appStore.getState().vstat).toMatchObject({ state: 'error', key: 'nope' });
  });

  test('下载中到就绪：轮询 2s 节奏、就绪后解锁门槛并落地 initial', async () => {
    vi.useFakeTimers();
    const calls: string[] = [];
    let statusCall = 0;
    const b = bridgeWith({
      select_version: () => {
        calls.push('select_version');
        return { ok: true };
      },
      version_status: () => {
        calls.push('version_status');
        const statuses: VersionStatus[] = [
          { state: 'downloading', sel: relSel, done: 300, total: 1200 },
          { state: 'ready', sel: relSel, methods: ['initial', 'check_source'] },
        ];
        return statuses[Math.min(statusCall++, statuses.length - 1)];
      },
      initial: () => {
        calls.push('initial');
        return initialReply;
      },
      check_source: () => {
        calls.push('check_source');
        return 'ok';
      },
    });
    setBridgeForTesting(b); // landInitial 的 callApi('initial') 走模块级桥
    await chooseVersion(b, relSel);
    // 轮询是 void 启动的：await chooseVersion 返回时首轮可能已完成
    await vi.advanceTimersByTimeAsync(0);
    expect(appStore.getState().vstat.state).toBe('downloading');
    expect(appStore.getState().vstat.done).toBe(300);
    await vi.advanceTimersByTimeAsync(2000);
    expect(appStore.getState().vstat.state).toBe('ready');
    expect(targetStore.getState().versionReady).toBe(true);
    // landInitial 落地：功能元数据 + 默认勾选 + 本地输出默认
    expect(appStore.getState().info).toMatchObject({ presets: ['p1', 'p2'], lut_precise: true });
    expect(appStore.getState().states).toEqual({ full: true });
    expect(targetStore.getState().folders.lut).toBe('C:/o/lut');
    expect(targetStore.getState().srcState).toBe('ok');
    expect(calls).toEqual(['select_version', 'version_status', 'version_status', 'initial', 'check_source']);
  });

  test('landInitial 保留先前的预设勾选', async () => {
    appStore.setState(s => ({ ...s, states: { p1: true, junk: true } }));
    setBridgeForTesting(bridgeWith({ initial: () => initialReply, check_source: () => 'ok' }));
    await landInitial();
    expect(appStore.getState().states).toEqual({ p1: true });
  });

  test('landInitial 失败 → vstat error(load_failed)', async () => {
    setBridgeForTesting(bridgeWith({
      initial: () => {
        throw new Error('worker gone');
      },
    }));
    appStore.setState(s => ({ ...s, vstat: { state: 'starting', sel: relSel } }));
    await landInitial();
    expect(appStore.getState().vstat).toMatchObject({ state: 'error', key: 'load_failed', sel: relSel });
    expect(appStore.getState().vstat.error).toContain('worker gone');
  });

  test('stopVersionPoll 中断后续轮询', async () => {
    vi.useFakeTimers();
    const b = bridgeWith({
      select_version: () => ({ ok: true }),
      version_status: () => ({ state: 'downloading', sel: relSel }),
    });
    await chooseVersion(b, relSel);
    await vi.advanceTimersByTimeAsync(0);
    expect(appStore.getState().vstat.state).toBe('downloading');
    stopVersionPoll();
    await vi.advanceTimersByTimeAsync(8000);
    expect(appStore.getState().vstat.state).toBe('downloading');
  });
});

describe('runBoot2', () => {
  test('新鲜列表：选 builtin 并就绪，不再刷新、冻结时查 builder_update', async () => {
    vi.useFakeTimers();
    const calls: string[] = [];
    const b = bridgeWith({
      versions: () => {
        calls.push('versions');
        return versInfo({ builtin: { label: 'v0.7.0', is_latest: true } });
      },
      select_version: () => {
        calls.push('select_version');
        return { ok: true };
      },
      version_status: () => {
        calls.push('version_status');
        return { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['initial'] };
      },
      initial: () => {
        calls.push('initial');
        return initialReply;
      },
      builder_update: () => {
        calls.push('builder_update');
        return { ok: true, newer: true, latest: 'builder-v1.0.0', url: 'u' };
      },
      check_source: () => {
        calls.push('check_source');
        return 'ok';
      },
    });
    setBridgeForTesting(b);
    appStore.setState(s => ({ ...s, frozen: true }));
    await runBoot2(b);
    await vi.advanceTimersByTimeAsync(0);
    expect(appStore.getState().vstat.state).toBe('ready');
    expect(appStore.getState().updateBanner).toMatchObject({ latest: '1.0.0' });
    // builder_update 与 landInitial 的 check_source 是并行的微任务，先后不保证
    expect(calls.slice(0, 4)).toEqual(['versions', 'select_version', 'version_status', 'initial']);
    expect(calls).toContain('builder_update');
    expect(calls).toContain('check_source');
  });

  test('列表过期：后台刷新；刷新失败保旧表不抛', async () => {
    const calls: string[] = [];
    const b = bridgeWith({
      versions: () => {
        calls.push('versions');
        return calls.length === 1 ? versInfo({ stale: true }) : Promise.reject(new Error('offline'));
      },
      select_version: () => {
        calls.push('select_version');
        return { ok: true };
      },
      version_status: () => {
        calls.push('version_status');
        return { state: 'ready', sel: { kind: 'builtin', name: '' }, methods: ['initial'] };
      },
      initial: () => {
        calls.push('initial');
        return initialReply;
      },
      check_source: () => {
        calls.push('check_source');
        return 'ok';
      },
    });
    setBridgeForTesting(b);
    await runBoot2(b);
    expect(appStore.getState().vstat.state).toBe('ready');
    expect(calls.slice(0, 3)).toEqual(['versions', 'select_version', 'version_status']);
    expect(calls).toContain('initial');
    expect(calls.filter(x => x === 'versions').length).toBe(2);
    expect(appStore.getState().checkingVers).toBe(false);
  });
});
