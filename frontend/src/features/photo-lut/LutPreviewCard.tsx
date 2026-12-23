// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页的预览卡（原型 lut-layout-v2 的右卡，照片名行取 slot-assignment 的紧凑形）：
   卡片头行（标题 + 说明 + 带图标的放大）、3:2 预览帧（有网格 = 左滤镜右原图的对比
   滑条 + 强度行）、照片名行（名称 + 「换一张自己的照片 ›」链接）、底部说明。受控焦点
   消费 useLutPreview 数据；放大回调交父层开弹窗；换照片走 hook 的 loadOwn。强度是
   页面层状态（弹窗与卡片共享）。帧是定尺寸的，画布永远填满帧——不按位图固有尺寸撑开卡片。 */
import { useEffect, useMemo, useRef } from 'react';
import type { ChangeEvent } from 'react';
import { CompareSlider } from '../../shared/CompareSlider';
import { t } from '../../i18n/i18n';
import { applyLutToPixels, paintPix, type PixSrc, type PvGrid } from '../preview/pv';
import { gridKey, type LutPreviewData, type LutPreviewFocus } from './useLutPreview';
import { PvStrengthRow } from './PvStrengthRow';
import { skinCls } from './pageSkin';

export interface LutPreviewCardProps {
  focus: LutPreviewFocus | null;
  preview: LutPreviewData & { loadOwn: (file: File) => void };
  busy: boolean;
  /** 滤镜强度 0..1（页面层状态，与放大弹窗共享）；缺省 1。 */
  strength?: number;
  /** 强度变化回调；不传 = 不渲染强度行（云创页无强度概念）。 */
  onStrengthChange?: (v: number) => void;
  onZoom: () => void;
  /** 皮肤命名空间（云创页传 'np3'）；缺省 = 照片 LUT 页类名。 */
  ns?: string;
  /** 头行说明，缺省 t('pv_subtitle')。 */
  subtitle?: string;
  /** 卡片底部说明，缺省 t('pv_note')。 */
  note?: string;
}

/** 放大按钮的放大镜图标（目检三轮：文本前加图标）。currentColor 随按钮色。 */
function ZoomIcon(): JSX.Element {
  return (
    <svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true">
      <circle cx="6" cy="6" r="4.2" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <line x1="9.2" y1="9.2" x2="12.4" y2="12.4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

export function LutPreviewCard(props: LutPreviewCardProps): JSX.Element {
  const { focus, preview } = props;
  const strength = props.strength ?? 1;
  const leftRef = useRef<HTMLCanvasElement>(null);
  const rightRef = useRef<HTMLCanvasElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const entry = focus ? preview.grids.get(gridKey(focus)) : undefined;
  const grid: PvGrid | null = entry && entry !== 'error' ? entry : null;
  const afterData = useMemo(
    () => (preview.photo && grid ? applyLutToPixels(preview.photo, grid, strength) : null),
    [preview.photo, grid, strength],
  );

  // 绘制（每次渲染后重画；jsdom 无 2d 上下文时静默跳过。角标是 DOM 胶囊，不画进位图）
  useEffect(() => {
    const pix = preview.photo;
    const right: PixSrc | null = pix && afterData ? { w: pix.w, h: pix.h, data: afterData } : null;
    paintPix(leftRef.current, pix);
    paintPix(rightRef.current, right);
  });

  const onOwnFile = (e: ChangeEvent<HTMLInputElement>): void => {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (f) preview.loadOwn(f);
  };

  const photoW = preview.photo?.w;
  const photoH = preview.photo?.h;
  return (
    <div className={skinCls(props.ns, 'panel pv')}>
      <div className={skinCls(props.ns, 'lut-ch')}>
        <b>{t('pv_title')}</b>
        <span className="note">{props.subtitle ?? t('pv_subtitle')}</span>
        {!afterData ? <span className="note">{t('pv_none')}</span> : null}
        <span className="sp" />
        <button type="button" className="btn sm" onClick={props.onZoom}><ZoomIcon />{t('pv_zoom')}</button>
      </div>
      {/* 帧居中区（.pv-cwrap）：吃掉卡内剩余高度并让 3:2 帧在其中居中——
          窗口拉高时卡变高，帧上下留白均匀，位图始终等比收纳不变形 */}
      <div className="pv-cwrap">
        {afterData ? (
          // 目检三轮：滤镜在左、原图在右（左角标 = 效果名，右角标 = 原图）
          <CompareSlider
            left={<canvas ref={rightRef} width={photoW} height={photoH} />}
            right={<canvas ref={leftRef} width={photoW} height={photoH} />}
            labelLeft={focus?.name ?? ''}
            labelRight={t('pv_before')}
          />
        ) : (
          <div className="pv-frame"><canvas ref={leftRef} width={photoW} height={photoH} /></div>
        )}
      </div>
      {/* 强度行（有滤镜效果且页面给了强度回调才显示）：25/50/75/100 四档，与放大弹窗共享状态 */}
      {afterData && props.onStrengthChange ? (
        <PvStrengthRow value={strength} onChange={props.onStrengthChange} />
      ) : null}
      {/* 照片名行：名称在左、换照片链接靠右（原型 .wl-pmeta）。换照片不单占一行按钮——
          预览卡要和选 LUT 卡等高，真机视口只有 761px 高，多一行整页就放不下 */}
      <div className="pv-pmeta">
        <b>{focus?.name ?? ''}</b>
        {preview.ownBad && <span className="badc">{t('pv_own_bad')}</span>}
        <span className="sp" />
        <button type="button" className="pv-own" onClick={() => fileRef.current?.click()}>{t('pv_own_link')}</button>
        <input ref={fileRef} type="file" accept="image/*" hidden onChange={onOwnFile} />
      </div>
      <div className="faint mt">{props.note ?? t('pv_note')}</div>
    </div>
  );
}
