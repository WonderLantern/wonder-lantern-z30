// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预设缩略图网格（原型 lut-layout-v2 的选 LUT 区）：滚动区（不出滚动条；内容放不下
   时底部/顶部渐隐提示还有内容）内的 5 列网格；tile = 缩略图（preview_lut 不可用或
   网格未到时降级为占位底）+ 槽位号角标 + 名称行。左键 = 选入/移出 + 切预览焦点，
   右键 = 仅预览（切焦点不动队列），无悬浮跟随（目检五轮：悬浮切焦点会误触）。
   搜索框不在本组件里——它在卡片头行（PhotoLutPage 渲染），这里只按 query 过滤。
   写入队列的 busy 拦截在父层，本组件只透传回调。 */
import { useEffect, useRef } from 'react';
import type { BuiltinLut } from '../../bridge/types';
import { t, useLang, type Lang } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { lutName, pad2 } from './lutState';

export interface LutThumbGridProps {
  luts: readonly BuiltinLut[];
  /** 滤镜 → 队列绑定的槽位号（-1 = 未选入）。选中态与角标都由它派生。 */
  slotOf: (id: string) => number;
  focusId: string;
  /** 搜索词（首尾空白忽略；匹配中英文名与 title）。 */
  query: string;
  canThumb: boolean;
  thumbOf: (id: string) => PixSrc | null;
  busy: boolean;
  /** 左键：选入/移出队列。 */
  onToggle: (id: string) => void;
  /** 左键/右键：切预览焦点。 */
  onFocus: (id: string) => void;
  /** 右键：仅预览（不动队列）。 */
  onPreview: (id: string) => void;
}

interface LutTileProps {
  p: BuiltinLut;
  lang: Lang;
  /** 队列绑定的槽位号（-1 = 未选入）。 */
  slot: number;
  focused: boolean;
  thumb: PixSrc | null;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
  onPreview: (id: string) => void;
}

function LutTile(props: LutTileProps): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  // 缩略图像素到位/更换后重画（jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, props.thumb);
  }, [props.thumb]);
  const picked = props.slot >= 0;
  return (
    <button
      type="button"
      className={`lut-tile${picked ? ' on' : ''}${props.focused ? ' lut-focus' : ''}`}
      onClick={() => {
        props.onFocus(props.p.id);
        props.onToggle(props.p.id);
      }}
      onContextMenu={e => {
        e.preventDefault();
        props.onFocus(props.p.id);
        props.onPreview(props.p.id);
      }}
    >
      <span className="lut-th">
        {props.thumb ? <canvas ref={cvRef} width={props.thumb.w} height={props.thumb.h} /> : null}
      </span>
      {picked ? <i className="lut-badge">{pad2(props.slot)}</i> : null}
      <span className="lut-tn">{lutName(props.p, props.lang)}</span>
    </button>
  );
}

/** 滚动区渐隐标记：对应方向还有未显示的内容时置 1（CSS 据此显隐渐隐层）。 */
function markMore(wrap: HTMLElement, scroller: HTMLElement): void {
  const below = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight > 1;
  const above = scroller.scrollTop > 1;
  wrap.dataset.moreBottom = below ? '1' : '0';
  wrap.dataset.moreTop = above ? '1' : '0';
}

export function LutThumbGrid(props: LutThumbGridProps): JSX.Element {
  const lang = useLang();
  const wrapRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const q = props.query.trim().toLowerCase();
  const list = props.luts.filter(
    p => !q || p.zh.toLowerCase().includes(q) || p.en.toLowerCase().includes(q) || p.title.toLowerCase().includes(q),
  );

  // 渐隐标记：滚动时更新；内容增减（过滤词变化）与尺寸变化不触发 scroll，补 ResizeObserver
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
  }, [list.length]);

  return (
    <div className="lut-scrollwrap" ref={wrapRef}>
      <div className="lut-scroll" ref={scrollRef}>
        {list.length === 0 ? (
          <div className="faint">{t('lut_search_none')}</div>
        ) : (
          <div className="lut-grid5">
            {list.map(p => (
              <LutTile
                key={p.id}
                p={p}
                lang={lang}
                slot={props.slotOf(p.id)}
                focused={props.focusId === p.id}
                thumb={props.canThumb ? props.thumbOf(p.id) : null}
                onToggle={props.onToggle}
                onFocus={props.onFocus}
                onPreview={props.onPreview}
              />
            ))}
          </div>
        )}
      </div>
      <div className="lut-fade t" aria-hidden="true" />
      <div className="lut-fade b" aria-hidden="true" />
    </div>
  );
}
