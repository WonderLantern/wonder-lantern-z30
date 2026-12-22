// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// Editor-side type declarations for the two builder API layers. Nothing compiles or
// ships this file; it exists so work on page.html gets completion and checks in
// editors that pick up tsconfig.json. Keep it in sync by hand with:
//   - window side:  wl_builder/app.py       (class Api)
//   - version side: z30_extensions/gui.py   (class Api)
//   - transport:    wl_builder/worker.py    (METHODS)
//
// The page talks to window.pywebview.api (layer 1). Version-side methods (layer 2)
// travel through Api.call(method, args): the worker subprocess forwards {method, args}
// to z30_extensions.gui.Api and answers {id, ok, result|error}. Older downloaded
// backends drop trailing arguments (worker.fit_args), so a call may pass fewer
// arguments than the signature has. A backend whose min_builder exceeds
// wl_builder.PROTOCOL refuses to load; version_status() then reports key
// 'need_new_builder'. page.html's inline script is not type-checked by default:
// treat this file as the contract reference, and as types for separate .js/.ts files.

type VersionMethod =
  | 'initial' | 'check_source' | 'resolve' | 'patch_folder' | 'next_kit'
  | 'folder_state' | 'list_drives' | 'inspect_card' | 'build' | 'inspect_cube'
  | 'cloud_np3_env' | 'download_hald_nef' | 'inspect_np3_file' | 'inspect_np3_slots'
  | 'convert_cloud_np3' | 'delete_cloud_np3_slot' | 'convert_lut' | 'convert_builtin_lut'
  | 'example_sound' | 'save_sound';

// ---------------------------------------------------------------- shared shapes

interface Settings {
  mirror: string;
  custom_prefix: string;
  advanced: boolean;
  last_mirror: string;
  np3_nx_dir: string;
  np3_hald_path: string;
}

interface VersionSel {
  kind: 'release' | 'tag' | 'branch' | 'commit' | 'builtin' | 'local';
  name?: string;
  sha?: string;
  path?: string;
}

interface Commit {
  sha: string;
  title: string;   // first line of the commit message, at most 120 chars
  date: string;    // YYYY-MM-DD
  cached?: boolean;
}

interface RefItem {
  name: string;
  sha: string;
  cached?: boolean;
  [key: string]: unknown;
}

// ---------------------------------------------------------------- layer 1 (app.py)

interface BootInfo {
  language: 'zh' | 'en';
  builder: string;
  code: string;              // '' when the program runs from source
  settings: Settings;
  frozen: boolean;
  mirrors: { id: string; name: string }[];
  selection: VersionSel | null;
}

interface VersionsInfo {
  online: boolean;
  error: string;
  mirror: string;
  checked_at: number;
  stale: boolean;
  latest: RefItem | null;
  releases: RefItem[];
  tags: RefItem[];
  branches: RefItem[];
  downloaded: { label?: string; sha: string; [key: string]: unknown }[];
  builtin: { label: string; is_latest: boolean };
}

interface VersionStatus {
  state: 'idle' | 'starting' | 'downloading' | 'ready' | 'error';
  sel?: VersionSel;
  done?: number;
  total?: number;
  mirror?: string;
  methods?: string[];
  label?: string;
  key?: 'need_new_builder' | 'load_failed';
  error?: string;
}

interface BuilderUpdate {
  ok: boolean;
  current: string;
  latest?: string;
  newer?: boolean;
  url?: string;
  mirror_url?: string;
  error?: string;
}

// ---------------------------------------------------------------- layer 2 shapes

interface InitialInfo {
  language: 'zh' | 'en';
  presets: string[];        // preset names offered by this backend
  full: string[];            // names of the features in the full build
  titles: Record<string, string>;
  labels: { zh: Record<string, string>; en: Record<string, string> };
  source: string;
  outputs: { loader: string; patch: string; sound: string; lut: string };
  drives: unknown[];
  builtin_luts: Record<string, unknown>[];
  lut_precise: boolean;
  version: string;
  mods: { id: string; [key: string]: unknown }[];
}

interface CardInfo {
  ok: boolean;
  status?: string;
  lut_slots?: unknown;
  [key: string]: unknown;  // loader state carries its own fields when status != ok
}

interface BuildOk {
  ok: true;
  kind: string;          // 'loader' | 'patch'
  folder: string;
  files: string[];
  sha256: string;
  resident_id: string;
  patch: string;
  patch_bytes: number;
  pat: string;           // '' unless the kit is FAT32-compatible
  fat32_compat: boolean;
  filesystem: string;
  mods: string[];        // mod file names written (patch mode)
  restore: unknown[];
  resident_from?: unknown;
}

interface BuildFail {
  ok: false;
  key: 'need_folder' | 'need_source' | 'need_preset' | 'kit_exists' | 'busy'
     | 'half_resident' | 'loader_mismatch' | 'failed';
  detail?: string;
}

interface ConvertLutOk {
  ok: true;
  folder: string;
  file: string;
  rel: string;
  slot: number;
  source_size: number;
  bytes: number;
  isp_only: boolean;     // 1 KiB Direct-ISP mode (.np3 source)
  sha256: string;
  is_bw: boolean;
  np3: unknown;           // NP3 details when the source was .np3
  lut_slots: unknown;
}

interface ConvertBuiltinLutOk {
  ok: true;
  preset_id: string;
  title: string;
  folder: string;
  file: string;
  rel: string;
  slot: number;
  source_size: number;
  bytes: number;
  sha256: string;
  is_bw: boolean;
  lut_slots: unknown;
}

interface LutFail {
  ok: false;
  key: 'lut_need_cube' | 'need_folder' | 'lut_failed' | 'lut_exists' | 'busy';
  detail?: string;
}

interface Np3SlotsInfo {
  ok: boolean;
  np3_slots?: unknown;
  [key: string]: unknown;
}

// Methods the page calls through window.pywebview.api; each runs on its own thread.
interface BuilderApi {
  boot(): Promise<BootInfo>;
  save_settings(updates: Partial<Settings> & { language?: 'zh' | 'en' }): Promise<Settings>;
  versions(refresh?: boolean): Promise<VersionsInfo>;
  commits(branch?: string): Promise<{ ok: boolean; commits: Commit[]; mirror?: string; error?: string }>;
  select_version(sel: VersionSel): Promise<{ ok: boolean; key?: string }>;
  cancel_download(): Promise<boolean>;
  version_status(): Promise<VersionStatus>;

  // Layer 2 forwarding. Overloads pin the positional arrays for the methods the page
  // calls in a fixed argument order; everything else takes the fallback below.
  // Older backends may drop trailing arguments (worker.fit_args).
  call(method: 'initial', args?: []): Promise<InitialInfo>;
  call(method: 'folder_state', args: [folder: string]): Promise<'both' | 'none' | 'partial'>;
  call(method: 'build', args: [mode: string, source: string, states: unknown, output: string,
                               overwrite?: boolean, check_loader?: boolean, mods?: string[]]):
    Promise<BuildOk | BuildFail>;
  call(method: 'convert_lut', args: [cube_path: string, folder: string, slot: number,
                                     title?: string, overwrite?: boolean, precise?: boolean]):
    Promise<ConvertLutOk | LutFail>;
  call(method: 'convert_builtin_lut', args: [preset_id: string, folder: string, slot: number,
                                             title?: string, overwrite?: boolean, precise?: boolean]):
    Promise<ConvertBuiltinLutOk | LutFail>;
  call(method: VersionMethod, args?: unknown[], request_access?: boolean):
    Promise<Record<string, unknown> | unknown[] | string>;

  choose_source(): Promise<string | null>;
  choose_folder(current?: string): Promise<string | null>;
  choose_cube(): Promise<string | null>;
  choose_np3(): Promise<string[]>;
  choose_hald_nef(): Promise<string | null>;
  choose_nx_dir(current?: string): Promise<string | null>;
  open_folder(folder: string): Promise<boolean>;
  open_url(url: string): Promise<boolean>;
  builder_update(): Promise<BuilderUpdate>;
  shutdown(): Promise<void>;
}

interface Window {
  pywebview?: { api: BuilderApi };
}

// Remaining version-side methods, loosely noted — see gui.py for exact details:
//   check_source(path) -> status string ('ok' | 'empty' | 'missing' | ...)
//   resolve(states) -> {ok, presets, features} | {ok: false, error}
//   patch_folder() -> string; next_kit(folder) -> string
//   list_drives() -> unknown[]; inspect_card(folder, source?, include_luts?) -> CardInfo
//   inspect_cube(path) -> {ok, kind: 'np3' | 'cube', ...} | {ok: false, error}
//   cloud_np3_env / download_hald_nef / inspect_np3_file / inspect_np3_slots /
//     convert_cloud_np3 / delete_cloud_np3_slot -> {ok, ...} dicts (Np3SlotsInfo shape)
//   example_sound(slot) -> {ok, ...} with the example WAV as base64
//   save_sound(folder, slot, pcm_b64, overwrite?) -> {ok, ...}
