// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* App-level state: boot info, version status, settings, tab and theme.
   Selection/card state lives in targetStore — drives/outputs here are the
   boot snapshot for display; operational reads use targetStore. */
import { useStoreValue } from './store';
import { createStore, type Store } from './store';
import type {
  BuiltinLut,
  DriveInfo,
  Lang,
  MirrorInfo,
  Outputs,
  Settings,
  VersionSel,
  VersionStatus,
} from '../bridge/types';
import type { Page } from './targetStore';

export interface AppState {
  booted: boolean;
  bootError: string | null;
  tab: Page;
  builder: string;
  code: string;
  frozen: boolean;
  settings: Settings;
  mirrors: MirrorInfo[];
  selection: VersionSel | null;
  vstat: VersionStatus;
  /** A build job is running (lut/np3 gates share it, the old S.running). */
  running: boolean;
  drives: DriveInfo[];
  builtinLuts: BuiltinLut[];
  outputs: Outputs | null;
  lang: Lang;
  theme: 'auto' | 'light' | 'dark';
}

/** The stored theme preference; anything unreadable falls back to auto. */
export function readStoredTheme(): 'auto' | 'light' | 'dark' {
  try {
    const v = localStorage.getItem('theme');
    return v === 'light' || v === 'dark' ? v : 'auto';
  } catch {
    return 'auto';
  }
}

export function initialAppState(): AppState {
  return {
    booted: false,
    bootError: null,
    tab: 'build',
    builder: '',
    code: '',
    frozen: false,
    settings: { mirror: '', custom_prefix: '', advanced: false },
    mirrors: [],
    selection: null,
    vstat: { state: 'idle' },
    running: false,
    drives: [],
    builtinLuts: [],
    outputs: null,
    lang: 'zh',
    theme: readStoredTheme(),
  };
}

export const appStore: Store<AppState> = createStore(initialAppState());

/** Subscribe to a slice of the app store; the selector must return a stable
 *  reference. */
export function useAppValue<S>(selector: (s: AppState) => S): S {
  return useStoreValue(appStore, selector);
}
