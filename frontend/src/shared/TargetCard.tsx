// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { t } from '../i18n/i18n';
import type { DriveInfo } from '../bridge/types';
import { outputPath } from '../state/target';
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
 *  no drive is mounted. The value stays verbatim in the store, but the view
 *  absorbs it: a typed path that trims to a drive path snaps the select back
 *  to that drive and hides the input (old-page behavior). */
export function TargetCard(props: TargetCardProps): JSX.Element {
  const selected = props.drives.find(d => d.path === outputPath(props.out))?.path ?? '';
  const hasDrives = props.drives.length > 0;
  return (
    <div className="target-card">
      {hasDrives ? (
        <select
          className="sel"
          data-testid={`${props.page}-drive-select`}
          value={selected}
          disabled={props.busy}
          onChange={e => props.onSelectDrive(e.target.value)}
        >
          <option value="">{t('drive_custom')}</option>
          {props.drives.map(d => (
            <option key={d.path} value={d.path}>{d.name}</option>
          ))}
        </select>
      ) : null}
      {!hasDrives || !selected ? (
        <>
          <input
            className="in"
            type="text"
            spellCheck={false}
            data-testid={`${props.page}-folder-input`}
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
