// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { useState } from 'react';
import { t } from '../i18n/i18n';
import type { DriveInfo } from '../bridge/types';
import './shared.css';

interface TargetCardProps {
  page: 'build' | 'lut' | 'np3' | 'sound';
  drives: DriveInfo[];
  out: string;
  onSelectDrive: (path: string) => void;
  onBrowse: () => void;
  onCustomChange?: (value: string) => void;
  busy?: boolean;
}

/** The shared storage-card row (old renderDriveSelects): a drive select with
 *  a custom-folder option that reveals the path input, or input + browse when
 *  no drive is mounted. */
export function TargetCard(props: TargetCardProps): JSX.Element {
  const [custom, setCustom] = useState(false);
  const selected = props.drives.some(d => d.path === props.out) ? props.out : '';
  const hasDrives = props.drives.length > 0;
  return (
    <div className="target-card">
      {hasDrives ? (
        <select
          className="sel"
          value={custom ? '' : selected}
          disabled={props.busy}
          onChange={e => { const v = e.target.value; setCustom(v === ''); props.onSelectDrive(v); }}
        >
          <option value="">{t('drive_custom')}</option>
          {props.drives.map(d => (
            <option key={d.path} value={d.path}>{d.name}</option>
          ))}
        </select>
      ) : null}
      {!hasDrives || !selected || custom ? (
        <>
          <input
            className="in"
            type="text"
            spellCheck={false}
            value={props.out}
            disabled={props.busy}
            onChange={e => props.onCustomChange?.(e.target.value)}
          />
          <button type="button" className="btn sm" disabled={props.busy} onClick={props.onBrowse}>
            {t('browse')}
          </button>
        </>
      ) : null}
    </div>
  );
}
