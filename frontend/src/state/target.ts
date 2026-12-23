// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* Pure target/card helpers, ported from the old page
   (outputPath 916, joinPath 1167, cardStatus 950, action 956). */
import type { CardInfo } from '../bridge/types';

/** Card verdict for the active page; 'unknown' covers a failed or
 *  unrecognized inspect reply, null means no card inspected yet. */
export type CardStatus = 'access' | 'match' | 'mismatch' | 'legacy' | 'present' | 'missing' | 'unknown';

/** Three-state override from the result card: force patch, force loader,
 *  or null (decide by status). */
export type OverrideChoice = 'patch' | 'loader' | null;

/** Some Nikon volume labels have a trailing space that is part of the mount
 *  path, so /Volumes/ values pass through untouched; everything else trims. */
export function outputPath(value: string): string {
  return value.startsWith('/Volumes/') ? value : value.trim();
}

export function joinPath(base: string, rel: string): string {
  const b = outputPath(base || '');
  if (!b) return rel;
  const sep = b.includes('\\') ? '\\' : '/';
  return b.replace(/[\\/]+$/, '') + sep + (sep === '\\' ? rel.replace(/\//g, '\\') : rel);
}

export function cardStatusOf(card: CardInfo | null): CardStatus | null {
  if (!card) return null;
  if (card.status === 'access') return 'access';
  if (card.ok) return (card.status ?? 'unknown') as CardStatus;
  return card.status === 'missing' ? 'missing' : 'unknown';
}

/** What the build page should offer next. `supported` is the caller's gate
 *  (a target is chosen and no job is busy). The branch table is the old
 *  action() verbatim: match/legacy/present default to patch, mismatch and
 *  unknown/missing default to loader; access or no card gives null. */
export function nextActionOf(card: CardInfo | null, override: OverrideChoice, supported: boolean): 'loader' | 'patch' | null {
  if (!supported) return null;
  const st = cardStatusOf(card);
  if (!st || st === 'access') return null;
  if (st === 'legacy' || st === 'match' || st === 'present') return override === 'loader' ? 'loader' : 'patch';
  if (st === 'mismatch') return override === 'patch' ? 'patch' : 'loader';
  return override === 'patch' ? 'patch' : 'loader';
}

/** The install flow reduced to three moments plus the loader-refresh
 *  exception, judged from the card's loader record: nothing yet (fresh),
 *  written but the camera has not run it (awaiting-camera), the camera ran
 *  it without a patch on the card (patch-first) or with one (patch-update);
 *  a version mismatch always demands a loader refresh first. A pathologic
 *  reply (WL.PATCH present but no run record) does not count as ran. */
export type InstallPhase = 'fresh' | 'awaiting-camera' | 'patch-first' | 'patch-update' | 'loader-refresh';

export function installPhaseOf(card: CardInfo): InstallPhase {
  if (card.status === 'mismatch') return 'loader-refresh';
  const source = card.source ?? 'none';
  const ran = source !== 'none' && source !== 'WL-LOADER.JSON';
  if (ran) return card.has_patch === true ? 'patch-update' : 'patch-first';
  if (source === 'WL-LOADER.JSON') return 'awaiting-camera';
  return 'fresh';
}
