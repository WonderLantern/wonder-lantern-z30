// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { useEffect, useRef } from 'react';
import { setMethods, type BuilderBridge } from '../bridge/api';
import type { BuiltinLut, DriveInfo, Outputs } from '../bridge/types';
import { setLang, t, type TextKey } from '../i18n/i18n';
import { appStore, useAppValue } from '../state/appStore';
import { outputPath } from '../state/target';
import { applyInitial, setActivePage, setVersionReady, startPollDrives, targetStore, type Page } from '../state/targetStore';
import './tokens.css';
import { TabBar } from './TabBar';

const TAB_KEY: Record<Page, TextKey> = {
  build: 'tab_build',
  lut: 'tab_lut',
  np3: 'tab_np3',
  sound: 'tab_sound',
};

interface AppProps {
  bridge: BuilderBridge;
}

/** The app shell: one boot sequence on mount (old start/boot2/pollDrives),
 *  the tab bar, the active page placeholder and the status tip. Pages render
 *  nothing until real data arrives — no fake data without a bridge. */
export function App(props: AppProps): JSX.Element {
  const started = useRef(false);
  const tab = useAppValue(s => s.tab);
  const theme = useAppValue(s => s.theme);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    let stop: (() => void) | null = null;
    void (async () => {
      try {
        const boot = await props.bridge.boot();
        setLang(boot.language);
        appStore.setState(s => ({
          ...s,
          booted: true,
          lang: boot.language,
          builder: boot.builder,
          code: boot.code,
          frozen: boot.frozen,
          settings: boot.settings,
          mirrors: boot.mirrors,
          selection: boot.selection,
        }));
        const vstat = await props.bridge.version_status();
        appStore.setState(s => ({ ...s, vstat }));
        if (vstat.state === 'ready') {
          setMethods(vstat.methods ?? []);
          setVersionReady(true);
          const info = await props.bridge.call('initial');
          if (info && typeof info === 'object' && !Array.isArray(info)) {
            const drives = Array.isArray(info.drives) ? (info.drives as DriveInfo[]) : [];
            const outputs =
              info.outputs && typeof info.outputs === 'object' && !Array.isArray(info.outputs)
                ? (info.outputs as Outputs)
                : null;
            const builtinLuts = Array.isArray(info.builtin_luts) ? (info.builtin_luts as BuiltinLut[]) : [];
            const source = typeof info.source === 'string' ? info.source : '';
            applyInitial({ drives, outputs: outputs ?? undefined, source });
            appStore.setState(s => ({ ...s, drives, outputs, builtinLuts }));
          }
        }
      } catch (e) {
        appStore.setState(s => ({ ...s, bootError: String(e) }));
      }
      stop = startPollDrives({
        gate: () => appStore.getState().vstat.state === 'ready' && !appStore.getState().running,
        isUntouched: () => {
          const st = targetStore.getState();
          const o = st.outputs;
          return o !== null && ['lut', 'sound', 'np3'].every(k => outputPath(st.folders[k]) === o[k]);
        },
      });
    })();
    return () => {
      stop?.();
    };
  }, [props.bridge]);

  useEffect(() => {
    // jsdom lacks matchMedia; a plain-browser window always has it.
    const mq: Pick<MediaQueryList, 'matches' | 'addEventListener' | 'removeEventListener'> =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(prefers-color-scheme: light)')
        : { matches: false, addEventListener: () => undefined, removeEventListener: () => undefined };
    const apply = (): void => {
      document.documentElement.dataset.theme =
        theme === 'light' || (theme === 'auto' && mq.matches) ? 'light' : 'dark';
    };
    apply();
    mq.addEventListener('change', apply);
    return () => mq.removeEventListener('change', apply);
  }, [theme]);

  const selectTab = (p: Page): void => {
    appStore.setState(s => ({ ...s, tab: p }));
    setActivePage(p);
  };

  return (
    <div className="app">
      <TabBar tab={tab} onSelect={selectTab} />
      <main>
        <h2>{t(TAB_KEY[tab])}</h2>
      </main>
      <div className="tip" id="tip"></div>
    </div>
  );
}
