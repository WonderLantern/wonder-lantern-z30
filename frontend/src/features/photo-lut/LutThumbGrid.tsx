// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预设缩略图网格（原型 lut-layout-v2 的选 LUT 区）：滚动区（不出滚动条；内容放不下
   时底部/顶部渐隐提示还有内容）内的 5 列网格；tile = 缩略图（preview_lut 不可用或
   网格未到时降级为占位底）+ 槽位号角标 + 名称行（可选第二行 sub：云创页 = 创作者，
   照片 LUT 页 = 写进相机的名字）。
   左键 = 选入/移出 + 切预览焦点，右键 = 仅预览（切焦点不动队列），无悬浮跟随
   （目检五轮：悬浮切焦点会误触）。搜索框不在本组件里——它在卡片头行（页面渲染），
   这里只按 query 过滤（名称 + title + 可选 sub/keywords）。写入队列的 busy 拦截在
   父层，本组件只透传回调。皮肤类名经 skinCls：ns 缺省 = 照片 LUT 页类名。 */
import { useEffect, useRef } from 'react';
import { t, useLang, type Lang } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { useMarkMore, skinCls } from './pageSkin';
import { foldSlots, lutName, pad2 } from './lutState';

/** 缩略图瓦片的来源条目：照片 LUT 页 = 内置预设（相机名入 sub），云创页 = 内置配方
    （创作者入 sub，标签入 keywords）。 */
interface LutThumbItem {
  id: string;
  zh: string;
  en: string;
  title: string;
  /** 名称行下方的第二行（云创页 = 创作者；照片 LUT 页 = 写进相机的名字）；缺省不渲染，
      空串渲染成不占高度的空元素（云创页没有创作者的配方），类名 lut-ts。 */
  readonly sub?: string;
  /** 搜索的补充匹配文本（云创页 = 创作者 + 标签）；缺省只匹配 zh / en / title。 */
  readonly keywords?: string;
}

export interface LutThumbGridProps {
  luts: readonly LutThumbItem[];
  /** 滤镜/配方 → 队列绑定的槽位号（-1 = 未选入）。选中态与角标都由它派生。 */
  slotOf: (id: string) => number;
  /** 预设已写入的卡上槽位号列表（升序；空 = 未写入）。页面按卡上 title 与预设
      title 精确等值派生（writtenSlotsByTitle）；空数组 = 未写入，点击照常入队。
      已写入的瓦片左键只切预览焦点——堵住重复勾选与重复写入。 */
  writtenOf: (id: string) => readonly number[];
  focusId: string;
  /** 搜索词（首尾空白忽略；匹配中英文名、title、sub 与 keywords）。 */
  query: string;
  canThumb: boolean;
  thumbOf: (id: string) => PixSrc | null;
  /** 左键：选入/移出队列。 */
  onToggle: (id: string) => void;
  /** 左键/右键：切预览焦点。 */
  onFocus: (id: string) => void;
  /** 右键：仅预览（不动队列）。 */
  onPreview: (id: string) => void;
  /** 皮肤命名空间（云创页传 'np3'）；缺省 = 照片 LUT 页类名。 */
  ns?: string;
  /** 搜索无结果时的空态文案；缺省 t('lut_search_none')。 */
  emptyText?: string;
}

interface LutTileProps {
  p: LutThumbItem;
  lang: Lang;
  /** 队列绑定的槽位号（-1 = 未选入）。 */
  slot: number;
  /** 已写入的卡上槽位号列表（升序；空 = 未写入）。 */
  written: readonly number[];
  focused: boolean;
  thumb: PixSrc | null;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
  onPreview: (id: string) => void;
  ns?: string;
}

function LutTile(props: LutTileProps): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  // 缩略图像素到位/更换后重画（jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, props.thumb);
  }, [props.thumb]);
  const picked = props.slot >= 0;
  const written = props.written;
  // 悬浮提示带完整槽位列表（多槽时左上角只放首个槽位号，不占瓦片地方）
  const writtenText = written.length
    ? `${t('lut_written_badge')} ${foldSlots(written, props.lang, props.ns === 'np3' ? 'B' : 'LUT')}`
    : '';
  return (
    <button
      type="button"
      className={skinCls(props.ns, `lut-tile${picked ? ' on' : ''}${props.focused ? ' lut-focus' : ''}${written.length ? ' written' : ''}`)}
      onClick={() => {
        props.onFocus(props.p.id);
        // 已写入的滤镜不可再入队（防重复勾选/写入）：左键只切预览焦点
        if (written.length === 0) props.onToggle(props.p.id);
      }}
      onContextMenu={e => {
        e.preventDefault();
        props.onFocus(props.p.id);
        props.onPreview(props.p.id);
      }}
    >
      <span className={skinCls(props.ns, 'lut-th')}>
        {props.thumb ? <canvas ref={cvRef} width={props.thumb.w} height={props.thumb.h} /> : null}
      </span>
      {/* 已写入瓦片与队列角标同位互斥（已写入的进不了队列）：左上角 = 槽位号数字
          （与勾选角标同款；多槽只放首个，完整列表在悬浮提示），右上角 = 「已写入」
          绿 tag + 绿色高亮边框（written 类）。written 优先于队列角标。 */}
      {written.length > 0 ? (
        <>
          <i className={skinCls(props.ns, 'lut-badge')} title={writtenText}>{pad2(written[0])}</i>
          <i className={skinCls(props.ns, 'lut-wtag')} title={writtenText}>{t('lut_written_badge')}</i>
        </>
      ) : picked ? (
        <i className={skinCls(props.ns, 'lut-badge')}>{pad2(props.slot)}</i>
      ) : null}
      <span className={skinCls(props.ns, 'lut-tn')}>{lutName(props.p, props.lang)}</span>
      {props.p.sub != null ? <span className={skinCls(props.ns, 'lut-ts')}>{props.p.sub}</span> : null}
    </button>
  );
}

export function LutThumbGrid(props: LutThumbGridProps): JSX.Element {
  const lang = useLang();
  const wrapRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const q = props.query.trim().toLowerCase();
  const list = props.luts.filter(
    p =>
      !q ||
      [p.zh, p.en, p.title, p.sub ?? '', p.keywords ?? '']
        .join(' ')
        .toLowerCase()
        .includes(q),
  );

  // 渐隐标记：滚动时更新；内容增减（过滤词变化）与尺寸变化不触发 scroll，补 ResizeObserver
  useMarkMore(wrapRef, scrollRef, list.length);

  return (
    <div className={skinCls(props.ns, 'lut-scrollwrap')} ref={wrapRef}>
      <div className={skinCls(props.ns, 'lut-scroll')} ref={scrollRef}>
        {list.length === 0 ? (
          <div className="faint">{props.emptyText ?? t('lut_search_none')}</div>
        ) : (
          <div className={skinCls(props.ns, 'lut-grid')}>
            {list.map(p => (
              <LutTile
                key={p.id}
                p={p}
                lang={lang}
                slot={props.slotOf(p.id)}
                written={props.writtenOf(p.id)}
                focused={props.focusId === p.id}
                thumb={props.canThumb ? props.thumbOf(p.id) : null}
                onToggle={props.onToggle}
                onFocus={props.onFocus}
                onPreview={props.onPreview}
                ns={props.ns}
              />
            ))}
          </div>
        )}
      </div>
      <div className={skinCls(props.ns, 'lut-fade t')} aria-hidden="true" />
      <div className={skinCls(props.ns, 'lut-fade b')} aria-hidden="true" />
    </div>
  );
}
