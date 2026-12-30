// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { Select } from 'radix-ui';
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

/** 「自定义文件夹」选项的内部哨兵值：Radix Select 不允许空串 item value，
 *  而存储层用空路径表示自定义目录，存取两端做一次映射。 */
const CUSTOM = '__wl_custom__';

/** The shared storage-card row (old renderDriveSelects): a drive select with
 *  a custom-folder option, or a browse button when no drive is mounted. The
 *  value stays verbatim in the store, but the view absorbs it: a path that
 *  trims to a drive path snaps the select back to that drive and hides the
 *  browse button (old-page behavior). The folder is chosen via the OS folder
 *  dialog, never typed (user ruling 2026-12-24). 2026-12-25: native <select>
 *  retired for a Radix Select — the popup list becomes themeable DOM. */
export function TargetCard(props: TargetCardProps): JSX.Element {
  const selected = props.drives.find(d => d.path === outputPath(props.out))?.path ?? '';
  const hasDrives = props.drives.length > 0;
  if (!hasDrives) return (
    <div className="target-card">
      {!selected ? (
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
  const shown = selected
    ? props.drives.find(d => d.path === selected)?.name ?? selected
    : t('drive_custom');
  return (
    <div className="target-card">
      <Select.Root
        value={selected || CUSTOM}
        onValueChange={v => props.onSelectDrive(v === CUSTOM ? '' : v)}
        disabled={props.busy}
      >
        <Select.Trigger className="sel" data-testid={`${props.page}-drive-select`}>
          <Select.Value>{shown}</Select.Value>
          <Select.Icon className="sel-arr">
            <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
              <path d="M1.5 3.5 5 7l3.5-3.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </Select.Icon>
        </Select.Trigger>
        <Select.Portal>
          <Select.Content position="popper" sideOffset={5} className="sel-pop">
            <Select.Viewport>
              <Select.Item value={CUSTOM} className="sel-it" data-testid={`${props.page}-drive-opt-custom`}>
                <Select.ItemText>{t('drive_custom')}</Select.ItemText>
              </Select.Item>
              {props.drives.map(d => (
                <Select.Item key={d.path} value={d.path} className="sel-it" data-testid={`${props.page}-drive-opt-${d.path}`}>
                  <Select.ItemText>{d.name}</Select.ItemText>
                </Select.Item>
              ))}
            </Select.Viewport>
          </Select.Content>
        </Select.Portal>
      </Select.Root>
      {!selected ? (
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
