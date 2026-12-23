// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页的预览卡（按原型重构）：受控焦点消费 useLutPreview 数据，
   大图 CompareSlider 左原图右 LUT 层；放大回调交父层开弹窗；换照片走
   hook 的 loadOwn。busy 由父层决定用途（焦点切换不拦），本组件不禁用。 */
import { useEffect, useMemo, useRef } from 'react';
import type { ChangeEvent } from 'react';
import { CompareSlider } from '../../shared/CompareSlider';
import { t } from '../../i18n/i18n';
import { applyLutToPixels, paintLabeled, type PixSrc, type PvGrid } from '../preview/pv';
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

  // 绘制（每次渲染后重画；jsdom 无 2d 上下文时静默跳过，标签画在各自层上）
  useEffect(() => {
    const pix = preview.photo;
    const right: PixSrc | null = pix && afterData ? { w: pix.w, h: pix.h, data: afterData } : null;
    paintLabeled(leftRef.current, pix, afterData ? t('pv_before') : '', 'l');
    paintLabeled(rightRef.current, right, right ? (focus?.name ?? '') : '', 'r');
  });

  const onOwnFile = (e: ChangeEvent<HTMLInputElement>): void => {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (f) preview.loadOwn(f);
  };

  return (
    <div className="panel pv">
      <h2>
        {t('pv_title')}
        <span className="muted">{t('pv_subtitle')}</span>
        {!afterData && <span className="muted">{t('pv_none')}</span>}
        <span className="sp" />
        <button type="button" className="btn sm" onClick={props.onZoom}>{t('pv_zoom')}</button>
      </h2>
      {afterData ? (
        <CompareSlider
          left={<canvas ref={leftRef} width={preview.photo?.w} height={preview.photo?.h} />}
          right={<canvas ref={rightRef} width={preview.photo?.w} height={preview.photo?.h} />}
        />
      ) : (
        <canvas ref={leftRef} width={preview.photo?.w} height={preview.photo?.h} />
      )}
      <div className="pv-pmeta">
        <b>{focus?.name ?? ''}</b>
        <span>{t('pv_render_note')}</span>
        {preview.ownBad && <span className="badc">{t('pv_own_bad')}</span>}
      </div>
      <div className="pv-prow">
        <button type="button" className="btn" onClick={() => fileRef.current?.click()}>{t('pv_own')}</button>
        <input ref={fileRef} type="file" accept="image/*" hidden onChange={onOwnFile} />
      </div>
      <div className="faint mt">{t('pv_note')}</div>
    </div>
  );
}
