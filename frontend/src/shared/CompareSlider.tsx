// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { useRef, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import './shared.css';

interface CompareSliderProps {
  left: ReactNode;
  right: ReactNode;
  /** 左上「原片」/ 右上效果名角标。DOM 胶囊——画布内绘制的标签会随位图缩放，
   *  在卡片尺寸下只剩 ~7.5px；不传则不渲染。 */
  labelLeft?: string;
  labelRight?: string;
  initial?: number;
  /** 照片宽高比（w/h）：经 --photo-r 交给 CSS，帧随照片比例收放（竖屏照
   *  高度吃满预览区、宽度按比例居中）；缺省回落 CSS 默认 3:2（模拟图即 3:2）。 */
  ratio?: number;
}

/** Before/after compare (old pvSplit canvas divider): a draggable, keyboard
 *  operable slider — arrows move 2%. The root is the photo-ratio frame
 *  (prototype .wl-cmp); the two layers fill it and are clipped, never sized by
 *  the canvases' intrinsic bitmap size. */
export function CompareSlider(props: CompareSliderProps): JSX.Element {
  const [pct, setPct] = useState(props.initial ?? 50);
  const box = useRef<HTMLDivElement>(null);
  const move = (clientX: number): void => {
    const r = box.current?.getBoundingClientRect();
    if (!r || r.width === 0) return;
    const p = ((clientX - r.left) / r.width) * 100;
    setPct(Math.max(0, Math.min(100, p)));
  };
  const frameStyle = props.ratio ? ({ ['--photo-r']: String(props.ratio) } as CSSProperties) : undefined;
  return (
    <div
      className="cmp"
      style={frameStyle}
      ref={box}
      onPointerDown={e => {
        // 点击图片任意位置：分割线跳到该处并开始拖动（2026-12-25 用户裁定）。
        // 滑条自身的 pointerdown 冒泡到根统一处理，无需重复挂。捕获在指针已
        // 释放的极端竞态下会抛 NotFoundError——吞掉它，跳档不受影响。
        try { box.current?.setPointerCapture(e.pointerId); } catch { /* 无活动指针 */ }
        move(e.clientX);
      }}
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
          // 方向键移动分割线后截断传播：放大弹窗在 document 上监听方向键翻看，
          // 不截断会一次按键既动滑条又切预设（终审 Important 3）。
          if (e.key === 'ArrowLeft') { e.stopPropagation(); setPct(p => Math.max(0, p - 2)); }
          if (e.key === 'ArrowRight') { e.stopPropagation(); setPct(p => Math.min(100, p + 2)); }
        }}
      />
      {props.labelLeft ? <span className="cmp-tag l" aria-hidden="true">{props.labelLeft}</span> : null}
      {props.labelRight ? <span className="cmp-tag r" aria-hidden="true">{props.labelRight}</span> : null}
    </div>
  );
}
