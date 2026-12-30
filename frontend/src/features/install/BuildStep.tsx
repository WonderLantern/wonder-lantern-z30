// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The features step body: the feature picker plus the build's failure panel
   only — success moments moved to the summary panel (done card) and the
   advanced section (details). An existing-file reply keeps its overwrite
   retry. */
import { msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { useAppValue } from '../../state/appStore';
import { runBuild } from './buildFlow';
import { FeaturePicker } from './FeaturePicker';

/** The failure panel: what the backend said, plus the overwrite retry for an
    existing-file reply. Success results live on the panel's done card now. */
function ResultPanel(props: { bridge: BuilderBridge }): JSX.Element | null {
  const r = useAppValue(s => s.result);
  if (!r || r.ok) return null;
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

/** The features step body of the install page. */
export function BuildStep(props: { bridge: BuilderBridge }): JSX.Element {
  return (
    <>
      <FeaturePicker />
      <ResultPanel bridge={props.bridge} />
    </>
  );
}
