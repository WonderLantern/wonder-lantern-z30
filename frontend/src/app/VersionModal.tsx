// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The version picker (old openVersions/renderVersionModal 783–854): release
   list with latest/downloaded badges, advanced groups for tags, branches,
   commits and local source. Picking a version closes the sheet and starts
   the choose/poll flow from versionFlow. */
import { useEffect, useState, type ReactNode } from 'react';
import { Select } from 'radix-ui';
import { t } from '../i18n/i18n';
import { msgOf, type BuilderBridge } from '../bridge/api';
import type { CommitItem, CommitsResult, RefItem, VersionSel } from '../bridge/types';
import { appStore, useAppValue } from '../state/appStore';
import { chooseVersion, loadVersions, refreshVersionsBg, verLabel } from '../features/install/versionFlow';
import { Modal } from '../shared/Modal';

/** Old vItem on-check: same kind, and same sha (or same local path). */
function isCurrent(cur: VersionSel | undefined | null, sel: VersionSel): boolean {
  if (!cur || cur.kind !== sel.kind) return false;
  if (sel.sha) return cur.sha === sel.sha;
  if (sel.kind === 'local') return cur.path === sel.path;
  return true;
}

function VItem(props: {
  label: string;
  sub?: string;
  disabled?: boolean;
  current: boolean;
  badge?: ReactNode;
  onPick: () => void;
}): JSX.Element {
  return (
    <button
      type="button"
      className={`vitem${props.current ? ' on' : ''}`}
      disabled={props.disabled}
      onClick={props.current ? undefined : props.onPick}
    >
      <span className="vn">{props.label}</span>
      {props.sub ? <span className="faint">{props.sub}</span> : null}
      {props.badge ?? null}
    </button>
  );
}

function refSel(kind: 'release' | 'tag' | 'branch', r: RefItem): VersionSel {
  return { kind, name: r.name, sha: r.sha };
}

/** The version picker sheet. */
export function VersionModal(props: { bridge: BuilderBridge; open: boolean; onClose: () => void }): JSX.Element | null {
  const bridge = props.bridge;
  const vers = useAppValue(s => s.vers);
  const vstat = useAppValue(s => s.vstat);
  const checking = useAppValue(s => s.checkingVers);
  const advanced = useAppValue(s => s.settings.advanced);
  const [commitBranch, setCommitBranch] = useState('');
  const [commits, setCommits] = useState<CommitsResult | null>(null);
  const [sha, setSha] = useState('');
  const [shaBad, setShaBad] = useState(false);

  useEffect(() => {
    if (props.open && appStore.getState().vers === null) void loadVersions(bridge, false);
  }, [props.open, bridge]);

  if (!props.open) return null;

  const pick = (sel: VersionSel): void => {
    props.onClose();
    void chooseVersion(bridge, sel);
  };

  const loadCommits = async (b: string): Promise<void> => {
    setCommitBranch(b);
    try {
      const r = await bridge.commits(b);
      if (r !== null && typeof r === 'object' && !Array.isArray(r) && r.ok === true && Array.isArray(r.commits)) {
        setCommits({ ok: true, commits: r.commits as CommitItem[] });
      } else {
        setCommits({ ok: false, commits: [], error: msgOf(r) });
      }
    } catch (e) {
      setCommits({ ok: false, commits: [], error: String(e) });
    }
  };

  const useSha = (): void => {
    const s = sha.trim().toLowerCase();
    if (!/^[0-9a-f]{40}$/.test(s)) {
      setShaBad(true);
      return;
    }
    pick({ kind: 'commit', name: s.slice(0, 7), sha: s });
  };

  const pickLocal = async (): Promise<void> => {
    const p = await bridge.choose_folder('');
    if (p) pick({ kind: 'local', path: p });
  };

  const item = (sel: VersionSel, label: string, extra?: { sub?: string; disabled?: boolean; badge?: ReactNode }): JSX.Element => (
    <VItem
      key={`${sel.kind}-${sel.name ?? ''}-${sel.sha ?? ''}-${sel.path ?? ''}`}
      label={label}
      sub={extra?.sub}
      disabled={extra?.disabled}
      current={isCurrent(vstat.sel, sel)}
      badge={extra?.badge}
      onPick={() => pick(sel)}
    />
  );

  const badge = (node: ReactNode): ReactNode => node;

  if (vers === null) {
    return (
      <Modal open title={t('ver_title')} className="wl-vers" onClose={props.onClose}>
        <div className="faint">—</div>
      </Modal>
    );
  }

  const rels: RefItem[] = vers.releases.length
    ? vers.releases
    : vers.downloaded.filter(d => /^v\d/.test(d.label ?? '')).map(d => ({ name: d.label ?? '', sha: d.sha, cached: true }));
  const branchSel = commitBranch || vers.branches[0]?.name || '';

  return (
    <Modal open title={t('ver_title')} className="wl-vers" onClose={props.onClose}>
      <div className="row">
        {advanced ? null : <span className="faint">🔒 {t('only_latest')}</span>}
        <span className="sp" />
        <button type="button" className="btn sm" onClick={() => void refreshVersionsBg(bridge)}>
          {checking ? t('refreshing') : t('refresh')}
        </button>
      </div>
      <div className="vgroup">{t('releases')}</div>
      <div className="vlist">
        {rels.map((r, i) => item(refSel('release', r), r.name, {
          disabled: !advanced && i !== 0,
          badge: badge(<>
            {i === 0 ? <span className="tag ok">{t('latest')}</span> : null}
            {r.cached ? <span className="tag">{t('downloaded')}</span> : null}
            {!advanced && i !== 0 ? <span aria-hidden>🔒</span> : null}
          </>),
        }))}
        {!rels.length ? <div className="faint">{vers.error || '—'}</div> : null}
      </div>
      {advanced && vers.tags.length ? (
        <>
          <div className="vgroup">{t('other_tags')}</div>
          <div className="vlist">{vers.tags.map(r => item(refSel('tag', r), r.name))}</div>
        </>
      ) : null}
      {advanced && vers.branches.length ? (
        <>
          <div className="vgroup">{t('branches')}</div>
          <div className="vlist">{vers.branches.map(b => item(refSel('branch', b), b.name))}</div>
          <div className="vgroup">{t('commits')}</div>
          <div className="row">
            <Select.Root value={branchSel} onValueChange={v => setCommitBranch(v)}>
              <Select.Trigger className="in" style={{ flex: 1 }} data-testid="vers-branch-select">
                <Select.Value>{branchSel}</Select.Value>
                <Select.Icon className="sel-arr">
                  <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
                    <path d="M1.5 3.5 5 7l3.5-3.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </Select.Icon>
              </Select.Trigger>
              <Select.Portal>
                <Select.Content position="popper" sideOffset={5} className="sel-pop">
                  <Select.Viewport>
                    {vers.branches.map(b => (
                      <Select.Item key={b.name} value={b.name} className="sel-it" data-testid={`vers-branch-opt-${b.name}`}>
                        <Select.ItemText>{b.name}</Select.ItemText>
                      </Select.Item>
                    ))}
                  </Select.Viewport>
                </Select.Content>
              </Select.Portal>
            </Select.Root>
            <button type="button" className="btn sm" onClick={() => void loadCommits(branchSel)}>
              {t('load_commits', { b: branchSel })}
            </button>
          </div>
          <div className="vlist mt">
            {commits === null ? null : !commits.ok ? (
              <div className="badc">{commits.error ?? ''}</div>
            ) : commits.commits.map(c => item({ kind: 'commit', name: c.sha.slice(0, 7), sha: c.sha }, c.sha.slice(0, 7), {
              sub: c.title ?? '',
              badge: c.cached ? badge(<span className="tag">{t('downloaded')}</span>) : undefined,
            }))}
          </div>
          <div className="row mt">
            <input
              className="in mono"
              style={{ flex: 1, borderColor: shaBad ? 'var(--bad)' : undefined }}
              placeholder={t('commit_sha')}
              spellCheck={false}
              value={sha}
              onChange={e => { setSha(e.target.value); setShaBad(false); }}
            />
            <button type="button" className="btn sm" onClick={useSha}>{t('use')}</button>
          </div>
        </>
      ) : null}
      {advanced ? (
        <>
          <div className="vgroup">{t('builtin')}</div>
          <div className="vlist">
            {item({ kind: 'builtin' }, verLabel({ kind: 'builtin' }))}
          </div>
          <div className="row mt">
            <button type="button" className="btn" onClick={() => void pickLocal()}>{t('local_pick')}</button>
          </div>
        </>
      ) : null}
    </Modal>
  );
}
