// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 两页共用皮肤底座：照片 LUT 页与云创色彩页复用同一批组件与同一份声明块，
   但四页常驻挂载、e2e 用全局类选择器量几何，两页类名不得同名。skinCls 把
   共享组件里的 LUT 皮肤类名映射成带命名空间前缀的同构类名（云创页 ns='np3'）；
   ns 缺省原样返回，照片 LUT 页 DOM 一字不变。样式侧由 shared.css 的孪生
   选择器共用同一份声明（cloudSkin-css.test.ts 守查漏）。 */
import { useEffect } from 'react';
import type { RefObject } from 'react';

/**
 * 皮肤类名映射：ns 缺省原样返回（照片 LUT 页 DOM 不变）；ns 给定时按空白
 * 切分类名逐个 token 映射——`lut-x` → `{ns}-x`、`ss-x` → `{ns}-ss-x`、
 * 单独的 `pv`（预览卡根类）→ `{ns}-pv`，其余类（pv-cwrap/btn/faint 等）不动。
 * 不用正则，token 级映射避免误伤子串。
 */
export function skinCls(ns: string | undefined, cls: string): string {
  if (!ns) return cls;
  return cls
    .split(' ')
    .filter((tok) => tok !== '')
    .map((tok) => {
      if (tok === 'pv') return `${ns}-pv`;
      if (tok.startsWith('lut-')) return `${ns}-${tok.slice('lut-'.length)}`;
      if (tok.startsWith('ss-')) return `${ns}-ss-${tok.slice('ss-'.length)}`;
      return tok;
    })
    .join(' ');
}

/** 滚动区渐隐标记：对应方向还有未显示的内容时置 1（CSS 据此显隐渐隐层）。 */
function markMore(wrap: HTMLElement, scroller: HTMLElement): void {
  const below = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight > 1;
  const above = scroller.scrollTop > 1;
  wrap.dataset.moreBottom = below ? '1' : '0';
  wrap.dataset.moreTop = above ? '1' : '0';
}

/**
 * 滚动区渐隐标记（从 LutThumbGrid 原样抽出）：对应方向还有未显示内容时给
 * 外层容器写 data-more-bottom / data-more-top = '1'；滚动、内容增减（dep）、
 * 尺寸变化（ResizeObserver）时更新。
 */
export function useMarkMore<T extends HTMLElement>(
  wrapRef: RefObject<T | null>,
  scrollRef: RefObject<T | null>,
  dep: unknown,
): void {
  useEffect(() => {
    const wrap = wrapRef.current;
    const scroller = scrollRef.current;
    if (!wrap || !scroller) return;
    const update = (): void => markMore(wrap, scroller);
    update();
    scroller.addEventListener('scroll', update);
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    if (observer) {
      observer.observe(scroller);
      if (scroller.firstElementChild) observer.observe(scroller.firstElementChild);
    }
    return () => {
      scroller.removeEventListener('scroll', update);
      observer?.disconnect();
    };
    // wrapRef/scrollRef 是稳定引用，列入依赖只为满足 exhaustive-deps，不引发重跑
  }, [wrapRef, scrollRef, dep]);
}
