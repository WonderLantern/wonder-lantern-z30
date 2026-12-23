// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预设缩略图网格（原型 lut-layout-v2 的选 LUT 区）：5 列滚动容器 + 搜索
   过滤（中英文名与 title），tile = 缩略图 canvas（preview_lut 不可用或网格
   未到时降级为占位底）+ 选中序号徽章 + 名称行。点击 = 选入/移出 + 切预览
   焦点，悬停 = 仅切焦点；写入队列的 busy 拦截在父层，本组件只透传回调。 */
import { useEffect, useRef, useState } from 'react';
import type { BuiltinLut } from '../../bridge/types';
import { t, useLang, type Lang } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { lutName } from './lutState';

export interface LutThumbGridProps {
  luts: readonly BuiltinLut[];
  picked: readonly string[];
  focusId: string;
  canThumb: boolean;
  thumbOf: (id: string) => PixSrc | null;
  busy: boolean;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
}

interface LutTileProps {
  p: BuiltinLut;
  lang: Lang;
  pickedIndex: number;
  focused: boolean;
  thumb: PixSrc | null;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
}

function LutTile(props: LutTileProps): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  // 每次渲染后重画（网格到达/换底图即刷新；jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, props.thumb);
  });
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
      {props.thumb ? (
        <canvas ref={cvRef} className="lut-th" width={props.thumb.w} height={props.thumb.h} />
      ) : (
        <span className="lut-th" />
      )}
      {picked ? <i className="lut-badge">{props.pickedIndex + 1}</i> : null}
      <span className="lut-tn">{lutName(props.p, props.lang)}</span>
    </button>
  );
}

export function LutThumbGrid(props: LutThumbGridProps): JSX.Element {
  const lang = useLang();
  const [query, setQuery] = useState('');
  const q = query.trim().toLowerCase();
  const list = props.luts.filter(
    p => !q || p.zh.toLowerCase().includes(q) || p.en.toLowerCase().includes(q) || p.title.toLowerCase().includes(q),
  );
  return (
    <div className="lut-grid5">
      <input
        className="in"
        data-testid="lut-search"
        placeholder={t('lut_search_ph')}
        value={query}
        onChange={e => setQuery(e.target.value)}
      />
      {list.length === 0 ? (
        <div className="faint">{t('lut_search_none')}</div>
      ) : (
        list.map(p => (
          <LutTile
            key={p.id}
            p={p}
            lang={lang}
            pickedIndex={props.picked.indexOf(p.id)}
            focused={props.focusId === p.id}
            thumb={props.canThumb ? props.thumbOf(p.id) : null}
            onToggle={props.onToggle}
            onFocus={props.onFocus}
          />
        ))
      )}
    </div>
  );
}
