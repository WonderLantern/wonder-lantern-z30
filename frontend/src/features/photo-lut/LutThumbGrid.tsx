// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预设缩略图网格（原型 lut-layout-v2 的选 LUT 区）：滚动区（不出滚动条；内容放不下
   时底部/顶部渐隐提示还有内容）内的 5 列网格；tile = 缩略图（preview_lut 不可用或
   网格未到时降级为占位底）+ 槽位号角标 + 名称行。点击 = 选入/移出 + 切预览焦点，
   悬停 = 仅切焦点。搜索框不在本组件里——它在卡片头行（PhotoLutPage 渲染），
   这里只按 query 过滤。写入队列的 busy 拦截在父层，本组件只透传回调。 */
import { useEffect, useRef } from 'react';
import type { BuiltinLut } from '../../bridge/types';
import { t, useLang, type Lang } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { lutName, pad2 } from './lutState';

export interface LutThumbGridProps {
  luts: readonly BuiltinLut[];
  picked: readonly string[];
  focusId: string;
  /** 写入起始槽位：选中角标显示该预设将落入的槽位号（起始槽位 + 选中顺序）。 */
  startSlot: number;
  /** 搜索词（首尾空白忽略；匹配中英文名与 title）。 */
  query: string;
  canThumb: boolean;
  thumbOf: (id: string) => PixSrc | null;
  busy: boolean;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
}

interface LutTileProps {
  p: BuiltinLut;
  lang: Lang;
  /** 选中序号（-1 = 未选中）。 */
  pickedIndex: number;
  /** 将写入的槽位号（仅选中时有意义）。 */
  slot: number;
  focused: boolean;
  thumb: PixSrc | null;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
}

function LutTile(props: LutTileProps): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  // 缩略图像素到位/更换后重画（jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, props.thumb);
  }, [props.thumb]);
  const picked = props.pickedIndex >= 0;
  return (
    <button
      type="button"
      className={`lut-tile${picked ? ' on' : ''}${props.focused ? ' lut-focus' : ''}`}
      onMouseEnter={() => props.onFocus(props.p.id)}
      onClick={() => {
        props.onFocus(props.p.id);
        props.onToggle(props.p.id);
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
            {list.map(p => {
              const pickedIndex = props.picked.indexOf(p.id);
              return (
                <LutTile
                  key={p.id}
                  p={p}
                  lang={lang}
                  pickedIndex={pickedIndex}
                  slot={props.startSlot + Math.max(0, pickedIndex)}
                  focused={props.focusId === p.id}
                  thumb={props.canThumb ? props.thumbOf(p.id) : null}
                  onToggle={props.onToggle}
                  onFocus={props.onFocus}
                />
              );
            })}
          </div>
        )}
      </div>
      <div className="lut-fade t" aria-hidden="true" />
      <div className="lut-fade b" aria-hidden="true" />
    </div>
  );
}
