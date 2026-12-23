// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 底部槽位条（原型 lut-layout-v2 的 wl-slots）：写入后「卡上的样子」——
   写入范围内 = 琥珀描边 + 「新」徽章 + 真缩略图（有网格时）；卡上已有 =
   暗底槽位号徽章（卡上 LUT 效果未知，不画图）；空槽 = 占位底。点格子改
   起始位置（lutSlotAuto 关闭由父层处理）。 */
import { useEffect, useRef } from 'react';
import type { LutSlot } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { LUT_SLOTS, pad2 } from './lutState';

export interface LutSlotStripProps {
  slotsInfo: readonly LutSlot[];
  startSlot: number;
  count: number;
  /** 写入范围逐项的内置 id（cube 项传 '' 占位，无缩略图）。 */
  pickedIds: readonly string[];
  canThumb: boolean;
  thumbOf: (id: string) => PixSrc | null;
  usedCount: number;
  onPick: (slot: number) => void;
}

interface SsCellProps {
  slot: number;
  isNew: boolean;
  existsOnCard: boolean;
  thumb: PixSrc | null;
  onPick: (slot: number) => void;
}

function SsCell(props: SsCellProps): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  useEffect(() => {
    paintPix(cvRef.current, props.thumb);
  });
  return (
    <button
      type="button"
      className={`ss-cell${props.isNew ? ' new' : ''}`}
      aria-label={`LUT${pad2(props.slot)}`}
      onClick={() => props.onPick(props.slot)}
    >
      {props.thumb ? (
        <canvas ref={cvRef} className="ss-th" width={props.thumb.w} height={props.thumb.h} />
      ) : (
        <span className="ss-th" />
      )}
      {props.isNew || props.existsOnCard ? (
        <em>{props.isNew ? t('lut_slot_new') : pad2(props.slot)}</em>
      ) : null}
      <code>{pad2(props.slot)}</code>
    </button>
  );
}

export function LutSlotStrip(props: LutSlotStripProps): JSX.Element {
  // count=0（未选任何预设）→ 空写入范围：黄色 = 本次写入，没有写入就没有黄格
  const end = props.startSlot + Math.max(0, props.count) - 1;
  const cells: JSX.Element[] = [];
  for (let n = 1; n <= LUT_SLOTS; n++) {
    const isNew = props.count > 0 && n >= props.startSlot && n <= end;
    const existsOnCard = !isNew && (props.slotsInfo.find(s => s.slot === n)?.exists ?? false);
    const thumb =
      isNew && props.canThumb ? (props.thumbOf(props.pickedIds[n - props.startSlot] ?? '') ?? null) : null;
    cells.push(
      <SsCell key={n} slot={n} isNew={isNew} existsOnCard={existsOnCard} thumb={thumb} onPick={props.onPick} />,
    );
  }
  return (
    <div>
      <div className="ss-cap">
        <span>{t('lut_slots_cap')}</span>
        <span>{t('lut_slots_have', { n: props.usedCount })}</span>
      </div>
      <div className="slotstrip">{cells}</div>
    </div>
  );
}
