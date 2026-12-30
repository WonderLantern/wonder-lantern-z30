// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* Badge and summary pure functions behind the step cards' header rows. The
   judgment order here is the test order: card gating first (no target →
   checking → access), then the phase decides the card's badge. */
import type { CardInfo, FeatureInfo } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import type { CardStatus, InstallPhase } from '../../state/target';
import type { SrcState } from '../../state/targetStore';

type BadgeTone = 'ok' | 'warn' | 'busy';

export interface Badge {
  text: string;
  tone: BadgeTone;
}

/** 原厂固件步骤的胶囊；empty 没有胶囊。 */
export function srcBadgeOf(state: SrcState): Badge | null {
  if (state === 'empty') return null;
  if (state === 'ok') return { text: t('src_ready'), tone: 'ok' };
  if (state === 'wait') return { text: t('src_checking'), tone: 'busy' };
  if (state === 'bad') return { text: t('src_failed'), tone: 'warn' };
  return { text: t('src_notfound'), tone: 'warn' };
}

/** 收起时的原厂固件摘要：就绪是「文件名 · 已校验」，其余沿用胶囊文案；没有路径返回空串。 */
export function srcSummaryOf(state: SrcState, source: string): string {
  if (!source || state === 'empty') return '';
  if (state === 'ok') return `${source.split(/[\\/]/).pop() ?? ''} · ${t('src_verified')}`;
  return srcBadgeOf(state)?.text ?? '';
}

export interface CardBadgeInput {
  card: CardInfo | null;
  status: CardStatus | null;
  phase: InstallPhase;
  hasTarget: boolean;
  busy: boolean;
  /** 目标是本地文件夹：没有「卡」的语义，fresh 相位显示「未安装」而非「新卡」。 */
  folder?: boolean;
}

/** 存储卡步骤的胶囊：目标与检测先行，相位定调。 */
export function cardBadgeOf(input: CardBadgeInput): Badge {
  if (!input.hasTarget) return { text: t('card_none'), tone: 'warn' };
  if (input.busy) return { text: t('v_checking'), tone: 'busy' };
  if (input.status === 'access') return { text: t('card_access_pending'), tone: 'warn' };
  if (input.phase === 'loader-refresh') return { text: t('card_refresh'), tone: 'warn' };
  if (input.phase === 'fresh') return { text: input.folder ? t('card_folder_new_badge') : t('card_new_badge'), tone: 'warn' };
  if (input.phase === 'awaiting-camera') return { text: t('card_await_badge'), tone: 'warn' };
  return { text: t('card_installed_badge'), tone: 'ok' };
}

/** 选择功能步骤的摘要与胶囊；功能信息未到时两者都空。 */
export function featBadgeOf(
  info: FeatureInfo | null,
  states: Record<string, boolean>,
): { summary: string; badge: Badge | null } {
  if (!info) return { summary: '', badge: null };
  if (states['full']) {
    const n = info.full.length;
    return { summary: t('feat_full_summary', { n }), badge: { text: t('all_sub', { n }), tone: 'ok' } };
  }
  const picked = info.presets.filter(p => p !== 'full' && states[p]).length;
  return {
    summary: t('feat_custom_summary', { n: picked }),
    badge: { text: t('all_sub', { n: picked }), tone: picked === 0 ? 'warn' : 'ok' },
  };
}
