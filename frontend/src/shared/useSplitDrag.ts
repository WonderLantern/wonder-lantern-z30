// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 两栏宽度拖拽（2026-12-25 用户新增）：滤镜卡与预览卡之间的分隔条可拖，预览轨
   下限 384px，上限随窗口走——max(552, 窗口宽一半)（2026-12-25 用户裁定：至少
   能拖到程序窗口 50% 宽；552 是默认窗版式平衡的保底）。CSS 轨道用同款公式
   clamp(384px, var(--pv-w, min(40%, 552px)), max(552px, 50%)) 兜底，窗口缩小时
   钉值自动收缩回上限内。未拖过时 width 为 null、style 为 undefined，CSS 走
   min(40%, 552px) 默认自适应；拖过之后用 --pv-w 变量钉住像素值。测宽：按下与
   拖动按「cols 右缘 − 指针 x」跳档/跟随；键盘从「cols 右缘 − 预览卡左缘」（当前
   渲染宽，分隔条 nextElementSibling 即预览卡）起调。拖动中 pointer capture
   接管后续移动（与 CompareSlider 同款机制）；窄窗单栏布局里分隔条
   display:none，不可达。 */
import { useState } from 'react';
import type { CSSProperties, KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from 'react';

export const SPLIT_MIN = 384;
export const SPLIT_MAX = 552;
const SPLIT_STEP = 16;

/** 实际上限：窗口宽一半与保底 552 取大（aria-valuemax 与拖动 clamp 共用） */
export const splitMaxNow = (): number =>
  Math.max(SPLIT_MAX, Math.round(window.innerWidth / 2));

const clampW = (w: number): number => Math.max(SPLIT_MIN, Math.min(splitMaxNow(), Math.round(w)));

export function useSplitDrag(): {
  width: number | null;
  style: CSSProperties | undefined;
  onDown: (e: ReactPointerEvent<HTMLDivElement>) => void;
  onMove: (e: ReactPointerEvent<HTMLDivElement>) => void;
  onKey: (e: ReactKeyboardEvent<HTMLDivElement>) => void;
} {
  const [width, setWidth] = useState<number | null>(null);
  const colsRight = (handle: HTMLElement): number | null => {
    const cols = handle.parentElement;
    return cols ? cols.getBoundingClientRect().right : null;
  };
  const renderedW = (handle: HTMLElement): number | null => {
    const cols = handle.parentElement;
    const pv = handle.nextElementSibling;
    if (!cols || !pv) return null;
    const right = cols.getBoundingClientRect().right;
    const left = pv.getBoundingClientRect().left;
    if (right <= left) return null;
    return right - left;
  };
  const onDown = (e: ReactPointerEvent<HTMLDivElement>): void => {
    const el = e.currentTarget;
    // 捕获在指针已释放的极端竞态下会抛 NotFoundError——吞掉，跳档不受影响
    try { el.setPointerCapture(e.pointerId); } catch { /* 无活动指针 */ }
    const right = colsRight(el);
    if (right !== null) setWidth(clampW(right - e.clientX));
  };
  const onMove = (e: ReactPointerEvent<HTMLDivElement>): void => {
    const el = e.currentTarget;
    // 未按下时 hasPointerCapture 为假，悬停划过分隔条不改宽度
    if (!el.hasPointerCapture(e.pointerId)) return;
    const right = colsRight(el);
    if (right !== null) setWidth(clampW(right - e.clientX));
  };
  const onKey = (e: ReactKeyboardEvent<HTMLDivElement>): void => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    const cur = width ?? renderedW(e.currentTarget) ?? SPLIT_MIN;
    setWidth(clampW(cur + (e.key === 'ArrowLeft' ? -SPLIT_STEP : SPLIT_STEP)));
  };
  const style = width === null ? undefined : ({ ['--pv-w']: `${width}px` } as CSSProperties);
  return { width, style, onDown, onMove, onKey };
}
