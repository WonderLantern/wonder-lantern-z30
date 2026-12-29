// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { useRef } from 'react';
import { t, useLang, type TextKey } from '../i18n/i18n';
import { useSlideThumb } from '../shared/useSlideThumb';
import type { Page } from '../state/targetStore';

const TABS: { id: Page; key: TextKey }[] = [
  { id: 'build', key: 'tab_build' },
  { id: 'lut', key: 'tab_lut' },
  { id: 'np3', key: 'tab_np3' },
  { id: 'sound', key: 'tab_sound' },
];

interface TabBarProps {
  tab: Page;
  onSelect(page: Page): void;
  /** 旧页在版本就绪后按方法集隐藏不支持的页签（1209/1521/1857）；未就绪时全显。 */
  hidden?: Partial<Record<Page, boolean>>;
}

/** The four page tabs (old .tab buttons), with tablist/tab semantics.
 *  选中胶囊画在 .tab-thumb 滑块层上，切页时滑到新页签（useSlideThumb）。
 *  Re-renders on language change via useLang. */
export function TabBar(props: TabBarProps): JSX.Element {
  useLang();
  const stripRef = useRef<HTMLElement>(null);
  const thumb = useSlideThumb(stripRef);
  return (
    <nav ref={stripRef} className="tabstrip" role="tablist">
      {thumb && (
        <span
          aria-hidden
          className="tab-thumb"
          style={{ transform: `translateX(${thumb.x}px)`, width: `${thumb.w}px` }}
        />
      )}
      {TABS.filter(x => !props.hidden?.[x.id]).map(x => (
        <button
          key={x.id}
          type="button"
          role="tab"
          aria-selected={props.tab === x.id}
          className={props.tab === x.id ? 'tab on' : 'tab'}
          onClick={() => props.onSelect(x.id)}
        >
          {t(x.key)}
        </button>
      ))}
    </nav>
  );
}
