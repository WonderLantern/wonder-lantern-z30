// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 云创色彩页（旧 page.html NP3 段 1494–1693 + 标记 333–368 + 事件 2056–2076）：
   内置配方与自己的 .NP3 文件两类来源，写入 Z30\NP3 的 B01–B16 槽位。
   页面由 App 常驻隐藏挂载（hidden 切换可见），状态在切页后保留 —— 与旧页
   全局变量跨页存活一致。槽位网格自绘而非复用 SlotsGrid：占用槽位需要内嵌
   删除按钮，按钮不可嵌套在按钮单元格里。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { callApi, has, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuiltinNp3, Np3SlotInfo } from '../../bridge/types';
import { joinPath, outputPath } from '../../state/target';
import {
  inspectTarget,
  setCustomFolder,
  setNp3SlotAuto,
  setPageBusy,
  targetStore,
  useTargetPage,
} from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { appStore, useAppValue } from '../../state/appStore';
import { t, tl, useLang } from '../../i18n/i18n';
import { AccessCallout } from '../../shared/AccessCallout';
import { TargetCard } from '../../shared/TargetCard';
import { pad2 } from '../photo-lut/lutState';

/** NP3 槽位总数（旧 NP3_SLOTS）。 */
const NP3_SLOTS = 16;

/** 一个待写入条目：内置配方的 path 是 builtin: 引用，由后端 resolve。
    error 时该条目不计入写入队列，只展示读取失败原因（旧 np3Files）。 */
interface Np3File {
  path: string;
  name: string;
  title: string;
  version: string;
  base_name: string;
  has_curve: boolean;
  error?: string;
}

/** 一次写入循环的收尾状态（旧 np3Result）。 */
interface Np3Result {
  folder: string;
  written: string[];
  errors: string[];
}

/** 旧 firstFreeNp3Slot：1..16 逐个找空槽，缺失条目视为空闲；全满返回 -1。 */
function firstFreeNp3Slot(slots: Np3SlotInfo[]): number {
  for (let i = 1; i <= NP3_SLOTS; i++) {
    const s = slots.find(x => x.slot === i);
    if (!s || !s.exists) return i;
  }
  return -1;
}

function baseName(p: string): string {
  return p.split(/[\\/]/).pop() ?? p;
}

function asRecord(r: ApiReply): Record<string, unknown> | null {
  return r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
}

/** 旧 targetPath()：构建页当前目标，access 授权后需要联动重查。 */
function currentTargetPath(): string {
  const st = targetStore.getState();
  return st.mode === 'drive' ? st.path : st.mode === 'local' ? outputPath(st.path) : '';
}

/** 云创色彩页主体。 */
export function CloudColorPage(props: { bridge: BuilderBridge }): JSX.Element {
  const { bridge } = props;
  const lang = useLang();
  const builtinNp3 = useAppValue(s => s.builtinNp3);
  const vstat = useAppValue(s => s.vstat);
  const tgt = useStoreValue(targetStore, s => s);
  const page = useTargetPage('np3');

  const [files, setFiles] = useState<Np3File[]>([]);
  const [slot, setSlot] = useState(1);
  const [slotsInfo, setSlotsInfo] = useState<Np3SlotInfo[]>([]);
  const [access, setAccess] = useState<ApiReply | null>(null);
  const [busy, setBusy] = useState(false);
  const [prog, setProg] = useState<{ cur: number; total: number; name: string } | null>(null);
  const [result, setResult] = useState<Np3Result | null>(null);
  const checkTicket = useRef(0);
  const cancelRef = useRef(false);
  /** 手动选卡刚发起的检查（folder@drivesEpoch）：随后一次同签名 effect 不重复触发。 */
  const manualCheckRef = useRef('');

  /** 槽位检查的异步核心（旧 checkNp3Folder 1657–1669）：所有 setState 都在
      await 之后，effect 挂载时可直接复用而不触发 set-state-in-effect。 */
  const runNp3Check = useCallback(async (folder: string, requestAccess: boolean, ticket: number): Promise<void> => {
    const r = await callApi('inspect_np3_slots', [folder], requestAccess);
    const st = targetStore.getState();
    if (ticket !== checkTicket.current || outputPath(st.folders.np3) !== folder) return;
    const rec = asRecord(r);
    if (rec && rec.status === 'access') setAccess(r);
    else if (requestAccess && folder === currentTargetPath()) void inspectTarget();
    const slots = rec && Array.isArray(rec.np3_slots) ? (rec.np3_slots as Np3SlotInfo[]) : [];
    setSlotsInfo(slots);
    if (st.np3SlotAuto) setSlot(firstFreeNp3Slot(slots));
  }, []);

  /** 旧 checkNp3Folder 1653–1670：检查目标卡的 NP3 槽位占用。 */
  const checkNp3 = useCallback((requestAccess = false): void => {
    const folder = outputPath(targetStore.getState().folders.np3);
    const ticket = ++checkTicket.current;
    setAccess(null);
    if (!folder || !has('inspect_np3_slots') || appStore.getState().vstat.state !== 'ready') {
      setSlotsInfo([]);
      if (targetStore.getState().np3SlotAuto) setSlot(firstFreeNp3Slot([]));
      return;
    }
    // 手动发起的检查先记账：随后一次同签名（folder@drivesEpoch）effect 不重复触发。
    manualCheckRef.current = `${folder}@${targetStore.getState().drivesEpoch}`;
    void runNp3Check(folder, requestAccess, ticket);
  }, [runNp3Check]);

  useEffect(() => {
    // 进入页面（旧 switchTab）、版本就绪、或换卡（np3 文件夹或驱动器集变化，
    // 旧 pollDrives 982-994 / selectTarget 923-935）都补跑检查；页面常驻挂载，
    // 不能只依赖挂载时机 —— 启动时方法集尚未就绪，首次切到本页时才是首次检查。
    if (tgt.page !== 'np3' || vstat.state !== 'ready') return;
    if (!page.out || !has('inspect_np3_slots')) return;
    if (manualCheckRef.current === `${page.out}@${tgt.drivesEpoch}`) {
      manualCheckRef.current = '';
      return;
    }
    void runNp3Check(page.out, false, ++checkTicket.current);
  }, [tgt.page, vstat.state, page.out, tgt.drivesEpoch, runNp3Check]);

  useEffect(() => {
    // 写入忙旗标同步进共享 store，供 App 的轮询 untouched 判定（旧页全局 np3Busy）。
    setPageBusy('np3', busy);
  }, [busy]);

  /** 旧 toggleBuiltinNp3 1509–1520：内置配方加入/移出写入列表，空位满则拦下。 */
  const toggleBuiltin = (p: BuiltinNp3): void => {
    if (busy) return;
    const idx = files.findIndex(f => f.path === p.ref);
    if (idx >= 0) {
      setFiles(prev => prev.filter((_f, i) => i !== idx));
      setResult(null);
      return;
    }
    if (files.filter(f => !f.error).length >= NP3_SLOTS) return;
    setFiles(prev => [...prev, {
      path: p.ref, name: p.en, title: p.title, version: '0310', base_name: p.author, has_curve: false,
    }]);
    setResult(null);
  };

  /** 旧 pickNp3Files 1671–1692：选文件 → 逐个读取标题/版本，去重并受 16 槽上限。 */
  const pickNp3Files = async (): Promise<void> => {
    if (busy) return;
    const chosen = await bridge.choose_np3();
    if (!chosen || !chosen.length) return;
    let list = files.slice();
    for (const p of chosen) {
      if (list.filter(f => !f.error).length >= NP3_SLOTS) break;
      if (list.some(f => f.path === p)) continue;
      const name = baseName(p);
      const r = await callApi('inspect_np3_file', [p]);
      const rec = asRecord(r);
      if (rec && rec.ok) {
        list = [...list, {
          path: typeof rec.path === 'string' && rec.path ? rec.path : p,
          name: typeof rec.name === 'string' && rec.name ? rec.name : name,
          title: ((typeof rec.stem === 'string' && rec.stem) || name.replace(/\.[^.]+$/, '')).slice(0, 31),
          version: typeof rec.version === 'string' ? rec.version : '',
          base_name: typeof rec.base_name === 'string' ? rec.base_name : '',
          has_curve: rec.has_curve === true,
        }];
      } else {
        list = [...list, { path: p, name, title: '', version: '', base_name: '', has_curve: false, error: msgOf(r) }];
      }
    }
    setFiles(list);
    setResult(null);
  };

  const removeFile = (i: number): void => {
    setFiles(prev => prev.filter((_f, j) => j !== i));
    setResult(null);
  };

  const clearFiles = (): void => {
    setFiles([]);
    setResult(null);
  };

  const setTitleAt = (i: number, value: string): void => {
    setFiles(prev => prev.map((f, j) => (j === i ? { ...f, title: value } : f)));
  };

  const pickSlot = (n: number): void => {
    if (busy) return;
    setSlot(n);
    setNp3SlotAuto(false);
    setResult(null);
  };

  /** 旧 deleteNp3Slot 1694–1706：删除指定槽位的 NP3 文件并刷新槽位表。 */
  const deleteNp3Slot = async (n: number): Promise<void> => {
    const folder = outputPath(targetStore.getState().folders.np3);
    if (!folder || busy) return;
    const r = await callApi('delete_cloud_np3_slot', [folder, n]);
    const rec = asRecord(r);
    if (rec && rec.ok) {
      const slots = rec && Array.isArray(rec.np3_slots) ? (rec.np3_slots as Np3SlotInfo[]) : [];
      setSlotsInfo(slots);
      setResult(null);
      if (targetStore.getState().np3SlotAuto) setSlot(firstFreeNp3Slot(slots));
    } else if (rec && rec.status === 'access') {
      setAccess(r);
    } else {
      setResult({ folder, written: [], errors: [msgOf(r)] });
    }
  };

  /** 旧 runNp3 1614–1651：从起始槽位依次写入，4 参数调用（无 precise）。 */
  const runNp3 = async (): Promise<void> => {
    const items = files.filter(f => !f.error);
    const folder = outputPath(targetStore.getState().folders.np3);
    if (busy || access || !items.length || !folder) return;
    if (slot + Math.max(1, items.length) - 1 > NP3_SLOTS) {
      setResult({ folder, written: [], errors: [t('np3_slot_range')] });
      return;
    }
    setBusy(true);
    cancelRef.current = false;
    setResult(null);
    const multi = items.length > 1;
    const written: string[] = [];
    const errors: string[] = [];
    let slots = slotsInfo;
    for (let i = 0; i < items.length && !cancelRef.current; i++) {
      const it = items[i];
      const cur = slot + i;
      if (multi) setProg({ cur: i, total: items.length, name: it.name });
      const r = await callApi('convert_cloud_np3', [it.path, folder, cur, it.title]);
      const rec = asRecord(r);
      if (rec && rec.ok) {
        written.push(`B${pad2(cur)} · ${(typeof rec.title === 'string' && rec.title) || it.title}`);
        // ok 回复携带最新槽位占用：刷新网格（旧 runNp3 1658），起步槽据此跳过刚写过的槽。
        if (Array.isArray(rec.np3_slots)) {
          slots = rec.np3_slots as Np3SlotInfo[];
          setSlotsInfo(slots);
        }
      } else {
        errors.push(`B${pad2(cur)}: ${msgOf(r)}`);
        if (rec && rec.status === 'access') {
          if (folder === outputPath(targetStore.getState().folders.np3)) setAccess(r);
          break;
        }
      }
    }
    setBusy(false);
    setProg(null);
    setResult({ folder, written, errors });
    if (written.length > 0) {
      setSlot(firstFreeNp3Slot(slots));
      setNp3SlotAuto(true);
    }
  };

  const count = files.filter(f => !f.error).length;
  const overflow = count > 0 && slot + Math.max(1, count) - 1 > NP3_SLOTS;
  const rangeStr = count > 1 ? `B${pad2(slot)}–B${pad2(slot + count - 1)}` : `B${pad2(slot)}`;
  const willOverwrite: string[] = [];
  if (count > 0 && !busy) {
    const end = Math.min(NP3_SLOTS, slot + Math.max(1, count) - 1);
    for (let i = slot; i <= end; i++) {
      const s = slotsInfo.find(x => x.slot === i);
      if (s && s.exists) willOverwrite.push(`B${pad2(i)}`);
    }
  }
  const goDisabled = busy || !!access || !count || !page.out || overflow;
  const local = !tgt.drives.some(d => d.path === page.out);
  const canDelete = has('delete_cloud_np3_slot');
  const slotCells = Array.from({ length: NP3_SLOTS }, (_v, k) => {
    const s = slotsInfo.find(x => x.slot === k + 1);
    return { slot: k + 1, exists: !!s?.exists, title: s?.title };
  });

  return (
    <div className="panel">
      <h2>{t('tab_np3')}</h2>

      {builtinNp3.length ? (
        <div>
          <h2>{t('np3_builtin')}</h2>
          <div className="muted">{t('np3_builtin_hint')}</div>
          <div className="lut-grid">
            {builtinNp3.map(p => {
              const i = files.findIndex(f => f.path === p.ref);
              return (
                <button
                  key={p.ref}
                  type="button"
                  title={`${p.en} · ${p.author}`}
                  className={i >= 0 ? 'lp on' : 'lp'}
                  disabled={busy || (i < 0 && count >= NP3_SLOTS)}
                  onClick={() => toggleBuiltin(p)}
                >
                  <div className="n">{lang === 'zh' ? p.zh : p.en}</div>
                  <div className="s">{lang === 'zh' ? p.tags_zh : p.tags_en}</div>
                  <div className="s">{p.author}</div>
                  {i >= 0 ? <span className="badge">{pad2(i + 1)}</span> : null}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}

      <h2>{t('np3_env_title')}</h2>
      <div className="faint">{t('np3_support')}</div>
      <div className="row">
        <button type="button" className="btn" disabled={busy} onClick={() => void pickNp3Files()}>{t('np3_pick')}</button>
        <button type="button" className="btn sm" disabled={busy || !files.length} onClick={clearFiles}>{t('np3_clear')}</button>
      </div>
      {files.length ? (
        <div>
          <div className="muted">{t('np3_files', { n: count })}</div>
          {files.map((f, i) => (
            <div key={`${f.path}-${i}`} className={f.error ? 'badc' : ''}>
              {f.error ? (
                t('np3_bad', { d: f.error })
              ) : (
                <>
                  <div className="n">{f.name}</div>
                  <div className="m">NP3 {f.version} · {f.base_name}{f.has_curve ? ' · 257pt' : ''}</div>
                  <input
                    className="in"
                    value={f.title}
                    maxLength={31}
                    placeholder={t('np3_title_ph')}
                    onChange={e => setTitleAt(i, e.target.value)}
                  />
                </>
              )}
              <button type="button" className="btn sm" disabled={busy} onClick={() => removeFile(i)}>{t('np3_remove')}</button>
            </div>
          ))}
        </div>
      ) : (
        <div className="muted">{t('np3_no_files')}</div>
      )}

      <div className="field">
        <div className="lbl">{t('np3_where')}</div>
        <TargetCard
          page="np3"
          drives={tgt.drives}
          out={page.out}
          onSelectDrive={v => {
            if (v !== '') {
              setCustomFolder('np3', v);
              checkNp3(true);
              return;
            }
            setCustomFolder('np3', tgt.outputs ? tgt.outputs.np3 || '' : '');
            checkNp3(false);
          }}
          onBrowse={() => {
            void (async () => {
              const p = await bridge.choose_folder(page.out);
              if (!p) return;
              setCustomFolder('np3', p);
              checkNp3(false);
            })();
          }}
          onCustomChange={v => { setCustomFolder('np3', v); checkNp3(false); }}
          busy={page.busy}
        />
        {tgt.drives.length === 0 ? <div className="faint mt">{t('no_card_tab')}</div> : null}
        {access ? <AccessCallout result={access} onRetry={() => checkNp3(true)} /> : null}
      </div>

      <div className="field">
        <div className="lbl">{t('np3_slot_hint')}</div>
        <div className="slots-grid" role="list">
          {slotCells.map(c => (
            <div
              key={c.slot}
              role="listitem"
              className={`slot-cell${c.exists ? ' filled' : ''}${slot === c.slot ? ' picked' : ''}`}
              aria-label={c.exists ? c.title || t('np3_delete_title') : t('np3_slot_hint')}
              title={c.exists ? c.title || t('np3_delete_title') : t('np3_slot_hint')}
              onClick={() => pickSlot(c.slot)}
            >
              <span className="slot-num">{`B${pad2(c.slot)}`}</span>
              <span className="slot-title">{c.exists ? c.title || '' : ''}</span>
              {c.exists && canDelete ? (
                <button
                  type="button"
                  className="slot-del"
                  title={t('np3_delete_title')}
                  onClick={e => { e.stopPropagation(); void deleteNp3Slot(c.slot); }}
                >
                  ×
                </button>
              ) : null}
            </div>
          ))}
        </div>
      </div>

      <div className="build-bar">
        {overflow ? (
          <span className="target-line badc">{t('np3_slot_range')}</span>
        ) : page.out ? (
          <span className={'target-line' + (willOverwrite.length ? ' warnc' : '')}>
            {t('to', { p: joinPath(page.out, `Z30/NP3/${rangeStr}.YF4`) })}
            {willOverwrite.length ? ` · ${t('np3_will_overwrite', { d: willOverwrite.join(', ') })}` : ''}
          </span>
        ) : (
          <span className="target-line" />
        )}
        <button type="button" className="btn" hidden={!(busy && count > 1)} onClick={() => { cancelRef.current = true; }}>
          {t('stop')}
        </button>
        <button type="button" className="go" disabled={goDisabled} onClick={() => void runNp3()}>
          {busy ? <><span className="spin" />{t('np3_converting')}</> : count > 1 ? t('np3_go_n', { n: count }) : t('np3_go')}
        </button>
      </div>

      {prog ? (
        <div className="mt">
          <div className="mono">{t('np3_batch', { cur: prog.cur + 1, total: prog.total, name: prog.name })}</div>
          <div className="progress"><i style={{ width: `${Math.round((prog.cur * 100) / prog.total)}%` }} /></div>
        </div>
      ) : null}

      {result ? (
        !result.written.length && result.errors.length ? (
          <div className="result bad">
            <h3>✗ {t('failed_t')}</h3>
            {result.errors.map((e, i) => <div key={i}>{e}</div>)}
          </div>
        ) : (
          <div className="result ok">
            <h3>
              <span className="okc">✓</span>
              {t('np3_done', { n: result.written.length })}
              <span className="sp" />
              <button type="button" className="btn sm" onClick={() => void bridge.open_folder(result.folder)}>{t('open')}</button>
            </h3>
            <ol>{tl(local ? 'next_np3_local' : 'next_np3').map((s, i) => <li key={i}>{s}</li>)}</ol>
            {result.errors.length ? <div className="badc">{result.errors.map((e, i) => <div key={i}>{e}</div>)}</div> : null}
            <details><summary>{t('details')}</summary>{result.written.join('\n')}</details>
          </div>
        )
      ) : null}
    </div>
  );
}
