// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import './shared.css';

interface SlotsGridProps<T extends { slot: number; exists: boolean; title?: string }> {
  items: T[];
  labelOf: (item: T) => string;
  onPick?: (slot: number) => void;
  pickedSlot?: number | null;
}

/** Slot grid (old lut/np3 slot rows): one cell per slot, filled slots show
 *  their title, optionally clickable to pick a write target. */
export function SlotsGrid<T extends { slot: number; exists: boolean; title?: string }>(props: SlotsGridProps<T>): JSX.Element {
  return (
    <div className="slots-grid" role="list">
      {props.items.map(it => (
        <button
          key={it.slot}
          type="button"
          role="listitem"
          className={`slot-cell${it.exists ? ' filled' : ''}${props.pickedSlot === it.slot ? ' picked' : ''}`}
          aria-label={props.labelOf(it)}
          onClick={() => props.onPick?.(it.slot)}
        >
          <span className="slot-num">{it.slot}</span>
          <span className="slot-title">{it.exists ? props.labelOf(it) : ''}</span>
        </button>
      ))}
    </div>
  );
}
