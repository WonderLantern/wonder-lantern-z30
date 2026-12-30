// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* API shapes, transcribed from src/wl_builder/app.py (the live backend).
   api.d.ts was stale — do not copy np3_nx_dir / np3_hald_path / choose_hald_nef /
   choose_nx_dir (methods that no longer exist); speed_state / speed_test /
   sample_images are added. */

export type Lang = 'zh' | 'en';

export interface DriveInfo {
  path: string;
  name: string;
  has_dcim: boolean;
  has_z30: boolean;
  has_loader_info: boolean;
  has_patch: boolean;
}

export interface BuiltinLut {
  id: string;
  zh: string;
  en: string;
  title: string;
  size: number;
}

export interface Outputs {
  patch: string;
  loader: string;
  lut: string;
  sound: string;
  np3: string;
}

export interface Settings {
  mirror: string;
  custom_prefix: string;
  advanced: boolean;
  /** Persisted UI language choice; 'auto' follows the system language. */
  language: 'auto' | 'zh' | 'en';
  /** Persisted theme choice; 'auto' follows the system preference. */
  theme: 'auto' | 'light' | 'dark';
  /** Ask before deleting a slot on the card; the backend always sends it, a missing key reads as true. */
  confirm_delete: boolean;
}

export interface BuildOk {
  ok: true;
  job: 'patch' | 'loader';
  files?: string[];
  resident_id?: string;
  sha256?: string;
  patch_bytes?: number;
  mods?: string[];
  folder?: string;
  fat32_compat?: boolean;
}

export interface BuildFail {
  ok: false;
  job: 'patch' | 'loader';
  key?: string;
  detail?: string;
  error?: string;
}

export type BuildResult = BuildOk | BuildFail;

export interface FeatureMod {
  id: string;
  title: string;
  file: string;
}

/** Feature metadata of the selected version (initial() reply extras). */
export interface FeatureInfo {
  presets: string[];
  full: string[];
  titles: Partial<Record<Lang, Record<string, string>>>;
  labels?: Partial<Record<Lang, Record<string, string>>>;
  mods: FeatureMod[];
  lut_precise?: boolean;
  half_sound_path?: string;
  builtin_np3?: BuiltinNp3[];
}

export type MirrorSpeedRowState = 'check' | 'wait' | 'speed' | 'ok' | 'slow' | 'down';

export interface MirrorSpeedRow {
  state: MirrorSpeedRowState;
  rate?: number;
  first?: number;
}

/** Reply of speed_state/speed_test (repo.SpeedTest.state). */
export interface SpeedState {
  running: boolean;
  everything: boolean;
  best: string;
  rows: Record<string, MirrorSpeedRow>;
}

export interface MirrorInfo {
  id: string;
  name: string;
}

export type VersionKind = 'release' | 'tag' | 'branch' | 'commit' | 'builtin' | 'local';

export interface VersionSel {
  kind: VersionKind;
  name?: string;
  sha?: string;
  path?: string;
}

export interface BootInfo {
  language: Lang;
  builder: string;
  code: string;
  settings: Settings;
  frozen: boolean;
  mirrors: MirrorInfo[];
  selection: VersionSel | null;
}

export interface RefItem {
  name: string;
  sha: string;
  cached?: boolean;
}

export interface DownloadedItem {
  sha: string;
  label?: string;
  cached?: boolean;
}

export interface VersionsInfo {
  online: boolean;
  error: string;
  mirror: string;
  checked_at: number;
  stale: boolean;
  latest: RefItem | null;
  releases: RefItem[];
  tags: RefItem[];
  branches: RefItem[];
  downloaded: DownloadedItem[];
  builtin: { label: string; is_latest: boolean };
}

export interface CommitItem {
  sha: string;
  title?: string;
  date?: string;
  cached?: boolean;
}

export interface CommitsResult {
  ok: boolean;
  commits: CommitItem[];
  mirror?: string;
  error?: string;
}

export type VersionState = 'idle' | 'starting' | 'downloading' | 'ready' | 'error';

export interface VersionStatus {
  state: VersionState;
  sel?: VersionSel;
  done?: number;
  total?: number;
  mirror?: string;
  key?: string;
  error?: string;
  methods?: string[];
  label?: string;
}

export interface LutSlot {
  slot: number;
  exists: boolean;
  title?: string;
  bytes?: number;
}

export interface Np3SlotInfo {
  slot: number;
  exists: boolean;
  title?: string;
  bytes?: number;
}

/** Built-in cloud-color recipe (builtin_np3.list_presets(); ref is the path
 *  the page passes back for conversion). */
export interface BuiltinNp3 {
  ref: string;
  id?: string;
  zh: string;
  en: string;
  title: string;
  author: string;
  tags_zh: string;
  tags_en: string;
}

/** Reply of inspect_card; an access-pending reply is
 *  {ok:false, status:'access', key:'card_access', detail} (macos.py). */
export interface CardInfo {
  ok: boolean;
  status?: string;
  card_version?: string;
  expected_version?: string;
  /** Resident ids when the card predates versioned loaders. */
  card_resident_id?: string;
  expected_resident_id?: string;
  /** Where the loader record came from: 'none', 'WL-LOADER.JSON' (written by the
   * program), 'WL.LOG' (written by the camera when it ran) or a legacy variant. */
  source?: string;
  /** Last WL.LOG status code and its text; null when the camera never ran. */
  last_load_status?: number | null;
  last_load_status_text?: string | null;
  has_patch?: boolean;
  lut_slots?: LutSlot[];
  np3_slots?: Np3SlotInfo[];
  /** PAT file sync state on FAT32 cards (old fat32_pat_sync). */
  fat32_pat_sync?: 'missing' | 'mismatch' | 'ok';
  key?: string;
  detail?: string;
}

export interface InitialInfo {
  drives: DriveInfo[];
  builtin_luts: BuiltinLut[];
  outputs: Outputs;
  source?: string;
  presets?: string[];
  full?: string[];
  titles?: Partial<Record<Lang, Record<string, string>>>;
  labels?: Partial<Record<Lang, Record<string, string>>>;
  mods?: FeatureMod[];
  lut_precise?: boolean;
  half_sound_path?: string;
  builtin_np3?: BuiltinNp3[];
}

export interface SampleImage {
  id: string;
  url: string;
}

/** Any reply from the worker call chain: dict replies, bare strings
 *  (check_source answers 'ok' | 'missing' | 'bad'), arrays (dict lists from
 *  list_drives, string lists from choose_np3), or null. */
export type ApiReply = Record<string, unknown> | string | unknown[] | null;
