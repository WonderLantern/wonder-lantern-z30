// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern zh/en key sets, types and spot-checked literal
// values are pinned by i18n.test.ts. The lookup chain and placeholder semantics
// replicate the old page's t()/tl() (page.html:586–588).
import { useStoreValue } from '../state/store';
import { createStore, type Store } from '../state/store';
import zhJson from './zh.json';
import enJson from './en.json';

export type Lang = 'zh' | 'en';

type Entry = string | string[];

// Compile-time check: en must provide every zh key with a string/string[] value.
const en: Record<keyof typeof zhJson, Entry> = enJson;

const TABLE: Record<Lang, Record<string, Entry>> = { zh: zhJson, en };

export const langStore: Store<Lang> = createStore<Lang>('zh');

export function getLang(): Lang {
  return langStore.getState();
}

export function setLang(l: Lang): void {
  langStore.setState(() => l);
}

/** Subscribe components to the language so a switch re-renders them; t()
 *  itself reads the store live. */
export function useLang(): Lang {
  return useStoreValue(langStore, s => s);
}

export type TextKey = keyof typeof zhJson;

export function t(key: TextKey, vars: Record<string, string | number> = {}): string {
  const e: Entry | undefined = TABLE[getLang()][key] ?? TABLE.en[key] ?? key;
  if (typeof e !== 'string') return key;
  return e.replace(/\{(\w+)\}/g, (_: string, x: string) => String(vars[x] ?? ''));
}

export function tl(key: TextKey): string[] {
  const e: Entry | undefined = TABLE[getLang()][key] ?? TABLE.en[key];
  return Array.isArray(e) ? [...e] : [];
}
