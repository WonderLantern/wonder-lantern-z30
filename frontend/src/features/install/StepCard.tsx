// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* One collapsible step card (prototype .wl-step / .wl-sh / .wl-sn / .wl-ssum
   / .wl-sright / .wl-sb): the header row is a real toggle button that carries
   the summary and the state badge while collapsed; the body renders only
   while open. The number dot is aria-hidden — state is expressed by
   aria-expanded and the badge text. */
import type { JSX, ReactNode } from 'react';
import { Check, ChevronDown } from 'lucide-react';
import type { Badge } from './stepBadge';

export type StepState = 'done' | 'active' | 'locked';

export interface StepCardProps {
  /** 序号 1–3 */
  n: number;
  state: StepState;
  title: string;
  /** 收起时标题后的摘要 */
  summary: string;
  /** 标题行右端的状态胶囊；null 不显示 */
  badge: Badge | null;
  open: boolean;
  onToggle: () => void;
  /** 需要示警（加载器版本不符）：卡片描边变琥珀 */
  warn?: boolean;
  children: ReactNode;
}

/** The collapsible step card shell of the install page's three steps. */
export function StepCard(props: StepCardProps): JSX.Element {
  return (
    <section className={`step ${props.state}${props.open ? ' open' : ''}${props.warn ? ' warn' : ''}`}>
      <button type="button" className="step-h" aria-expanded={props.open} onClick={props.onToggle}>
        <span className={`num${props.state === 'done' ? ' ok' : ''}`} aria-hidden>
          {props.state === 'done' ? <Check size={13} strokeWidth={3} /> : props.n}
        </span>
        <b className="step-t">{props.title}</b>
        {props.open ? null : <span className="step-s">{props.summary}</span>}
        {props.badge ? <span className={`wl-badge ${props.badge.tone}`}>{props.badge.text}</span> : null}
        <ChevronDown size={14} className={`wl-chev${props.open ? ' up' : ''}`} aria-hidden />
      </button>
      {props.open ? <div className="step-b">{props.children}</div> : null}
    </section>
  );
}
