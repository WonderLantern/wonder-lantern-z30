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
  busy?: boolean;
}

/** The shared storage-card row (old renderDriveSelects): a drive select with
 *  a custom-folder option, or a browse button when no drive is mounted. The
 *  value stays verbatim in the store, but the view absorbs it: a path that
 *  trims to a drive path snaps the select back to that drive and hides the
 *  browse button (old-page behavior). The folder is chosen via the OS folder
 *  dialog, never typed (user ruling 2026-12-24). */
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
        <button
          type="button"
          className="btn sm"
          data-testid={`${props.page}-folder-browse`}
          disabled={props.busy}
          onClick={props.onBrowse}
        >
          {t('browse')}
        </button>
      ) : null}
    </div>
  );
}
