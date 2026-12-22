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
  BuiltinNp3,
  BuildResult,
  DriveInfo,
  FeatureInfo,
  Lang,
  MirrorInfo,
  Outputs,
  Settings,
  VersionsInfo,
  VersionSel,
  VersionStatus,
} from '../bridge/types';
import type { Page } from './targetStore';

export type StepId = 'st1' | 'st2' | 'st3' | 'st4';

/** Builder-update banner (showBuilderUpdate): latest label and download URLs. */
export interface BuilderUpdateBanner {
  latest: string;
  url: string;
  mirrorUrl: string;
}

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
  builtinNp3: BuiltinNp3[];
  outputs: Outputs | null;
  lang: Lang;
  theme: 'auto' | 'light' | 'dark';
  /** Version list reply (old S.vers); null until the first load. */
  vers: VersionsInfo | null;
  checkingVers: boolean;
  /** Feature metadata of the selected version (initial() reply extras). */
  info: FeatureInfo | null;
  /** Picked feature presets, `{full: true}` by default (old S.states). */
  states: Record<string, boolean>;
  /** Picked experimental mods (old S.mods). */
  mods: Record<string, boolean>;
  /** The custom preset list is expanded (old S.customOpen). */
  customOpen: boolean;
  /** Finished build outcome + job, null otherwise (old S.result). */
  result: BuildResult | null;
  /** The step the user pinned open (old S.opened). */
  opened: StepId | null;
  setModalOpen: boolean;
  verModalOpen: boolean;
  updateBanner: BuilderUpdateBanner | null;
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
    builtinNp3: [],
    outputs: null,
    lang: 'zh',
    theme: readStoredTheme(),
    vers: null,
    checkingVers: false,
    info: null,
    states: { full: true },
    mods: {},
    customOpen: false,
    result: null,
    opened: null,
    setModalOpen: false,
    verModalOpen: false,
    updateBanner: null,
  };
}

export const appStore: Store<AppState> = createStore(initialAppState());

/** Subscribe to a slice of the app store; the selector must return a stable
 *  reference. */
export function useAppValue<S>(selector: (s: AppState) => S): S {
  return useStoreValue(appStore, selector);
}
