// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The version step body (old renderVersionStep 747–777): error / downloading
   / ready / starting rows with their buttons. */
import { t } from '../../i18n/i18n';
import { appStore, useAppValue } from '../../state/appStore';
import type { BuilderBridge } from '../../bridge/api';
import { availableUpdate, chooseVersion, refreshVersionsBg, runBoot2, verLabel, isLatest } from './versionFlow';

/** The version step body of the build page. */
export function VersionStep(props: { bridge: BuilderBridge }): JSX.Element {
  const bridge = props.bridge;
  const vstat = useAppValue(s => s.vstat);
  const checkingVers = useAppValue(s => s.checkingVers);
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
  if (vstat.state === 'ready') {
    const upd = availableUpdate();
    return (
      <div className="row">
        <span className="okc">✓</span>
        <b>{verLabel(vstat.sel)}</b>
        {isLatest(vstat.sel) ? <span className="tag ok">{t('latest')}</span> : null}
        <button type="button" className="btn sm" onClick={openVersions}>{t('change')}</button>
        {upd ? (
          <button type="button" className="btn sm" onClick={() => void chooseVersion(bridge, { kind: 'release', name: upd.name, sha: upd.sha })}>
            ⬆ {t('update_to', { v: upd.name })}
          </button>
        ) : null}
        <span className="sp" />
        <button type="button" className="btn sm" disabled={checkingVers} onClick={() => void refreshVersionsBg(bridge)}>
          {checkingVers ? t('refreshing') : t('refresh')}
        </button>
      </div>
    );
  }
  return (
    <div className="row">
      <span className="spin" />
      <span>{vstat.state === 'starting' ? t('ver_starting', { v: verLabel(vstat.sel) }) : t('ver_loading')}</span>
    </div>
  );
}
