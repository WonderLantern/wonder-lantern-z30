// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test } from 'vitest';
import zh from './zh.json';
import enJson from './en.json';
import { getLang, setLang, t, tl } from './i18n';

type Entry = string | string[];

test('zh/en 键集合与类型完全对等', () => {
  const en = enJson as Record<string, Entry>;
  for (const k of Object.keys(zh)) {
    expect(k in en, `en 缺少 ${k}`).toBe(true);
    expect(typeof en[k], `类型不一致: ${k}`).toBe(typeof zh[k as keyof typeof zh]);
  }
  expect(Object.keys(en).sort()).toEqual(Object.keys(zh).sort());
});

test('抽查逐字文案', () => {
  setLang('zh');
  expect(t('tab_np3')).toBe('云创色彩');
  expect(t('snd_write_slot', { t: '主快门声' })).toBe('写入「主快门声」');
  expect(tl('next_sound')).toHaveLength(1);
  expect(tl('next_sound')[0].startsWith('相机：扩展菜单')).toBe(true);
  setLang('en');
  expect(t('tab_np3')).toBe('Cloud Color');
  setLang('zh');
  expect(getLang()).toBe('zh');
});

test('照片 LUT 与云创色彩的相机路径都在「图像效果」分类下', () => {
  for (const [lang, category] of [['zh', '图像效果'], ['en', 'Image effects']] as const) {
    setLang(lang);
    for (const key of ['next_lut', 'next_lut_local', 'next_np3', 'next_np3_local'] as const) {
      expect(tl(key).at(-1), `${lang} ${key}`).toContain(` › ${category} › `);
    }
  }
  setLang('zh');
});

test('照片 LUT 页的文件入口只提 .cube', () => {
  for (const lang of ['zh', 'en'] as const) {
    setLang(lang);
    expect(t('lut_cube')).toContain('.cube');
    expect(t('lut_cube')).not.toMatch(/np3/i);
  }
  setLang('zh');
});

test('t 占位符替换：缺失变量为空串，缺键回落键名', () => {
  setLang('zh');
  expect(t('ver_dl', { v: 'v9.9', p: 'x' })).toBe('下载 v9.9 x');
  expect(t('ver_dl', {})).toBe('下载  ');
  expect(t('no_such_key_xyz')).toBe('no_such_key_xyz');
});

test('后端错误码全部有文案', () => {
  const codes = ['need_source', 'kit_exists', 'loader_mismatch', 'lut_failed', 'sound_exists', 'busy', 'half_resident', 'need_preset', 'delete_failed', 'delete_denied', 'delete_busy', 'move_failed', 'move_denied', 'move_busy', 'move_stuck'];
  for (const c of codes) expect(c in zh, c).toBe(true);
});

test('槽位删除结果文案：逐字取 spec §5.7（zh 与 en）', () => {
  setLang('zh');
  expect(t('del_done', { target: 'LUT03「Velvia 50」' })).toBe('已删除 LUT03「Velvia 50」');
  expect(t('del_failed', { d: 'locked' })).toBe('删除失败：locked');
  expect(t('delete_denied')).toBe('没有删除权限：存储卡可能开了写保护，或文件正被其他程序占用。');
  expect(t('delete_busy')).toBe('正在写入，完成后再删除。');
  expect(t('del_pref_savefail', { d: '失败：x' })).toBe('「不再确认」没有保存：失败：x');
  setLang('en');
  expect(t('del_done', { target: 'LUT03 “Velvia 50”' })).toBe('Deleted LUT03 “Velvia 50”');
  expect(t('del_failed', { d: 'locked' })).toBe('Delete failed: locked');
  expect(t('delete_denied')).toBe("Couldn't delete: the card may be write-protected, or the file is in use by another program.");
  expect(t('delete_busy')).toBe('Still writing — delete after it finishes.');
  expect(t('del_pref_savefail', { d: 'failed: x' })).toBe("“Don't ask again” wasn't saved: failed: x");
  setLang('zh');
});

test('槽位调整文案：逐字取 spec §5.8（zh 与 en）', () => {
  setLang('zh');
  expect(t('move_done_swap', { a: 'LUT03「Velvia 50」', b: 'LUT05「Mono」' })).toBe('已互换 LUT03「Velvia 50」和 LUT05「Mono」');
  expect(t('move_done_to_empty', { a: 'LUT03「Velvia 50」', b: 'LUT07' })).toBe('已把 LUT03「Velvia 50」移到 LUT07');
  expect(t('move_failed', { d: 'locked' })).toBe('调整顺序失败：locked');
  expect(t('move_denied')).toBe('没有修改权限：存储卡可能开了写保护，或文件正被其他程序占用。');
  expect(t('move_busy')).toBe('正在写入，完成后再调整顺序。');
  expect(t('move_stuck', { d: 'E:/Z30/LUT/WLMV0305.TMP' })).toBe('上次调整顺序没有完成，无法自动恢复。请手动处理：E:/Z30/LUT/WLMV0305.TMP');
  expect(t('move_hint_card')).toBe('拖动可调整位置：拖到其他「卡上已有」槽位互换，拖到空槽位移动');
  setLang('en');
  expect(t('move_done_swap', { a: 'LUT03 “Velvia 50”', b: 'LUT05 “Mono”' })).toBe('Swapped LUT03 “Velvia 50” and LUT05 “Mono”');
  expect(t('move_done_to_empty', { a: 'LUT03 “Velvia 50”', b: 'LUT07' })).toBe('Moved LUT03 “Velvia 50” to LUT07');
  expect(t('move_failed', { d: 'locked' })).toBe("Couldn't reorder: locked");
  expect(t('move_denied')).toBe("Couldn't change the card: it may be write-protected, or a file is in use by another program.");
  expect(t('move_busy')).toBe('Still writing — reorder after it finishes.');
  expect(t('move_hint_card')).toBe('Drag to reorder: drop on an occupied slot to swap, or on an empty slot to move');
  setLang('zh');
});
