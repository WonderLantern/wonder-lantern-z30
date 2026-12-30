// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* Port of the old page's canned backend (page.html mockApi), hung on the
   BuilderBridge shape, plus scenario flags for tests: #mock+overflow widens
   builtin_luts past the visible grid, #mock+access answers the access-pending
   reply macOS sends before storage-card confirmation, #mock+sound makes the
   shutter-sound example/save succeed and adds the half-press slot, #mock+ran puts a camera WL.LOG record
   on the card (install moment ③), #mock+done adds the patch on top (one-step
   patch-update state), #mock+badsrc fails the firmware check (download-entry
   screenshots), #mock+noloader keeps the card always reading as loader-less
   (moment-② continue is refused), #mock+np3fill pre-fills cloud slots B01/B02,
   #mock+np3files makes the file picker offer three canned .NP3 files,
   #mock+sndfill pre-fills three shutter-sound slots, #mock+samples bundles
   one sample photo (a flat blue picture) for the colour preview. The card's
   photo-LUT slot table is mutable: +ran / +done (and a successful loader
   build) put LUT01「Film」on the card and delete_lut_slot drops a slot, so
   the photo-LUT delete flow is drivable in the browser preview and e2e. */
import type { BuilderBridge } from '../bridge/api';
import type { ApiReply, CardInfo, Settings, VersionSel, VersionStatus } from '../bridge/types';

export interface Scenarios {
  mock: boolean;
  overflow: boolean;
  access: boolean;
  sound: boolean;
  sndfill: boolean;
  ran: boolean;
  done: boolean;
  badsrc: boolean;
  noloader: boolean;
  np3fill: boolean;
  np3files: boolean;
  samples: boolean;
}

/** Flags live as plain words in the hash or the query string. */
export function parseScenarios(hash: string, search: string): Scenarios {
  const all = hash + search;
  return {
    mock: /mock/.test(all),
    overflow: /overflow/.test(all),
    access: /access/.test(all),
    sound: /sound/.test(all),
    sndfill: /sndfill/.test(all),
    ran: /ran/.test(all),
    done: /done/.test(all),
    badsrc: /badsrc/.test(all),
    noloader: /noloader/.test(all),
    np3fill: /np3fill/.test(all),
    np3files: /np3files/.test(all),
    samples: /samples/.test(all),
  };
}

/** A flat blue 60x40 picture: nothing in the synthetic colour chart looks like it. */
const SAMPLE_URL = 'data:image/svg+xml,' + encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" width="60" height="40"><rect width="60" height="40" fill="#0000ff"/></svg>',
);

function bytesToB64(bytes: Uint8Array): string {
  let s = '';
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

function writeAscii(data: Uint8Array, offset: number, text: string): void {
  for (let i = 0; i < text.length; i++) data[offset + i] = text.charCodeAt(i);
}

/** 8 kHz mono 16-bit canonical WAV — 0.5 s of an 880 Hz test tone. */
function exampleWavB64(): string {
  const rate = 8000;
  const samples = 4000;
  const data = new Uint8Array(44 + samples * 2);
  const view = new DataView(data.buffer);
  writeAscii(data, 0, 'RIFF');
  view.setUint32(4, 36 + samples * 2, true);
  writeAscii(data, 8, 'WAVE');
  writeAscii(data, 12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeAscii(data, 36, 'data');
  view.setUint32(40, samples * 2, true);
  for (let i = 0; i < samples; i++) {
    view.setInt16(44 + i * 2, Math.round(12000 * Math.sin((2 * Math.PI * 880 * i) / rate)), true);
  }
  return bytesToB64(data);
}

const pad2 = (n: number): string => String(n).padStart(2, '0');

/** Preview in a plain browser (no Python): canned answers for every call. */
export function createMockApi(): BuilderBridge {
  const sc = parseScenarios(window.location.hash, window.location.search);
  const presets = ['full', 'liveview-dual', 'shutter-sound', 'm900', 'video-rot', 'aspect-profiles', 'photo-zebra', 'date-stamp', 'film-grain', 'photo-lut', 'gyro-evr'];
  const titles = { zh: { full: '全部功能', 'liveview-dual': '直方图＋水平仪', 'shutter-sound': '自定义快门声', m900: 'M 档 900 秒', 'video-rot': '视频自动方向', 'aspect-profiles': '多画幅', 'photo-zebra': '照片斑马纹', 'date-stamp': '日期水印', 'film-grain': '胶片颗粒', 'photo-lut': '照片 LUT', 'gyro-evr': '陀螺仪防抖' }, en: { full: 'Everything' } };
  const drives = [{ path: 'E:\\', name: 'E: (NIKON Z 30)', has_dcim: true, has_z30: true, has_loader_info: false, has_patch: false }];
  let settings: Settings = { mirror: 'auto', custom_prefix: '', advanced: false, language: 'auto', theme: 'auto', confirm_delete: true };
  // Card state machine for the three install moments: fresh (moment ①) by
  // default, WL-LOADER.JSON after a successful loader build (moment ②), and a
  // camera WL.LOG record with the +ran flag (moment ③).
  let loaderWritten = false;
  // Photo-LUT card state: the on-card LUT slot table the page reads through
  // inspect_card's lut_slots and mutates through delete_lut_slot and
  // move_lut_slot (sparse — only occupied slots are listed; the page only
  // consumes slot/exists/title). +ran/+done pre-fill LUT01 (the canned camera
  // WL.LOG content), a successful loader build pre-fills it too,
  // delete_lut_slot drops a slot, move_lut_slot swaps/moves entries.
  let lutSlots: { slot: number; exists: boolean; title: string }[] = [];
  if (sc.ran || sc.done) {
    lutSlots = [{ slot: 1, exists: true, title: 'Film' }];
  }
  // Cloud-color card state: the 16-slot NP3 table the page reads through
  // inspect_np3_slots and mutates through convert/delete (+np3fill pre-fills
  // B01/B02 so the "on card" state is visible without a write).
  const emptyNp3Slots = (): { slot: number; rel: string; exists: boolean; bytes: number; title: string; valid: boolean; isp_only: boolean }[] =>
    Array.from({ length: 16 }, (_, i) => ({ slot: i + 1, rel: `Z30/NP3/B${pad2(i + 1)}.YF4`, exists: false, bytes: 0, title: '', valid: false, isp_only: false }));
  let np3Slots = emptyNp3Slots();
  if (sc.np3fill) {
    np3Slots = np3Slots.map(s => {
      if (s.slot === 1) return { ...s, exists: true, bytes: 33, title: 'Warm Amber', valid: true };
      if (s.slot === 2) return { ...s, exists: true, bytes: 33, title: 'Cine Teal', valid: true };
      return s;
    });
  }
  const np3SlotsReply = (): { slot: number; rel: string; exists: boolean; bytes: number; title: string; valid: boolean; isp_only: boolean }[] =>
    np3Slots.map(s => ({ ...s }));
  // Shutter-sound card state: the slots the page reads through
  // inspect_sound_slots and mutates through save_sound (+sndfill pre-fills
  // the root shutter sound and slots 1/4 so the "on card" state is visible
  // without a write).
  const emptySoundSlots = (): { slot: string; exists: boolean; duration_ms?: number }[] =>
    ['root', '1', '2', '3', '4', ...(sc.sound ? ['half'] : [])].map(slot => ({ slot, exists: false }));
  let soundSlots = emptySoundSlots();
  if (sc.sndfill) {
    soundSlots = soundSlots.map(s => {
      if (s.slot === 'root') return { slot: s.slot, exists: true, duration_ms: 900 };
      if (s.slot === '1') return { slot: s.slot, exists: true, duration_ms: 1000 };
      if (s.slot === '4') return { slot: s.slot, exists: true, duration_ms: 600 };
      return s;
    });
  }
  const soundSlotsReply = (): { slot: string; exists: boolean; duration_ms?: number }[] =>
    soundSlots.map(s => ({ ...s }));
  const soundRel = (slot: string): string => (slot === 'root' ? 'SHUTTER.WAV' : `SHUTTER/${slot.toUpperCase()}.WAV`);
  const cardInfo = (): CardInfo => {
    // +noloader：无论加载器是否已生成，卡上始终读不到加载记录（时刻②点「继续」被拦下）。
    if (sc.noloader) {
      return { ok: true, status: 'missing', source: 'none', last_load_status: null, last_load_status_text: null, has_patch: false, lut_slots: [] };
    }
    // +done：相机已更新（WL.LOG）且卡上已有补丁 —— patch-update 一步直达态。
    if (sc.done) {
      return { ok: true, status: 'match', card_version: '2.2', expected_version: '2.2', source: 'WL.LOG', last_load_status: 1, last_load_status_text: 'loaded', has_patch: true, lut_slots: lutSlots.map(s => ({ ...s })) };
    }
    if (sc.ran) {
      return { ok: true, status: 'match', card_version: '2.2', expected_version: '2.2', source: 'WL.LOG', last_load_status: 1, last_load_status_text: 'loaded', has_patch: false, lut_slots: lutSlots.map(s => ({ ...s })) };
    }
    if (loaderWritten) {
      return { ok: true, status: 'match', card_version: '2.2', expected_version: '2.2', source: 'WL-LOADER.JSON', last_load_status: null, last_load_status_text: null, has_patch: true, lut_slots: lutSlots.map(s => ({ ...s })) };
    }
    return { ok: true, status: 'missing', source: 'none', last_load_status: null, last_load_status_text: null, has_patch: false, lut_slots: [] };
  };
  const builtinLuts = sc.overflow
    ? Array.from({ length: 20 }, (_, i) => ({ id: `ov${i + 1}`, zh: `溢出预设 ${i + 1}`, en: `Overflow LUT ${i + 1}`, title: `Overflow LUT ${i + 1}`, size: 33 }))
    : [{ id: 'a', zh: '电影质感', en: 'Film Look', title: 'Film Look', size: 33 }, { id: 'b', zh: '夜景', en: 'Night', title: 'Night', size: 33 }];
  // Cloud-color page creators' recipes (e2e: three stems → three camera names).
  const builtinNp3 = [
    { ref: 'builtin:warm-amber', zh: '暖琥珀', en: 'Warm Amber', title: 'Warm Amber', author: 'Creator A', tags_zh: '暖调 · 人像', tags_en: 'warm, portrait' },
    { ref: 'builtin:cine-teal', zh: '电影青橙', en: 'Cine Teal', title: 'Cine Teal', author: 'Creator B', tags_zh: '电影感 · 风景', tags_en: 'cinematic, landscape' },
    { ref: 'builtin:clean-skin', zh: '清透肤色', en: 'Clean Skin', title: 'Clean Skin', author: 'Creator C', tags_zh: '日常 · 人像', tags_en: 'everyday, portrait' },
  ];
  const vers = {
    online: true, error: '', mirror: '', checked_at: 0, stale: false,
    latest: { name: 'v0.7.0', sha: 'ffa4cc473d17553020dd17930937a44005e6b15a' },
    releases: [{ name: 'v0.7.0', sha: 'ffa4cc473d17553020dd17930937a44005e6b15a', cached: true }, { name: 'v0.6.0', sha: '811ee9e7617f3a7cb59dea5773b0cef4c71b6e8e' }, { name: 'v0.5.0', sha: 'b59543cca72f26b4ad714b2b715e66e63ec693b6' }],
    tags: [], branches: [{ name: 'main', sha: '81a3aff7a32514ef9b37913c1d019448e9c94a6f' }, { name: 'experimental', sha: 'd7bfb2dc60e3892d7b792d513c4ee6f6a4d3ef57' }], downloaded: [],
    builtin: { label: 'v0.7.0', is_latest: true },
  };
  let status: VersionStatus = { state: 'idle' };
  const accessReply = (detail: string): ApiReply => ({ ok: false, status: 'access', key: 'card_access', detail, lut_slots: [], np3_slots: [] });
  const backend: Record<string, (...args: unknown[]) => ApiReply> = {
    initial: () => ({ presets, full: presets.slice(1), titles, labels: { zh: { full: '包含全部稳定功能' }, en: {} }, source: 'C:/WL/Z_30_0120.bin', drives, outputs: { patch: 'C:/WL/output/card', loader: 'C:/WL/output/card', lut: 'C:/WL/output/lut', sound: 'C:/WL/output/sound', np3: 'C:/WL/output/np3' }, builtin_luts: builtinLuts, builtin_np3: builtinNp3, mods: [],
      ...(sc.sound ? { half_sound_path: soundRel('half') } : {}),
    }),
    check_source: () => (sc.badsrc ? 'bad' : 'ok'),
    list_drives: () => drives,
    inspect_card: f => (sc.access ? accessReply(String(f)) : f === 'E:\\' ? cardInfo() : { ok: false, status: 'missing', source: 'none', lut_slots: [] }),
    build: m => {
      if (m === 'loader') {
        loaderWritten = true;
        lutSlots = [{ slot: 1, exists: true, title: 'Film' }];
      }
      return { ok: true, folder: 'E:\\', files: [m === 'loader' ? 'E:\\EG209020.BIN' : 'E:\\Z30\\WL.PATCH'], resident_id: '0xf9eb127c', patch_bytes: 409864 };
    },
    example_sound: () => (sc.sound ? { ok: true, name: '示例 1.wav', data_b64: exampleWavB64() } : { ok: false }),
    save_sound: (...args) => {
      if (!sc.sound) return { ok: false, key: 'sound_failed', detail: 'preview' };
      const slot = String(args[1] ?? '');
      const rel = soundRel(slot);
      soundSlots = soundSlots.map(s => (s.slot === slot ? { slot: s.slot, exists: true, duration_ms: 500 } : s));
      return { ok: true, folder: String(args[0] ?? ''), file: rel, rel, bytes: 8044, samples: 4000, duration_ms: 500 };
    },
    inspect_sound_slots: f => (f
      ? { ok: true, folder: String(f), sound_slots: soundSlotsReply() }
      : { ok: false, sound_slots: [] }),
    read_sound: (...args) => {
      const slot = String(args[1] ?? '');
      const info = soundSlots.find(s => s.slot === slot);
      if (!info?.exists) return { ok: false, key: 'sound_missing' };
      return { ok: true, folder: String(args[0] ?? ''), rel: soundRel(slot), duration_ms: info.duration_ms, data_b64: exampleWavB64() };
    },
    // A 2^3 grid: warm, slightly faded.
    preview_lut: () => {
      const warm = [255, 240, 205];
      const dark = [30, 20, 25];
      const grid = Uint8Array.from({ length: 24 }, (_, i) => ((((i / 3) | 0) >> (i % 3)) & 1 ? warm[i % 3] : dark[i % 3]) ?? 0);
      return { ok: true, size: 2, grid_b64: bytesToB64(grid) };
    },
    convert_builtin_lut: () => ({ ok: false, key: 'lut_failed', detail: 'preview' }),
    inspect_np3_file: p => {
      const name = String(p).split(/[\\/]/).pop() ?? '';
      return { ok: true, path: p, name, stem: name.replace(/\.[^.]*$/, ''), version: '0310', base_name: 'Flexible (Standard)', monochrome: false, has_curve: true };
    },
    inspect_np3_slots: f => (sc.access
      ? accessReply(String(f))
      : { ok: true, folder: String(f ?? 'E:\\'), np3_slots: np3SlotsReply() }),
    convert_cloud_np3: (...args) => {
      const slot = Number(args[2]);
      const title = String(args[3] ?? '');
      if (slot >= 1 && slot <= 16) {
        np3Slots = np3Slots.map(s => (s.slot === slot ? { ...s, exists: true, bytes: 33, title, valid: true } : s));
      }
      return { ok: true, title, np3_slots: np3SlotsReply() };
    },
    delete_cloud_np3_slot: (...args) => {
      const slot = Number(args[1]);
      if (slot >= 1 && slot <= 16) {
        np3Slots = np3Slots.map(s => (s.slot === slot ? { ...s, exists: false, bytes: 0, title: '', valid: false } : s));
      }
      return { ok: true, np3_slots: np3SlotsReply() };
    },
    delete_lut_slot: (...args) => {
      const slot = Number(args[1]);
      lutSlots = lutSlots.filter(s => s.slot !== slot);
      return { ok: true, lut_slots: lutSlots.map(s => ({ ...s })) };
    },
    move_lut_slot: (...args) => {
      const src = Number(args[1]);
      const dst = Number(args[2]);
      const a = lutSlots.find(s => s.slot === src);
      const b = lutSlots.find(s => s.slot === dst);
      if (a) {
        lutSlots = [...lutSlots.filter(s => s !== a && s !== b), { ...a, slot: dst }, ...(b ? [{ ...b, slot: src }] : [])];
      }
      return { ok: true, swapped: !!b, lut_slots: lutSlots.map(s => ({ ...s })) };
    },
    move_cloud_np3_slot: (...args) => {
      const src = Number(args[1]);
      const dst = Number(args[2]);
      const a = np3Slots.find(s => s.slot === src);
      const b = np3Slots.find(s => s.slot === dst);
      if (a) {
        np3Slots = np3Slots.map(s => (s.slot === dst ? { ...a, slot: dst }
          : s.slot === src && b ? { ...b, slot: src }
            : s.slot === src ? { ...s, exists: false, bytes: 0, title: '', valid: false } : s));
      }
      // NP3 表是 16 条满表（空槽也有记录），互换与否要看 exists——真机回复
      // swapped = 目标槽有文件才真（gui._move_slot），移到空槽是 false。
      return { ok: true, swapped: !!(b && b.exists), np3_slots: np3SlotsReply() };
    },
  };
  return {
    boot: async () => ({
      language: settings.language === 'zh' || settings.language === 'en' ? settings.language : 'zh',
      builder: 'preview', code: 'preview', settings, frozen: false,
      mirrors: [{ id: 'ghfast', name: 'ghfast.top' }, { id: 'ghproxy', name: 'gh-proxy.com' }, { id: 'direct', name: 'GitHub' }],
      selection: null,
    }),
    versions: async () => vers,
    select_version: (sel: VersionSel) => {
      status = { state: 'downloading', sel, done: 0, total: 12900000, mirror: 'ghfast' };
      const tick = (): void => {
        status = { ...status, done: (status.done ?? 0) + 2500000 };
        if ((status.done ?? 0) >= 12900000) status = { state: 'ready', sel, methods: Object.keys(backend).concat(['convert_lut', 'inspect_cube']) };
        else setTimeout(tick, 200);
      };
      setTimeout(tick, 200);
      return Promise.resolve({ ok: true });
    },
    speed_state: async () => ({ running: false, best: 'ghproxy', rows: { ghfast: { state: 'ok', rate: 2.1e6 }, ghproxy: { state: 'ok', rate: 5.2e6 }, direct: { state: 'down' } } }),
    speed_test: async () => ({ running: false, best: '', rows: {} }),
    version_status: async () => status,
    cancel_download: async () => true,
    commits: async () => ({ ok: true, commits: [{ sha: '833b10f0000000000000000000000000000000ab', title: 'Core API v8', date: '2026-12-08' }] }),
    call: async (m, args) => {
      const fn = backend[m];
      return fn ? fn(...(args ?? [])) : { ok: false, key: 'failed', detail: 'preview' };
    },
    save_settings: async u => {
      settings = { ...settings, ...u };
      return settings;
    },
    choose_source: async () => null,
    // 预览模式的「系统文件夹对话框」：固定返回带尾空格的尼康卷名，让
    // 「选择文件夹…」在浏览器里也真实改目标，并验证卷名逐字保留语义。
    choose_folder: async () => '/Volumes/NIKON Z 30 ',
    choose_cube: async () => null,
    choose_np3: async () => (sc.np3files ? ['C:/n/Warm_Amber.NP3', 'C:/n/Cinematic_Teal.NP3', 'C:/n/Clean_Skin.NP3'] : []),
    sample_images: async () => (sc.samples ? [{ id: 'blue', url: SAMPLE_URL }] : []),
    open_folder: async () => true,
    open_url: async () => true,
    builder_update: async () => ({ ok: true, newer: false }),
    shutdown: async () => undefined,
  };
}
