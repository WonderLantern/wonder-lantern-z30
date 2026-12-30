// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页的放大弹窗（原型 lut-layout-v2 的 wl-dlg）：头行 = 标题 + 上一个 /
   下一个 + 关闭；下方是 3:2 的对比滑条（左滤镜右原图 + 强度行，与预览卡共享状态，
   状态切换重渲染预览位图）或单图帧；底行 = 操作提示 + 换一张自己的照片 + 完成。
   按钮与方向键都在全部可预览项中循环，循环由父层 onMove(delta) 负责；Esc 关闭交给
   Modal 自带行为，本组件不重复监听。弹窗用 wide 主题随视口加宽（目检三轮：固定
   720px 在全屏下显得小）。 */
import { useEffect, useMemo, useRef } from 'react';
import type { ChangeEvent, CSSProperties } from 'react';
import { CompareSlider } from '../../shared/CompareSlider';
import { Modal } from '../../shared/Modal';
import { t } from '../../i18n/i18n';
import { applyLutToPixels, paintPix, type PixSrc, type PvGrid } from '../preview/pv';
import { gridKey, type LutPreviewData, type LutPreviewFocus } from './useLutPreview';
import { PvStrengthRow } from './PvStrengthRow';

export interface LutZoomModalProps {
  items: readonly LutPreviewFocus[];
  focus: LutPreviewFocus | null;
  preview: LutPreviewData & { loadOwn: (file: File) => void };
  /** 滤镜强度 0..1（页面层状态，与预览卡共享）；缺省 1。 */
  strength?: number;
  /** 强度变化回调；不传 = 不渲染强度行（云创页无强度概念）。 */
  onStrengthChange?: (v: number) => void;
  onMove: (delta: number) => void;
  onClose: () => void;
}

export function LutZoomModal(props: LutZoomModalProps): JSX.Element {
  const { focus, preview, onMove } = props;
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

  // 方向键翻看（仅在弹窗打开期间监听 document；Esc 归 Modal）。依赖 onMove
  // 引用（父层 useCallback 化）：闭包新鲜且不必每次渲染重挂（终审 Minor 5）。
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'ArrowLeft') onMove(-1);
      if (e.key === 'ArrowRight') onMove(1);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onMove]);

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
  // 帧随照片比例（与预览卡同款，2026-12-25）：弹窗帧宽按可用高换算，竖屏照不吃成滚动条
  const photoRatio = photoW && photoH ? photoW / photoH : undefined;
  // 翻页统计（2026-12-25 用户需求）：当前焦点在列表中的序号 / 总数，夹在上下一个
  // 按钮之间（‹ 2 / 5 ›）。焦点不在列表里（异常态）不渲染。
  const idx = focus ? props.items.findIndex(it => gridKey(it) === gridKey(focus)) : -1;
  const pageStat = idx >= 0 && props.items.length > 0
    ? `${idx + 1} / ${props.items.length}`
    : null;
  return (
    <Modal
      open
      wide
      title={t('pv_dlg_title', { n: focus?.name ?? '' })}
      onClose={props.onClose}
      actions={(
        <>
          <button type="button" className="btn sm" onClick={() => onMove(-1)}>{t('pv_prev')}</button>
          {pageStat ? (
            <span
              className="pv-page"
              aria-label={t('pv_page_aria', { i: idx + 1, total: props.items.length })}
            >{pageStat}</span>
          ) : null}
          <button type="button" className="btn sm" onClick={() => onMove(1)}>{t('pv_next')}</button>
        </>
      )}
    >
      {afterData ? (
        // 目检三轮：滤镜在左、原图在右（与预览卡一致）
        <CompareSlider
          left={<canvas ref={rightRef} width={photoW} height={photoH} />}
          right={<canvas ref={leftRef} width={photoW} height={photoH} />}
          labelLeft={focus?.name ?? ''}
          labelRight={t('pv_before')}
          ratio={photoRatio}
        />
      ) : (
        <div
          className="pv-frame"
          style={photoRatio ? ({ ['--photo-r']: String(photoRatio) } as CSSProperties) : undefined}
        >
          <canvas ref={leftRef} width={photoW} height={photoH} />
        </div>
      )}
      {afterData && props.onStrengthChange ? (
        <PvStrengthRow value={strength} onChange={props.onStrengthChange} />
      ) : null}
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
