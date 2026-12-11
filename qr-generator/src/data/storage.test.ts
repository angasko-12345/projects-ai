import AsyncStorage from '@react-native-async-storage/async-storage';

import { EMPTY_DRAFT, DEFAULT_APPEARANCE, DEFAULT_SETTINGS, type HistoryEntry } from '../types';
import {
  HISTORY_LIMIT,
  loadHistory,
  loadSavedCodes,
  loadSettings,
  prependHistory,
  shouldRecordHistory,
  saveSettings,
  writeSavedCodes,
} from './storage';

function entry(payload: string): HistoryEntry {
  return {
    id: `id-${payload}`,
    createdAt: 1,
    type: 'text',
    label: payload,
    payload,
    draft: EMPTY_DRAFT,
  };
}

beforeEach(async () => {
  await AsyncStorage.clear();
});

describe('history privacy', () => {
  it('does not automatically record Wi-Fi codes', () => {
    expect(shouldRecordHistory('wifi')).toBe(false);
    expect(shouldRecordHistory('text')).toBe(true);
  });

  it('purges Wi-Fi credentials from history written by older versions', async () => {
    const oldWifiEntry: HistoryEntry = {
      ...entry('WIFI:T:WPA;S:Home;P:secret-password;;'),
      type: 'wifi',
      draft: {
        ...EMPTY_DRAFT,
        type: 'wifi',
        wifi: { ssid: 'Home', password: 'secret-password', security: 'wpa', hidden: false },
      },
    };
    await AsyncStorage.setItem(
      '@qrgen:v1:history',
      JSON.stringify([entry('ordinary'), oldWifiEntry]),
    );

    await expect(loadHistory()).resolves.toEqual([entry('ordinary')]);

    const stored = await AsyncStorage.getItem('@qrgen:v1:history');
    expect(stored).not.toContain('secret-password');
    expect(JSON.parse(stored ?? '[]')).toHaveLength(1);
  });
});

describe('prependHistory', () => {
  it('puts the newest entry first', () => {
    const result = prependHistory([entry('a'), entry('b')], entry('c'));
    expect(result.map((item) => item.payload)).toEqual(['c', 'a', 'b']);
  });

  it('moves a repeated payload to the front instead of duplicating it', () => {
    const result = prependHistory([entry('a'), entry('b')], entry('a'));
    expect(result.map((item) => item.payload)).toEqual(['a', 'b']);
    expect(result).toHaveLength(2);
  });

  it('caps the list at the history limit', () => {
    const many = Array.from({ length: HISTORY_LIMIT }, (_, index) => entry(`item-${index}`));
    const result = prependHistory(many, entry('newest'));
    expect(result).toHaveLength(HISTORY_LIMIT);
    expect(result[0].payload).toBe('newest');
    expect(result[result.length - 1].payload).toBe(`item-${HISTORY_LIMIT - 2}`);
  });
});

describe('settings persistence', () => {
  it('returns defaults when nothing is stored', async () => {
    await expect(loadSettings()).resolves.toEqual(DEFAULT_SETTINGS);
  });

  it('round-trips the theme mode', async () => {
    await saveSettings({ themeMode: 'dark' });
    await expect(loadSettings()).resolves.toEqual({ themeMode: 'dark' });
  });

  it('falls back to defaults on corrupt data', async () => {
    await AsyncStorage.setItem('@qrgen:v1:settings', '{not json');
    await expect(loadSettings()).resolves.toEqual(DEFAULT_SETTINGS);
  });

  it('ignores unknown theme modes from older or newer versions', async () => {
    await AsyncStorage.setItem('@qrgen:v1:settings', JSON.stringify({ themeMode: 'neon' }));
    await expect(loadSettings()).resolves.toEqual(DEFAULT_SETTINGS);
  });
});

describe('saved codes persistence', () => {
  it('rejects corrupt stored JSON instead of treating it as an empty library', async () => {
    await AsyncStorage.setItem('@qrgen:v1:saved', '[');
    await expect(loadSavedCodes()).rejects.toThrow();
    await expect(AsyncStorage.getItem('@qrgen:v1:saved')).resolves.toBe('[');
  });

  it('does not hand the load path an entry without a draft (reproducer)', async () => {
    // Valid JSON, but not a SavedCode: no `draft` (older schema or hand-edited data).
    await AsyncStorage.setItem(
      '@qrgen:v1:saved',
      JSON.stringify([{ id: 'broken', createdAt: 1, label: 'broken', appearance: {} }]),
    );
    const codes = await loadSavedCodes();
    // App.tsx handleLoadSaved:372 does `{ ...code.draft, wifi: { ...code.draft.wifi } }` on press.
    expect(() =>
      codes.forEach((code) => ({ ...code.draft, wifi: { ...code.draft.wifi } })),
    ).not.toThrow();
  });

  it('keeps valid saved codes when a sibling entry is malformed', async () => {
    const valid = {
      id: 'ok',
      createdAt: 2,
      label: 'ok',
      draft: EMPTY_DRAFT,
      appearance: DEFAULT_APPEARANCE,
    };
    await AsyncStorage.setItem(
      '@qrgen:v1:saved',
      JSON.stringify([{ id: 'broken', createdAt: 1, label: 'broken', appearance: {} }, valid]),
    );
    await expect(loadSavedCodes()).resolves.toEqual([valid]);
  });

  it('keeps a saved code with a valid draft when only its appearance is malformed', async () => {
    await AsyncStorage.setItem(
      '@qrgen:v1:saved',
      JSON.stringify([
        { id: 'ok', createdAt: 1, label: 'ok', draft: EMPTY_DRAFT, appearance: { foreground: 42 } },
      ]),
    );
    const [code] = await loadSavedCodes();
    expect(code.draft).toEqual(EMPTY_DRAFT);
    expect(code.appearance).toEqual(DEFAULT_APPEARANCE);
  });

  it('propagates a storage read failure so callers do not overwrite unread data', async () => {
    jest.mocked(AsyncStorage.getItem).mockRejectedValueOnce(new Error('read failed'));
    await expect(loadSavedCodes()).rejects.toThrow('read failed');
  });

  it('propagates write failures so the UI can avoid reporting persistence success', async () => {
    jest.mocked(AsyncStorage.setItem).mockRejectedValueOnce(new Error('disk full'));
    await expect(writeSavedCodes([])).rejects.toThrow('disk full');
  });
});

describe('history load robustness (reproducers)', () => {
  it('drops entries that are not objects and keeps the readable ones', async () => {
    await AsyncStorage.setItem(
      '@qrgen:v1:history',
      JSON.stringify([null, 'junk', 42, entry('ordinary')]),
    );
    await expect(loadHistory()).resolves.toEqual([entry('ordinary')]);
  });

  it('does not hand the history load path an entry without a draft', async () => {
    // Valid JSON array, but the entry has no `draft` object.
    await AsyncStorage.setItem(
      '@qrgen:v1:history',
      JSON.stringify([{ id: 'broken', createdAt: 1, type: 'text', label: 'broken', payload: 'x' }]),
    );
    const entries = await loadHistory();
    // App.tsx handleLoadHistory:379 does `{ ...entry.draft, wifi: { ...entry.draft.wifi } }`.
    expect(() =>
      entries.forEach((item) => ({ ...item.draft, wifi: { ...item.draft.wifi } })),
    ).not.toThrow();
  });

  it('still returns readable history when the Wi-Fi purge write fails', async () => {
    await AsyncStorage.setItem(
      '@qrgen:v1:history',
      JSON.stringify([entry('ordinary'), { ...entry('wifi'), type: 'wifi' }]),
    );
    jest.mocked(AsyncStorage.setItem).mockRejectedValueOnce(new Error('disk full'));
    await expect(loadHistory()).resolves.toEqual([entry('ordinary')]);
  });
});
