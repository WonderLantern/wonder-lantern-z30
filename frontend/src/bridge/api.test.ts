// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import type { BuilderBridge } from './api';
import { callApi, getBridge, has, msgOf, resolveBridge, setBridgeForTesting, setMethods } from './api';

afterEach(() => {
  setBridgeForTesting(null);
  setMethods([]);
  window.location.hash = '';
  delete (window as { pywebview?: unknown }).pywebview;
});

function fakeBridge(call: BuilderBridge['call']): BuilderBridge {
  return { call } as unknown as BuilderBridge;
}

test('callApi 在无桥时也返回失败回复', async () => {
  setBridgeForTesting(null);
  await expect(callApi('anything')).resolves.toMatchObject({
    ok: false,
    key: 'failed',
    detail: 'Error: bridge unavailable',
    _error: true,
  });
});

test('getBridge 返回注入的桥实例', () => {
  const b = fakeBridge(async () => ({ ok: true }));
  setBridgeForTesting(b);
  expect(getBridge()).toBe(b);
  setBridgeForTesting(null);
  expect(getBridge()).toBeNull();
});

test('callApi 把桥异常包成失败回复而不 reject', async () => {
  setBridgeForTesting(fakeBridge(() => {
    throw new Error('bridge gone');
  }));
  await expect(callApi('boom')).resolves.toMatchObject({ ok: false, key: 'failed', detail: 'Error: bridge gone' });
});

test('callApi 透传正常回复', async () => {
  setBridgeForTesting(fakeBridge(async () => ({ ok: true, folder: 'E:\\x' })));
  await expect(callApi('inspect_card', ['E:\\'], true)).resolves.toEqual({ ok: true, folder: 'E:\\x' });
});

test('callApi 只转发构建后端 gui.Api 真有的方法（窗口层方法走 bridge 自己的函数）', () => {
  const gui = readFileSync(resolve(process.cwd(), '../src/z30_extensions/gui.py'), 'utf8');
  const backend = new Set([...gui.matchAll(/^ {4}def ([a-z]\w*)\(self/gm)].map(m => m[1]));
  const src = resolve(process.cwd(), 'src');
  const used = new Set<string>();
  for (const name of readdirSync(src, { recursive: true, encoding: 'utf8' })) {
    if (!/\.tsx?$/.test(name) || /\.test\.tsx?$/.test(name)) continue;
    const text = readFileSync(join(src, name), 'utf8');
    // 第一个参数里的全部字符串字面量（含「条件 ? 'a' : 'b'」）
    for (const m of text.matchAll(/\bcallApi\(([^,)]*)/g)) {
      for (const lit of (m[1] ?? '').matchAll(/'(\w+)'/g)) if (lit[1]) used.add(lit[1]);
    }
  }
  expect(used).toContain('preview_lut');
  expect(used).toContain('convert_builtin_lut');
  expect([...used].filter(m => !backend.has(m))).toEqual([]);
});

test('msgOf 优先 key 文案，缺失时回落 detail/error', () => {
  expect(msgOf({ key: 'card_access' })).toBe('请在 macOS 窗口中确认存储卡，才能检查并写入文件。');
  expect(msgOf({ key: 'sound_exists', detail: 'E:\\x.wav' })).toBe('文件已存在：E:\\x.wav');
  expect(msgOf({ detail: 'boom' })).toBe('boom');
  expect(msgOf({ error: 'oops', detail: 'boom' })).toBe('oops');
  expect(msgOf(null)).toBe('error');
  expect(msgOf({ ok: false })).toBe('error');
});

test('has 依赖 setMethods 注入的方法表', () => {
  expect(has('save_sound')).toBe(false);
  setMethods(['save_sound', 'convert_lut']);
  expect(has('save_sound')).toBe(true);
  expect(has('convert_lut')).toBe(true);
  expect(has('boot')).toBe(false);
});

describe('resolveBridge', () => {
  test('已注入测试桥时直接返回，不看 hash 也不包 pywebview', async () => {
    const b = fakeBridge(async () => ({ ok: true }));
    setBridgeForTesting(b);
    window.location.hash = '#mock';
    await expect(resolveBridge()).resolves.toBe(b);
  });

  test('hash 含 mock 时使用 canned mock 后端', async () => {
    window.location.hash = '#mock';
    const b = await resolveBridge();
    const boot = await b.boot();
    expect(boot).toMatchObject({ language: 'zh' });
    expect(getBridge()).toBe(b);
  });

  test('pywebview 已就绪时包装其 api，缺方法时报错', async () => {
    (window as { pywebview?: unknown }).pywebview = {
      api: {
        boot: async () => ({ language: 'en' }),
        choose_folder: async (current: string) => current,
      },
    };
    const b = await resolveBridge();
    await expect(b.boot()).resolves.toEqual({ language: 'en' });
    await expect(b.choose_folder('E:\\x')).resolves.toBe('E:\\x');
    // 版本参数有默认值；未注册的方法返回 reject 而不是抛同步异常
    await expect(b.commits()).rejects.toThrow('pywebview api has no method commits');
    await expect(b.call('inspect_card')).rejects.toThrow('pywebview api has no method call');
  });

  test('pywebview 未就绪时等 pywebviewready 事件', async () => {
    let resolved: BuilderBridge | null = null;
    const p = resolveBridge().then(b => {
      resolved = b;
      return b;
    });
    // 事件未派发前 promise 挂起（无超时回落 —— 旧页同款语义）
    await Promise.resolve();
    expect(resolved).toBeNull();
    (window as { pywebview?: unknown }).pywebview = { api: { boot: async () => ({ language: 'zh' }) } };
    window.dispatchEvent(new Event('pywebviewready'));
    const b = await p;
    await expect(b.boot()).resolves.toEqual({ language: 'zh' });
  });

  test('包装后的每个命名方法都转发到 pywebview api（含默认参数）', async () => {
    const seen: Array<[string, unknown[]]> = [];
    const api = new Proxy({}, {
      get(_target, prop: string) {
        return (...args: unknown[]) => {
          seen.push([prop, args]);
          return Promise.resolve({ ok: true });
        };
      },
    });
    (window as { pywebview?: unknown }).pywebview = { api };
    const b = await resolveBridge();
    await b.boot();
    await b.save_settings({ mirror: 'direct' });
    await b.versions(false);
    await b.commits();
    await b.commits('dev');
    await b.select_version({ kind: 'builtin', name: '' });
    await b.cancel_download();
    await b.version_status();
    await b.speed_state();
    await b.speed_test();
    await b.sample_images();
    await b.choose_source();
    await b.choose_folder('E:\\x');
    await b.choose_folder();
    await b.choose_cube();
    await b.choose_np3();
    await b.open_folder('E:\\out');
    await b.open_url('https://example.invalid');
    await b.builder_update();
    await b.shutdown();
    await b.call('inspect_card', ['E:\\'], true);
    await b.call('check_source');
    expect(seen).toEqual([
      ['boot', []],
      ['save_settings', [{ mirror: 'direct' }]],
      ['versions', [false]],
      ['commits', ['main']],
      ['commits', ['dev']],
      ['select_version', [{ kind: 'builtin', name: '' }]],
      ['cancel_download', []],
      ['version_status', []],
      ['speed_state', []],
      ['speed_test', []],
      ['sample_images', []],
      ['choose_source', []],
      ['choose_folder', ['E:\\x']],
      ['choose_folder', ['']],
      ['choose_cube', []],
      ['choose_np3', []],
      ['open_folder', ['E:\\out']],
      ['open_url', ['https://example.invalid']],
      ['builder_update', []],
      ['shutdown', []],
      ['call', ['inspect_card', ['E:\\'], true]],
      ['call', ['check_source', [], false]],
    ]);
  });
});
