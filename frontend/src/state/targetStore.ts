// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* Shared target/drive/card state, ported from the old page's
   selectTarget/inspectTarget/pollDrives (page.html 916–995, boot2 713–722).
   One shared card per active page: the inspect target follows the page's
   own semantics (build target vs lut/np3/sound folder). */
import { callApi, has } from '../bridge/api';
import type { ApiReply, CardInfo, DriveInfo, Outputs } from '../bridge/types';
import { appStore } from './appStore';
import { useStoreValue, type Store, createStore } from './store';
import { cardStatusOf, outputPath, type OverrideChoice } from './target';

export type Page = 'build' | 'lut' | 'sound' | 'np3';

/** Firmware source check states (old S.srcState). */
export type SrcState = 'empty' | 'wait' | 'ok' | 'bad' | 'missing';

export interface TargetState {
  page: Page;
  mode: 'drive' | 'local' | null;
  path: string;
  folders: { lut: string; sound: string; np3: string };
  card: CardInfo | null;
  cardBusy: boolean;
  override: OverrideChoice;
  lutSlotAuto: boolean;
  np3SlotAuto: boolean;
  drives: DriveInfo[];
  outputs: Outputs | null;
  source: string;
  srcState: SrcState;
  versionReady: boolean;
  /** 驱动器集每次实际变化的计数：页面据此补跑槽位检查（旧 pollDrives 每次变化都重查）。 */
  drivesEpoch: number;
  /** LUT/NP3 写入进行中（旧页全局 lutBusy/np3Busy）：轮询的 untouched 判定据此不自动换卡。 */
  lutBusy: boolean;
  np3Busy: boolean;
}

export function initialTargetState(): TargetState {
  return {
    page: 'build',
    mode: null,
    path: '',
    folders: { lut: '', sound: '', np3: '' },
    card: null,
    cardBusy: false,
    override: null,
    lutSlotAuto: true,
    np3SlotAuto: true,
    drives: [],
    outputs: null,
    source: '',
    srcState: 'empty',
    versionReady: false,
    drivesEpoch: 0,
    lutBusy: false,
    np3Busy: false,
  };
}

export const targetStore: Store<TargetState> = createStore(initialTargetState());

function update(patch: Partial<TargetState>): void {
  targetStore.setState(prev => ({ ...prev, ...patch }));
}

/** The folder this page inspects: build uses the chosen target, the other
 *  pages their own output folder. */
function pageTarget(page: Page, st: TargetState): string {
  if (page === 'build') return st.mode === 'drive' ? st.path : st.mode === 'local' ? outputPath(st.path) : '';
  if (page === 'lut') return outputPath(st.folders.lut);
  if (page === 'sound') return outputPath(st.folders.sound);
  return outputPath(st.folders.np3);
}

/** initial() landing: drives, local output defaults, firmware source, and the
 *  boot auto-select (a drive with loader info, else the only one) — the old
 *  boot2 target block. */
export function applyInitial(info: { drives?: DriveInfo[]; outputs?: Outputs; source?: string }): void {
  const st = targetStore.getState();
  const drives = info.drives ?? [];
  const outputs: Outputs = { patch: '', loader: '', lut: '', sound: '', np3: '', ...(info.outputs ?? {}) };
  if (st.mode) {
    update({ drives, outputs, source: st.source || info.source || '' });
    return;
  }
  const card = drives.find(d => d.has_loader_info) ?? (drives.length === 1 ? drives[0] : null);
  if (card) {
    update({
      drives, outputs, source: st.source || info.source || '',
      mode: 'drive', path: card.path, folders: { lut: card.path, sound: card.path, np3: card.path },
      lutSlotAuto: true, np3SlotAuto: true,
    });
    return;
  }
  // Without a card the per-page folders keep whatever the user had typed and
  // fall back to the local defaults (old onVersionReady keeps non-empty values).
  update({
    drives, outputs, source: st.source || info.source || '',
    folders: {
      lut: st.folders.lut || outputs.lut,
      sound: st.folders.sound || outputs.sound,
      np3: st.folders.np3 || outputs.np3,
    },
  });
}

export function setFirmwareSource(value: string, state: SrcState): void {
  update({ source: value, srcState: state });
}

/** Firmware source check (old checkSource): trims, then asks the worker; a
 *  newer value typed meanwhile wins over a stale reply. */
export async function checkSource(value?: string): Promise<void> {
  const st0 = targetStore.getState();
  const val = (value ?? st0.source).trim();
  update({ source: val, srcState: val ? 'wait' : 'empty' });
  if (!val) return;
  const r = await callApi('check_source', [val]);
  if (targetStore.getState().source !== val) return;
  const state: SrcState = typeof r === 'string' && ['ok', 'missing', 'bad'].includes(r) ? (r as SrcState) : 'missing';
  update({ srcState: state });
  if (state === 'ok' && targetStore.getState().mode) void inspectTarget();
}

export function setVersionReady(ready: boolean): void {
  update({ versionReady: ready });
}

export function setOverride(choice: OverrideChoice): void {
  update({ override: choice });
}

/** Build-page target selection: syncs all three page folders like the old
 *  selectTarget('drive'). Per-page drive selects go through setCustomFolder.
 *  requestAccess asks macOS for card access during the inspect. */
export function selectDrive(path: string, requestAccess = false): void {
  update({
    mode: 'drive', path, folders: { lut: path, sound: path, np3: path },
    lutSlotAuto: true, np3SlotAuto: true, card: null, override: null,
  });
  // The old selectTarget also dropped the finished result and the pinned step.
  appStore.setState(s => ({ ...s, result: null, opened: null }));
  void inspectTarget(requestAccess);
}

export function setCustomFolder(page: Page, value: string): void {
  const st = targetStore.getState();
  if (page === 'build') update({ mode: 'local', path: value });
  else if (page === 'lut') update({ folders: { ...st.folders, lut: value }, lutSlotAuto: true });
  else if (page === 'np3') update({ folders: { ...st.folders, np3: value }, np3SlotAuto: true });
  else update({ folders: { ...st.folders, sound: value } });
}

/** LUT 页手动点选起始槽位后关闭自动跟随；写完后恢复自动。 */
export function setLutSlotAuto(on: boolean): void {
  update({ lutSlotAuto: on });
}

/** 云创色彩页手动点选起始槽位后关闭自动跟随；写完后恢复自动。 */
export function setNp3SlotAuto(on: boolean): void {
  update({ np3SlotAuto: on });
}

/** LUT/NP3 写入忙旗标同步进共享 store（旧页全局 lutBusy/np3Busy）：App 的
    轮询 untouched 判定据此在写入进行中不自动切换目标。 */
export function setPageBusy(page: 'lut' | 'np3', busy: boolean): void {
  update(page === 'lut' ? { lutBusy: busy } : { np3Busy: busy });
}

/** Page entry (the old switchTab): the shared card re-inspects for the page's
 *  own semantics; the sound page has no card inspection. */
export function setActivePage(page: Page): void {
  if (targetStore.getState().page === page) return;
  update({ page });
  if (page === 'build' || page === 'lut') void inspectTarget();
  else if (page === 'np3' && outputPath(targetStore.getState().folders.np3)) void inspectTarget();
}

let inspectTicket = 0;

export async function inspectTarget(requestAccess = false): Promise<void> {
  const st0 = targetStore.getState();
  const page = st0.page;
  // 声音页没有共享卡检查语义：完全无操作，连 cardBusy 也不碰（旧页同款）。
  if (page === 'sound') return;
  const folder = pageTarget(page, st0);
  const ticket = ++inspectTicket;
  if (!folder) {
    update({ card: null, cardBusy: false });
    return;
  }
  update({ cardBusy: true });
  let ci: ApiReply = { ok: false, status: 'unknown' };
  if (page === 'build') {
    if (has('inspect_card')) ci = await callApi('inspect_card', [folder, st0.srcState === 'ok' ? st0.source : '', false], requestAccess);
    else if (has('folder_state')) ci = { ok: true, status: 'legacy' };
  } else if (page === 'lut') {
    if (has('inspect_card')) ci = await callApi('inspect_card', [folder, '', true], requestAccess);
  } else if (page === 'np3') {
    if (has('inspect_np3_slots') && st0.versionReady) ci = await callApi('inspect_np3_slots', [folder], requestAccess);
  }
  const st1 = targetStore.getState();
  if (ticket !== inspectTicket || pageTarget(page, st1) !== folder) return;
  const card = ci && typeof ci === 'object' && !Array.isArray(ci) && !ci._error
    ? (ci as unknown as CardInfo)
    : ({ ok: false, status: 'unknown' } as CardInfo);
  update({ card, cardBusy: false });
}

export interface PollOptions {
  /** Act only when true — version ready and no job running (old pollDrives gate). */
  gate?: () => boolean;
  /** Folders at local defaults and no lut/np3 job busy — gates the auto-select
   *  of a freshly inserted card on non-build pages. */
  isUntouched?: () => boolean;
}

let lastDrivesKey = '';

/** 2.5 s drive poll; returns a stop function for unmount (old pollDrives). */
export function startPollDrives(opts: PollOptions = {}): () => void {
  let stopped = false;
  const tick = async (): Promise<void> => {
    if (stopped) return;
    if ((!opts.gate || opts.gate()) && has('list_drives')) {
      const d = await callApi('list_drives');
      if (!stopped && Array.isArray(d)) {
        const key = JSON.stringify(d);
        if (key !== lastDrivesKey) {
          lastDrivesKey = key;
          applyDriveChanges(d as DriveInfo[], opts);
        }
      }
    }
    if (!stopped) setTimeout(() => { void tick(); }, 2500);
  };
  void tick();
  return () => { stopped = true; };
}

function applyDriveChanges(d: DriveInfo[], opts: PollOptions): void {
  const st = targetStore.getState();
  const before = st.drives.map(x => x.path);
  const gone = before.filter(p => !d.some(y => y.path === p));
  const fresh = d.find(y => !before.includes(y.path));
  // 仅在驱动器集实际变化时进入（lastDrivesKey 门控），此处计数即变化次数。
  let next: TargetState = { ...st, drives: d, drivesEpoch: st.drivesEpoch + 1 };
  if (next.mode === 'drive' && !d.some(y => y.path === next.path)) {
    next = { ...next, mode: null, path: '', card: null, cardBusy: false };
    inspectTicket++;
  }
  let folders = next.folders;
  const outputs = next.outputs;
  for (const kind of ['lut', 'sound', 'np3'] as const) {
    if (outputs && gone.includes(outputPath(folders[kind]))) {
      folders = { ...folders, [kind]: outputs[kind] };
    }
  }
  next = { ...next, folders };
  if (gone.length) next = { ...next, lutSlotAuto: true, np3SlotAuto: true };
  targetStore.setState(() => next);
  if (fresh && !next.mode && (next.page === 'build' || (opts.isUntouched?.() ?? true))) {
    selectDrive(fresh.path);
  }
}

export interface TargetPage {
  out: string;
  card: CardInfo | null;
  cardStatus: ReturnType<typeof cardStatusOf>;
  busy: boolean;
  selectDrive: (path: string) => void;
  setCustomFolder: (page: Page, value: string) => void;
  inspect: (requestAccess?: boolean) => Promise<void>;
}

export function useTargetPage(page: Page): TargetPage {
  const state = useStoreValue(targetStore, s => s);
  // 页面挂载即翻页的逻辑已移除：构建页/LUT 页常驻隐藏挂载，翻页只由
  // App 的 selectTab 调 setActivePage，避免启动时共享页被隐藏页顶掉。
  return {
    out: pageTarget(page, state),
    card: state.card,
    cardStatus: cardStatusOf(state.card),
    busy: state.cardBusy,
    selectDrive,
    setCustomFolder,
    inspect: inspectTarget,
  };
}
