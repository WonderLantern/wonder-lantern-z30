// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 分段开关（.seg-row/.seg + 滑块层）：选中底色画在 .seg-thumb 上，切档时
   180ms 滑到新选中项。量位与首帧/缩放跟随逻辑在 useSlideThumb。
   mode 决定按钮语义：tabs = role=tab + aria-selected，
   toggle = aria-pressed（强度档这类单选按钮组）。 */
import { useRef } from 'react';
import { useSlideThumb } from './useSlideThumb';

export interface SegOption {
  key: string;
  label: string;
  disabled?: boolean;
  title?: string;
  testid?: string;
}

export function SegRow(props: {
  mode: 'tabs' | 'toggle';
  label: string;
  value: string;
  options: SegOption[];
  onChange: (key: string) => void;
}) {
  const rowRef = useRef<HTMLDivElement>(null);
  const thumb = useSlideThumb(rowRef);
  return (
    <div
      ref={rowRef}
      className="seg-row"
      role={props.mode === 'tabs' ? 'tablist' : 'group'}
      aria-label={props.label}
    >
      {thumb && (
        <span
          aria-hidden
          className="seg-thumb"
          style={{ transform: `translateX(${thumb.x}px)`, width: `${thumb.w}px` }}
        />
      )}
      {props.options.map(o => (
        <button
          key={o.key}
          type="button"
          role={props.mode === 'tabs' ? 'tab' : undefined}
          aria-selected={props.mode === 'tabs' ? o.key === props.value : undefined}
          aria-pressed={props.mode === 'toggle' ? o.key === props.value : undefined}
          className={o.key === props.value ? 'seg on' : 'seg'}
          data-testid={o.testid}
          disabled={o.disabled}
          title={o.title}
          onClick={() => props.onChange(o.key)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
