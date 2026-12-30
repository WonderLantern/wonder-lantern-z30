// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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

/** The install page's three steps: firmware source, storage card, features. */
export type StepId = 'src' | 'card' | 'feat';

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
  /** 高级区的强制重刷勾选：下次构建改发 loader 任务并带 overwrite。 */
  forceLoader: boolean;
  /** Finished build outcome + job, null otherwise (old S.result). */
  result: BuildResult | null;
  /** The step the user pinned open (old S.opened). */
  opened: StepId | null;
  setModalOpen: boolean;
  verModalOpen: boolean;
  updateBanner: BuilderUpdateBanner | null;
}

export function initialAppState(): AppState {
  return {
    booted: false,
    bootError: null,
    tab: 'build',
    builder: '',
    code: '',
    frozen: false,
    settings: { mirror: '', custom_prefix: '', advanced: false, language: 'auto', theme: 'auto', confirm_delete: true },
    mirrors: [],
    selection: null,
    vstat: { state: 'idle' },
    running: false,
    drives: [],
    builtinLuts: [],
    builtinNp3: [],
    outputs: null,
    lang: 'zh',
    theme: 'auto',
    vers: null,
    checkingVers: false,
    info: null,
    states: { full: true },
    mods: {},
    forceLoader: false,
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

/** 删除卡上槽位前是否先确认：后端恒返回该键，缺键按开启读。 */
export function confirmDeleteOn(): boolean {
  return appStore.getState().settings.confirm_delete !== false;
}

/** 不可变更新 settings.confirm_delete（删除弹窗勾选「不再确认」时关闭）。 */
export function setConfirmDelete(on: boolean): void {
  appStore.setState(s => ({ ...s, settings: { ...s.settings, confirm_delete: on } }));
}
