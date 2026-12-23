// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The features step body (old renderFeatures/renderResult 998–1043): the
   feature picker and the three result moments. The go bar and the loader
   flow block moved to the page shell's summary panel (ActionPanel); builds
   are triggered from there via buildFlow.runBuild. */
import { msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { t, tl } from '../../i18n/i18n';
import { appStore, useAppValue } from '../../state/appStore';
import { inspectTarget, setOverride, targetStore } from '../../state/targetStore';
import { runBuild } from './buildFlow';
import { useStoreValue } from '../../state/store';
import { FeaturePicker } from './FeaturePicker';

/** The result panel (old renderResult 1020–1043). The write-now button is
 *  gone: the phase-driven summary panel owns the "camera updated, continue"
 *  path now. */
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
        </div>
      ) : null}
      <details><summary>{t('details')}</summary>{detail}</details>
    </div>
  );
}

/** The features step body of the install page. */
export function BuildStep(props: { bridge: BuilderBridge }): JSX.Element {
  const isCard = useStoreValue(targetStore, s => s.mode === 'drive');
  return (
    <>
      <FeaturePicker />
      <ResultPanel bridge={props.bridge} isCard={isCard} />
    </>
  );
}
