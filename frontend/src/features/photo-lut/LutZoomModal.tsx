// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页的放大弹窗（按原型重构）：大图 CompareSlider + 上一个/下一个
   （按钮与方向键都在全部可预览项中循环，循环由父层 onMove(delta) 负责）；
   Esc 关闭交给 Modal 自带行为，本组件不重复监听。 */
import { useEffect, useMemo, useRef } from 'react';
import type { ChangeEvent } from 'react';
import { CompareSlider } from '../../shared/CompareSlider';
import { Modal } from '../../shared/Modal';
import { t } from '../../i18n/i18n';
import { applyLutToPixels, paintLabeled, type PixSrc, type PvGrid } from '../preview/pv';
import { gridKey, type LutPreviewData, type LutPreviewFocus } from './useLutPreview';

export interface LutZoomModalProps {
  items: readonly LutPreviewFocus[];
  focus: LutPreviewFocus | null;
  preview: LutPreviewData & { loadOwn: (file: File) => void };
  onMove: (delta: number) => void;
  onClose: () => void;
}

export function LutZoomModal(props: LutZoomModalProps): JSX.Element {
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

  // 方向键翻看（仅在弹窗打开期间监听 document；Esc 归 Modal）
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'ArrowLeft') props.onMove(-1);
      if (e.key === 'ArrowRight') props.onMove(1);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  });

  // 绘制（每次渲染后重画；jsdom 无 2d 上下文时静默跳过）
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
    <Modal open title={t('pv_dlg_title', { n: focus?.name ?? '' })} onClose={props.onClose}>
      <div className="pv-prow">
        <button type="button" className="btn sm" onClick={() => props.onMove(-1)}>{t('pv_prev')}</button>
        <button type="button" className="btn sm" onClick={() => props.onMove(1)}>{t('pv_next')}</button>
      </div>
      {afterData ? (
        <CompareSlider
          left={<canvas ref={leftRef} width={preview.photo?.w} height={preview.photo?.h} />}
          right={<canvas ref={rightRef} width={preview.photo?.w} height={preview.photo?.h} />}
        />
      ) : (
        <canvas ref={leftRef} width={preview.photo?.w} height={preview.photo?.h} />
      )}
      <div className="pv-prow">
        <span className="muted">{t('pv_dlg_hint')}</span>
        <span className="sp" />
        <button type="button" className="btn" onClick={() => fileRef.current?.click()}>{t('pv_own')}</button>
        <input ref={fileRef} type="file" accept="image/*" hidden onChange={onOwnFile} />
        <button type="button" className="btn pri" onClick={props.onClose}>{t('done')}</button>
      </div>
    </Modal>
  );
}
