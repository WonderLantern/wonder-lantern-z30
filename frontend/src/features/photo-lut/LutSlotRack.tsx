// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 写入卡的槽位架（原型 slot-assignment 的 wl-rack，目检五轮改队列绑定模型）：
   2 行 × 8 大格子，表示「写入后卡上的样子」。三种状态——本次写入（队列绑定的
   槽位：琥珀内描边 +「新写入」标签 + 写进相机的名字 + 真缩略图）、卡上已有（「卡上
   已有」标签 + 卡上标题，标题匹配到内置预设时画其缩略图）、空槽位（虚线框）。
   黄格显示的是写进卡后的名字：写入完成该格变成「卡上已有」，带了相机名时名字不变
   （相机名缺失时页面退回界面语言名，写入后以卡上标题为准）。
   黄格点击 = 取消该滤镜（自动补位开时由页面压实）；卡上已有格与空格点击无反应
   （后端无移动卡上 LUT 的接口）。黄格可拖拽：落到空格/黄格 = 移动/插入挤占
   （onMove，由页面按挤占顺延语义裁决），卡上已有格不接拖拽。cap 行右侧 =
   自动补位勾选 + 整理按钮。提供 onDeleteSlot 时卡上已有格的缩略图右下角多一个
   × 删除按钮（可访问名 =「删除」+ 槽位指称，见 slotDelete.ts），点击只回调槽位号，
   删不删、先不先确认由页面裁决。 */
import { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import type { LutSlot } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { LUT_SLOTS, pad2 } from './lutState';
import { skinCls } from './pageSkin';
import { slotTarget } from './slotDelete';

interface QueuedCell {
  /** 队列成员标识：内置预设 id；cube 文件为 'cube'。 */
  id: string;
  /** 绑定的写入槽位（1 起）。 */
  slot: number;
  /** 静态黄格（cube 单文件项）：点击/拖拽无意义，title/aria 换写入说明。 */
  readonly inert?: boolean;
}

export interface LutSlotRackProps {
  slotsInfo: readonly LutSlot[];
  /** 待写入队列成员（含绑定槽位），名字与缩略图向父层要。 */
  queue: readonly QueuedCell[];
  /** 队列成员写进卡后的名字（相机里显示的那个）：黄格的名称行与可访问名。 */
  nameOf: (id: string) => string;
  /** 队列成员的缩略图：按成员 id 向父层要（cube 成员父层返回 null）。 */
  thumbOf: (id: string) => PixSrc | null;
  /** 卡上已有槽位的缩略图：按卡上 LUT 标题向父层要（匹配到内置预设才有图）。 */
  cardThumbOf: (title: string) => PixSrc | null;
  canThumb: boolean;
  usedCount: number;
  autoFill: boolean;
  canCompact: boolean;
  /** 点击黄格：取消该槽位上的滤镜。 */
  onCancel: (slot: number) => void;
  /** 拖拽落位：来源槽位 → 目标槽位（无效移动由页面返回不生效）。 */
  onMove: (from: number, to: number) => void;
  onAutoFillChange: (next: boolean) => void;
  onCompact: () => void;
  /** 皮肤命名空间（云创页传 'np3'）；缺省 = 照片 LUT 页类名。 */
  ns?: string;
  /** 可访问名里的槽位前缀（云创页传 'B'）；缺省 'LUT'。 */
  slotPrefix?: string;
  /** 提供时：卡上已有格渲染删除按钮，点击回调槽位号。 */
  onDeleteSlot?: (slot: number) => void;
  /** 提供时：cap 行在说明与控件之间居中显示一行提示（两页的互斥说明）；缺省 DOM 不变。 */
  capNote?: string;
}

/** 一个格子的展示状态。 */
type RackCellView =
  | { kind: 'new'; slot: number; id: string; name: string; thumb: PixSrc | null; inert: boolean }
  | { kind: 'card'; slot: number; title: string; thumb: PixSrc | null }
  | { kind: 'empty'; slot: number };

/** 第 n 格的状态：队列绑定的槽位 = 本次写入（即使卡上已有——写入覆盖旧内容）；
    否则卡上已占用 = 卡上已有；否则空槽位。 */
function cellView(n: number, props: LutSlotRackProps): RackCellView {
  const member = props.queue.find(m => m.slot === n);
  if (member) {
    return {
      kind: 'new',
      slot: n,
      id: member.id,
      name: props.nameOf(member.id),
      thumb: props.canThumb ? (props.thumbOf(member.id) ?? null) : null,
      inert: !!member.inert,
    };
  }
  const onCard = props.slotsInfo.find(s => s.slot === n);
  if (onCard?.exists) {
    const title = onCard.title ?? '';
    return { kind: 'card', slot: n, title, thumb: props.canThumb && title ? (props.cardThumbOf(title) ?? null) : null };
  }
  return { kind: 'empty', slot: n };
}

function cellLabel(cell: RackCellView, prefix: string): string {
  const n = pad2(cell.slot);
  if (cell.kind === 'new') {
    return cell.inert
      ? t('lut_slot_aria_cube', { n, name: cell.name })
      : t('lut_slot_aria_new', { p: prefix, n, name: cell.name });
  }
  if (cell.kind === 'card') {
    return cell.title
      ? t('lut_slot_aria_card', { p: prefix, n, name: cell.title })
      : `${prefix}${n} · ${t('lut_slot_card')}`;
  }
  return t('lut_slot_aria_empty', { p: prefix, n });
}

interface RackCellProps {
  cell: RackCellView;
  onCancel: (slot: number) => void;
  onMove: (from: number, to: number) => void;
  /** 皮肤命名空间（skinCls 缺省原样返回，照片 LUT 页 DOM 不变）。 */
  ns?: string;
  onDeleteSlot?: (slot: number) => void;
  slotPrefix: string;
}

/** 黄格（本次写入）可点击取消（含键盘 Enter/Space）、可拖拽；inert 黄格（cube 单文件）
    只展示不交互；其余格子无反应（aria-disabled，不接拖拽落点——浏览器默认策略下未
    preventDefault 的 drop 不会触发）。格子根节点是 div[role=button]（云创页卡上已有格
    内嵌删除按钮，× 不能嵌套在 button 里）；黄格键盘 Space 触发取消并 preventDefault
    （防页面滚动），非交互格不拦截。带删除按钮的卡上格不置 aria-disabled：AXTree 会把
    它传播给后代，内嵌的删除按钮会被标成 disabled（读屏不可用、Playwright 拒点）。 */
function RackCell(props: RackCellProps): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [dropOk, setDropOk] = useState(false);
  const { cell } = props;
  const thumb = cell.kind === 'empty' ? null : cell.thumb;
  // 缩略图像素到位/更换后重画（jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, thumb);
  }, [thumb]);
  const interactive = cell.kind === 'new' && !cell.inert;
  const cls = `ss-cell ${cell.kind === 'new' ? 'new' : cell.kind === 'card' ? 'has' : 'empty'}${
    dragging ? ' dragging' : ''
  }${dropOk ? ' drop-ok' : ''}${cell.kind === 'new' && cell.inert ? ' inert' : ''}`;
  const label = cellLabel(cell, props.slotPrefix);
  const name = cell.kind === 'new' ? cell.name : cell.kind === 'card' ? cell.title : t('lut_slot_empty');
  const isNew = cell.kind === 'new';
  const acceptsDrop = interactive || cell.kind === 'empty';
  // 局部常量收窄：闭包里直接访问可选属性 props.onDeleteSlot 无法被条件收窄
  const onDeleteSlot = props.onDeleteSlot;
  return (
    <div
      role="button"
      tabIndex={0}
      className={skinCls(props.ns, cls)}
      aria-label={label}
      title={isNew
        ? (cell.inert ? t('lut_slot_hint_cube') : t('lut_slot_hint_new', { name: cell.name }))
        : label}
      aria-disabled={isNew && !cell.inert ? undefined
        : cell.kind === 'card' && onDeleteSlot ? undefined : 'true'}
      draggable={interactive}
      onClick={interactive ? () => props.onCancel(cell.slot) : undefined}
      onKeyDown={interactive
        ? e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              props.onCancel(cell.slot);
            }
          }
        : undefined}
      onDragStart={interactive
        ? e => {
            e.dataTransfer.setData('text/plain', String(cell.slot));
            e.dataTransfer.effectAllowed = 'move';
            setDragging(true);
          }
        : undefined}
      onDragEnd={interactive ? () => setDragging(false) : undefined}
      onDragOver={acceptsDrop
        ? e => {
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            setDropOk(true);
          }
        : undefined}
      onDragLeave={acceptsDrop ? () => setDropOk(false) : undefined}
      onDrop={acceptsDrop
        ? e => {
            e.preventDefault();
            setDropOk(false);
            const from = Number(e.dataTransfer.getData('text/plain'));
            if (Number.isInteger(from) && from >= 1) props.onMove(from, cell.slot);
          }
        : undefined}
    >
      <span className={skinCls(props.ns, 'ss-th')}>
        {thumb ? <canvas ref={cvRef} width={thumb.w} height={thumb.h} /> : null}
        <em className={skinCls(props.ns, 'ss-num')}>{pad2(cell.slot)}</em>
        {cell.kind === 'new' ? <i className={skinCls(props.ns, 'ss-stt')}>{t('lut_slot_new')}</i> : null}
        {cell.kind === 'card' ? <i className={skinCls(props.ns, 'ss-stt')}>{t('lut_slot_card')}</i> : null}
        {cell.kind === 'card' && onDeleteSlot ? (
          <button
            type="button"
            className={skinCls(props.ns, 'ss-del')}
            aria-label={`${t('del_btn')} ${slotTarget(props.slotPrefix, cell.slot, cell.title)}`}
            title={`${t('del_btn')} ${slotTarget(props.slotPrefix, cell.slot, cell.title)}`}
            onClick={e => {
              e.stopPropagation();
              onDeleteSlot(cell.slot);
            }}
          >
            <X size={14} aria-hidden="true" />
          </button>
        ) : null}
      </span>
      <span className={skinCls(props.ns, 'ss-name')}>{name}</span>
    </div>
  );
}

export function LutSlotRack(props: LutSlotRackProps): JSX.Element {
  const cells: JSX.Element[] = [];
  for (let n = 1; n <= LUT_SLOTS; n++) {
    const cell = cellView(n, props);
    // 成员变化即换 key 重挂（React 官方「用 key 重置 state」）：dragging/dropOk
    // 等瞬时本地态随旧实例一起丢弃。真实浏览器 drop 触发重渲染后源格 draggable
    // 翻转，dragend 不再派发，靠实例自身复位不可靠——残留 .dragging 会让之后
    // 落进本槽的新滤镜整格 0.55 透明泛白（目检复现；e2e 只派发 drop 不派发
    // dragstart，此泄漏对旧测试不可见）。
    const key = cell.kind === 'new' ? `${n}:${cell.id}` : String(n);
    cells.push(
      <RackCell
        key={key}
        cell={cell}
        onCancel={props.onCancel}
        onMove={props.onMove}
        ns={props.ns}
        onDeleteSlot={props.onDeleteSlot}
        slotPrefix={props.slotPrefix ?? 'LUT'}
      />,
    );
  }
  return (
    <div>
      <div className={skinCls(props.ns, 'ss-cap')}>
        <span>{t('lut_slots_cap')}</span>
        <span className="sp" />
        {props.capNote != null ? (
          <>
            <span className={skinCls(props.ns, 'ss-note')}>{props.capNote}</span>
            <span className="sp" />
          </>
        ) : null}
        <label className={skinCls(props.ns, 'ss-auto')}>
          <input
            type="checkbox"
            checked={props.autoFill}
            onChange={e => props.onAutoFillChange(e.target.checked)}
          />{' '}
          {t('lut_autofill')}
        </label>
        <button type="button" className="btn sm" disabled={!props.canCompact} onClick={props.onCompact}>
          {t('lut_compact')}
        </button>
        <span>{t('lut_slots_have', { n: props.usedCount })}</span>
      </div>
      <div className={skinCls(props.ns, 'ss-rack')}>{cells}</div>
    </div>
  );
}
