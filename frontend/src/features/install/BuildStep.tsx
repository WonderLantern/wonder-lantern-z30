// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The build step body (old renderFeatures/renderResult/build/runBuild
   998–1043, 1149–1165): feature picker, go bar and the three result moments. */
import { callApi, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuildResult, CardInfo } from '../../bridge/types';
import { t, tl } from '../../i18n/i18n';
import { appStore, useAppValue } from '../../state/appStore';
import { cardStatusOf, joinPath, nextActionOf, outputPath } from '../../state/target';
import { inspectTarget, setOverride, targetStore } from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { FeaturePicker } from './FeaturePicker';

function currentTargetPath(): string {
  const st = targetStore.getState();
  return st.mode === 'drive' ? st.path : st.mode === 'local' ? outputPath(st.path) : '';
}

/** The build call (old runBuild 1003–1019): an access reply re-pins step 3
 *  instead of finishing; a real reply lands as the result and re-inspects. */
async function runBuild(bridge: BuilderBridge, job: 'patch' | 'loader', overwrite: boolean): Promise<void> {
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
    appStore.setState(s => ({ ...s, opened: 'st3' }));
    return;
  }
  const result: BuildResult = rec
    ? ({ job, ...rec } as unknown as BuildResult)
    : { ok: false, job, key: 'failed', detail: msgOf(r) };
  appStore.setState(s => ({ ...s, result }));
  await inspectTarget();
  if (job === 'loader' && rec && rec.ok === true) setOverride(null);
}

function startBuild(bridge: BuilderBridge): void {
  const st = targetStore.getState();
  const act = nextActionOf(
    st.card,
    st.override,
    !!currentTargetPath() && !!st.card && !st.cardBusy && cardStatusOf(st.card) !== 'access',
  );
  if (!act || appStore.getState().running) return;
  void runBuild(bridge, act, st.mode === 'drive');
}

/** The result panel (old renderResult 1020–1043). */
function ResultPanel(props: { bridge: BuilderBridge; isCard: boolean }): JSX.Element | null {
  const r = useAppValue(s => s.result);
  if (!r) return null;
  if (!r.ok) {
    return (
      <div className="result bad">
        <h3>✗ {t('failed_t')}</h3>
        <div>{msgOf(r as unknown as ApiReply)}</div>
        {r.key === 'kit_exists' ? (
          <div className="row">
            <button type="button" className="btn" onClick={() => void runBuild(props.bridge, r.job, true)}>{t('overwrite')}</button>
          </div>
        ) : null}
      </div>
    );
  }
  const steps = r.job === 'loader'
    ? tl('next_loader')
    : tl(props.isCard ? (r.fat32_compat ? 'next_patch_card_fat32' : 'next_patch_card') : 'next_patch_local');
  const detail = [
    ...(r.files ?? []),
    r.resident_id ? `loader ${r.resident_id}` : '',
    r.sha256 ? `SHA-256 ${r.sha256}` : '',
    r.patch_bytes ? `WL.PATCH ${r.patch_bytes.toLocaleString()} B` : '',
    (r.mods ?? []).length ? `mods ${(r.mods ?? []).join(', ')}` : '',
  ].filter(Boolean).join('\n');
  return (
    <div className="result ok">
      <h3>
        <span className="okc">✓</span>
        {t('done')}
        <span className="sp" />
        <button type="button" className="btn sm" onClick={() => void props.bridge.open_folder(r.folder ?? '')}>{t('open')}</button>
      </h3>
      {r.fat32_compat ? <div className="faint" style={{ marginBottom: 6 }}>{t('fat32_pat_written')}</div> : null}
      <ol>{steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
      {r.job === 'loader' ? (
        <div className="row">
          <button
            type="button"
            className="btn"
            onClick={() => { appStore.setState(s => ({ ...s, result: null })); setOverride(null); void inspectTarget(); }}
          >
            {t('after_flash')}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => { appStore.setState(s => ({ ...s, result: null })); setOverride('patch'); }}
          >
            {t('write_now')}
          </button>
        </div>
      ) : null}
      <details><summary>{t('details')}</summary>{detail}</details>
    </div>
  );
}

/** The build step body of the build page (old renderBuild 1083–1096). */
export function BuildStep(props: {
  bridge: BuilderBridge;
  act: 'loader' | 'patch' | null;
  goReady: boolean;
  out: string;
}): JSX.Element {
  const running = useAppValue(s => s.running);
  const isCard = useStoreValue(targetStore, s => s.mode === 'drive');
  const file = props.act === 'loader' ? 'EG209020.BIN' : 'Z30/WL.PATCH';
  return (
    <>
      <div hidden={props.act !== 'loader'}>
        <div className="flow">
          {[t('flow1'), t('flow2'), t('flow3')].map((x, i) => <div key={i}><b>{i + 1}</b>{x}</div>)}
        </div>
      </div>
      {props.act === 'patch' ? <FeaturePicker /> : null}
      <div className="build-bar">
        <span className="target-line">{props.out ? t('to', { p: joinPath(props.out, file) }) : ''}</span>
        <button type="button" className="go" disabled={running || !props.goReady} onClick={() => startBuild(props.bridge)}>
          {running ? <><span className="spin" />{t('building')}</> : t(props.act === 'loader' ? 'go_loader' : 'go_patch')}
        </button>
      </div>
      <ResultPanel bridge={props.bridge} isCard={isCard} />
    </>
  );
}
