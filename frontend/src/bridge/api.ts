// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { t, type TextKey } from '../i18n/i18n';
import { createMockApi, parseScenarios } from '../mock/mockApi';
import type {
  ApiReply,
  BootInfo,
  Lang,
  SampleImage,
  Settings,
  VersionSel,
  VersionStatus,
} from './types';

export type { ApiReply };

export interface BuilderBridge {
  boot(): Promise<BootInfo>;
  save_settings(s: Partial<Settings> & { language?: Lang }): Promise<unknown>;
  versions(refresh?: boolean): Promise<ApiReply>;
  commits(branch?: string): Promise<ApiReply>;
  select_version(sel: VersionSel): Promise<unknown>;
  cancel_download(): Promise<unknown>;
  version_status(): Promise<VersionStatus>;
  speed_state(): Promise<ApiReply>;
  speed_test(): Promise<ApiReply>;
  sample_images(): Promise<SampleImage[]>;
  choose_source(): Promise<string | null>;
  choose_folder(current?: string): Promise<string | null>;
  choose_cube(): Promise<string | null>;
  choose_np3(): Promise<string[]>;
  open_folder(folder: string): Promise<unknown>;
  open_url(url: string): Promise<unknown>;
  builder_update(): Promise<unknown>;
  shutdown(): Promise<unknown>;
  call(method: string, args?: unknown[], requestAccess?: boolean): Promise<ApiReply>;
}

let bridge: BuilderBridge | null = null;

/** Test/mock injection point; production code goes through resolveBridge(). */
export function setBridgeForTesting(b: BuilderBridge | null): void {
  bridge = b;
}

export function getBridge(): BuilderBridge | null {
  return bridge;
}

function wrapPywebview(): BuilderBridge {
  const api = window.pywebview?.api;
  if (!api) throw new Error('pywebview api unavailable');
  const invoke = (name: string): ((...args: unknown[]) => Promise<unknown>) => {
    const fn = api[name];
    if (typeof fn !== 'function') {
      return () => Promise.reject(new Error(`pywebview api has no method ${name}`));
    }
    return fn.bind(api);
  };
  const b: BuilderBridge = {
    boot: () => invoke('boot')() as Promise<BootInfo>,
    save_settings: s => invoke('save_settings')(s),
    versions: refresh => invoke('versions')(refresh ?? true) as Promise<ApiReply>,
    commits: branch => invoke('commits')(branch ?? 'main') as Promise<ApiReply>,
    select_version: sel => invoke('select_version')(sel),
    cancel_download: () => invoke('cancel_download')(),
    version_status: () => invoke('version_status')() as Promise<VersionStatus>,
    speed_state: () => invoke('speed_state')() as Promise<ApiReply>,
    speed_test: () => invoke('speed_test')() as Promise<ApiReply>,
    sample_images: () => invoke('sample_images')() as Promise<SampleImage[]>,
    choose_source: () => invoke('choose_source')() as Promise<string | null>,
    choose_folder: current => invoke('choose_folder')(current ?? '') as Promise<string | null>,
    choose_cube: () => invoke('choose_cube')() as Promise<string | null>,
    choose_np3: () => invoke('choose_np3')() as Promise<string[]>,
    open_folder: folder => invoke('open_folder')(folder),
    open_url: url => invoke('open_url')(url),
    builder_update: () => invoke('builder_update')(),
    shutdown: () => invoke('shutdown')(),
    call: (method, args, requestAccess) => invoke('call')(method, args ?? [], requestAccess ?? false) as Promise<ApiReply>,
  };
  return b;
}

/** Resolve the one bridge for this page. Hash/search containing "mock" selects
 *  the canned mock backend (page preview in a plain browser); otherwise the
 *  pywebview api is wrapped as soon as it is present — without any timeout
 *  fallback: until pywebviewready fires the promise stays pending and the page
 *  shows no data. */
export function resolveBridge(): Promise<BuilderBridge> {
  if (bridge) return Promise.resolve(bridge);
  if (parseScenarios(window.location.hash, window.location.search).mock) {
    bridge = createMockApi();
    return Promise.resolve(bridge);
  }
  return new Promise(resolve => {
    const ready = (): void => {
      bridge = wrapPywebview();
      resolve(bridge);
    };
    if (window.pywebview) {
      ready();
      return;
    }
    window.addEventListener('pywebviewready', ready, { once: true });
  });
}

let methods: ReadonlySet<string> = new Set();

export function setMethods(list: string[]): void {
  methods = new Set(list);
}

export function has(method: string): boolean {
  return methods.has(method);
}

/** Call a worker method through the bridge. Never rejects: a bridge error
 *  becomes a failed reply, exactly like the old page's callApi. */
export async function callApi(method: string, args?: unknown[], requestAccess?: boolean): Promise<ApiReply> {
  try {
    if (!bridge) throw new Error('bridge unavailable');
    return await bridge.call(method, args, requestAccess);
  } catch (e) {
    return { ok: false, key: 'failed', detail: String(e), _error: true };
  }
}

export function msgOf(r: ApiReply): string {
  if (r && typeof r === 'object' && !Array.isArray(r)) {
    const key = r.key;
    if (typeof key === 'string' && key) {
      const detail = typeof r.detail === 'string' ? r.detail : '';
      return t(key as TextKey, { d: detail });
    }
    const error = r.error;
    const detail = r.detail;
    return String((typeof error === 'string' && error) || (typeof detail === 'string' && detail) || 'error');
  }
  return 'error';
}
