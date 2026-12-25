// SPDX-License-Identifier: MIT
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
  const codes = ['need_source', 'kit_exists', 'loader_mismatch', 'lut_failed', 'sound_exists', 'busy', 'half_resident', 'need_preset'];
  for (const c of codes) expect(c in zh, c).toBe(true);
});
