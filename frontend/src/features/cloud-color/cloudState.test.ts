// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { afterEach, expect, test } from 'vitest';
import { setBridgeForTesting, type BuilderBridge } from '../../bridge/api';
import { setLang } from '../../i18n/i18n';
import { baseName, cardSigOf, fileDisplayName, mergeChosenFiles, np3FileFromReply, type Np3File } from './cloudState';

afterEach(() => {
  setBridgeForTesting(null);
  setLang('zh');
});

// file(over) = { path: 'C:/a/Alpha.np3', name: 'Alpha.np3', title: 'Alpha', version: '0310', base_name: 'Tester', has_curve: false, ...over }
function file(over: Partial<Np3File>): Np3File {
  return { path: 'C:/a/Alpha.np3', name: 'Alpha.np3', title: 'Alpha', version: '0310', base_name: 'Tester', has_curve: false, ...over };
}

// 桥桩写法同 bridge/api.test.ts 的 fakeBridge（参数放宽为 unknown，null 回复也收）。
function bridgeWith(call: (method: string, args?: unknown[]) => unknown): BuilderBridge {
  return { call } as unknown as BuilderBridge;
}

test('np3FileFromReply：ok 回复取 stem 当相机名并截到 31 字符，缺字段按所选路径回退', () => {
  const f = np3FileFromReply('C:/a/Alpha.np3', { ok: true, path: '', name: '', stem: 'X'.repeat(40), version: '0310', base_name: 'Tester', has_curve: true });
  expect(f).toEqual({ path: 'C:/a/Alpha.np3', name: 'Alpha.np3', title: 'X'.repeat(31), version: '0310', base_name: 'Tester', has_curve: true });
  expect(np3FileFromReply('C:/a/Bare.np3', { ok: true })).toMatchObject({ path: 'C:/a/Bare.np3', name: 'Bare.np3', title: 'Bare', version: '', base_name: '', has_curve: false });
});

test('np3FileFromReply：失败回复生成读取失败的卡片（原因 = msgOf）', () => {
  const f = np3FileFromReply('C:/a/Broken.np3', { ok: false, key: 'np3_unsupported' });
  expect(f.error).toBe('只能转换 Flexible Color（0310）配方，且旧版「色相」滑块要保持默认');
  expect(f.title).toBe('');
});

test('mergeChosenFiles：跳过已在列表的路径（含读取失败的），其余逐个读取后按选择顺序追加', async () => {
  const prev = [file({}), file({ path: 'C:/a/Broken.np3', name: 'Broken.np3', title: '', error: '坏文件' })];
  setBridgeForTesting(bridgeWith(method => (method === 'inspect_np3_file' ? { ok: true, stem: 'Beta' } : null)));
  const next = await mergeChosenFiles(prev, ['C:/a/Alpha.np3', 'C:/a/Broken.np3', 'C:/b/Beta.np3']);
  expect(next.map(f => f.path)).toEqual(['C:/a/Alpha.np3', 'C:/a/Broken.np3', 'C:/b/Beta.np3']);
  expect(next[1]?.error).toBe('坏文件');
  expect(next[2]).toMatchObject({ name: 'Beta.np3', title: 'Beta' });
});

test('fileDisplayName / baseName：相机名优先（去首尾空格），为空时回落去扩展名的文件名', () => {
  expect(fileDisplayName(file({ title: '  My Cam  ' }))).toBe('My Cam');
  expect(fileDisplayName(file({ title: '' }))).toBe('Alpha');
  expect(baseName('C:/dir/Sub/x.NP3')).toBe('x.NP3');
});

test('cardSigOf：槽位号与卡上标题组成签名，空槽只留槽位号', () => {
  expect(cardSigOf([{ slot: 1, exists: true, title: 'A' }, { slot: 2, exists: false }, { slot: 3, exists: true }])).toBe('1:A|2:|3:');
});

test('cardSigOf：exists=false 的槽只留槽位号（与照片 LUT 页签名契约一致）', () => {
  expect(cardSigOf([{ slot: 1, exists: false, title: 'X' }])).toBe('1:');
  expect(cardSigOf([{ slot: 1, exists: true, title: 'X' }])).toBe('1:X');
});
