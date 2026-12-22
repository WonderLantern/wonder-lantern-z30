// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test } from 'vitest';
import type { BuilderBridge } from './api';
import { callApi, has, msgOf, setBridgeForTesting, setMethods } from './api';

afterEach(() => {
  setBridgeForTesting(null);
  setMethods([]);
});

function fakeBridge(call: BuilderBridge['call']): BuilderBridge {
  return { call } as unknown as BuilderBridge;
}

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
