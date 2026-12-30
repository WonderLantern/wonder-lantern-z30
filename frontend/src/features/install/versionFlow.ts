// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* Version selection flow, ported from the old page (page.html 617–747 and
   boot2 2136). Chooses a version, polls version_status, and lands the
   initial() reply into the stores when a version becomes ready. */
import { callApi, msgOf, setMethods, type BuilderBridge } from '../../bridge/api';
import type {
  ApiReply,
  InitialInfo,
  Outputs,
  RefItem,
  VersionsInfo,
  VersionSel,
} from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { appStore, type BuilderUpdateBanner } from '../../state/appStore';
import { applyInitial, checkSource, inspectTarget, setVersionReady, targetStore } from '../../state/targetStore';

/** Poll cadence while a version downloads/starts (brief pins 2 s; the old
 *  page used 300 ms). */
const VERSION_POLL_MS = 2000;

function isRecord(r: unknown): r is Record<string, unknown> {
  return r !== null && typeof r === 'object' && !Array.isArray(r);
}

// ---------------------------------------------------------------- helpers

function cmpVer(a: string, b: string): number {
  const pa = a.slice(1).split('.').map(Number);
  const pb = b.slice(1).split('.').map(Number);
  for (let i = 0; i < 3; i++) {
    const d = (pa[i] ?? 0) - (pb[i] ?? 0);
    if (d) return d;
  }
  return 0;
}

export function verLabel(sel: VersionSel | null | undefined): string {
  if (!sel) return '';
  if (sel.kind === 'builtin') {
    const vers = appStore.getState().vers;
    const label = vers && vers.builtin ? vers.builtin.label : '';
    // 开发态后端报 'local'（无版本戳）：标注「程序内置（开发版）」；打包版带真实版本号。
    if (label === 'local') return t('builtin_dev');
    return t('builtin') + (label ? ' ' + label : '');
  }
  if (sel.kind === 'local') return t('local_src');
  if (sel.kind === 'branch') return `${sel.name ?? ''} @ ${(sel.sha ?? '').slice(0, 7)}`;
  if (sel.kind === 'commit') return (sel.sha ?? '').slice(0, 7);
  return sel.name ?? '';
}

export function isLatest(sel: VersionSel | null | undefined): boolean {
  if (!sel) return false;
  const vers = appStore.getState().vers;
  if (!vers || !vers.latest) return false;
  if (sel.sha && sel.sha === vers.latest.sha) return true;
  if (sel.kind === 'builtin' && vers.builtin && vers.builtin.is_latest) return true;
  if (
    sel.kind === 'release'
    && /^v\d+\.\d+(\.\d+)?$/.test(sel.name ?? '')
    && /^v\d+\.\d+(\.\d+)?$/.test(vers.latest.name ?? '')
  ) {
    return cmpVer(sel.name ?? '', vers.latest.name ?? '') >= 0;
  }
  return false;
}

/** The newest release when the ready version is older (old availableUpdate). */
export function availableUpdate(): RefItem | null {
  const { vers, vstat, frozen } = appStore.getState();
  if (!vers || !vers.latest || vstat.state !== 'ready') return null;
  const sel = vstat.sel;
  if (!sel || isLatest(sel)) return null;
  if (sel.kind === 'builtin' && !frozen) return null;
  if (sel.kind === 'local' || sel.kind === 'branch' || sel.kind === 'commit') return null;
  return vers.latest;
}

/** The version to start with: the saved advanced pick when still cached, the
 *  newest downloaded release for frozen builds, else builtin (old
 *  pickInstantSelection). */
function pickInstantSelection(): VersionSel {
  const { vers, selection, settings, frozen } = appStore.getState();
  const v = vers ?? { downloaded: [], builtin: { label: '' } } as VersionsInfo;
  const cachedShas = new Set((v.downloaded ?? []).map(d => d.sha));
  if (settings.advanced && selection && selection.kind) {
    if (
      selection.kind === 'builtin'
      || selection.kind === 'local'
      || (selection.sha !== undefined && cachedShas.has(selection.sha))
    ) {
      return selection;
    }
  }
  const rel = (v.downloaded ?? [])
    .filter(d => /^v\d+\.\d+(\.\d+)?$/.test(d.label ?? ''))
    .sort((a, b) => cmpVer(b.label ?? '', a.label ?? ''))[0];
  const builtinVer = frozen ? v.builtin?.label ?? '' : '';
  if (rel && (!/^v\d+\.\d+(\.\d+)?$/.test(builtinVer) || cmpVer(rel.label ?? '', builtinVer) > 0)) {
    if (frozen) return { kind: 'release', name: rel.label ?? '', sha: rel.sha };
  }
  return { kind: 'builtin', name: '' };
}

// ---------------------------------------------------------------- loads

export async function loadVersions(bridge: BuilderBridge, refresh: boolean): Promise<VersionsInfo | null> {
  appStore.setState(s => ({ ...s, checkingVers: !!refresh }));
  const r = await bridge.versions(refresh);
  const v = isRecord(r) ? (r as unknown as VersionsInfo) : null;
  appStore.setState(s => ({ ...s, vers: v, checkingVers: false }));
  return v;
}

export function applyBuilderUpdate(r: ApiReply): void {
  if (!isRecord(r) || r.ok !== true || r.newer !== true) return;
  const latest = String(r.latest ?? '').replace(/^builder-v/, '');
  const url = typeof r.url === 'string' ? r.url : '';
  const mirrorUrl = typeof r.mirror_url === 'string' ? r.mirror_url : url;
  const banner: BuilderUpdateBanner = { latest, url, mirrorUrl };
  appStore.setState(s => ({ ...s, updateBanner: banner }));
}

/** Background refresh: keeps the current list on failure and, for frozen
 *  builds, surfaces a builder update banner (old refreshVersionsBg). */
export async function refreshVersionsBg(bridge: BuilderBridge): Promise<void> {
  if (appStore.getState().checkingVers) return;
  appStore.setState(s => ({ ...s, checkingVers: true }));
  try {
    const r = await bridge.versions(true);
    if (isRecord(r)) appStore.setState(s => ({ ...s, vers: r as unknown as VersionsInfo }));
  } catch {
    // Offline: keep the current list (the old page swallowed this error too).
  }
  appStore.setState(s => ({ ...s, checkingVers: false }));
  if (appStore.getState().frozen) {
    try {
      applyBuilderUpdate(await bridge.builder_update());
    } catch {
      // Banner is advisory only.
    }
  }
}

// ---------------------------------------------------------------- choose

export async function chooseVersion(bridge: BuilderBridge, sel: VersionSel): Promise<void> {
  const r = await bridge.select_version(sel);
  if (!isRecord(r) || r.ok !== true) {
    const key = isRecord(r) && typeof r.key === 'string' && r.key ? r.key : 'failed';
    appStore.setState(s => ({ ...s, vstat: { state: 'error', sel, key } }));
    return;
  }
  // Don't expose the previous worker's optional features while initial() is pending.
  appStore.setState(s => ({ ...s, info: null, vstat: { state: 'starting', sel } }));
  void pollVersion(bridge);
}

let pollTimer: ReturnType<typeof setTimeout> | null = null;

export function stopVersionPoll(): void {
  if (pollTimer !== null) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

async function pollVersion(bridge: BuilderBridge): Promise<void> {
  stopVersionPoll();
  const prev = appStore.getState().vstat;
  const st = await bridge.version_status();
  const prevReady = prev.state === 'ready' && !!prev.sel && !!st.sel
    && prev.sel.kind === st.sel.kind && prev.sel.sha === st.sel.sha;
  appStore.setState(s => ({ ...s, vstat: st }));
  if (st.state === 'ready') {
    setMethods(st.methods ?? []);
    // 版本就绪后解锁构建门槛与 NP3 检查（App 启动路径同款，旧页无此分叉）。
    setVersionReady(true);
    if (!prevReady) await landInitial();
    return;
  }
  if (st.state === 'downloading' || st.state === 'starting') {
    pollTimer = setTimeout(() => {
      void pollVersion(bridge);
    }, VERSION_POLL_MS);
  }
}

/** initial() landing (old onVersionReady): feature metadata, kept preset
 *  picks, drive/target defaults, source check and card re-inspect. */
export async function landInitial(): Promise<void> {
  const version = appStore.getState().vstat;
  const info = await callApi('initial');
  if (appStore.getState().vstat !== version) return;
  if (!isRecord(info) || info._error) {
    appStore.setState(s => ({
      ...s,
      vstat: { state: 'error', sel: s.vstat.sel, key: 'load_failed', error: msgOf(info) },
    }));
    return;
  }
  const ii = info as unknown as InitialInfo;
  const presets = Array.isArray(ii.presets) ? ii.presets : [];
  const kept: Record<string, boolean> = {};
  for (const n of presets) {
    if (appStore.getState().states[n]) kept[n] = true;
  }
  const states = Object.keys(kept).length ? kept : { full: true };
  const outputs = isRecord(ii.outputs) ? (ii.outputs as unknown as Outputs) : undefined;
  const drives = Array.isArray(ii.drives) ? ii.drives : [];
  appStore.setState(s => ({
    ...s,
    info: {
      presets,
      full: Array.isArray(ii.full) ? ii.full : [],
      titles: ii.titles ?? {},
      labels: ii.labels ?? {},
      mods: Array.isArray(ii.mods) ? ii.mods : [],
      lut_precise: ii.lut_precise === true,
      half_sound_path: typeof ii.half_sound_path === 'string' ? ii.half_sound_path : undefined,
    },
    states,
    drives,
    builtinLuts: Array.isArray(ii.builtin_luts) ? ii.builtin_luts : [],
    builtinNp3: Array.isArray(ii.builtin_np3) ? ii.builtin_np3 : [],
    outputs: outputs ?? s.outputs,
  }));
  applyInitial({ drives, outputs, source: typeof ii.source === 'string' ? ii.source : undefined });
  await checkSource();
  if (targetStore.getState().mode) await inspectTarget();
  // LUT / NP3 folder checks land with their own pages (Tasks 9 and 10).
}

// ---------------------------------------------------------------- boot2

/** Startup version flow (old boot2): load the list, pick instantly, then
 *  refresh in the background when the list may be stale. */
export async function runBoot2(bridge: BuilderBridge): Promise<void> {
  const v = await loadVersions(bridge, false);
  await chooseVersion(bridge, pickInstantSelection());
  if (!v || v.stale) await refreshVersionsBg(bridge);
  else if (appStore.getState().frozen) {
    try {
      applyBuilderUpdate(await bridge.builder_update());
    } catch {
      // Banner is advisory only.
    }
  }
}
