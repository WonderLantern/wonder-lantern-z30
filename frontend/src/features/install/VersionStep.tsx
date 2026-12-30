// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The version status bar (old renderVersionStep 747–777), demoted from a step
   (Task 7): rendered above the steps only while the code version is not ready
   — error / downloading / starting rows. The ready state lives in the header
   version chip (App.tsx) and the version modal. */
import { t } from '../../i18n/i18n';
import { appStore, useAppValue } from '../../state/appStore';
import type { BuilderBridge } from '../../bridge/api';
import { runBoot2, verLabel } from './versionFlow';

/** The version status bar of the install page. */
export function VersionStep(props: { bridge: BuilderBridge }): JSX.Element {
  const bridge = props.bridge;
  const vstat = useAppValue(s => s.vstat);
  const openVersions = (): void => appStore.setState(s => ({ ...s, verModalOpen: true }));
  const openSettings = (): void => appStore.setState(s => ({ ...s, setModalOpen: true }));
  if (vstat.state === 'error') {
    const why = vstat.key === 'need_new_builder' ? t('need_new_builder')
      : vstat.key === 'only_latest' ? t('only_latest')
      : t('load_failed', { d: vstat.error ?? '' });
    return (
      <>
        <div className="row"><span className="badc">✗ {why}</span></div>
        <div className="row mt">
          <button type="button" className="btn" onClick={() => void runBoot2(bridge)}>{t('retry')}</button>
          <button type="button" className="btn" onClick={openSettings}>{t('change_mirror')}</button>
          <button type="button" className="btn" onClick={openVersions}>{t('change')}</button>
        </div>
      </>
    );
  }
  if (vstat.state === 'downloading') {
    const pct = vstat.total ? Math.round((vstat.done ?? 0) * 100 / vstat.total) : 0;
    const p = vstat.total ? `${pct}%` : `${((vstat.done ?? 0) / 1048576).toFixed(1)} MB`;
    return (
      <>
        <div className="row">
          <span className="spin" />
          <span>{t('ver_dl', { v: verLabel(vstat.sel), p })}</span>
          <span className="faint">{vstat.mirror ?? ''}</span>
          <span className="sp" />
          <button type="button" className="btn sm" onClick={() => void bridge.cancel_download()}>{t('cancel')}</button>
        </div>
        <div className="progress"><i style={{ width: `${vstat.total ? pct : 15}%` }} /></div>
      </>
    );
  }
  return (
    <div className="row">
      <span className="spin" />
      <span>{vstat.state === 'starting' ? t('ver_starting', { v: verLabel(vstat.sel) }) : t('ver_loading')}</span>
    </div>
  );
}
