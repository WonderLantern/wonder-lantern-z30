// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The feature picker (old featBox + renderFeatures 1149–1165 + handlers
   1998–2012): everything toggle, preset chips and experimental mods. */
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
  const mods = useAppValue(s => s.mods);
  const customOpen = useAppValue(s => s.customOpen);
  const lang = useLang();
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
            onClick={() => pickPreset(n)}
          >
            {info.titles[lang]?.[n] ?? n}
          </button>
        ))}
      </div>
      <div className="feats" hidden={!info.mods.length || !customOpen}>
        {info.mods.map(m => (
          <button
            type="button"
            key={m.id}
            className={`feat${mods[m.id] ? ' on' : ''}`}
            onClick={() => appStore.setState(s => ({ ...s, mods: { ...s.mods, [m.id]: !s.mods[m.id] } }))}
          >
            {m.title} <span className="faint">{m.file}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
