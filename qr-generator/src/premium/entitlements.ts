import type { Entitlement } from '../billing/types';
import { DEFAULT_APPEARANCE, type QrAppearance } from '../types';

export const FREE_SAVED_CODE_LIMIT = 3;

export type PremiumFeatureId = 'colors' | 'styles' | 'logo' | 'saved-codes' | 'history';

export interface PremiumFeature {
  id: PremiumFeatureId;
  title: string;
  detail: string;
}

export const PREMIUM_FEATURES: PremiumFeature[] = [
  { id: 'colors', title: 'Custom colors', detail: 'Pick your own code and background colors.' },
  { id: 'styles', title: 'QR styles', detail: 'Switch between square, rounded and dot styles.' },
  { id: 'logo', title: 'Logo in the code', detail: 'Place one of your images in the center.' },
  { id: 'saved-codes', title: 'Unlimited saved codes', detail: `Free saves up to ${FREE_SAVED_CODE_LIMIT} codes. Premium removes the limit.` },
  { id: 'history', title: 'QR history', detail: 'Reopen codes you made earlier.' },
];

// Honest positioning line for the premium sheet. The free tier has no ads
// either, so "no ads" must never be sold as a premium feature.
export const FREE_TIER_PROMISE = 'Free stays ad-free. Static codes never expire and need no account.';

export function canSaveCode(isPremium: boolean, currentCount: number): boolean {
  return isPremium || currentCount < FREE_SAVED_CODE_LIMIT;
}

// History is premium-only in the Library, so free users (including anyone
// whose entitlement lapsed) must not record entries they cannot open. Stored
// entries from an earlier premium period are kept until the user clears them.
export function canRecordHistory(isPremium: boolean): boolean {
  return isPremium;
}

// Free users render with the default appearance; their stored preferences
// stay untouched and take effect once premium is active.
export function effectiveAppearance(isPremium: boolean, appearance: QrAppearance): QrAppearance {
  return isPremium ? appearance : DEFAULT_APPEARANCE;
}

// A rejected entitlement read leaves premium state untouched; only a
// fulfilled read applies, and a rejection never grants premium.
export function resolvePremiumState(
  current: boolean,
  result: PromiseSettledResult<Entitlement>,
): boolean {
  return result.status === 'fulfilled' ? result.value.isPremium : current;
}
