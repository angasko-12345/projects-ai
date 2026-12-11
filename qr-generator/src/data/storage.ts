import AsyncStorage from '@react-native-async-storage/async-storage';

import type {
  AppSettings,
  HistoryEntry,
  QrAppearance,
  QrDraft,
  QrType,
  SavedCode,
  WifiFields,
} from '../types';
import { DEFAULT_APPEARANCE, DEFAULT_SETTINGS } from '../types';

const SETTINGS_KEY = '@qrgen:v1:settings';
const SAVED_KEY = '@qrgen:v1:saved';
const HISTORY_KEY = '@qrgen:v1:history';

export const HISTORY_LIMIT = 100;

export function makeId(): string {
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function isQrType(value: unknown): value is QrType {
  return value === 'text' || value === 'url' || value === 'email' || value === 'phone' || value === 'wifi';
}

function isWifiFields(value: unknown): value is WifiFields {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.ssid === 'string' &&
    typeof value.password === 'string' &&
    (value.security === 'wpa' || value.security === 'wep' || value.security === 'none') &&
    typeof value.hidden === 'boolean'
  );
}

function isDraft(value: unknown): value is QrDraft {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isQrType(value.type) &&
    typeof value.text === 'string' &&
    typeof value.url === 'string' &&
    typeof value.email === 'string' &&
    typeof value.phone === 'string' &&
    isWifiFields(value.wifi)
  );
}

function isAppearance(value: unknown): value is QrAppearance {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.foreground === 'string' &&
    typeof value.background === 'string' &&
    (value.style === 'square' || value.style === 'rounded' || value.style === 'dots') &&
    (value.logoUri === null || typeof value.logoUri === 'string')
  );
}

// Stored JSON can be hand-edited or written by an older schema, so entries are
// checked before they reach the UI. An entry without a usable draft cannot be
// loaded at all; a saved code with an invalid appearance keeps its content and
// falls back to the default look.
function asSavedCode(value: unknown): SavedCode | null {
  if (
    !isRecord(value) ||
    typeof value.id !== 'string' ||
    typeof value.createdAt !== 'number' ||
    !Number.isFinite(value.createdAt) ||
    !isDraft(value.draft)
  ) {
    return null;
  }
  return {
    id: value.id,
    createdAt: value.createdAt,
    label: typeof value.label === 'string' ? value.label : '',
    draft: value.draft,
    appearance: isAppearance(value.appearance) ? value.appearance : DEFAULT_APPEARANCE,
  };
}

function asHistoryEntry(value: unknown): HistoryEntry | null {
  if (
    !isRecord(value) ||
    typeof value.id !== 'string' ||
    typeof value.createdAt !== 'number' ||
    !Number.isFinite(value.createdAt) ||
    !isQrType(value.type) ||
    !isDraft(value.draft)
  ) {
    return null;
  }
  return {
    id: value.id,
    createdAt: value.createdAt,
    type: value.type,
    label: typeof value.label === 'string' ? value.label : '',
    payload: typeof value.payload === 'string' ? value.payload : '',
    draft: value.draft,
  };
}

async function readList<T>(key: string, parseEntry: (value: unknown) => T | null): Promise<T[]> {
  const raw = await AsyncStorage.getItem(key);
  if (!raw) {
    return [];
  }
  const parsed: unknown = JSON.parse(raw);
  if (!Array.isArray(parsed)) {
    throw new Error(`Stored list ${key} is not an array.`);
  }
  return parsed
    .map(parseEntry)
    .filter((entry): entry is T => entry !== null);
}

async function writeList(key: string, entries: unknown[]): Promise<void> {
  // Propagate errors so the UI can distinguish a persisted change from an
  // in-memory-only change. Callers must not report durable success on failure.
  await AsyncStorage.setItem(key, JSON.stringify(entries));
}

export async function loadSettings(): Promise<AppSettings> {
  try {
    const raw = await AsyncStorage.getItem(SETTINGS_KEY);
    if (!raw) {
      return DEFAULT_SETTINGS;
    }
    const parsed: unknown = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && 'themeMode' in parsed) {
      const themeMode = (parsed as AppSettings).themeMode;
      if (themeMode === 'system' || themeMode === 'light' || themeMode === 'dark') {
        return { themeMode };
      }
    }
  } catch {
    // Fall through to defaults.
  }
  return DEFAULT_SETTINGS;
}

export async function saveSettings(settings: AppSettings): Promise<void> {
  try {
    await AsyncStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
  } catch {
    // Settings stay applied for this session even if persistence fails.
  }
}

export function loadSavedCodes(): Promise<SavedCode[]> {
  return readList(SAVED_KEY, asSavedCode);
}

export function writeSavedCodes(entries: SavedCode[]): Promise<void> {
  return writeList(SAVED_KEY, entries);
}

export async function loadHistory(): Promise<HistoryEntry[]> {
  const entries = await readList(HISTORY_KEY, asHistoryEntry);
  // Older app versions automatically retained Wi-Fi payloads (including
  // passwords). Remove those on upgrade before exposing history to the UI.
  const safeEntries = entries.filter((entry) => entry.type !== 'wifi');
  if (safeEntries.length !== entries.length) {
    try {
      await writeList(HISTORY_KEY, safeEntries);
    } catch (error) {
      // The in-memory history is already purged; a failed write must not hide
      // the readable entries from the user.
      console.warn('Could not persist the Wi-Fi history purge.', error);
    }
  }
  return safeEntries;
}

/** Wi-Fi credentials are intentionally never retained in automatic history. */
export function shouldRecordHistory(type: QrType): boolean {
  return type !== 'wifi';
}

/** Newest first, deduplicated by payload, capped at HISTORY_LIMIT. */
export function prependHistory(history: HistoryEntry[], entry: HistoryEntry): HistoryEntry[] {
  const withoutDuplicate = history.filter((existing) => existing.payload !== entry.payload);
  return [entry, ...withoutDuplicate].slice(0, HISTORY_LIMIT);
}

export function writeHistory(entries: HistoryEntry[]): Promise<void> {
  return writeList(HISTORY_KEY, entries);
}
