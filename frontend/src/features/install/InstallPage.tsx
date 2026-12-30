// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The install page shell (spec 7.1): three collapsible step cards — firmware
   source, storage card, features — plus the right-hand moment panel
   (ActionPanel). The phase from installPhaseOf decides the active step
   (source first while it is not verified). Open/close rule: a step is open
   while the flow pins it (app.opened), else while it is the active step (the
   feature step also while feature info is present); the user's header toggle
   overrides both and clears the pin. The version flow runs as a status bar
   above the steps only while it is not ready — the header chip covers the
   ready state. */
import { useState } from 'react';
import type { BuilderBridge } from '../../bridge/api';
import { installPhaseOf } from '../../state/target';
import { targetStore, useTargetPage } from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { t, useLang } from '../../i18n/i18n';
import { appStore, useAppValue, type StepId } from '../../state/appStore';
import { runBuild, continueAfterCamera } from './buildFlow';
import { AdvancedSection } from './AdvancedSection';
import { VersionStep } from './VersionStep';
import { StepCard } from './StepCard';
import { cardBadgeOf, featBadgeOf, srcBadgeOf, srcSummaryOf } from './stepBadge';
import { SourceStep } from './SourceStep';
import { TargetStep } from './TargetStep';
import { BuildStep } from './BuildStep';
import { ActionPanel } from './ActionPanel';

interface InstallPageProps {
  bridge: BuilderBridge;
}

/** The install tab: three collapsible step cards with done/active/locked
 *  styling, the version status bar while it is not ready, and the summary
 *  panel on the right. */
export function InstallPage(props: InstallPageProps): JSX.Element {
  const bridge = props.bridge;
  const page = useTargetPage('build');
  const tgt = useStoreValue(targetStore, s => s);
  const app = useAppValue(s => s);
  const [toggled, setToggled] = useState<Partial<Record<StepId, boolean>>>({});
  useLang();
  const srcOk = tgt.srcState === 'ok';
  const phase = installPhaseOf(tgt.card ?? { ok: false });
  // Pinned rule: fresh → source unverified ? src : card; awaiting-camera and
  // loader-refresh → card; patch-first / patch-update → feat.
  const active: StepId = phase === 'patch-first' || phase === 'patch-update'
    ? 'feat'
    : phase === 'fresh' && !srcOk ? 'src' : 'card';
  const order: StepId[] = ['src', 'card', 'feat'];
  const ai = order.indexOf(active);
  const cls = (id: StepId): string => {
    const i = order.indexOf(id);
    if (i < ai) return 'done';
    return i === ai ? 'active' : 'locked';
  };
  const defaultOpen = (id: StepId): boolean => id === active || (id === 'feat' && app.info !== null);
  const isOpen = (id: StepId): boolean => (toggled[id] ?? defaultOpen(id)) || app.opened === id;
  const toggle = (id: StepId): void => {
    if (appStore.getState().opened === id) appStore.setState(s => ({ ...s, opened: null }));
    setToggled(o => ({ ...o, [id]: !isOpen(id) }));
  };
  const tgtName = tgt.mode === 'drive' ? (tgt.drives.find(d => d.path === tgt.path)?.name ?? tgt.path) : page.out;
  const cardBadge = cardBadgeOf({
    card: tgt.card,
    status: page.cardStatus,
    phase,
    hasTarget: tgt.mode !== null,
    busy: tgt.cardBusy,
    folder: tgt.mode === 'local',
  });
  const feat = featBadgeOf(app.info, app.states);
  const build = (job: 'loader' | 'patch'): void => {
    if (appStore.getState().running) return;
    // 强制重刷勾选：无论相位，改发 loader 任务并带 overwrite（旧的重刷按钮语义）。
    if (appStore.getState().forceLoader) { void runBuild(bridge, 'loader', true); return; }
    void runBuild(bridge, job, targetStore.getState().mode === 'drive');
  };
  return (
    <div className="install">
      <main className="install-main">
        {app.vstat.state !== 'ready' ? (
          <div className="ver-status"><VersionStep bridge={bridge} /></div>
        ) : null}
        <StepCard
          n={1}
          state={cls('src') as 'done' | 'active' | 'locked'}
          title={t('s2')}
          summary={srcSummaryOf(tgt.srcState, tgt.source)}
          badge={srcBadgeOf(tgt.srcState)}
          open={isOpen('src')}
          onToggle={() => toggle('src')}
        >
          <SourceStep bridge={bridge} />
        </StepCard>
        <StepCard
          n={2}
          state={cls('card') as 'done' | 'active' | 'locked'}
          title={t('s3')}
          summary={tgtName ? `${tgtName} · ${cardBadge.text}` : cardBadge.text}
          badge={cardBadge}
          warn={page.cardStatus === 'mismatch'}
          open={isOpen('card')}
          onToggle={() => toggle('card')}
        >
          <TargetStep bridge={bridge} />
        </StepCard>
        <StepCard
          n={3}
          state={cls('feat') as 'done' | 'active' | 'locked'}
          title={t('s_feat')}
          summary={feat.summary}
          badge={feat.badge}
          open={isOpen('feat')}
          onToggle={() => toggle('feat')}
        >
          <BuildStep bridge={bridge} />
        </StepCard>
        <AdvancedSection />
      </main>
      <ActionPanel onBuild={build} onContinue={continueAfterCamera} onOpenFolder={folder => void bridge.open_folder(folder)} />
    </div>
  );
}
