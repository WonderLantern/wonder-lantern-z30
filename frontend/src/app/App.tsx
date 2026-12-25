// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { useEffect, useRef } from 'react';
import { Settings } from 'lucide-react';
import { has, setBridgeForTesting, setMethods, type BuilderBridge } from '../bridge/api';
import type { VersionStatus, VersionsInfo } from '../bridge/types';
import { setLang, t, useLang, type TextKey } from '../i18n/i18n';
import { appStore, useAppValue } from '../state/appStore';
import { outputPath } from '../state/target';
import { setActivePage, setVersionReady, startPollDrives, targetStore, type Page } from '../state/targetStore';
import { availableUpdate, isLatest, landInitial, runBoot2, stopVersionPoll, verLabel } from '../features/install/versionFlow';
import { InstallPage } from '../features/install/InstallPage';
import { PhotoLutPage } from '../features/photo-lut/PhotoLutPage';
import { CloudColorPage } from '../features/cloud-color/CloudColorPage';
import { ShutterSoundPage } from '../features/shutter-sound/ShutterSoundPage';
import { SettingsModal } from './SettingsModal';
import { VersionModal } from './VersionModal';
import type { BuilderUpdateBanner } from '../state/appStore';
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
 *  the version chip + settings gear, the update banner, the tab bar and the
 *  active page. Pages render nothing until real data arrives. */
export function App(props: AppProps): JSX.Element {
  const started = useRef(false);
  const tab = useAppValue(s => s.tab);
  const theme = useAppValue(s => s.theme);
  const vstat = useAppValue(s => s.vstat);
  const vers = useAppValue(s => s.vers);
  const verModalOpen = useAppValue(s => s.verModalOpen);
  const settingsOpen = useAppValue(s => s.setModalOpen);
  const banner = useAppValue(s => s.updateBanner);
  useLang();

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    let stop: (() => void) | null = null;
    void (async () => {
      try {
        setBridgeForTesting(props.bridge);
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
          // 主题以 settings 为准；旧后端缺键时回落 auto（不报错）。
          theme: boot.settings.theme ?? 'auto',
          mirrors: boot.mirrors,
          selection: boot.selection,
        }));
        const vstat = await props.bridge.version_status();
        appStore.setState(s => ({ ...s, vstat }));
        if (vstat.state === 'ready') {
          setMethods(vstat.methods ?? []);
          setVersionReady(true);
          await landInitial();
        } else {
          await runBoot2(props.bridge);
        }
      } catch (e) {
        appStore.setState(s => ({ ...s, bootError: String(e) }));
      }
      stop = startPollDrives({
        gate: () => appStore.getState().vstat.state === 'ready' && !appStore.getState().running,
        isUntouched: () => {
          const st = targetStore.getState();
          const o = st.outputs;
          // LUT/NP3 写入进行中不自动切换目标（旧 untouched 还含 !lutBusy && !np3Busy）。
          return o !== null
            && ['lut', 'sound', 'np3'].every(k => outputPath(st.folders[k]) === o[k])
            && !st.lutBusy && !st.np3Busy;
        },
      });
    })();
    return () => {
      stop?.();
      stopVersionPoll();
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

  // 旧页在版本就绪后按方法集隐藏不支持的页签（1209/1521/1857）；未就绪时全显。
  const hiddenTabs: Partial<Record<Page, boolean>> = vstat.state === 'ready'
    ? {
        lut: !(has('convert_lut') || has('convert_builtin_lut')),
        np3: !has('convert_cloud_np3'),
        sound: !has('save_sound'),
      }
    : {};

  return (
    <div className="app">
      <header className="tabs">
        <div className="brand">
          <span className="lamp" aria-hidden />
          <div className="brand-text">
            <div className="brand-name">Wonder Lantern Z30</div>
            <div className="brand-sub">{t('brand_sub')}</div>
          </div>
        </div>
        <TabBar tab={tab} onSelect={selectTab} hidden={hiddenTabs} />
        <span className="sp" />
        <button type="button" className="chip" onClick={() => appStore.setState(s => ({ ...s, verModalOpen: true }))}>
          <span className={`dot ${verDotCls(vstat)}`} /> {verChipText(vstat, vers)}
        </button>
        <button type="button" className="iconbtn" title={t('settings')} aria-label={t('settings')} onClick={() => appStore.setState(s => ({ ...s, setModalOpen: true }))}>
          <Settings size={16} />
        </button>
      </header>
      {banner ? <UpdateBanner bridge={props.bridge} banner={banner} /> : null}
      {/* 构建页/照片 LUT 页/云创色彩页/快门声音页常驻隐藏挂载：切页保留各自状态（旧页全局变量同款）。 */}
      <div className="page-slot" hidden={tab !== 'build'}><InstallPage bridge={props.bridge} /></div>
      <div className="page-slot" hidden={tab !== 'lut'}><PhotoLutPage bridge={props.bridge} /></div>
      <div className="page-slot" hidden={tab !== 'np3'}><CloudColorPage bridge={props.bridge} /></div>
      <div className="page-slot" hidden={tab !== 'sound'}><ShutterSoundPage bridge={props.bridge} /></div>
      <main hidden={tab === 'build' || tab === 'lut' || tab === 'np3' || tab === 'sound'}><h2>{t(TAB_KEY[tab])}</h2></main>
      <SettingsModal bridge={props.bridge} open={settingsOpen} onClose={() => appStore.setState(s => ({ ...s, setModalOpen: false }))} />
      <VersionModal bridge={props.bridge} open={verModalOpen} onClose={() => appStore.setState(s => ({ ...s, verModalOpen: false }))} />
      <div className="tip" id="tip"></div>
    </div>
  );
}

function verDotCls(vstat: VersionStatus): string {
  if (vstat.state === 'ready') return 'ok';
  if (vstat.state === 'error') return 'bad';
  return 'busy';
}

/** Old renderVersionChip 728–748: state text with the offline suffix.
    Download progress keeps one decimal; ready shows — without a selection,
    the update blurb only when an update object exists. */
function verChipText(vstat: VersionStatus, vers: VersionsInfo | null): string {
  const pct = vstat.total ? Math.round(((vstat.done ?? 0) / vstat.total) * 100) : 0;
  const prog = vstat.total ? `${pct}%` : `${((vstat.done ?? 0) / 1048576).toFixed(1)} MB`;
  switch (vstat.state) {
    case 'idle':
      return '—';
    case 'downloading':
      return t('ver_dl', { v: verLabel(vstat.sel), p: prog });
    case 'starting':
      return t('ver_starting', { v: verLabel(vstat.sel) });
    case 'ready': {
      const sel = vstat.sel;
      if (!sel) return '—';
      const upd = availableUpdate();
      const base = verLabel(sel);
      const suffix = isLatest(sel)
        ? ` · ${t('latest')}`
        : upd ? ` · ${t('new_ver', { v: upd.name ?? '' })}` : '';
      const offline = vers && !vers.online && vers.error ? ` · ${t('offline')}` : '';
      return `${base}${suffix}${offline}`;
    }
    case 'error':
      return t('ver_err');
  }
}

function UpdateBanner(props: { bridge: BuilderBridge; banner: BuilderUpdateBanner }): JSX.Element {
  const b = props.banner;
  return (
    <div className="ubanner">
      <span>⬆ {t('update_found', { v: b.latest })}</span>
      <span className="sp" />
      {b.mirrorUrl ? <button type="button" className="btn sm" onClick={() => void props.bridge.open_url(b.mirrorUrl)}>{t('dl_mirror')}</button> : null}
      <button type="button" className="btn sm" onClick={() => void props.bridge.open_url(b.url)}>{t('dl_github')}</button>
      <button type="button" className="btn sm" onClick={() => appStore.setState(s => ({ ...s, updateBanner: null }))}>✕</button>
    </div>
  );
}
