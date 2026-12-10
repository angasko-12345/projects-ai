"use strict";

function parseTabKey(tabKey) {
  const match = /^tab:([a-z]+)-(\d+)$/.exec(String(tabKey || ""));
  if (!match) return null;
  return { sitekey: match[1], n: Number(match[2]) };
}

function defaultLabelFor(site, n) {
  return site.label + (n > 1 ? " " + n : "");
}

function labelSourceFor(site, n, label, storedSource) {
  if (storedSource === "user" || storedSource === "default") return storedSource;
  if (!label) return "default";
  return label === defaultLabelFor(site, n) ? "default" : "user";
}

function loadPersistedIdentity() {
  if (identityLoadPromise) return identityLoadPromise;
  identityLoadPromise = new Promise(function (resolve) {
    const applyLocal = function () {
      try {
        if (!chrome.storage || !chrome.storage.local || !chrome.storage.local.get) {
          resolve();
          return;
        }
        chrome.storage.local.get(["tabKeysLocal", "tabLabelsLocal", "tabLabelSourcesLocal"], function (items) {
          void chrome.runtime.lastError;
          const stored = items || {};
          const localKeys = stored.tabKeysLocal && typeof stored.tabKeysLocal === "object" ? stored.tabKeysLocal : {};
          const localLabels = stored.tabLabelsLocal && typeof stored.tabLabelsLocal === "object" ? stored.tabLabelsLocal : {};
          const localSources = stored.tabLabelSourcesLocal && typeof stored.tabLabelSourcesLocal === "object" ? stored.tabLabelSourcesLocal : {};
          for (const idStr of Object.keys(localKeys)) {
            if (!(idStr in persistedTabKeys)) persistedTabKeys[idStr] = localKeys[idStr];
          }
          for (const idStr of Object.keys(localLabels)) {
            if (!(idStr in persistedTabLabels)) persistedTabLabels[idStr] = localLabels[idStr];
          }
          for (const idStr of Object.keys(localSources)) {
            if (!(idStr in persistedTabLabelSources)) persistedTabLabelSources[idStr] = localSources[idStr];
          }
          resolve();
        });
      } catch {
        resolve();
      }
    };
    try {
      if (!chrome.storage || !chrome.storage.session || !chrome.storage.session.get) {
        applyLocal();
        return;
      }
      chrome.storage.session.get(["tabKeys", "tabLabels", "tabLabelSources"], function (items) {
        void chrome.runtime.lastError;
        const stored = items || {};
        persistedTabKeys = stored.tabKeys && typeof stored.tabKeys === "object" ? stored.tabKeys : {};
        persistedTabLabels = stored.tabLabels && typeof stored.tabLabels === "object" ? stored.tabLabels : {};
        persistedTabLabelSources = stored.tabLabelSources && typeof stored.tabLabelSources === "object" ? stored.tabLabelSources : {};
        applyLocal();
      });
    } catch {
      applyLocal();
    }
  });
  return identityLoadPromise;
}

function persistIdentity() {
  try {
    if (chrome.storage && chrome.storage.session && chrome.storage.session.set) {
      chrome.storage.session.set({
        tabKeys: persistedTabKeys,
        tabLabels: persistedTabLabels,
        tabLabelSources: persistedTabLabelSources
      }, function () {
        void chrome.runtime.lastError;
      });
    }
  } catch {
    // Session storage is best effort. The in-memory map still works this run.
  }
  try {
    if (chrome.storage && chrome.storage.local && chrome.storage.local.set) {
      chrome.storage.local.set({
        tabKeysLocal: persistedTabKeys,
        tabLabelsLocal: persistedTabLabels,
        tabLabelSourcesLocal: persistedTabLabelSources
      }, function () {
        void chrome.runtime.lastError;
      });
    }
  } catch {
    // Local mirror is best effort too. Session storage covers this browser run.
  }
}

function isRelayPersistQueued() {
  return relayPersistQueued;
}

function persistRelayStates() {
  if (!relayStatesLoaded) {
    relayPersistQueued = true;
    return;
  }
  relayPersistQueued = false;
  try {
    if (!chrome.storage || !chrome.storage.session || !chrome.storage.session.set) return;
    const next = {};
    if (relayStatesLoaded) {
      for (const tabIdStr of Object.keys(persistedRelayStates)) {
        if (relayStateTombstones.has(Number(tabIdStr))) continue;
        if (!tabStates.has(Number(tabIdStr))) {
          next[tabIdStr] = persistedRelayStates[tabIdStr];
        }
      }
    }
    for (const entry of tabStates.entries()) {
      if (!entry[1].autoOn) continue;
      relayStateTombstones.delete(entry[0]);
      next[String(entry[0])] = {
        autoOn: true,
        conversationId: entry[1].conversationId === undefined ? null : entry[1].conversationId,
        cursor: Number(entry[1].cursor) || 0,
        autoStartedAt: Number(entry[1].autoStartedAt) || 0,
        lastInjectAt: Number(entry[1].lastInjectAt) || 0,
        tabKey: entry[1].tabKey || "",
        label: entry[1].label || "",
        labelSource: entry[1].labelSource === "user" ? "user" : "default"
      };
    }
    for (const tombstone of relayStateTombstones) {
      delete next[String(tombstone)];
    }
    persistedRelayStates = next;
    chrome.storage.session.set({ relayStates: next }, function () {
      void chrome.runtime.lastError;
    });
  } catch {
    // Session storage is best effort. In-memory relay still works this run.
  }
}

function deletePersistedRelayState(tabId) {
  const key = Number(tabId);
  relayStateTombstones.add(key);
  delete persistedRelayStates[String(key)];
  persistRelayStates();
}

function resumeSavedAtSec(savedAt) {
  const value = Number(savedAt);
  if (!Number.isFinite(value) || value <= 0) return 0;
  // Accept millisecond epochs too, by treating clearly large values as ms.
  if (value > 100000000000) return Math.floor(value / 1000);
  return Math.floor(value);
}

function isResumeMarkerFresh(marker, nowSec) {
  const savedAt = resumeSavedAtSec(marker && marker.savedAt);
  if (!savedAt) return false;
  const now = Number.isFinite(Number(nowSec)) && Number(nowSec) > 0 ? Number(nowSec) : Math.floor(Date.now() / 1000);
  return now - savedAt < RESUME_MAX_AGE_SEC;
}

function normalizeResumeEntry(entry) {
  if (!entry || typeof entry !== "object") return null;
  const tabKey = String(entry.tabKey || "").trim();
  const host = String(entry.host || "").trim().toLowerCase();
  if (!tabKey && !host) return null;
  return {
    tabKey: tabKey,
    host: host,
    conversationId: entry.conversationId === undefined || entry.conversationId === null || entry.conversationId === ""
      ? null
      : String(entry.conversationId)
  };
}

function normalizeResumeMarker(raw) {
  if (!raw || typeof raw !== "object") return null;
  const savedAt = resumeSavedAtSec(raw.savedAt);
  if (!savedAt) return null;
  const list = Array.isArray(raw.tabs) ? raw.tabs : [];
  const tabs = [];
  const seen = new Set();
  for (const item of list) {
    const entry = normalizeResumeEntry(item);
    if (!entry) continue;
    const key = entry.tabKey || ("host:" + entry.host);
    if (seen.has(key)) continue;
    seen.add(key);
    tabs.push(entry);
    if (tabs.length >= RESUME_MAX_TABS) break;
  }
  if (!tabs.length) return null;
  return { savedAt: savedAt, tabs: tabs };
}

function hostForSitekey(sitekey) {
  const wanted = String(sitekey || "").trim().toLowerCase();
  if (!wanted) return "";
  for (const domain of Object.keys(SITE_CHANNELS)) {
    if (String(SITE_CHANNELS[domain].sitekey || "").toLowerCase() === wanted) return domain;
  }
  return "";
}

function hostForTabKey(tabKey) {
  const parsed = parseTabKey(tabKey);
  return parsed ? hostForSitekey(parsed.sitekey) : "";
}

function resumeLocalGet() {
  return new Promise(function (resolve) {
    try {
      if (!chrome.storage || !chrome.storage.local || !chrome.storage.local.get) {
        resolve(null);
        return;
      }
      chrome.storage.local.get([RESUME_RELAY_KEY], function (items) {
        void chrome.runtime.lastError;
        resolve(items && items[RESUME_RELAY_KEY] ? items[RESUME_RELAY_KEY] : null);
      });
    } catch {
      resolve(null);
    }
  });
}

function resumeLocalSet(value) {
  return new Promise(function (resolve) {
    try {
      if (!chrome.storage || !chrome.storage.local || !chrome.storage.local.set) {
        resolve(false);
        return;
      }
      chrome.storage.local.set({ [RESUME_RELAY_KEY]: value }, function () {
        void chrome.runtime.lastError;
        resolve(true);
      });
    } catch {
      resolve(false);
    }
  });
}

function resumeLocalRemove() {
  return new Promise(function (resolve) {
    try {
      if (!chrome.storage || !chrome.storage.local) {
        resolve(false);
        return;
      }
      if (chrome.storage.local.remove) {
        chrome.storage.local.remove(RESUME_RELAY_KEY, function () {
          void chrome.runtime.lastError;
          resolve(true);
        });
        return;
      }
      if (chrome.storage.local.set) {
        chrome.storage.local.set({ [RESUME_RELAY_KEY]: undefined }, function () {
          void chrome.runtime.lastError;
          resolve(true);
        });
        return;
      }
      resolve(false);
    } catch {
      resolve(false);
    }
  });
}

async function readResumeMarkerRaw() {
  const marker = normalizeResumeMarker(await resumeLocalGet());
  resumeMarkerCache = marker;
  return marker;
}

async function writeResumeMarker(marker) {
  if (!marker || !Array.isArray(marker.tabs) || !marker.tabs.length) {
    resumeMarkerCache = null;
    await resumeLocalRemove();
    return null;
  }
  const capped = {
    savedAt: resumeSavedAtSec(marker.savedAt) || Math.floor(Date.now() / 1000),
    tabs: marker.tabs.slice(0, RESUME_MAX_TABS)
  };
  resumeMarkerCache = capped;
  await resumeLocalSet(capped);
  return capped;
}

function enqueueResumeWrite(task) {
  const run = function () { return task(); };
  const pending = resumeWriteQueue.then(run, run);
  resumeWriteQueue = pending.catch(function () {});
  return pending;
}

async function loadResumeMarker() {
  try {
    await resumeWriteQueue;
  } catch {
    // A failed earlier write must not block a fresh read.
  }
  const marker = await readResumeMarkerRaw();
  if (!marker) return null;
  if (!isResumeMarkerFresh(marker)) {
    await enqueueResumeWrite(function () { return writeResumeMarker(null); });
    return null;
  }
  return marker;
}

async function checkResumeMarkerOnStartup() {
  // Startup only validates the marker. Nothing is auto-enabled here; the
  // panel decides after a panel-resume-check for its own tab.
  return loadResumeMarker();
}

function saveResumeEntry(entry) {
  const normalized = normalizeResumeEntry(entry);
  if (!normalized) return Promise.resolve(null);
  return enqueueResumeWrite(async function () {
    const nowSec = Math.floor(Date.now() / 1000);
    const existing = await readResumeMarkerRaw();
    let tabs = existing && isResumeMarkerFresh(existing, nowSec) ? existing.tabs.slice() : [];
    tabs = tabs.filter(function (item) {
      if (normalized.tabKey) {
        if (item.tabKey === normalized.tabKey) return false;
        return item.tabKey || !normalized.host || item.host !== normalized.host;
      }
      return item.host !== normalized.host;
    });
    tabs.unshift(normalized);
    tabs = tabs.slice(0, RESUME_MAX_TABS);
    return writeResumeMarker({ savedAt: nowSec, tabs: tabs });
  });
}

function removeResumeEntry(tabKey, host) {
  const key = String(tabKey || "").trim();
  const hostNorm = String(host || "").trim().toLowerCase();
  if (!key && !hostNorm) return Promise.resolve(null);
  return enqueueResumeWrite(async function () {
    const existing = await readResumeMarkerRaw();
    if (!existing) return null;
    if (!isResumeMarkerFresh(existing)) return writeResumeMarker(null);
    const tabs = existing.tabs.filter(function (item) {
      if (key) {
        if (item.tabKey === key) return false;
        return item.tabKey || !hostNorm || item.host !== hostNorm;
      }
      return item.host !== hostNorm;
    });
    if (tabs.length === existing.tabs.length) return existing;
    if (!tabs.length) return writeResumeMarker(null);
    return writeResumeMarker({ savedAt: existing.savedAt, tabs: tabs });
  });
}

function syncResumeMarkerForTab(tabId, site) {
  const promise = (async function () {
    const state = stateFor(Number(tabId));
    let host = site && site.key ? String(site.key).toLowerCase() : "";
    if (!host && state.tabKey) host = hostForTabKey(state.tabKey);
    if (!host && state.sitekey) host = hostForSitekey(state.sitekey);
    if (state.autoOn) {
      return saveResumeEntry({
        tabKey: state.tabKey || "",
        host: host,
        conversationId: state.conversationId
      });
    }
    return removeResumeEntry(state.tabKey || "", host);
  })();
  promise.catch(function () {});
  return promise;
}

function findResumeEntry(marker, tabKey, host) {
  if (!marker || !Array.isArray(marker.tabs)) return null;
  const key = String(tabKey || "").trim();
  const hostNorm = String(host || "").trim().toLowerCase();
  if (key) {
    for (const entry of marker.tabs) {
      if (entry && entry.tabKey === key) return entry;
    }
    if (hostNorm) {
      for (const entry of marker.tabs) {
        if (entry && !entry.tabKey && entry.host === hostNorm) return entry;
      }
    }
    return null;
  }
  if (hostNorm) {
    for (const entry of marker.tabs) {
      if (entry && entry.host === hostNorm) return entry;
    }
  }
  return null;
}

async function resolveResumeTabContext(message) {
  let tabKey = String((message && message.tabKey) || "").trim();
  let host = String((message && message.host) || "").trim().toLowerCase();
  let tabId = null;
  if (message && message.tabId !== undefined && message.tabId !== null && message.tabId !== "") {
    const parsedTabId = Number(message.tabId);
    if (Number.isFinite(parsedTabId)) tabId = parsedTabId;
  }
  if (tabId !== null) {
    const known = tabStates.get(tabId);
    if (!tabKey && known && known.tabKey) tabKey = String(known.tabKey);
    if (!host) {
      try {
        const site = await siteForTab(tabId);
        if (site) {
          host = String(site.key || "").toLowerCase();
          if (!tabKey) {
            const ensured = await ensureTabIdentity(tabId, site);
            if (ensured && ensured.tabKey) tabKey = String(ensured.tabKey);
          }
        }
      } catch {
        // Fall back to whatever identity the panel already sent.
      }
    }
  }
  if (!host && tabKey) host = hostForTabKey(tabKey);
  return { tabId: tabId, tabKey: tabKey, host: host };
}

async function handlePanelResumeCheck(message) {
  const context = await resolveResumeTabContext(message || {});
  const marker = await loadResumeMarker();
  if (!marker) return { ok: true, marker: null };
  const entry = findResumeEntry(marker, context.tabKey, context.host);
  return { ok: true, marker: entry ? Object.assign({}, entry) : null };
}

async function handlePanelResumeDismiss(message) {
  const context = await resolveResumeTabContext(message || {});
  await removeResumeEntry(context.tabKey, context.host);
  return { ok: true, marker: null };
}

function loadPersistedRelayStates() {
  return new Promise(function (resolve) {
    try {
      if (!chrome.storage || !chrome.storage.session || !chrome.storage.session.get) {
        resolve({});
        return;
      }
      chrome.storage.session.get(["relayStates"], function (items) {
        void chrome.runtime.lastError;
        const stored = items && items.relayStates;
        resolve(stored && typeof stored === "object" ? stored : {});
      });
    } catch {
      resolve({});
    }
  });
}

function restoreAborted(tabId, tabIdStr, entry, state) {
  if (relayStateTombstones.has(Number(tabId))) return true;
  if (persistedRelayStates[tabIdStr] !== entry) return true;
  if (state && !state.autoOn) return true;
  return false;
}

async function restoreTabMoved(tabId, site) {
  const currentSite = await siteForTab(tabId);
  return !currentSite || currentSite.sitekey !== site.sitekey;
}

function restoreRelayStates() {
  if (relayRestorePromise) return relayRestorePromise;
  relayRestorePromise = (async function () {
    try {
      await loadPersistedIdentity();
      const stored = await loadPersistedRelayStates();
      relayStatesLoaded = true;
      persistedRelayStates = {};
      for (const tabIdStr of Object.keys(stored)) {
        if (relayStateTombstones.has(Number(tabIdStr))) continue;
        const storedEntry = stored[tabIdStr];
        if (storedEntry && typeof storedEntry === "object") persistedRelayStates[tabIdStr] = storedEntry;
      }
      for (const tabIdStr of Object.keys(persistedRelayStates)) {
        const entry = persistedRelayStates[tabIdStr];
        const tabId = Number(tabIdStr);
        if (!Number.isFinite(tabId) || !entry || !entry.autoOn) {
          delete persistedRelayStates[tabIdStr];
          continue;
        }
        const existing = tabStates.get(tabId);
        if (existing && existing.autoOn) continue;
        let site = null;
        try {
          const tab = await chrome.tabs.get(tabId);
          site = siteForHostname(hostnameOf(tab && tab.url));
        } catch {
          site = null;
        }
        if (!site) {
          delete persistedRelayStates[tabIdStr];
          continue;
        }
        if (restoreAborted(tabId, tabIdStr, entry, null)) {
          delete persistedRelayStates[tabIdStr];
          continue;
        }
        const parsed = parseTabKey(entry.tabKey || "");
        if (parsed && parsed.sitekey !== site.sitekey) {
          delete persistedRelayStates[tabIdStr];
          continue;
        }
        const state = stateFor(tabId);
        state.autoOn = true;
        state.conversationId = entry.conversationId === undefined || entry.conversationId === null || entry.conversationId === "" ? null : String(entry.conversationId);
        state.cursor = Number(entry.cursor) || 0;
        state.autoStartedAt = Number(entry.autoStartedAt) || 0;
        state.lastInjectAt = Number(entry.lastInjectAt) || 0;
        state.tabKey = entry.tabKey ? String(entry.tabKey) : "";
        state.label = entry.label ? String(entry.label) : "";
        state.labelSource = labelSourceFor(site, parsed ? parsed.n : 1, state.label, entry.labelSource);
        state.pollFailures = 0;
        state.sitekey = site.sitekey;
        state.stoppedReason = "";
        state.injectFailures = 0;
        state.convCacheAt = 0;
        state.convCacheData = null;
        try {
          await ensureTabIdentity(tabId, site);
        } catch {
          // Keep the restored fields; registration below is best effort.
        }
        if (restoreAborted(tabId, tabIdStr, entry, state) || await restoreTabMoved(tabId, site)) {
          state.autoOn = false;
          delete persistedRelayStates[tabIdStr];
          continue;
        }
        let ping = await sendToTabWithAck(tabId, { type: "relay-ping" }, 5000);
        if (!ping || !ping.ok) {
          if (ping && ping.noReceiver) {
            const injected = await injectContentScript(tabId);
            if (injected) {
              if (restoreAborted(tabId, tabIdStr, entry, state) || await restoreTabMoved(tabId, site)) {
                state.autoOn = false;
                delete persistedRelayStates[tabIdStr];
                continue;
              }
              ping = await sendToTabWithAck(tabId, { type: "relay-ping" }, 5000);
            }
          }
          if (!ping || !ping.ok) {
            delete persistedRelayStates[tabIdStr];
            markStopped(tabId, "This tab lost its connection to the extension. Reload this chat tab, then turn Auto-relay on again.");
            continue;
          }
        }
        if (restoreAborted(tabId, tabIdStr, entry, state) || await restoreTabMoved(tabId, site)) {
          state.autoOn = false;
          delete persistedRelayStates[tabIdStr];
          continue;
        }
        setAutoDiscardable(tabId, false);
        try {
          await registerTab(tabId, site);
        } catch {
          // pushState still publishes the restored state to the panel.
        }
        if (restoreAborted(tabId, tabIdStr, entry, state) || await restoreTabMoved(tabId, site)) {
          state.autoOn = false;
          delete persistedRelayStates[tabIdStr];
          continue;
        }
        pushState(tabId, site);
        syncResumeMarkerForTab(tabId, site);
      }
      relayRestoreCompleted = true;
      persistRelayStates();
    } catch {
      relayRestorePromise = null;
      if (relayStatesLoaded) persistRelayStates();
    }
  })();
  return relayRestorePromise;
}


function loadSelectors() {
  if (selectorsCache) return Promise.resolve(selectorsCache);
  if (!selectorsPromise) {
    selectorsPromise = fetch(chrome.runtime.getURL("selectors.json"))
      .then(function (response) {
        if (!response.ok) throw new Error("selectors.json returned status " + response.status + ".");
        return response.json();
      })
      .then(function (data) {
        selectorsCache = data || {};
        return selectorsCache;
      })
      .catch(function () {
        selectorsPromise = null;
        // Do not cache the empty fallback. The next call should retry the fetch.
        selectorsCache = null;
        return {};
      });
  }
  return selectorsPromise;
}

function readSettings() {
  return new Promise(function (resolve) {
    chrome.storage.local.get(["serverUrl", "token"], function (items) {
      const stored = items || {};
      let serverUrl = String(stored.serverUrl || "").trim();
      try {
        const parsed = new URL(serverUrl);
        const hostname = parsed.hostname.toLowerCase();
        const loopback = hostname === "127.0.0.1" || hostname === "localhost" || hostname === "::1" || hostname === "[::1]";
        if (loopback && parsed.port === "8765") serverUrl = DEFAULT_SERVER;
      } catch {
        serverUrl = "";
      }
      serverUrl = normalizeServerUrl(serverUrl) || DEFAULT_SERVER;
      resolve({ serverUrl: serverUrl, token: String(stored.token || "") });
    });
  });
}

function getCooldownSec() {
  return new Promise(function (resolve) {
    try {
      chrome.storage.local.get(["relayCooldownSec"], function (items) {
        void chrome.runtime.lastError;
        let value = Number(items && items.relayCooldownSec);
        if (!Number.isFinite(value)) value = DEFAULT_COOLDOWN_SEC;
        value = Math.min(60, Math.max(5, value));
        resolve(value);
      });
    } catch {
      resolve(DEFAULT_COOLDOWN_SEC);
    }
  });
}

async function apiRequest(path, method, body) {
  const settings = await readSettings();
  const headers = { "Content-Type": "application/json" };
  if (settings.token) headers["X-Agent-Bridge-Token"] = settings.token;
  let response;
  let controller = null;
  let timer = null;
  if (typeof AbortController !== "undefined") {
    controller = new AbortController();
    timer = setTimeout(function () {
      try { controller.abort(); } catch { /* already settled */ }
    }, API_TIMEOUT_MS);
  }
  try {
    response = await fetch(settings.serverUrl + path, {
      method: method || "GET",
      headers: headers,
      // The token header must not be carried to a redirect target.
      redirect: "error",
      signal: controller ? controller.signal : undefined,
      body: body === undefined || body === null ? undefined : JSON.stringify(body)
    });
  } catch (error) {
    if (timer) clearTimeout(timer);
    return { ok: false, status: 0, data: null, error: "Server not reachable. " + (error && error.message ? error.message : "") };
  }
  if (timer) clearTimeout(timer);
  const text = await response.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { error: "Server returned a response that was not valid JSON." };
    }
  }
  const errorText = response.ok ? "" : String((data && data.error) || "Request failed with status " + response.status + ".");
  return { ok: response.ok, status: response.status, data: data, error: errorText };
}


function markStopped(tabId, reason) {
  const key = Number(tabId);
  const state = stateFor(key);
  state.autoOn = false;
  state.stoppedReason = reason;
  setAutoDiscardable(key, true);
  persistRelayStates();
  syncResumeMarkerForTab(key, null);
  try {
    chrome.action.setBadgeBackgroundColor({ tabId: key, color: "#B91C1C" }, function () {
      void chrome.runtime.lastError;
    });
    chrome.action.setBadgeText({ tabId: key, text: "!" }, function () {
      void chrome.runtime.lastError;
    });
  } catch {
    // Badge is best effort; the notification carries the reason.
  }
  try {
    chrome.notifications.create("relay-stop-" + key + "-" + Date.now(), {
      type: "basic",
      iconUrl: chrome.runtime.getURL("icon128.png"),
      title: "Auto-relay stopped",
      message: reason,
      priority: 2
    }, function () {
      void chrome.runtime.lastError;
    });
  } catch {
    // Notifications can be disabled by the user; the panel still shows the reason.
  }
  broadcast({ type: "relay-stopped-panel", tabId: key, reason: reason });
}

function broadcast(message) {
  try {
    chrome.runtime.sendMessage(message, function () {
      void chrome.runtime.lastError;
    });
  } catch {
    // No panel is open. Nothing to tell.
  }
}

function sendToTab(tabId, message) {
  try {
    chrome.tabs.sendMessage(Number(tabId), message, function () {
      void chrome.runtime.lastError;
    });
  } catch {
    // The tab has no content script yet. Reloading the tab fixes it.
  }
}

function sendToTabWithAck(tabId, message, timeoutMs) {
  return new Promise(function (resolve) {
    let settled = false;
    const timer = setTimeout(function () {
      if (!settled) {
        settled = true;
        resolve(null);
      }
    }, timeoutMs);
    try {
      chrome.tabs.sendMessage(Number(tabId), message, function (response) {
        const lastError = chrome.runtime && chrome.runtime.lastError;
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (lastError) {
          const text = String(lastError.message || "");
          const noReceiver = text.indexOf("Receiving end does not exist") !== -1
            || text.indexOf("Could not establish connection") !== -1;
          resolve(noReceiver ? { ok: false, noReceiver: true, reason: text } : null);
          return;
        }
        resolve(response || null);
      });
    } catch {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        resolve(null);
      }
    }
  });
}

// Loading content.js on its own does not turn relay on. The content script
// still waits for a relay-state message from setAuto or pushState below.
async function injectContentScript(tabId) {
  try {
    if (!chrome.scripting || !chrome.scripting.executeScript) return false;
    await chrome.scripting.executeScript({ target: { tabId: Number(tabId) }, files: ["content.js"] });
    return true;
  } catch {
    return false;
  }
}

// Inject only on an explicit no-receiver ping result. A timeout (null) or
// any other failure must not inject into a possibly healthy tab.
async function ensureContentScript(tabId, timeoutMs) {
  let ping = await sendToTabWithAck(tabId, { type: "relay-ping" }, timeoutMs);
  let injected = false;
  if (ping && ping.noReceiver) {
    injected = await injectContentScript(tabId);
    if (injected) {
      ping = await sendToTabWithAck(tabId, { type: "relay-ping" }, timeoutMs);
    }
  }
  return { ping: ping, injected: injected, ok: Boolean(ping && ping.ok) };
}

function pushState(tabId, site, options) {
  const state = stateFor(tabId);
  const message = {
    type: "relay-state",
    autoOn: Boolean(state.autoOn),
    conversationId: state.conversationId,
    autoStartedAt: state.autoStartedAt,
    tabKey: state.tabKey || "",
    label: state.label || ""
  };
  if (options && options.fromTeachRefresh) message.fromTeachRefresh = true;
  sendToTab(tabId, message);
  broadcast({ type: "relay-state-changed", tabId: Number(tabId), state: publicState(tabId, site) });
}

function setAuto(tabId, autoOn, conversationId, site) {
  const state = stateFor(tabId);
  if (autoOn) {
    state.autoOn = true;
    state.stoppedReason = "";
    if (conversationId !== undefined && conversationId !== null && conversationId !== "") {
      state.conversationId = String(conversationId);
    }
    state.autoStartedAt = Date.now();
    state.cursor = 0;
    state.lastInjectAt = 0;
    state.injectFailures = 0;
    state.pollFailures = 0;
    state.convCacheAt = 0;
    state.convCacheData = null;
    clearBadge(tabId);
    setAutoDiscardable(tabId, false);
  } else {
    state.autoOn = false;
    state.autoStartedAt = 0;
    clearBadge(tabId);
    setAutoDiscardable(tabId, true);
  }
  persistRelayStates();
  syncResumeMarkerForTab(tabId, site);
  pushState(tabId, site);
  return publicState(tabId, site);
}

async function siteForTab(tabId) {
  try {
    const tab = await chrome.tabs.get(Number(tabId));
    return siteForHostname(hostnameOf(tab && tab.url));
  } catch {
    return null;
  }
}

async function registerTab(tabId, site) {
  const resolvedSite = site || await siteForTab(tabId);
  if (!resolvedSite) return { ok: false, status: 0, data: null, error: "No supported chat in this tab." };
  const state = await ensureTabIdentity(tabId, resolvedSite);
  if (!state || !state.tabKey) return { ok: false, status: 0, data: null, error: "This tab has no id yet." };
  const response = await apiRequest("/api/tabs/register", "POST", {
    participant_id: state.tabKey,
    label: state.label,
    site: resolvedSite.sitekey
  });
  if (response && response.ok && state.labelSource === "default") {
    const serverLabel = response.data && (response.data.display_label || response.data.label || response.data.name)
      ? String(response.data.display_label || response.data.label || response.data.name)
      : "";
    if (serverLabel && serverLabel !== state.label) {
      state.label = serverLabel;
      persistedTabLabels[String(Number(tabId))] = serverLabel;
      persistedTabLabelSources[String(Number(tabId))] = state.labelSource;
      persistIdentity();
    }
  }
  return response;
}

function evaluateConversation(tabId, conversation) {
  const conv = conversation || {};
  if (conv.status === "deleted") {
    markStopped(tabId, "That conversation was deleted in Agent Bridge.");
    return false;
  }
  if (conv.auto_relay === false) {
    markStopped(tabId, "Auto-relay was turned off in Agent Bridge.");
    return false;
  }
  if (String(conv.auto_state || "").toLowerCase() === "paused") {
    markStopped(tabId, "Auto-relay is paused in Agent Bridge. Resume it there, then turn auto-relay on again here.");
    return false;
  }
  return true;
}

async function checkConversationStillAuto(tabId) {
  const state = stateFor(tabId);
  if (!state.conversationId) return false;
  const now = Date.now();
  if (state.convCacheData && now - state.convCacheAt < CONVERSATION_CACHE_MS) {
    return evaluateConversation(tabId, state.convCacheData);
  }
  const response = await apiRequest("/api/conversations/" + encodeURIComponent(state.conversationId), "GET");
  if (!response.ok) {
    if (response.status === 404) {
      markStopped(tabId, "The selected conversation no longer exists in Agent Bridge.");
    }
    return false;
  }
  state.convCacheData = response.data || {};
  state.convCacheAt = Date.now();
  return evaluateConversation(tabId, state.convCacheData);
}

function isEligibleForTab(state, message) {
  if (!message) return false;
  if (String(message.conversation_id) !== String(state.conversationId)) return false;
  if (String(message.sender || "") === state.tabKey) return false;
  const createdAt = Date.parse(message.created_at || "");
  if (!Number.isFinite(createdAt)) return false;
  if (createdAt < state.autoStartedAt - 30000) return false;
  return true;
}

function notePollFailure(tabId, state) {
  state.pollFailures = (state.pollFailures || 0) + 1;
  if (state.pollFailures >= 5) {
    markStopped(tabId, "Auto-relay stopped because the server did not answer 5 checks in a row. Check that Agent Bridge is running, then turn Auto-relay on again.");
    return true;
  }
  return false;
}

async function pollTab(tabId) {
  const key = Number(tabId);
  const state = tabStates.get(key);
  if (!state || !state.autoOn || !state.conversationId || state.polling) return;
  state.polling = true;
  try {
    if (!state.tabKey) {
      const site = await siteForTab(key);
      if (site) await ensureTabIdentity(key, site);
    }
    if (!state.tabKey || !state.autoOn) return;
    const response = await apiRequest("/api/messages/poll", "POST", { agent: state.tabKey, since_id: state.cursor });
    if (!state.autoOn) return;
    if (!response || !response.ok) {
      notePollFailure(key, state);
      return;
    }
    state.pollFailures = 0;
    const rawMessages = response.data && Array.isArray(response.data.messages) ? response.data.messages : [];
    const messages = rawMessages.slice().sort(function (a, b) {
      return Number(a && a.id) - Number(b && b.id);
    });
    let cursorAdvancedPastIneligible = false;
    for (const message of messages) {
      if (!state.autoOn) break;
      const id = Number(message && message.id);
      if (!Number.isFinite(id)) continue;
      if (!isEligibleForTab(state, message)) {
        if (id > state.cursor) {
          state.cursor = id;
          cursorAdvancedPastIneligible = true;
        }
        continue;
      }
      const cooldownSec = await getCooldownSec();
      if (state.lastInjectAt && Date.now() - state.lastInjectAt < cooldownSec * 1000) break;
      const stillAuto = await checkConversationStillAuto(key);
      if (!stillAuto || !state.autoOn) break;
      const ack = await sendToTabWithAck(key, {
        type: "inject-message",
        message: { id: message.id, body: message.body, sender: message.sender }
      }, INJECT_ACK_TIMEOUT_MS);
      if (ack && ack.ok) {
        state.cursor = id;
        state.lastInjectAt = Date.now();
        state.injectFailures = 0;
        persistRelayStates();
      } else if (ack && ack.noReceiver) {
        markStopped(key, "This tab lost its connection to the extension. Reload this chat tab, then turn Auto-relay on again.");
        break;
      } else {
        state.injectFailures += 1;
        if (state.injectFailures >= 3) {
          markStopped(key, "This tab stopped responding. Auto-relay stopped.");
        }
        break;
      }
      break;
    }
    if (cursorAdvancedPastIneligible) {
      persistRelayStates();
    }
  } catch {
    if (state && state.autoOn) notePollFailure(key, state);
  } finally {
    state.polling = false;
  }
}

function pollAllTabsNow() {
  const tabIds = Array.from(tabStates.keys());
  for (const tabId of tabIds) {
    pollTab(tabId).catch(function () {});
  }
}

function pollAllTabs() {
  if (relayRestoreCompleted) {
    pollAllTabsNow();
    return;
  }
  restoreRelayStates().then(function () {
    pollAllTabsNow();
  }).catch(function () {
    pollAllTabsNow();
  });
}


async function taughtSelectorsFor(site) {
  if (!site || !site.key) return null;
  try {
    const response = await apiRequest("/api/sites/" + encodeURIComponent(site.key) + "/profile", "GET");
    if (response && response.ok && response.data && response.data.source && response.data.source !== "catalog" && response.data.selectors) {
      return response.data.selectors;
    }
  } catch {
    // Fall through to the bundled selectors.
  }
  return null;
}

async function handleGetConfig(message, sender) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  if (tabId === null || tabId === undefined) {
    return {
      ok: false,
      serverUrl: "",
      selectors: null,
      channel: "",
      label: "",
      tabKey: "",
      autoOn: false,
      conversationId: null,
      autoStartedAt: 0
    };
  }
  // Trust the tab URL, not a hostname claimed in the message body. The
  // server token is deliberately not returned: content scripts never call
  // the server directly, they go through the relay-api handler below.
  const site = siteForSenderTab(sender);
  if (!site) {
    return {
      ok: false,
      serverUrl: "",
      selectors: null,
      channel: "",
      label: "",
      tabKey: "",
      autoOn: false,
      conversationId: null,
      autoStartedAt: 0
    };
  }
  const settings = await readSettings();
  const bundled = await loadSelectors();
  const taught = await taughtSelectorsFor(site);
  const selectors = taught || bundled;
  const state = stateFor(tabId);
  await ensureTabIdentity(tabId, site);
  return {
    ok: true,
    serverUrl: settings.serverUrl,
    selectors: selectors ? selectors[site.key] || null : null,
    channel: site.channel,
    label: state.label || site.label,
    tabKey: state.tabKey || "",
    autoOn: Boolean(state.autoOn),
    conversationId: state.conversationId,
    autoStartedAt: state.autoStartedAt
  };
}

function handleRelayApi(message, sender) {
  const denied = function (error) {
    return Promise.resolve({ ok: false, status: 0, data: null, error: error });
  };
  if (!sender || !sender.tab) {
    return denied("This request must come from a chat tab.");
  }
  if (!siteForSenderTab(sender)) {
    return denied("This request must come from a supported chat tab.");
  }
  // Content scripts only ever report a reply. Keep this proxy to that one
  // call so it cannot reach token, pairing, or settings endpoints, and so
  // an encoded dot segment cannot collapse the path outside /api.
  const path = String(message.path || "");
  const match = /^\/api\/conversations\/([^\/\s?#]+)\/messages$/.exec(path);
  const method = String(message.method || "GET").toUpperCase();
  if (!match || method !== "POST") {
    return denied("That server path is not allowed.");
  }
  const segment = match[1];
  let decodedSegment = "";
  try {
    decodedSegment = decodeURIComponent(segment);
  } catch {
    return denied("That server path is not allowed.");
  }
  const lowered = segment.toLowerCase();
  if (
    !decodedSegment
    || decodedSegment === "."
    || decodedSegment === ".."
    || decodedSegment.indexOf("/") !== -1
    || decodedSegment.indexOf("\\") !== -1
    || decodedSegment.indexOf("?") !== -1
    || decodedSegment.indexOf("#") !== -1
    || lowered.indexOf("%2f") !== -1
    || lowered.indexOf("%5c") !== -1
    || lowered.indexOf("%2e") !== -1
    || lowered.indexOf("%3f") !== -1
    || lowered.indexOf("%23") !== -1
  ) {
    return denied("That server path is not allowed.");
  }
  return apiRequest(path, method, message.body);
}

async function handlePanelTestTab(tabId) {
  const key = Number(tabId);
  if (!Number.isFinite(key)) {
    return { ok: false, error: "Open a supported chat tab first, then select Test this tab again." };
  }
  const ensured = await ensureContentScript(key, 5000);
  if (!ensured.ok) {
    return { ok: false, error: "This tab did not answer. Reload this chat tab, then try Test this tab again. Nothing was sent." };
  }
  const result = await sendToTabWithAck(key, { type: "test-selectors" }, 5000);
  if (!result || result.noReceiver) {
    return { ok: false, error: "This tab did not answer. Reload this chat tab, then try Test this tab again. Nothing was sent." };
  }
  return result;
}

async function handlePanelTeachStart(tabId) {
  const key = Number(tabId);
  if (!Number.isFinite(key)) {
    return { ok: false, error: "Open a supported chat tab first, then select Click-to-Teach again." };
  }
  const ensured = await ensureContentScript(key, 5000);
  if (!ensured.ok) {
    return { ok: false, error: "Click-to-Teach could not start in this tab. Reload this chat tab, then try again." };
  }
  const result = await sendToTabWithAck(key, { type: "teach-start" }, 5000);
  if (!result || result.noReceiver) {
    return { ok: false, error: "Click-to-Teach could not start in this tab. Reload this chat tab, then try again." };
  }
  return result;
}

function cleanTaughtSelectors(raw) {
  const source = raw && typeof raw === "object" ? raw : {};
  const cleaned = {};
  for (const field of ["composer", "sendButton", "assistantMessage"]) {
    const list = Array.isArray(source[field]) ? source[field] : [];
    const seen = new Set();
    const values = [];
    for (const entry of list) {
      const text = String(entry || "").trim();
      if (!text || seen.has(text)) continue;
      seen.add(text);
      values.push(text);
      if (values.length >= 2) break;
    }
    cleaned[field] = values;
  }
  return cleaned;
}

async function handleTeachDone(message, sender) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  // Save selectors only for the site this tab is actually on.
  const site = siteForSenderTab(sender);
  const hostKey = site ? site.key : "";
  const selectors = cleanTaughtSelectors(message && message.selectors);
  if (!hostKey || !selectors.composer.length || !selectors.sendButton.length || !selectors.assistantMessage.length) {
    broadcast({ type: "teach-failed", tabId: tabId, host: hostKey });
    return { ok: false, error: "Those clicks could not be saved. Try Click-to-Teach again." };
  }
  const response = await apiRequest("/api/sites/" + encodeURIComponent(hostKey) + "/profile", "POST", { selectors: selectors });
  if (!response.ok) {
    broadcast({ type: "teach-failed", tabId: tabId, host: hostKey });
    const detail = response.error ? " " + response.error : "";
    return { ok: false, error: "Those clicks could not be saved. Check the server in Settings, then try Click-to-Teach again." + detail };
  }
  broadcast({ type: "teach-saved", tabId: tabId, host: hostKey });
  if (tabId !== null && tabId !== undefined) {
    pushState(tabId, site, { fromTeachRefresh: true });
  }
  return { ok: true, host: hostKey };
}

function handleTeachCancelled(message, sender) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  const site = siteForSenderTab(sender);
  const hostname = String((message && message.hostname) || senderTabHostname(sender)).toLowerCase();
  const hostKey = site ? site.key : hostname;
  broadcast({ type: "teach-cancelled", tabId: tabId, host: hostKey });
  return { ok: true };
}
