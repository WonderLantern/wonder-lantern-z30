// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 预览滤镜强度档位（目检三轮新增；拉平轮并入预览卡元信息行）：25/50/75/100 四档 seg。
   两个出口共用「标签 + 档位组」片段（2026-12-25 用户裁定：内联处也补上可见标签，
   与放大弹窗同款）：PvStrengthSegs = 片段直接内联进预览卡元信息行（不占独立行高——
   真机视口只有 761px，独立行会把预览卡最小高度顶破上排配额，整页比云创页高出一截）；
   PvStrengthRow = 片段包一层 .pv-srow 弹性行（放大弹窗用）。预览卡与弹窗共用同一份
   状态（页面层持有），在任一处切换两处同步；样式复用 .seg-row/.seg（双作用域），弹窗
   portal 到 body 也吃得到；标签在预览卡深色皮肤下走 .panel.pv .lbl 规则。 */
import { t } from '../../i18n/i18n';
import { SegRow } from '../../shared/SegRow';
import { LUT_STRENGTHS } from './lutState';

function StrengthSegs(props: { value: number; onChange: (v: number) => void }): JSX.Element {
  return (
    <>
      <span className="lbl">{t('pv_strength')}</span>
      <SegRow
        mode="toggle"
        label={t('pv_strength')}
        value={String(props.value)}
        options={LUT_STRENGTHS.map(v => ({ key: String(v), label: `${Math.round(v * 100)}%` }))}
        onChange={key => props.onChange(Number(key))}
      />
    </>
  );
}

/** 标签+档位组片段：预览卡元信息行内联（标签样式走预览卡皮肤规则）。 */
export function PvStrengthSegs(props: { value: number; onChange: (v: number) => void }): JSX.Element {
  return <StrengthSegs value={props.value} onChange={props.onChange} />;
}

/** 整行版：放大弹窗用（.pv-srow 弹性行）。 */
export function PvStrengthRow(props: { value: number; onChange: (v: number) => void }): JSX.Element {
  return (
    <div className="pv-srow">
      <StrengthSegs value={props.value} onChange={props.onChange} />
    </div>
  );
}
