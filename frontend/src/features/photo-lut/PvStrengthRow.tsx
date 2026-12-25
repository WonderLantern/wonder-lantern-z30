// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预览滤镜强度档位（目检三轮新增；拉平轮并入预览卡元信息行）：25/50/75/100 四档 seg。
   两个出口共用同一组按钮：PvStrengthSegs = 裸档位组（预览卡元信息行内联，不占
   独立行高——真机视口只有 761px，独立行会把预览卡最小高度顶破上排配额，整页
   比云创页高出一截）；PvStrengthRow = 带「滤镜强度」标签的整行（放大弹窗用）。
   预览卡与弹窗共用同一份状态（页面层持有），在任一处切换两处同步；样式复用
   .seg-row/.seg（双作用域），弹窗 portal 到 body 也吃得到。 */
import { t } from '../../i18n/i18n';
import { LUT_STRENGTHS } from './lutState';

function StrengthSegs(props: { value: number; onChange: (v: number) => void }): JSX.Element {
  return (
    <div className="seg-row" role="group" aria-label={t('pv_strength')}>
      {LUT_STRENGTHS.map(v => (
        <button
          key={v}
          type="button"
          className={props.value === v ? 'seg on' : 'seg'}
          aria-pressed={props.value === v}
          onClick={() => props.onChange(v)}
        >
          {Math.round(v * 100)}%
        </button>
      ))}
    </div>
  );
}

/** 裸档位组：预览卡元信息行内联（无可见文字标签，语义在 aria-label）。 */
export function PvStrengthSegs(props: { value: number; onChange: (v: number) => void }): JSX.Element {
  return <StrengthSegs value={props.value} onChange={props.onChange} />;
}

/** 带标签整行：放大弹窗用。 */
export function PvStrengthRow(props: { value: number; onChange: (v: number) => void }): JSX.Element {
  return (
    <div className="pv-srow">
      <span className="lbl">{t('pv_strength')}</span>
      <StrengthSegs value={props.value} onChange={props.onChange} />
    </div>
  );
}
