// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页的预览卡（原型 lut-layout-v2 的右卡，照片名行取 slot-assignment 的紧凑形）：
   卡片头行（标题 + 说明 + 放大）、3:2 预览帧（有网格 = 左原图右 LUT 的对比滑条，
   否则单图原片）、照片名行（名称 + 「换一张自己的照片 ›」链接）、底部说明。受控焦点
   消费 useLutPreview 数据；放大回调交父层开弹窗；换照片走 hook 的 loadOwn。帧是定
   尺寸的，画布永远填满帧——不按位图固有尺寸撑开卡片。 */
import { useEffect, useMemo, useRef } from 'react';
import type { ChangeEvent } from 'react';
import { CompareSlider } from '../../shared/CompareSlider';
import { t } from '../../i18n/i18n';
import { applyLutToPixels, paintPix, type PixSrc, type PvGrid } from '../preview/pv';
import { gridKey, type LutPreviewData, type LutPreviewFocus } from './useLutPreview';

export interface LutPreviewCardProps {
  focus: LutPreviewFocus | null;
  preview: LutPreviewData & { loadOwn: (file: File) => void };
  busy: boolean;
  onZoom: () => void;
}

export function LutPreviewCard(props: LutPreviewCardProps): JSX.Element {
  const { focus, preview } = props;
  const leftRef = useRef<HTMLCanvasElement>(null);
  const rightRef = useRef<HTMLCanvasElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const entry = focus ? preview.grids.get(gridKey(focus)) : undefined;
  const grid: PvGrid | null = entry && entry !== 'error' ? entry : null;
  const afterData = useMemo(
    () => (preview.photo && grid ? applyLutToPixels(preview.photo, grid) : null),
    [preview.photo, grid],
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
    <div className="panel pv">
      <div className="lut-ch">
        <b>{t('pv_title')}</b>
        <span className="note">{t('pv_subtitle')}</span>
        {!afterData ? <span className="note">{t('pv_none')}</span> : null}
        <span className="sp" />
        <button type="button" className="btn sm" onClick={props.onZoom}>{t('pv_zoom')}</button>
      </div>
      {/* 帧居中区（.pv-cwrap）：吃掉卡内剩余高度并让 3:2 帧在其中居中——
          窗口拉高时卡变高，帧上下留白均匀，位图始终等比收纳不变形 */}
      <div className="pv-cwrap">
        {afterData ? (
          <CompareSlider
            left={<canvas ref={leftRef} width={photoW} height={photoH} />}
            right={<canvas ref={rightRef} width={photoW} height={photoH} />}
            labelLeft={t('pv_before')}
            labelRight={focus?.name ?? ''}
          />
        ) : (
          <div className="pv-frame"><canvas ref={leftRef} width={photoW} height={photoH} /></div>
        )}
      </div>
      {/* 照片名行：名称在左、换照片链接靠右（原型 .wl-pmeta）。换照片不单占一行按钮——
          预览卡要和选 LUT 卡等高，真机视口只有 761px 高，多一行整页就放不下 */}
      <div className="pv-pmeta">
        <b>{focus?.name ?? ''}</b>
        {preview.ownBad && <span className="badc">{t('pv_own_bad')}</span>}
        <span className="sp" />
        <button type="button" className="pv-own" onClick={() => fileRef.current?.click()}>{t('pv_own_link')}</button>
        <input ref={fileRef} type="file" accept="image/*" hidden onChange={onOwnFile} />
      </div>
      <div className="faint mt">{t('pv_note')}</div>
    </div>
  );
}
