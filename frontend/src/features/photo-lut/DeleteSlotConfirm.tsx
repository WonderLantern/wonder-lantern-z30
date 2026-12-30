// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 槽位删除确认弹窗（照片 LUT 页 / 云创色彩页共用）：标题随 kind，正文随 local
   换「存储卡 / 文件夹」措辞与槽位指称（slotDelete.slotTarget），警示行说明不可恢复，
   「以后删除不再确认」勾选框只记在弹窗内部（关掉再打开自动复位，不落设置）。
   打开时焦点放在「取消」上（Modal.initialFocus），键盘连按回车不会误删；
   点「删除」才回调 onConfirm(dontAsk)，点「取消」、Esc、点遮罩都只回调 onCancel。
   勾选状态的存取（设置里的 confirm_delete）与删除动作由页面（Task 6/7）裁决。 */
import { useRef, useState, type JSX } from 'react';
import { t } from '../../i18n/i18n';
import { Modal } from '../../shared/Modal';
import { slotTarget, type PendingDelete } from './slotDelete';

export interface DeleteSlotConfirmProps {
  /** 待删除的槽位；null = 不渲染。 */
  pending: PendingDelete | null;
  /** 照片 LUT（前缀 LUT，标题「删除照片 LUT？」）或云创色彩（前缀 B，标题「删除云创色彩？」）。 */
  kind: 'lut' | 'np3';
  /** 目标是电脑上的文件夹：正文里的「存储卡」换成「文件夹」。 */
  local: boolean;
  onCancel: () => void;
  /** 点「删除」；dontAsk = 勾了「以后删除不再确认」。 */
  onConfirm: (dontAsk: boolean) => Promise<void>;
}

/** pending 非空才挂载的弹窗本体：勾选框的本地状态随它的挂载 / 卸载自动复位。 */
function ConfirmBody(props: DeleteSlotConfirmProps & { pending: PendingDelete }): JSX.Element {
  const [dontAsk, setDontAsk] = useState(false);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const target = slotTarget(props.kind === 'lut' ? 'LUT' : 'B', props.pending.slot, props.pending.title);
  return (
    <Modal
      open
      className="wl-dlg"
      title={t(props.kind === 'lut' ? 'del_title_lut' : 'del_title_np3')}
      initialFocus={cancelRef}
      onClose={props.onCancel}
    >
      <p className="del-body">{t('del_body', { where: t(props.local ? 'del_where_local' : 'del_where_card'), target })}</p>
      <p className="del-warn">{t('del_warn')}</p>
      <label className="del-ask">
        <input
          type="checkbox"
          checked={dontAsk}
          onChange={e => setDontAsk(e.target.checked)}
        />{' '}
        {t('del_dont_ask')}
      </label>
      <div className="wl-foot">
        <button type="button" className="btn" ref={cancelRef} onClick={props.onCancel}>{t('cancel')}</button>
        <button type="button" className="btn danger" onClick={() => void props.onConfirm(dontAsk)}>{t('del_btn')}</button>
      </div>
    </Modal>
  );
}

export function DeleteSlotConfirm(props: DeleteSlotConfirmProps): JSX.Element | null {
  if (!props.pending) return null;
  return <ConfirmBody {...props} pending={props.pending} />;
}
