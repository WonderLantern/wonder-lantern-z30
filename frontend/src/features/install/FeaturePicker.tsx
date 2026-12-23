// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The feature picker (old featBox + renderFeatures 1149–1165 + handlers
   1998–2012): everything toggle and preset chips. The experimental mods
   moved to the page's advanced section (AdvancedSection). */
import { useState } from 'react';
import { t, useLang } from '../../i18n/i18n';
import { appStore, useAppValue } from '../../state/appStore';

/** Seed a non-full states map from the version's full set (old handlers). */
function seedFull(full: string[]): Record<string, boolean> {
  const seeded: Record<string, boolean> = {};
  for (const m of full) seeded[m] = true;
  return seeded;
}

/** The feature picker of the build step. */
export function FeaturePicker(): JSX.Element | null {
  const info = useAppValue(s => s.info);
  const states = useAppValue(s => s.states);
  const customOpen = useAppValue(s => s.customOpen);
  const lang = useLang();
  // 列表下方固定说明区：默认全部功能总说明，悬停/点击预设后跟随该功能。
  const [descId, setDescId] = useState('full');
  if (!info) return null;
  const full = !!states.full;
  const toggleEverything = (): void => {
    appStore.setState(s => {
      // 旧页 1998–2003：满选点击 → 退到逐项全开的自定义并展开面板；
      // 非满选点击 → 恢复满选。开合状态只在退场分支设置。
      if (s.states.full) return { ...s, states: seedFull(s.info?.full ?? []), customOpen: true };
      return { ...s, states: { full: true } };
    });
  };
  const pickPreset = (n: string): void => {
    appStore.setState(s => {
      const base = s.states.full ? seedFull(s.info?.full ?? []) : s.states;
      return { ...s, states: { ...base, [n]: !base[n] } };
    });
  };
  return (
    <div>
      <div
        className={`everything${full ? ' on' : ''}`}
        role="button"
        tabIndex={0}
        onMouseEnter={() => setDescId('full')}
        onClick={e => { if (!(e.target as HTMLElement).closest('[data-custom]')) toggleEverything(); }}
      >
        <div className="sw" />
        <div><b>{info.titles[lang]?.full ?? t('all')}</b> <span className="muted">{t('all_sub', { n: (info.full ?? []).length })}</span></div>
        <span className="sp" />
        <button
          type="button"
          data-custom="1"
          className="btn sm"
          onClick={() => appStore.setState(s => ({ ...s, customOpen: !s.customOpen }))}
        >
          {customOpen ? t('done_custom') : t('custom')}
        </button>
      </div>
      <div className="feats" hidden={!customOpen}>
        {(info.presets ?? []).filter(n => n !== 'full').map(n => (
          <button
            type="button"
            key={n}
            className={`feat${(full ? (info.full ?? []).includes(n) : !!states[n]) ? ' on' : ''}`}
            title={info.labels?.[lang]?.[n] ?? ''}
            onMouseEnter={() => setDescId(n)}
            onFocus={() => setDescId(n)}
            onClick={() => { setDescId(n); pickPreset(n); }}
          >
            {info.titles[lang]?.[n] ?? n}
          </button>
        ))}
      </div>
      <div className="feat-desc">{info.labels?.[lang]?.[descId] ?? ''}</div>
    </div>
  );
}
