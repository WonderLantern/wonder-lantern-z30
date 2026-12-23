// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The install page's right-hand summary (spec 7.2): card status on top, what
   this run will do below, the main button at the bottom. The phase comes from
   installPhaseOf (Task 5); onBuild/onContinue are wired by Task 7. The
   features row shows only installed / not installed — the backend cannot read
   a feature version, so none is shown (spec pins this). */
import { useState } from 'react';
import { t, useLang, type TextKey } from '../../i18n/i18n';
import { Modal } from '../../shared/Modal';
import { useAppValue } from '../../state/appStore';
import { useStoreValue } from '../../state/store';
import { cardStatusOf, installPhaseOf, type InstallPhase } from '../../state/target';
import { targetStore, useTargetPage } from '../../state/targetStore';
import { verLabel } from './versionFlow';

interface ActionPanelProps {
  /** Loader or patch build request, by phase (Task 7 wires this to the build flow). */
  onBuild: (job: 'loader' | 'patch') => void;
  /** Continue past the moment-② confirmation (Task 7 wires this). */
  onContinue: () => void;
}

/** Phase → the loader line of the card status. */
const LOADER_KEY: Record<InstallPhase, TextKey> = {
  fresh: 'ap_loader_none',
  'awaiting-camera': 'ap_loader_generated',
  'patch-first': 'ap_loader_running',
  'patch-update': 'ap_loader_running',
  'loader-refresh': 'ap_loader_mismatch',
};

/** Phase → the one-line action sentence (the update one carries {v}). */
function actionText(phase: InstallPhase, v: string): string {
  switch (phase) {
    case 'fresh': return t('ap_action_fresh');
    case 'awaiting-camera': return t('ap_action_continue');
    case 'patch-first': return t('ap_action_write');
    case 'patch-update': return t('ap_action_update', { v });
    case 'loader-refresh': return t('ap_action_refresh');
  }
}

/** Phase → the main button's label (the update one carries {v}). */
function buttonLabel(phase: InstallPhase, v: string): string {
  switch (phase) {
    case 'fresh': return t('btn_start_loader');
    case 'awaiting-camera': return t('btn_camera_continue');
    case 'patch-first': return t('btn_write_features');
    case 'patch-update': return t('btn_update_features', { v });
    case 'loader-refresh': return t('go_loader');
  }
}

/** The summary panel. Reads the stores directly like the other install-page
 *  components; the panel is the only thing this file renders. */
export function ActionPanel(props: ActionPanelProps): JSX.Element {
  const tgt = useStoreValue(targetStore, s => s);
  const app = useAppValue(s => s);
  useLang();
  const page = useTargetPage('build');
  const [confirming, setConfirming] = useState(false);
  const v = verLabel(app.vstat.sel);
  const phase = installPhaseOf(tgt.card ?? { ok: false });
  const ready = tgt.versionReady && app.vstat.state === 'ready';
  const srcGate = tgt.srcState === 'ok';
  const cardGate = !!page.out && !!tgt.card && !tgt.cardBusy && cardStatusOf(tgt.card) !== 'access';
  const reason = !ready ? t('no_version') : !srcGate ? t('need_source') : !cardGate ? t('need_folder') : '';
  const installed = tgt.card?.has_patch === true;
  const click = (): void => {
    if (phase === 'awaiting-camera') setConfirming(true);
    else if (phase === 'fresh' || phase === 'loader-refresh') props.onBuild('loader');
    else props.onBuild('patch');
  };
  return (
    <aside className="ap">
      <div className="ap-title">{t('ap_title')}</div>
      <div className="ap-sec">
        <div className="ap-h">{t('ap_card_status')}</div>
        <div className="ap-row"><span>{t('card_loader')}</span><span>{t(LOADER_KEY[phase])}</span></div>
        <div className="ap-row">
          <span>{t('ap_features_label')}</span>
          <span>{t(installed ? 'ap_features_installed' : 'ap_features_missing')}</span>
        </div>
      </div>
      <div className="ap-sec">
        <div className="ap-h">{t('ap_action')}</div>
        <div className="ap-action">{actionText(phase, v)}</div>
      </div>
      <button type="button" className="btn" disabled={!!reason || app.running} onClick={click}>
        {app.running ? t('building') : buttonLabel(phase, v)}
      </button>
      {reason && !app.running ? <div className="ap-reason">{reason}</div> : null}
      <Modal open={confirming} title={t('confirm_no_log_title')} onClose={() => setConfirming(false)}>
        <p>{t('confirm_no_log_body')}</p>
        <button
          type="button"
          className="btn"
          onClick={() => { setConfirming(false); props.onContinue(); }}
        >
          {t('confirm_still_continue')}
        </button>
      </Modal>
    </aside>
  );
}
