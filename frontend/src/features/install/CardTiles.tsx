// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The storage-card tiles (prototype .wl-tiles / .wl-dtile): one radio tile
   per inserted card plus the trailing local-folder entry. The selected card's
   mark (✓ verified / ! version mismatch) is part of the tile's accessible
   name — the flow's e2e anchors click tiles by that name. */
import { useRef } from 'react';
import type { JSX, KeyboardEvent } from 'react';
import { t } from '../../i18n/i18n';
import type { DriveInfo } from '../../bridge/types';

interface CardTilesProps {
  drives: DriveInfo[];
  /** 选中的卡（驱动器路径）；目标是本地文件夹或还没选时为 null */
  selected: string | null;
  /** 目标是本地文件夹 */
  local: boolean;
  /** 选中卡的检测结果标记：校验通过 'ok' / 版本不符 'warn' / 无 null */
  mark: 'ok' | 'warn' | null;
  busy: boolean;
  onSelectDrive: (path: string) => void;
  onPickLocal: () => void;
}

/** The card tiles of the install page's storage-card step; null when no card
 *  is inserted (the caller renders the browse button instead). Arrow keys
 *  move both focus and selection (WAI-ARIA radio roving tabindex). */
export function CardTiles(props: CardTilesProps): JSX.Element | null {
  const groupRef = useRef<HTMLDivElement | null>(null);
  if (props.drives.length === 0) return null;
  const onKey = (e: KeyboardEvent<HTMLDivElement>): void => {
    if (props.busy) return;
    const forward = e.key === 'ArrowDown' || e.key === 'ArrowRight';
    const back = e.key === 'ArrowUp' || e.key === 'ArrowLeft';
    if (!forward && !back) return;
    e.preventDefault();
    const buttons = Array.from(groupRef.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]') ?? []);
    const i = buttons.indexOf(e.target as HTMLButtonElement);
    const next = back ? i - 1 : i + 1;
    const target = buttons[next];
    if (i < 0 || !target) return;
    target.focus();
    const nextDrive = props.drives[next];
    if (nextDrive) props.onSelectDrive(nextDrive.path);
    else props.onPickLocal();
  };
  const anyCard = props.selected !== null;
  return (
    <div className="wl-tiles" role="radiogroup" aria-label={t('s3')} ref={groupRef} onKeyDown={onKey}>
      {props.drives.map((d, i) => {
        const on = props.selected === d.path;
        return (
          <button
            type="button"
            key={d.path}
            role="radio"
            aria-checked={on}
            tabIndex={on || (!anyCard && !props.local && i === 0) ? 0 : -1}
            data-testid="build-drive-tile"
            className={`wl-dtile${on ? ' on' : ''}`}
            disabled={props.busy}
            onClick={() => props.onSelectDrive(d.path)}
          >
            {d.name}
            {on && props.mark ? (
              <i className={props.mark === 'warn' ? 'warn' : undefined}>{props.mark === 'warn' ? '!' : '✓'}</i>
            ) : null}
          </button>
        );
      })}
      <button
        type="button"
        role="radio"
        aria-checked={props.local}
        tabIndex={props.local ? 0 : -1}
        data-testid="build-folder-tile"
        className={`wl-dtile${props.local ? ' on' : ''}`}
        disabled={props.busy}
        onClick={props.onPickLocal}
      >
        {t('drive_custom')}…
      </button>
    </div>
  );
}
