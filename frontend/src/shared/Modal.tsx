// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { Dialog } from 'radix-ui';
import type { ReactNode, RefObject } from 'react';
import './shared.css';

interface ModalProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** 头行内容（标题与关闭钮之间），例如放大弹窗的「上一个 / 下一个」。 */
  actions?: ReactNode;
  /** 随视口加宽（.modal-content.wide）：内容驱动的弹窗（如放大预览）用，
      通用提示弹窗保持 720px 不变。 */
  wide?: boolean;
  /** 追加到内容根节点的类名：设置窗口的窄版宽度与皮肤作用域靠它。 */
  className?: string;
  /** 打开时把焦点落到指定元素（缺省 = Radix 的第一个可聚焦元素）。破坏性弹窗用它把焦点放在「取消」上。 */
  initialFocus?: RefObject<HTMLElement | null>;
}

export function Modal(props: ModalProps): JSX.Element {
  // 局部常量收窄：闭包里直接访问可选 prop 无法被类型收窄
  const initialFocus = props.initialFocus;
  return (
    <Dialog.Root open={props.open} onOpenChange={o => { if (!o) props.onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-overlay" />
        <Dialog.Content
          className={['modal-content', props.wide ? 'wide' : '', props.className ?? ''].filter(Boolean).join(' ')}
          aria-label={props.title}
          onOpenAutoFocus={e => {
            const el = initialFocus?.current;
            if (el) {
              e.preventDefault();
              el.focus();
            }
          }}
        >
          <div className="modal-head">
            <Dialog.Title className="modal-title">{props.title}</Dialog.Title>
            {props.actions}
            <Dialog.Close className="modal-close" aria-label="✕">✕</Dialog.Close>
          </div>
          {props.children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
