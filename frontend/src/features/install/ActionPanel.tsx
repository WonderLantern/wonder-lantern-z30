// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 安装页右侧面板（原型 flow-settings 的三个时刻）：时刻①「这次会做什么」
   给出卡上现状与操作列表，时刻②「安装进度」给相机指引，「继续」的提示在面
   板内显示（没有相机记录 → 按钮变「仍然继续」；没检测到加载器 → 提示并停
   留），写入完成后是完成卡。「检测中」旗标与面板内提示放在 key={phase} 的
   子组件里：相位一变即重挂载、提示自动清空，不用 effect。 */
import { useState } from 'react';
import { Check } from 'lucide-react';
import { t, useLang } from '../../i18n/i18n';
import { useAppValue } from '../../state/appStore';
import { useStoreValue } from '../../state/store';
import { cardStatusOf, installPhaseOf } from '../../state/target';
import { targetStore, useTargetPage } from '../../state/targetStore';
import { currentTargetPath, type ContinueOutcome } from './buildFlow';
import { featureCountOf, panelViewOf, type PanelStep, type PanelView } from './panelView';
import { verLabel } from './versionFlow';

export interface ActionPanelProps {
  /** Loader or patch build request, by the panel view's button kind. */
  onBuild: (job: 'loader' | 'patch') => void;
  /** Moment-② continue: re-inspects the card and answers with the outcome. */
  onContinue: () => Promise<ContinueOutcome>;
  /** Open the result folder on the done card. */
  onOpenFolder: (folder: string) => void;
}

interface PanelBodyProps extends ActionPanelProps {
  view: PanelView;
  reason: string;
  running: boolean;
  cardBusy: boolean;
  fat32: boolean;
}

type Nudge = 'none' | 'no-loader' | 'no-log';

/** The step list: the plan moment draws dots on multi-row lists only, and the
 *  progress moment marks the current row with a small caption. */
function StepList(props: { steps: PanelStep[]; progress: boolean }): JSX.Element {
  const dots = props.steps.length > 1;
  return (
    <ol className="wl-vsteps">
      {props.steps.map((s, i) => (
        <li key={i} className={`wl-vs ${s.state}`}>
          {dots ? <i>{s.state === 'done' ? <Check size={12} /> : null}</i> : null}
          <span>{s.label}</span>
          {props.progress && s.state === 'cur' ? <small>{t('ap_cur')}</small> : null}
        </li>
      ))}
    </ol>
  );
}

/** The panel body: prompt state lives here so remounting on phase change
 *  clears it. The button click guards against double dispatch synchronously —
 *  fireEvent still delivers clicks to disabled buttons. */
function PanelBody(props: PanelBodyProps): JSX.Element {
  const view = props.view;
  const [nudge, setNudge] = useState<Nudge>('none');
  const [going, setGoing] = useState(false);
  const busy = props.running || props.cardBusy;
  const openFolder = (): void => props.onOpenFolder(view.button.folder ?? '');
  const click = (): void => {
    if (going || busy) return;
    const kind = view.button.kind;
    if (kind === 'continue') {
      if (nudge === 'no-log') { setNudge('none'); props.onBuild('patch'); return; }
      setGoing(true);
      void (async () => {
        const outcome = await props.onContinue();
        if (outcome === 'write') props.onBuild('patch');
        else if (outcome === 'no-log' || outcome === 'no-loader') setNudge(outcome);
        else setNudge('none');
      })().finally(() => setGoing(false));
      return;
    }
    props.onBuild(kind === 'loader' ? 'loader' : 'patch');
  };
  const buttonLabel = props.running
    ? t('building')
    : props.cardBusy ? t('v_checking')
      : nudge === 'no-log' && view.button.kind === 'continue' ? t('confirm_still_continue')
        : view.button.label;
  return (
    <>
      <div className="wl-ptitle">{view.title}</div>
      {view.card ? (
        <>
          <div className="wl-kv">
            <span>{t('ap_card_status')}</span>
            <span className="wl-kvv">
              <span>
                {t('card_loader')}：<em className={view.card.loaderWarn ? 'warn' : ''}>{view.card.loader}</em>
              </span>
              <span>{t('ap_features_label')}：<span>{view.card.features}</span></span>
            </span>
          </div>
          <hr className="wl-hr" />
          <div className="wl-kv">
            <span>{t('ap_action')}</span>
            <StepList steps={view.steps} progress={false} />
          </div>
        </>
      ) : (
        <StepList steps={view.steps} progress={view.moment === 'progress'} />
      )}
      {view.done ? <div className="wl-ok" role="status"><Check size={14} />{t('ap_done')}</div> : null}
      {nudge !== 'none' ? (
        <div className="wl-callout amber" role="status">
          {nudge === 'no-log' ? t('confirm_no_log_body') : t('ap_hint_no_loader')}
        </div>
      ) : null}
      {view.callout ? (
        <div className={view.calloutTone === 'amber' ? 'wl-callout amber' : 'wl-callout'}>
          {view.callout.map((line, i) => <div key={i}>{line}</div>)}
        </div>
      ) : null}
      {view.button.kind === 'open-folder' ? (
        view.button.folder ? (
          <button type="button" className="btn wl-full" onClick={openFolder}>{view.button.label}</button>
        ) : null
      ) : (
        <button type="button" className="btn pri wl-full" disabled={busy || going || !!props.reason} onClick={click}>
          {buttonLabel}
        </button>
      )}
      {!busy && props.reason ? <div className="wl-note">{props.reason}</div> : null}
      {view.note ? <div className="wl-note wl-center">{view.note}</div> : null}
      {props.fat32 ? <div className="wl-note">{t('fat32_pat_written')}</div> : null}
    </>
  );
}

/** The summary panel. Reads the stores directly like the other install-page
 *  components; the panel is the only thing this file renders. */
export function ActionPanel(props: ActionPanelProps): JSX.Element {
  const tgt = useStoreValue(targetStore, s => s);
  const app = useAppValue(s => s);
  useLang();
  const page = useTargetPage('build');
  const phase = installPhaseOf(tgt.card ?? { ok: false });
  const ready = tgt.versionReady && app.vstat.state === 'ready';
  const srcGate = tgt.srcState === 'ok';
  const cardGate = !!page.out && !!tgt.card && !tgt.cardBusy && cardStatusOf(tgt.card) !== 'access';
  const reason = !ready ? t('no_version') : !srcGate ? t('need_source') : !cardGate ? t('need_folder') : '';
  const view = panelViewOf({
    phase,
    card: tgt.card,
    result: app.result,
    target: tgt.mode,
    path: currentTargetPath(),
    version: verLabel(app.vstat.sel),
    featureCount: featureCountOf(app.info, app.states),
  });
  return (
    <aside className="ap">
      <PanelBody
        key={phase}
        view={view}
        reason={reason}
        running={app.running}
        cardBusy={tgt.cardBusy}
        fat32={app.result?.ok === true && app.result.fat32_compat === true}
        onBuild={props.onBuild}
        onContinue={props.onContinue}
        onOpenFolder={props.onOpenFolder}
      />
    </aside>
  );
}
