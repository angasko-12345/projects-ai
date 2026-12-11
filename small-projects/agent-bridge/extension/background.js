"use strict";

importScripts("channels.js", "background-relay.js", "background-teach.js");


const DEFAULT_SERVER = "http://127.0.0.1:6767";
const POLL_INTERVAL_MS = 4000;
const INJECT_ACK_TIMEOUT_MS = 15000;
const CONVERSATION_CACHE_MS = 15000;
const DEFAULT_COOLDOWN_SEC = 8;
const API_TIMEOUT_MS = 15000;
const RESUME_RELAY_KEY = "resumeRelay";
const RESUME_MAX_AGE_SEC = 24 * 60 * 60;
const RESUME_MAX_TABS = 20;

const tabStates = new Map();
let selectorsCache = null;
let selectorsPromise = null;
let persistedTabKeys = {};
let persistedTabLabels = {};
let persistedTabLabelSources = {};
let identityLoadPromise = null;
let persistedRelayStates = {};
let relayStatesLoaded = false;
let relayPersistQueued = false;
let relayRestorePromise = null;
let relayRestoreCompleted = false;
const relayStateTombstones = new Set();
let resumeWriteQueue = Promise.resolve();
let resumeMarkerCache = null;

if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
  Promise.resolve(chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true })).catch(function () {});
}

function siteForHostname(hostname) {
  const host = String(hostname || "").toLowerCase();
  if (!host) return null;
  for (const domain of Object.keys(SITE_CHANNELS)) {
    if (host === domain || host.endsWith("." + domain)) {
      return {
        key: domain,
        channel: SITE_CHANNELS[domain].channel,
        label: SITE_CHANNELS[domain].label,
        sitekey: SITE_CHANNELS[domain].sitekey
      };
    }
  }
  return null;
}

function hostnameOf(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}

function normalizeServerUrl(value) {
  const raw = String(value || "").trim().replace(/\/+$/, "");
  if (!raw) return "";
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  if (!parsed.hostname || parsed.username || parsed.password) return null;
  const hostname = parsed.hostname.toLowerCase();
  const loopback = hostname === "127.0.0.1" || hostname === "localhost" || hostname === "::1" || hostname === "[::1]";
  if (parsed.protocol === "http:" && !loopback) return null;
  return parsed.protocol + "//" + parsed.host;
}

function senderTabHostname(sender) {
  if (!sender || !sender.tab) return "";
  return hostnameOf(sender.tab.url || "");
}

function siteForSenderTab(sender) {
  return siteForHostname(senderTabHostname(sender));
}

function isOwnExtensionPage(sender) {
  if (!sender || !chrome.runtime || !chrome.runtime.id || sender.id !== chrome.runtime.id || sender.tab) return false;
  const url = String(sender.url || "");
  if (!url.startsWith("chrome-extension://" + chrome.runtime.id + "/")) return false;
  try {
    return new URL(url).pathname === "/sidepanel.html";
  } catch {
    return false;
  }
}

const PANEL_MESSAGE_TYPES = new Set([
  "panel-test-tab",
  "panel-teach-start",
  "panel-get-state",
  "panel-ensure-tabkey",
  "panel-set-auto",
  "panel-set-label",
  "panel-kill-all",
  "panel-set-conversation",
  "panel-stop",
  "panel-teach-cancel",
  "panel-radar-tabs",
  "panel-resume-check",
  "panel-resume-dismiss"
]);


function stateFor(tabId) {
  const key = Number(tabId);
  let state = tabStates.get(key);
  if (!state) {
    state = {
      autoOn: false,
      conversationId: null,
      stoppedReason: "",
      autoStartedAt: 0,
      tabKey: "",
      label: "",
      sitekey: "",
      cursor: 0,
      lastInjectAt: 0,
      injectFailures: 0,
      pollFailures: 0,
      labelSource: "",
      convCacheAt: 0,
      convCacheData: null,
      polling: false
    };
    tabStates.set(key, state);
  }
  return state;
}

async function ensureTabIdentity(tabId, site) {
  if (tabId === null || tabId === undefined || !site) return tabId === null || tabId === undefined ? null : stateFor(tabId);
  await loadPersistedIdentity();
  const key = Number(tabId);
  const state = stateFor(key);
  const idStr = String(key);
  const parsedExisting = parseTabKey(state.tabKey);
  if (parsedExisting && parsedExisting.sitekey === site.sitekey) {
    if (!state.label) {
      state.label = persistedTabLabels[idStr] || defaultLabelFor(site, parsedExisting.n);
      state.labelSource = labelSourceFor(site, parsedExisting.n, state.label, persistedTabLabelSources[idStr]);
    } else if (!state.labelSource) {
      state.labelSource = labelSourceFor(site, parsedExisting.n, state.label, persistedTabLabelSources[idStr]);
    }
    state.sitekey = site.sitekey;
    persistedTabKeys[idStr] = state.tabKey;
    persistedTabLabels[idStr] = state.label;
    persistedTabLabelSources[idStr] = state.labelSource;
    persistIdentity();
    return state;
  }
  const persistedKey = persistedTabKeys[idStr];
  const parsedPersisted = parseTabKey(persistedKey);
  if (parsedPersisted && parsedPersisted.sitekey === site.sitekey) {
    let usedByOther = false;
    for (const entry of tabStates.entries()) {
      if (entry[0] !== key && entry[1].tabKey === persistedKey) {
        usedByOther = true;
        break;
      }
    }
    if (!usedByOther) {
      state.tabKey = persistedKey;
      state.sitekey = site.sitekey;
      state.label = persistedTabLabels[idStr] || defaultLabelFor(site, parsedPersisted.n);
      state.labelSource = labelSourceFor(site, parsedPersisted.n, state.label, persistedTabLabelSources[idStr]);
      persistedTabLabels[idStr] = state.label;
      persistedTabLabelSources[idStr] = state.labelSource;
      persistIdentity();
      return state;
    }
  }
  const used = new Set();
  for (const entry of tabStates.entries()) {
    if (entry[0] === key) continue;
    const parsed = parseTabKey(entry[1].tabKey);
    if (parsed && parsed.sitekey === site.sitekey) used.add(parsed.n);
  }
  for (const otherIdStr of Object.keys(persistedTabKeys)) {
    if (otherIdStr === idStr) continue;
    const parsed = parseTabKey(persistedTabKeys[otherIdStr]);
    if (parsed && parsed.sitekey === site.sitekey) used.add(parsed.n);
  }
  let n = 1;
  while (used.has(n)) n += 1;
  state.tabKey = "tab:" + site.sitekey + "-" + n;
  state.sitekey = site.sitekey;
  state.label = persistedTabLabels[idStr] || defaultLabelFor(site, n);
  state.labelSource = persistedTabLabels[idStr]
    ? labelSourceFor(site, n, state.label, persistedTabLabelSources[idStr])
    : "default";
  persistedTabKeys[idStr] = state.tabKey;
  persistedTabLabels[idStr] = state.label;
  persistedTabLabelSources[idStr] = state.labelSource;
  persistIdentity();
  return state;
}

async function handlePanelRadarTabs() {
  if (!chrome.tabs || typeof chrome.tabs.query !== "function") {
    return { ok: true, tabs: [] };
  }
  const patterns = [];
  for (const domain of Object.keys(SITE_CHANNELS)) {
    patterns.push("*://" + domain + "/*");
    patterns.push("*://*." + domain + "/*");
  }
  let tabs = [];
  try {
    tabs = await chrome.tabs.query({ url: patterns });
  } catch {
    return { ok: true, tabs: [] };
  }
  const out = [];
  for (const tab of tabs || []) {
    if (!tab || tab.id === undefined || tab.id === null || !tab.url) continue;
    const site = siteForHostname(hostnameOf(tab.url));
    if (!site) continue;
    try {
      await ensureTabIdentity(tab.id, site);
    } catch {
      // Identity is best effort here; the row still lists the tab.
    }
    const entry = tabStates.get(Number(tab.id)) || stateFor(tab.id);
    out.push({
      tabId: Number(tab.id),
      label: entry.label || site.label,
      host: hostnameOf(tab.url),
      title: String(tab.title || "").slice(0, 80),
      autoOn: Boolean(entry.autoOn),
      tabKey: entry.tabKey || "",
      conversationId: entry.conversationId || null
    });
  }
  return { ok: true, tabs: out };
}

function publicState(tabId, site) {
  const state = stateFor(tabId);
  return {
    tabId: Number(tabId),
    autoOn: Boolean(state.autoOn),
    conversationId: state.conversationId,
    stoppedReason: state.stoppedReason,
    autoStartedAt: state.autoStartedAt,
    tabKey: state.tabKey || "",
    label: state.label || (site ? site.label : ""),
    labelSource: state.labelSource || "default",
    sitekey: state.sitekey || (site ? site.sitekey : ""),
    site: site || null
  };
}


function clearBadge(tabId) {
  try {
    chrome.action.setBadgeText({ tabId: Number(tabId), text: "" }, function () {
      void chrome.runtime.lastError;
    });
  } catch {
    // Tab may be gone. Nothing to clear.
  }
}

function setAutoDiscardable(tabId, value) {
  try {
    const result = chrome.tabs.update(Number(tabId), { autoDiscardable: Boolean(value) });
    if (result && result.catch) result.catch(function () {});
  } catch {
    // Tab may be gone, or the browser refused. Nothing more to do.
  }
}


function setupRelayAlarm() {
  try {
    if (!chrome.alarms || !chrome.alarms.create || !chrome.alarms.onAlarm || !chrome.alarms.onAlarm.addListener) return;
    chrome.alarms.create("relay-poll", { periodInMinutes: 0.5 });
    chrome.alarms.onAlarm.addListener(function (alarm) {
      if (!alarm || alarm.name !== "relay-poll") return;
      restoreRelayStates().then(function () {
        pollAllTabs();
      }).catch(function () {
        pollAllTabs();
      });
    });
  } catch {
    // Alarms are a backstop only. The 4s interval remains primary while the worker is alive.
  }
}

setupRelayAlarm();

setInterval(function () {
  pollAllTabs();
}, POLL_INTERVAL_MS);


chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
  const type = message && message.type;
  if (!type) return false;

  if (PANEL_MESSAGE_TYPES.has(type) && !isOwnExtensionPage(sender)) {
    sendResponse({ ok: false, error: "This request must come from the extension panel." });
    return false;
  }

  if (type === "relay-get-config") {
    handleGetConfig(message, sender).then(sendResponse).catch(function (error) {
      sendResponse({ ok: false, error: error && error.message ? error.message : "Config could not be loaded." });
    });
    return true;
  }

  if (type === "relay-api") {
    handleRelayApi(message, sender).then(sendResponse).catch(function (error) {
      sendResponse({ ok: false, status: 0, data: null, error: error && error.message ? error.message : "Request failed." });
    });
    return true;
  }

  if (type === "panel-test-tab") {
    handlePanelTestTab(message.tabId).then(sendResponse).catch(function (error) {
      sendResponse({ ok: false, error: error && error.message ? error.message : "This tab could not be tested." });
    });
    return true;
  }

  if (type === "panel-teach-start") {
    handlePanelTeachStart(message.tabId).then(sendResponse).catch(function (error) {
      sendResponse({ ok: false, error: error && error.message ? error.message : "Click-to-Teach could not start." });
    });
    return true;
  }

  if (type === "teach-done") {
    handleTeachDone(message, sender).then(sendResponse).catch(function (error) {
      sendResponse({ ok: false, error: error && error.message ? error.message : "Those clicks could not be saved." });
    });
    return true;
  }

  if (type === "teach-cancelled") {
    sendResponse(handleTeachCancelled(message, sender));
    return false;
  }

  if (type === "relay-stopped") {
    if (sender && sender.tab) {
      const reason = String(message.reason || "Auto-relay stopped for safety.").trim();
      markStopped(sender.tab.id, reason || "Auto-relay stopped for safety.");
    }
    sendResponse({ ok: true });
    return false;
  }

  if (type === "panel-get-state") {
    const tabId = Number(message.tabId);
    siteForTab(tabId).then(async function (site) {
      if (site) await ensureTabIdentity(tabId, site);
      if (message.conversationId !== undefined && message.conversationId !== null) {
        const state = stateFor(tabId);
        if (state.conversationId === null && message.conversationId !== "") {
          state.conversationId = String(message.conversationId);
        }
      }
      if (stateFor(tabId).autoOn) {
        const ensured = await ensureContentScript(tabId, 3000);
        if (ensured.ok && ensured.injected) pushState(tabId, site);
      }
      sendResponse(publicState(tabId, site));
    }).catch(function () {
      sendResponse(publicState(tabId, null));
    });
    return true;
  }

  if (type === "panel-ensure-tabkey") {
    const tabId = Number(message.tabId);
    siteForTab(tabId).then(async function (site) {
      if (!site) {
        sendResponse(publicState(tabId, null));
        return;
      }
      await ensureTabIdentity(tabId, site);
      await registerTab(tabId, site).catch(function () { return null; });
      sendResponse(publicState(tabId, site));
    }).catch(function () {
      sendResponse(publicState(tabId, null));
    });
    return true;
  }

  if (type === "panel-set-auto") {
    const tabId = Number(message.tabId);
    siteForTab(tabId).then(async function (site) {
      if (Boolean(message.autoOn)) {
        const registration = await registerTab(tabId, site).catch(function () { return null; });
        if (!registration || !registration.ok) {
          const blockedState = publicState(tabId, site);
          sendResponse(Object.assign(blockedState, {
            ok: false,
            error: (registration && registration.error) || "This tab could not be registered with Agent Bridge. Check the server in Settings, then turn Auto-relay on again."
          }));
          return;
        }
        // Before setAuto, so the relay-state push reaches a fresh content
        // script. A healthy tab answers the ping and is not injected again.
        const ensured = await ensureContentScript(tabId, 2500);
        if (!ensured.ok) {
          const blockedState = publicState(tabId, site);
          sendResponse(Object.assign(blockedState, {
            ok: false,
            error: "This tab did not answer. Reload this chat tab, then turn Auto-relay on again."
          }));
          return;
        }
      }
      const state = setAuto(tabId, Boolean(message.autoOn), message.conversationId, site);
      sendResponse(state);
    }).catch(function () {
      sendResponse(publicState(tabId, null));
    });
    return true;
  }

  if (type === "panel-set-label") {
    const tabId = Number(message.tabId);
    const label = String(message.label || "").trim();
    siteForTab(tabId).then(async function (site) {
      const state = stateFor(tabId);
      if (site) await ensureTabIdentity(tabId, site);
      if (label) {
        state.label = label;
        state.labelSource = "user";
        persistedTabLabels[String(tabId)] = label;
        persistedTabLabelSources[String(tabId)] = "user";
        if (state.tabKey) persistedTabKeys[String(tabId)] = state.tabKey;
        persistIdentity();
      }
      if (site && state.tabKey) {
        await registerTab(tabId, site).catch(function () { return null; });
      }
      const result = publicState(tabId, site);
      broadcast({ type: "relay-state-changed", tabId: tabId, state: result });
      sendResponse(result);
    }).catch(function () {
      sendResponse(publicState(tabId, null));
    });
    return true;
  }

  if (type === "panel-kill-all") {
    (async function () {
      const autoEntries = [];
      for (const entry of tabStates.entries()) {
        if (entry[1].autoOn) {
          autoEntries.push({ tabId: entry[0], conversationId: entry[1].conversationId });
        }
      }
      const distinctConversations = new Set();
      for (const item of autoEntries) {
        if (item.conversationId) distinctConversations.add(String(item.conversationId));
      }
      for (const item of autoEntries) {
        const site = await siteForTab(item.tabId);
        setAuto(item.tabId, false, null, site);
      }
      for (const conversationId of distinctConversations) {
        await apiRequest("/api/conversations/" + encodeURIComponent(conversationId) + "/stop", "POST", {});
      }
      sendResponse({ ok: true, stoppedTabs: autoEntries.length });
    })().catch(function () {
      sendResponse({ ok: true, stoppedTabs: 0 });
    });
    return true;
  }

  if (type === "panel-set-conversation") {
    const tabId = Number(message.tabId);
    const state = stateFor(tabId);
    state.conversationId = message.conversationId === "" || message.conversationId === null
      ? null
      : String(message.conversationId);
    state.convCacheAt = 0;
    state.convCacheData = null;
    siteForTab(tabId).then(async function (site) {
      if (site) await ensureTabIdentity(tabId, site);
      persistRelayStates();
      if (state.autoOn) syncResumeMarkerForTab(tabId, site);
      sendToTab(tabId, {
        type: "relay-state",
        autoOn: Boolean(state.autoOn),
        conversationId: state.conversationId,
        autoStartedAt: state.autoStartedAt,
        tabKey: state.tabKey || "",
        label: state.label || ""
      });
      sendResponse(publicState(tabId, site));
    });
    return true;
  }

  if (type === "panel-stop") {
    const tabId = Number(message.tabId);
    siteForTab(tabId).then(function (site) {
      sendResponse(setAuto(tabId, false, null, site));
    });
    return true;
  }

  if (type === "panel-teach-cancel") {
    const tabId = Number(message.tabId);
    if (Number.isFinite(tabId)) {
      sendToTab(tabId, { type: "teach-stop" });
    }
    sendResponse({ ok: true });
    return false;
  }

  if (type === "panel-resume-check") {
    handlePanelResumeCheck(message).then(sendResponse).catch(function () {
      sendResponse({ ok: true, marker: null });
    });
    return true;
  }

  if (type === "panel-resume-dismiss") {
    handlePanelResumeDismiss(message).then(sendResponse).catch(function () {
      sendResponse({ ok: true, marker: null });
    });
    return true;
  }

  if (type === "panel-radar-tabs") {
    handlePanelRadarTabs().then(sendResponse).catch(function (error) {
      sendResponse({ ok: false, tabs: [], error: error && error.message ? error.message : "Open chat tabs could not be listed." });
    });
    return true;
  }

  if (type === "panel-open-tab") {
    return false;
  }

  return false;
});

chrome.tabs.onRemoved.addListener(function (tabId) {
  const key = Number(tabId);
  const closingState = tabStates.get(key);
  const closingTabKey = closingState ? closingState.tabKey || "" : "";
  setAutoDiscardable(key, true);
  tabStates.delete(key);
  if (closingTabKey) removeResumeEntry(closingTabKey, hostForTabKey(closingTabKey)).catch(function () {});
  deletePersistedRelayState(key);
  loadPersistedIdentity().then(function () {
    delete persistedTabKeys[String(key)];
    delete persistedTabLabels[String(key)];
    delete persistedTabLabelSources[String(key)];
    persistIdentity();
  }).catch(function () {});
  broadcast({ type: "radar-tab-closed", tabId: key });
});

chrome.tabs.onUpdated.addListener(function (tabId, changeInfo) {
  if (changeInfo && changeInfo.url) {
    const key = Number(tabId);
    const state = stateFor(tabId);
    const previousTabKey = state.tabKey || "";
    if (previousTabKey) removeResumeEntry(previousTabKey, hostForTabKey(previousTabKey)).catch(function () {});
    state.autoOn = false;
    state.autoStartedAt = 0;
    state.stoppedReason = "";
    state.conversationId = null;
    state.tabKey = "";
    state.sitekey = "";
    state.label = "";
    state.labelSource = "";
    state.cursor = 0;
    state.lastInjectAt = 0;
    state.injectFailures = 0;
    state.pollFailures = 0;
    state.convCacheAt = 0;
    state.convCacheData = null;
    setAutoDiscardable(tabId, true);
    clearBadge(tabId);
    deletePersistedRelayState(key);
    const idStr = String(key);
    delete persistedTabKeys[idStr];
    delete persistedTabLabels[idStr];
    delete persistedTabLabelSources[idStr];
    persistIdentity();
    loadPersistedIdentity().then(function () {
      delete persistedTabKeys[idStr];
      delete persistedTabLabels[idStr];
      delete persistedTabLabelSources[idStr];
      persistIdentity();
    }).catch(function () {});
    pushState(tabId, siteForHostname(hostnameOf(changeInfo.url)));
  }
});

chrome.runtime.onInstalled.addListener(function () {
  loadSelectors();
  loadPersistedIdentity();
});

loadPersistedIdentity().then(function () {
  return restoreRelayStates();
}).then(function () {
  return checkResumeMarkerOnStartup();
}).catch(function () {});
