// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 右栏面板的三时刻视图模型（原型 flow-settings 的三个时刻）：纯函数，不碰
   DOM 和 store。判定顺序：刚写入功能成功 → 完成时刻；相机还没运行（或本次
   会话刚生成加载器）→ 进度时刻；其余按相位给计划时刻。本地文件夹目标永远
   读不出加载记录，所以「刚生成加载器」只看本次结果、不看相位。 */
import type { BuildOk, BuildResult, CardInfo, FeatureInfo } from '../../bridge/types';
import { t, tl } from '../../i18n/i18n';
import { joinPath, type InstallPhase } from '../../state/target';

type PanelMoment = 'plan' | 'progress' | 'done';
type PanelButtonKind = 'loader' | 'continue' | 'patch' | 'open-folder';
export interface PanelStep { state: 'done' | 'cur' | 'todo'; label: string }
interface PanelButton { kind: PanelButtonKind; label: string; folder?: string }
/** 卡上现状两行的值；进度时刻与完成时刻没有这一块（null）。 */
interface PanelCard { loader: string; loaderWarn: boolean; features: string }
export interface PanelView {
  moment: PanelMoment;
  /** 面板标题：这次会做什么 / 安装进度 */
  title: string;
  card: PanelCard | null;
  /** 操作 / 进度列表（已按当前语言取好文案） */
  steps: PanelStep[];
  /** 列表下方的提示行；无则 null */
  callout: string[] | null;
  calloutTone: 'neutral' | 'amber';
  /** 完成横幅「安装完成」 */
  done: boolean;
  button: PanelButton;
  /** 主按钮下方居中的底注；无则空串 */
  note: string;
}
export interface PanelInput {
  phase: InstallPhase;
  card: CardInfo | null;
  result: BuildResult | null;
  target: 'drive' | 'local' | null;
  /** 目标路径（卡根目录或本地文件夹） */
  path: string;
  /** 所选代码版本的标签（verLabel 的结果） */
  version: string;
  /** 本次写入的功能数；功能信息还没到时为 null */
  featureCount: number | null;
}

/** 满选取 full 的项数，自定义取勾选的预设数；info 缺失为 null。 */
export function featureCountOf(info: FeatureInfo | null, states: Record<string, boolean>): number | null {
  if (!info) return null;
  if (states.full) return info.full.length;
  return Object.entries(states).filter(([k, v]) => v && k !== 'full' && info.presets.includes(k)).length;
}

const writtenLabel = (input: PanelInput): string => input.featureCount === null
  ? t('ap_written', { v: input.version })
  : t('ap_written_n', { n: input.featureCount, v: input.version });

/** 计划时刻的「卡上现状」：本地文件夹目标没有卡，按未安装处理。 */
const planCard = (input: PanelInput): PanelCard => {
  const warn = input.phase === 'fresh' || input.phase === 'loader-refresh';
  return {
    loader: warn
      ? (input.phase === 'loader-refresh' ? t('ap_loader_mismatch') : t('ap_loader_none'))
      : t('ap_loader_latest'),
    loaderWarn: warn,
    features: input.card?.has_patch === true ? t('ap_features_installed') : t('ap_features_none'),
  };
};

/** 计划时刻：按相位给操作列表与主按钮。 */
const planView = (input: PanelInput): PanelView => {
  if (input.phase === 'patch-first' || input.phase === 'patch-update') {
    const label = input.phase === 'patch-update'
      ? t('btn_update_features', { v: input.version })
      : t('btn_write_features');
    return {
      moment: 'plan', title: t('ap_title'), card: planCard(input),
      steps: [{ state: 'cur', label: input.phase === 'patch-update' ? label : t('ap_write_step') }],
      callout: null, calloutTone: 'neutral', done: false,
      button: { kind: 'patch', label },
      note: t('to', { p: joinPath(input.path, 'Z30\\WL.PATCH') }),
    };
  }
  const local = input.target === 'local';
  const first = input.phase === 'loader-refresh'
    ? t('ap_refresh_step')
    : local ? t('ap_step_loader_local') : t('ap_step_loader');
  return {
    moment: 'plan', title: t('ap_title'), card: planCard(input),
    steps: [
      { state: 'cur', label: first },
      { state: 'todo', label: t('ap_step_camera') },
      { state: 'todo', label: local ? t('ap_step_write_local') : t('ap_step_write') },
    ],
    callout: null, calloutTone: 'neutral', done: false,
    button: { kind: 'loader', label: input.phase === 'loader-refresh' ? t('go_loader') : t('btn_start_loader') },
    note: t('to', { p: joinPath(input.path, 'EG209020.BIN') }),
  };
};

/** 进度时刻：加载器已写好，等相机完成更新。 */
const progressView = (input: PanelInput): PanelView => {
  const local = input.target === 'local';
  return {
    moment: 'progress', title: t('ap_title_progress'), card: null,
    steps: [
      { state: 'done', label: t('ap_ps_loader_done') },
      { state: 'cur', label: t('ap_ps_camera') },
      { state: 'todo', label: t('ap_ps_write') },
    ],
    callout: [
      local ? t('ap_cam_local_1') : t('ap_cam_1'),
      t('ap_cam_2'),
      t('ap_cam_3'),
    ],
    calloutTone: 'amber', done: false,
    button: { kind: 'continue', label: t('btn_camera_continue') },
    note: local ? t('ap_continue_note_local') : t('ap_continue_note'),
  };
};

/** 完成时刻：写入成功。真卡的三步按卡上实际文件画——相机那步没有运行
    记录就不算完成，后续提示换成相机操作指引（主规格 §7.2）。 */
const doneView = (input: PanelInput, result: BuildOk): PanelView => {
  const button: PanelButton = { kind: 'open-folder', label: t('open'), folder: result.folder ?? '' };
  if (input.target === 'local') {
    return {
      moment: 'done', title: t('ap_title_progress'), card: null,
      steps: [{ state: 'done', label: writtenLabel(input) }],
      callout: tl('next_patch_local'), calloutTone: 'neutral', done: true,
      button, note: '',
    };
  }
  const cameraRan = input.phase === 'patch-first' || input.phase === 'patch-update';
  return {
    moment: 'done', title: t('ap_title_progress'), card: null,
    steps: [
      { state: input.phase !== 'fresh' ? 'done' : 'todo', label: t('ap_ps_loader_done') },
      { state: cameraRan ? 'done' : 'todo', label: cameraRan ? t('ap_ps_camera_done') : t('ap_ps_camera') },
      { state: 'done', label: writtenLabel(input) },
    ],
    callout: cameraRan
      ? tl(result.fat32_compat ? 'next_patch_card_fat32' : 'next_patch_card')
      : [t('ap_cam_1'), t('ap_cam_2'), t('ap_cam_3')],
    calloutTone: cameraRan ? 'neutral' : 'amber',
    done: true,
    button, note: '',
  };
};

export function panelViewOf(input: PanelInput): PanelView {
  const result = input.result;
  if (result?.ok && result.job === 'patch') return doneView(input, result);
  if (input.phase === 'awaiting-camera' || (result?.ok && result.job === 'loader')) return progressView(input);
  return planView(input);
}
