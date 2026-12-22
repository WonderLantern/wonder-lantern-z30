// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { useRef, useState } from 'react';
import type { ReactNode } from 'react';
import './shared.css';

interface CompareSliderProps {
  left: ReactNode;
  right: ReactNode;
  initial?: number;
}

/** Before/after compare (old pvSplit canvas divider): a draggable, keyboard
 *  operable slider — arrows move 2%. */
export function CompareSlider(props: CompareSliderProps): JSX.Element {
  const [pct, setPct] = useState(props.initial ?? 50);
  const box = useRef<HTMLDivElement>(null);
  const move = (clientX: number): void => {
    const r = box.current?.getBoundingClientRect();
    if (!r || r.width === 0) return;
    const p = ((clientX - r.left) / r.width) * 100;
    setPct(Math.max(0, Math.min(100, p)));
  };
  return (
    <div
      className="cmp"
      ref={box}
      onPointerMove={e => {
        // 按下后 setPointerCapture 把后续 pointermove 重定向到容器本身，
        // 移动处理必须挂在容器上才会触发；未拖动时 hasPointerCapture 为假。
        if (box.current?.hasPointerCapture(e.pointerId)) move(e.clientX);
      }}
    >
      <div className="cmp-left">{props.left}</div>
      <div className="cmp-right" style={{ clipPath: `inset(0 0 0 ${pct}%)` }}>{props.right}</div>
      <div
        className="cmp-handle"
        style={{ left: `${pct}%` }}
        role="slider"
        tabIndex={0}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pct)}
        onKeyDown={e => {
          if (e.key === 'ArrowLeft') setPct(p => Math.max(0, p - 2));
          if (e.key === 'ArrowRight') setPct(p => Math.min(100, p + 2));
        }}
        onPointerDown={e => {
          box.current?.setPointerCapture(e.pointerId);
          move(e.clientX);
        }}
      />
    </div>
  );
}
