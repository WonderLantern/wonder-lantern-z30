// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预览滤镜强度行（目检三轮新增）：标签 + 25/50/75/100 四档 seg。预览卡与
   放大弹窗共用同一份状态（页面层持有），在任一处切换两处同步；样式复用
   .seg-row/.seg（双作用域），弹窗 portal 到 body 也吃得到。 */
import { t } from '../../i18n/i18n';
import { LUT_STRENGTHS } from './lutState';

export function PvStrengthRow(props: { value: number; onChange: (v: number) => void }): JSX.Element {
  return (
    <div className="pv-srow">
      <span className="lbl">{t('pv_strength')}</span>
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
    </div>
  );
}
