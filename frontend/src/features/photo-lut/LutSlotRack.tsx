// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 写入卡的槽位架（原型 slot-assignment 的 wl-rack）：2 行 × 8 大格子，表示「写入后
   卡上的样子」。三种状态——本次写入（写入范围内：琥珀内描边 +「新写入」标签 +
   名称 + 真缩略图）、卡上已有（范围外已占用：「卡上已有」标签 + 卡上标题，标题
   匹配到内置预设时画其缩略图）、空槽位（虚线框）。点格子改起始位置（「起始槽位 +
   依次写入」的语义不变；拖拽互换、逐槽位独立映射、弹选择器、清空撤销 = 主设计
   阶段 3，不在本轮）。 */
import { useEffect, useRef } from 'react';
import type { LutSlot } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { LUT_SLOTS, pad2 } from './lutState';

/** 一项待写入内容（从起始槽位起按顺序落槽）。 */
export interface LutWrite {
  /** 显示名：内置预设名或 cube 卷名。 */
  name: string;
  /** 内置预设 id（有则可取真缩略图）；cube 文件为空串。 */
  builtinId: string;
}

export interface LutSlotRackProps {
  slotsInfo: readonly LutSlot[];
  startSlot: number;
  writes: readonly LutWrite[];
  canThumb: boolean;
  thumbOf: (id: string) => PixSrc | null;
  /** 卡上已有槽位的缩略图：按卡上 LUT 标题向父层要（匹配到内置预设才有图）。 */
  cardThumbOf: (title: string) => PixSrc | null;
  usedCount: number;
  onPick: (slot: number) => void;
}

/** 一个格子的展示状态。 */
type RackCellView =
  | { kind: 'new'; slot: number; name: string; thumb: PixSrc | null }
  | { kind: 'card'; slot: number; title: string; thumb: PixSrc | null }
  | { kind: 'empty'; slot: number };

/** 第 n 格的状态：写入范围内 = 本次写入；否则卡上已占用 = 卡上已有；否则空槽位。
    写入范围越过 LUT16 的部分不算新（越界由页面提示并禁用写入）。 */
function cellView(n: number, props: LutSlotRackProps): RackCellView {
  const index = n - props.startSlot;
  const write = index >= 0 && index < props.writes.length ? props.writes[index] : undefined;
  if (write) {
    return {
      kind: 'new',
      slot: n,
      name: write.name,
      thumb: props.canThumb && write.builtinId ? (props.thumbOf(write.builtinId) ?? null) : null,
    };
  }
  const onCard = props.slotsInfo.find(s => s.slot === n);
  if (onCard?.exists) {
    const title = onCard.title ?? '';
    return { kind: 'card', slot: n, title, thumb: props.canThumb && title ? (props.cardThumbOf(title) ?? null) : null };
  }
  return { kind: 'empty', slot: n };
}

function cellLabel(cell: RackCellView): string {
  const n = pad2(cell.slot);
  if (cell.kind === 'new') return t('lut_slot_aria_new', { n, name: cell.name });
  if (cell.kind === 'card') {
    return cell.title ? t('lut_slot_aria_card', { n, name: cell.title }) : `LUT${n} · ${t('lut_slot_card')}`;
  }
  return t('lut_slot_aria_empty', { n });
}

interface RackCellProps {
  cell: RackCellView;
  onPick: (slot: number) => void;
}

function RackCell(props: RackCellProps): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  const { cell } = props;
  // 缩略图像素到位/更换后重画（jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, cell.thumb);
  }, [cell.thumb]);
  const cls = `ss-cell ${cell.kind === 'new' ? 'new' : cell.kind === 'card' ? 'has' : 'empty'}`;
  const label = cellLabel(cell);
  const name = cell.kind === 'new' ? cell.name : cell.kind === 'card' ? cell.title : t('lut_slot_empty');
  return (
    <button type="button" className={cls} aria-label={label} title={label} onClick={() => props.onPick(cell.slot)}>
      <span className="ss-th">
        {cell.thumb ? <canvas ref={cvRef} width={cell.thumb.w} height={cell.thumb.h} /> : null}
        <em className="ss-num">{pad2(cell.slot)}</em>
        {cell.kind === 'new' ? <i className="ss-stt">{t('lut_slot_new')}</i> : null}
        {cell.kind === 'card' ? <i className="ss-stt">{t('lut_slot_card')}</i> : null}
      </span>
      <span className="ss-name">{name}</span>
    </button>
  );
}

export function LutSlotRack(props: LutSlotRackProps): JSX.Element {
  const cells: JSX.Element[] = [];
  for (let n = 1; n <= LUT_SLOTS; n++) {
    cells.push(<RackCell key={n} cell={cellView(n, props)} onPick={props.onPick} />);
  }
  return (
    <div>
      <div className="ss-cap">
        <span>{t('lut_slots_cap')}</span>
        <span>{t('lut_slots_have', { n: props.usedCount })}</span>
      </div>
      <div className="ss-rack">{cells}</div>
    </div>
  );
}
