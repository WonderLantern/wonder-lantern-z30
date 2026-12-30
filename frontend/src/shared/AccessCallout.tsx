// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { msgOf } from '../bridge/api';
import type { ApiReply } from '../bridge/types';
import { t } from '../i18n/i18n';
import './shared.css';

interface AccessCalloutProps {
  result: ApiReply | null;
  onRetry: () => void;
}

/** The access-pending verdict (old renderAccess): message text plus the
 *  grant button that retries with access requested. */
export function AccessCallout(props: AccessCalloutProps): JSX.Element | null {
  if (!props.result) return null;
  return (
    <div className="verdict amber">
      <span className="vt">{msgOf(props.result)}</span>
      <button type="button" className="btn sm" onClick={props.onRetry}>{t('grant')}</button>
    </div>
  );
}
