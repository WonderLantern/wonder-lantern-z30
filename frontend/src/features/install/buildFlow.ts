// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The build call, lifted from the old step-4 body so both the page shell
   (ActionPanel wiring) and the result panel's overwrite retry can trigger it.
   Same shape as versionFlow.ts: store-driven flow helpers beside the pages. */
import { callApi, msgOf, type BuilderBridge } from '../../bridge/api';
import type { BuildOk, BuildResult, CardInfo } from '../../bridge/types';
import { appStore } from '../../state/appStore';
import { installPhaseOf, outputPath } from '../../state/target';
import { inspectTarget, setOverride, targetStore } from '../../state/targetStore';

/** The card/folder path the build targets on the build page. */
export function currentTargetPath(): string {
  const st = targetStore.getState();
  return st.mode === 'drive' ? st.path : st.mode === 'local' ? outputPath(st.path) : '';
}

/** The successful build's detail text — files, ids, sizes, one per line.
    Shared by the result panel's fold and the advanced section. */
export function resultDetailOf(r: BuildOk): string {
  return [
    ...(r.files ?? []),
    r.resident_id ? `loader ${r.resident_id}` : '',
    r.sha256 ? `SHA-256 ${r.sha256}` : '',
    r.patch_bytes ? `WL.PATCH ${r.patch_bytes.toLocaleString()} B` : '',
    (r.mods ?? []).length ? `mods ${(r.mods ?? []).join(', ')}` : '',
  ].filter(Boolean).join('\n');
}

/** The build call (old runBuild 1003–1019): an access reply re-pins the card
 *  step instead of finishing; a real reply lands as the result — the panel
 *  shows the moment by itself, no step pinning — and re-inspects. A loader
 *  success clears a manual override. */
export async function runBuild(bridge: BuilderBridge, job: 'patch' | 'loader', overwrite: boolean): Promise<void> {
  appStore.setState(s => ({ ...s, running: true, result: null }));
  const st = targetStore.getState();
  const ap = appStore.getState();
  const tp = currentTargetPath();
  const mods = job === 'patch' ? Object.keys(ap.mods).filter(k => ap.mods[k]) : [];
  const args: unknown[] = [job, st.source, ap.states, tp, overwrite, job === 'patch' && st.mode === 'drive'];
  if (mods.length) args.push(mods);
  const r = await callApi('build', args);
  appStore.setState(s => ({ ...s, running: false }));
  const rec = r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
  if (rec && rec.status === 'access' && currentTargetPath() === tp) {
    // A passive re-check would hide the actual error behind a generic prompt.
    targetStore.setState(p => ({ ...p, card: rec as unknown as CardInfo }));
    appStore.setState(s => ({ ...s, opened: 'card' }));
    return;
  }
  const result: BuildResult = rec
    ? ({ job, ...rec } as unknown as BuildResult)
    : { ok: false, job, key: 'failed', detail: msgOf(r) };
  appStore.setState(s => ({ ...s, result }));
  await inspectTarget();
  if (job === 'loader' && rec && rec.ok === true) setOverride(null);
}

/** Moment-② 「继续」的结论：write = 发起写入；no-log = 卡上有加载记录但没有
 *  相机记录，面板内提示、按钮变「仍然继续」；no-loader = 还没检测到加载器，
 *  提示并停留；blocked = 检测期间目标已变或加载器需重刷，不写入也不提示。 */
export type ContinueOutcome = 'write' | 'no-log' | 'no-loader' | 'blocked';

/** 时刻②的「继续」：真卡先重新检测，再按检测到的相位给结论。本地文件夹目标
 *  没有可检测的加载记录，直接放行。 */
export async function continueAfterCamera(): Promise<ContinueOutcome> {
  const before = targetStore.getState();
  if (before.mode === 'local') return 'write';
  if (before.mode !== 'drive') return 'blocked';
  await inspectTarget();
  const after = targetStore.getState();
  if (after.mode !== 'drive' || after.path !== before.path) return 'blocked';
  const phase = installPhaseOf(after.card ?? { ok: false });
  if (phase === 'patch-first' || phase === 'patch-update') return 'write';
  if (phase === 'awaiting-camera') return 'no-log';
  return phase === 'loader-refresh' ? 'blocked' : 'no-loader';
}
