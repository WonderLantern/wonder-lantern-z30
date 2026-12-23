// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The build call, lifted from the old step-4 body so both the page shell
   (ActionPanel wiring) and the result panel's overwrite retry can trigger it.
   Same shape as versionFlow.ts: store-driven flow helpers beside the pages. */
import { callApi, msgOf, type BuilderBridge } from '../../bridge/api';
import type { BuildOk, BuildResult, CardInfo } from '../../bridge/types';
import { appStore } from '../../state/appStore';
import { outputPath } from '../../state/target';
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
 *  step instead of finishing; a real reply lands as the result — pinned open
 *  on the features step, since the phase may have moved the active step —
 *  and re-inspects. A loader success clears a manual override. */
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
  appStore.setState(s => ({ ...s, result, opened: 'feat' }));
  await inspectTarget();
  if (job === 'loader' && rec && rec.ok === true) setOverride(null);
}
