// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 量取 host 内 .on 元素的位置，驱动滑动选中层（.seg-thumb / .tab-thumb）。
   每次渲染后 paint 前量一次——宿主渲染频率低（切档/切页/换语言）成本可忽略，
   选中类与文案长度的变化都会被覆盖；窗口缩放由 ResizeObserver 跟随。
   jsdom 尺寸恒 0，量出零尺寸无害；首帧在 paint 前即位不播动画，
   之后的位移才走 CSS 过渡。 */
import { useCallback, useEffect, useLayoutEffect, useState, type RefObject } from 'react';

export function useSlideThumb(hostRef: RefObject<HTMLElement | null>): { x: number; w: number } | null {
  const [thumb, setThumb] = useState<{ x: number; w: number } | null>(null);
  const measure = useCallback(() => {
    const host = hostRef.current;
    const on = host?.querySelector<HTMLElement>('.on');
    if (!host || !on) { setThumb(null); return; }
    const next = { x: on.offsetLeft, w: on.offsetWidth };
    // 值不变时返回旧引用，避免 layout effect 里 setState 造成的多余渲染
    setThumb(prev => (prev && prev.x === next.x && prev.w === next.w ? prev : next));
  }, [hostRef]);
  useLayoutEffect(measure);
  useEffect(() => {
    const host = hostRef.current;
    if (!host || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(measure);
    ro.observe(host);
    return () => ro.disconnect();
  }, [hostRef, measure]);
  return thumb;
}
