// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { Dialog } from 'radix-ui';
import type { ReactNode } from 'react';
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
}

export function Modal(props: ModalProps): JSX.Element {
  return (
    <Dialog.Root open={props.open} onOpenChange={o => { if (!o) props.onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-overlay" />
        <Dialog.Content
          className={['modal-content', props.wide ? 'wide' : '', props.className ?? ''].filter(Boolean).join(' ')}
          aria-label={props.title}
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
