// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The install page shell (spec 7.1): three steps — firmware source, storage
   card, features — plus the right-hand "what this will do" panel. The phase
   from installPhaseOf decides the active step (source first while it is not
   verified); the user can still open any step freely (openId). The version
   flow runs as a status bar above the steps only while it is not ready — the
   header chip covers the ready state. */
import type { BuilderBridge } from '../../bridge/api';
import { installPhaseOf } from '../../state/target';
import { targetStore, useTargetPage } from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { t, useLang } from '../../i18n/i18n';
import { appStore, useAppValue, type StepId } from '../../state/appStore';
import { runBuild } from './buildFlow';
import { AdvancedSection } from './AdvancedSection';
import { VersionStep } from './VersionStep';
import { SourceStep } from './SourceStep';
import { TargetStep } from './TargetStep';
import { BuildStep } from './BuildStep';
import { ActionPanel } from './ActionPanel';

interface InstallPageProps {
  bridge: BuilderBridge;
}

/** The install tab: three steps with done/active/locked styling, the version
 *  status bar while it is not ready, and the summary panel on the right. */
export function InstallPage(props: InstallPageProps): JSX.Element {
  const bridge = props.bridge;
  const page = useTargetPage('build');
  const tgt = useStoreValue(targetStore, s => s);
  const app = useAppValue(s => s);
  useLang();
  const srcOk = tgt.srcState === 'ok';
  const phase = installPhaseOf(tgt.card ?? { ok: false });
  // Pinned rule: fresh → source unverified ? src : card; awaiting-camera and
  // loader-refresh → card; patch-first / patch-update → feat.
  const active: StepId = phase === 'patch-first' || phase === 'patch-update'
    ? 'feat'
    : phase === 'fresh' && !srcOk ? 'src' : 'card';
  const openId: StepId = app.opened ?? active;
  const order: StepId[] = ['src', 'card', 'feat'];
  const ai = order.indexOf(active);
  const cls = (id: StepId): string => {
    const i = order.indexOf(id);
    if (i < ai) return 'done';
    return i === ai ? 'active' : 'locked';
  };
  const srcName = tgt.source ? tgt.source.split(/[\\/]/).pop() ?? '' : '';
  const tgtName = tgt.mode === 'drive' ? (tgt.drives.find(d => d.path === tgt.path)?.name ?? tgt.path) : page.out;
  const build = (job: 'loader' | 'patch'): void => {
    if (appStore.getState().running) return;
    // 强制重刷勾选：无论相位，改发 loader 任务并带 overwrite（旧的重刷按钮语义）。
    if (appStore.getState().forceLoader) { void runBuild(bridge, 'loader', true); return; }
    void runBuild(bridge, job, targetStore.getState().mode === 'drive');
  };
  const continueAfterCamera = (): void => {
    if (appStore.getState().running) return;
    void runBuild(bridge, 'patch', targetStore.getState().mode === 'drive');
  };
  return (
    <div className="install">
      <main className="install-main">
        {app.vstat.state !== 'ready' ? (
          <div className="ver-status"><VersionStep bridge={bridge} /></div>
        ) : null}
        <section className={`step ${cls('src')}${openId === 'src' ? ' open' : ''}`}>
          <div className="step-h">
            <span className="num">1</span>
            <span className="step-t">{t('s2')}</span>
            <span className="step-s">{srcOk ? <b>{srcName}</b> : null}</span>
          </div>
          <div className="step-b"><SourceStep bridge={bridge} /></div>
        </section>
        <section className={`step ${cls('card')}${page.cardStatus === 'mismatch' && cls('card') === 'done' ? ' warn' : ''}${openId === 'card' ? ' open' : ''}`}>
          <div className="step-h">
            <span className="num">2</span>
            <span className="step-t">{t('s3')}</span>
            <span className="step-s">
              {page.out ? (
                <>
                  <b>{tgtName}</b>
                  {page.cardStatus === 'match' ? <span className="okc"> ✓</span> : null}
                  {page.cardStatus === 'mismatch' ? <span className="warnc"> !</span> : null}
                </>
              ) : null}
            </span>
          </div>
          <div className="step-b"><TargetStep bridge={bridge} /></div>
        </section>
        <section className={`step ${cls('feat')}${openId === 'feat' ? ' open' : ''}`}>
          <div className="step-h">
            <span className="num">3</span>
            <span className="step-t">{t('s_feat')}</span>
          </div>
          <div className="step-b"><BuildStep bridge={bridge} /></div>
        </section>
        <AdvancedSection />
      </main>
      <ActionPanel onBuild={build} onContinue={continueAfterCamera} />
    </div>
  );
}
