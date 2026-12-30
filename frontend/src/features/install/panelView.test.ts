// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 三时刻视图模型：把卡状态、构建结果、目标类型归约成面板内容（设计文档 §4.3）。 */
import { afterEach, expect, test } from 'vitest';
import type { BuildResult, CardInfo, FeatureInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { featureCountOf, panelViewOf, type PanelInput } from './panelView';

const FRESH: CardInfo = { ok: true, status: 'missing', source: 'none', has_patch: false };
const AWAIT: CardInfo = { ok: true, status: 'match', source: 'WL-LOADER.JSON' };
const PATCH_FIRST: CardInfo = { ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: false };
const PATCH_UPDATE: CardInfo = { ok: true, status: 'match', source: 'WL.LOG', last_load_status: 0, has_patch: true };
const MISMATCH: CardInfo = { ok: true, status: 'mismatch' };
const LOADER_OK: BuildResult = { ok: true, job: 'loader', folder: 'E:\\' };
const PATCH_OK: BuildResult = { ok: true, job: 'patch', folder: 'E:\\' };
const PLAN = ['生成加载器到这张卡', '相机：设定 › 固件版本 › 更新', '插回电脑，写入功能'];
const CAM = ['弹出存储卡，插回相机', '相机：设定菜单 › 固件版本 › 更新', '更新完成后开一次机，再把卡插回电脑'];
const AFTER = ['弹出存储卡，插回相机开机即可。', '想恢复原厂：删除卡上的 Z30\\WL.PATCH。'];

const base = (over: Partial<PanelInput> = {}): PanelInput => ({
  phase: 'fresh', card: FRESH, result: null, target: 'drive', path: 'E:\\', version: 'v2.1.0', featureCount: 3, ...over,
});
const LOCAL = { target: 'local', path: 'C:/out', card: null } as const;
const labels = (v: ReturnType<typeof panelViewOf>): string[] => v.steps.map(s => s.label);
const states = (v: ReturnType<typeof panelViewOf>): string[] => v.steps.map(s => s.state);

afterEach(() => setLang('zh'));

test('时刻① fresh：三步计划、生成加载器按钮、加载器路径底注', () => {
  const v = panelViewOf(base());
  expect(v.moment).toBe('plan');
  expect(v.title).toBe('这次会做什么');
  expect(v.card).toEqual({ loader: '未安装', loaderWarn: true, features: '无' });
  expect(v.steps).toEqual([
    { state: 'cur', label: PLAN[0] }, { state: 'todo', label: PLAN[1] }, { state: 'todo', label: PLAN[2] },
  ]);
  expect(v.button).toEqual({ kind: 'loader', label: '开始：生成加载器' });
  expect(v.note).toBe('→ E:\\EG209020.BIN');
  expect(v.callout).toBeNull();
  expect(v.done).toBe(false);
});

test('日常更新 patch-update：加载器最新、功能已安装，操作一行带版本，底注指向 WL.PATCH', () => {
  const v = panelViewOf(base({ phase: 'patch-update', card: PATCH_UPDATE }));
  expect(v.moment).toBe('plan');
  expect(v.card).toEqual({ loader: '最新', loaderWarn: false, features: '已安装' });
  expect(labels(v)).toEqual(['更新功能到 v2.1.0']);
  expect(v.button).toEqual({ kind: 'patch', label: '更新功能到 v2.1.0' });
  expect(v.note).toBe('→ E:\\Z30\\WL.PATCH');
});

test('patch-first：加载器最新、功能无，操作一行「写入所选功能」', () => {
  const v = panelViewOf(base({ phase: 'patch-first', card: PATCH_FIRST }));
  expect(v.card).toEqual({ loader: '最新', loaderWarn: false, features: '无' });
  expect(labels(v)).toEqual(['写入所选功能']);
  expect(v.button).toEqual({ kind: 'patch', label: '写入功能' });
});

test('loader-refresh：加载器与版本不符（警示色），三步从重新生成加载器开始', () => {
  const v = panelViewOf(base({ phase: 'loader-refresh', card: MISMATCH }));
  expect(v.card).toEqual({ loader: '与本次构建的版本不符', loaderWarn: true, features: '无' });
  expect(labels(v)).toEqual(['重新生成加载器固件', PLAN[1], PLAN[2]]);
  expect(v.button).toEqual({ kind: 'loader', label: '生成加载器固件' });
  expect(v.note).toBe('→ E:\\EG209020.BIN');
});

test('本地文件夹目标：计划三步说「这个文件夹」，底注用文件夹路径', () => {
  const v = panelViewOf(base(LOCAL));
  expect(labels(v)).toEqual(['生成加载器到这个文件夹', PLAN[1], '写入功能到这个文件夹']);
  expect(v.note).toBe('→ C:/out/EG209020.BIN');
});

test('时刻②（awaiting-camera）：三步进度、琥珀底相机指引、继续按钮', () => {
  const v = panelViewOf(base({ phase: 'awaiting-camera', card: AWAIT }));
  expect(v.moment).toBe('progress');
  expect(v.title).toBe('安装进度');
  expect(v.card).toBeNull();
  expect(states(v)).toEqual(['done', 'cur', 'todo']);
  expect(labels(v)).toEqual(['加载器已生成', '在相机里更新固件', '写入功能']);
  expect(v.callout).toEqual(CAM);
  expect(v.calloutTone).toBe('amber');
  expect(v.button).toEqual({ kind: 'continue', label: '我已在相机里更新，继续' });
  expect(v.note).toBe('程序会重新检测这张卡，再写功能');
});

test('时刻②由「刚生成加载器」触发：不看相位（真卡仍是 fresh、本地文件夹都算）', () => {
  const drive = panelViewOf(base({ result: LOADER_OK }));
  expect(drive.moment).toBe('progress');
  const local = panelViewOf(base({ ...LOCAL, result: LOADER_OK }));
  expect(local.moment).toBe('progress');
  expect(local.callout).toEqual(['把生成的 EG209020.BIN 复制到存储卡根目录。', CAM[1], CAM[2]]);
  expect(local.note).toBe('功能文件会写入这个文件夹');
});

test('完成时刻（卡上已有相机运行记录）：三步全完成、安装完成、后续提示、打开文件夹', () => {
  const v = panelViewOf(base({ phase: 'patch-update', card: PATCH_UPDATE, result: PATCH_OK }));
  expect(v.moment).toBe('done');
  expect(v.title).toBe('安装进度');
  expect(states(v)).toEqual(['done', 'done', 'done']);
  expect(labels(v)).toEqual(['加载器已生成', '相机固件已更新', '已写入 3 项功能（v2.1.0）']);
  expect(v.done).toBe(true);
  expect(v.callout).toEqual(AFTER);
  expect(v.calloutTone).toBe('neutral');
  expect(v.button).toEqual({ kind: 'open-folder', label: '打开文件夹', folder: 'E:\\' });
  expect(v.note).toBe('');
});

test('完成时刻但相机那步没有运行记录：中间步不算完成，提示换成相机操作指引', () => {
  const v = panelViewOf(base({ phase: 'awaiting-camera', card: AWAIT, result: PATCH_OK }));
  expect(states(v)).toEqual(['done', 'todo', 'done']);
  expect(v.callout).toEqual(CAM);
  expect(v.calloutTone).toBe('amber');
});

test('完成时刻的本地文件夹：只有「已写入功能」一步，提示复制 Z30 文件夹', () => {
  const v = panelViewOf(base({ ...LOCAL, result: PATCH_OK }));
  expect(labels(v)).toEqual(['已写入 3 项功能（v2.1.0）']);
  expect(v.callout).toEqual(['把生成的 Z30 文件夹复制到存储卡根目录，重启相机。']);
});

test('完成时刻的 FAT32 卡：恢复原厂要多删 WL.PAT', () => {
  const v = panelViewOf(base({ phase: 'patch-update', card: PATCH_UPDATE, result: { ...PATCH_OK, fat32_compat: true } }));
  expect(v.callout?.[1]).toContain('Z30\\WL.PAT');
});

test('featureCountOf：满选取 full 的项数，自定义取勾选数，info 缺失为 null', () => {
  const info: FeatureInfo = { presets: ['full', 'a', 'b', 'c'], full: ['a', 'b', 'c'], titles: {}, mods: [] };
  expect(featureCountOf(info, { full: true })).toBe(3);
  expect(featureCountOf(info, { a: true, b: true, z: true })).toBe(2);
  expect(featureCountOf(info, {})).toBe(0);
  expect(featureCountOf(null, { full: true })).toBeNull();
  // 功能数未知时完成行不写项数
  expect(panelViewOf(base({ phase: 'patch-update', card: PATCH_UPDATE, result: PATCH_OK, featureCount: null })).steps[2]?.label)
    .toBe('已写入功能（v2.1.0）');
});
