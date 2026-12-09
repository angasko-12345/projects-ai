"use strict";

const DEFAULT_SERVER = "http://127.0.0.1:6767";
const SITE_CHANNELS = {
  "chatgpt.com": { channel: "consumer:chatgpt", label: "ChatGPT" },
  "claude.ai": { channel: "consumer:claude", label: "Claude" },
  "aistudio.google.com": { channel: "consumer:aistudio", label: "AI Studio" },
  "gemini.google.com": { channel: "consumer:gemini", label: "Gemini" }
};

const tabStates = new Map();
let selectorsCache = null;
let selectorsPromise = null;

if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
  Promise.resolve(chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true })).catch(function () {});
}

function siteForHostname(hostname) {
  const host = String(hostname || "").toLowerCase();
  if (!host) return null;
  for (const domain of Object.keys(SITE_CHANNELS)) {
    if (host === domain || host.endsWith("." + domain)) {
      return { key: domain, channel: SITE_CHANNELS[domain].channel, label: SITE_CHANNELS[domain].label };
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

function stateFor(tabId) {
  const key = Number(tabId);
  let state = tabStates.get(key);
  if (!state) {
    state = { autoOn: false, conversationId: null, stoppedReason: "", autoStartedAt: 0 };
    tabStates.set(key, state);
  }
  return state;
}

function publicState(tabId, site) {
  const state = stateFor(tabId);
  return {
    tabId: Number(tabId),
    autoOn: Boolean(state.autoOn),
    conversationId: state.conversationId,
    stoppedReason: state.stoppedReason,
    autoStartedAt: state.autoStartedAt,
    site: site || null
  };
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
        selectorsCache = {};
        return selectorsCache;
      });
  }
  return selectorsPromise;
}

function readSettings() {
  return new Promise(function (resolve) {
    chrome.storage.local.get(["serverUrl", "token"], function (items) {
      const stored = items || {};
      let serverUrl = String(stored.serverUrl || "").trim().replace(/\/+$/, "");
      if (!serverUrl) serverUrl = DEFAULT_SERVER;
      try {
        const parsed = new URL(serverUrl);
        const loopback = parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
        if (loopback && parsed.port === "8765") serverUrl = DEFAULT_SERVER;
      } catch {
        serverUrl = DEFAULT_SERVER;
      }
      resolve({ serverUrl: serverUrl, token: String(stored.token || "") });
    });
  });
}

async function apiRequest(path, method, body) {
  const settings = await readSettings();
  const headers = { "Content-Type": "application/json" };
  if (settings.token) headers["X-Agent-Bridge-Token"] = settings.token;
  let response;
  try {
    response = await fetch(settings.serverUrl + path, {
      method: method || "GET",
      headers: headers,
      body: body === undefined || body === null ? undefined : JSON.stringify(body)
    });
  } catch (error) {
    return { ok: false, status: 0, data: null, error: "Server not reachable. " + (error && error.message ? error.message : "") };
  }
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

function clearBadge(tabId) {
  try {
    chrome.action.setBadgeText({ tabId: Number(tabId), text: "" }, function () {
      void chrome.runtime.lastError;
    });
  } catch {
    // Tab may be gone. Nothing to clear.
  }
}

function markStopped(tabId, reason) {
  const key = Number(tabId);
  const state = stateFor(key);
  state.autoOn = false;
  state.stoppedReason = reason;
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

function pushState(tabId, site) {
  const state = stateFor(tabId);
  sendToTab(tabId, {
    type: "relay-state",
    autoOn: Boolean(state.autoOn),
    conversationId: state.conversationId,
    autoStartedAt: state.autoStartedAt
  });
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
    clearBadge(tabId);
  } else {
    state.autoOn = false;
    state.autoStartedAt = 0;
    clearBadge(tabId);
  }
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

async function handleGetConfig(message, sender) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  const hostname = String(message.hostname || hostnameOf(sender && sender.tab ? sender.tab.url : "")).toLowerCase();
  const site = siteForHostname(hostname);
  const settings = await readSettings();
  const selectors = site ? await loadSelectors() : {};
  const state = tabId === null ? { autoOn: false, conversationId: null, autoStartedAt: 0 } : stateFor(tabId);
  return {
    ok: Boolean(site),
    serverUrl: settings.serverUrl,
    token: settings.token,
    selectors: site && selectors ? selectors[site.key] || null : null,
    channel: site ? site.channel : "",
    label: site ? site.label : "",
    autoOn: Boolean(state.autoOn),
    conversationId: state.conversationId,
    autoStartedAt: state.autoStartedAt
  };
}

function handleRelayApi(message, sender) {
  if (!sender || !sender.tab) {
    return Promise.resolve({ ok: false, status: 0, data: null, error: "This request must come from a chat tab." });
  }
  const path = String(message.path || "");
  if (!/^\/api\/[A-Za-z0-9_./?=&%+-]*$/.test(path) || path.indexOf("..") !== -1) {
    return Promise.resolve({ ok: false, status: 0, data: null, error: "That server path is not allowed." });
  }
  const method = String(message.method || "GET").toUpperCase();
  if (method !== "GET" && method !== "POST") {
    return Promise.resolve({ ok: false, status: 0, data: null, error: "That request method is not allowed." });
  }
  return apiRequest(path, method, message.body);
}

chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
  const type = message && message.type;
  if (!type) return false;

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
    siteForTab(tabId).then(function (site) {
      if (message.conversationId !== undefined && message.conversationId !== null) {
        const state = stateFor(tabId);
        if (state.conversationId === null && message.conversationId !== "") {
          state.conversationId = String(message.conversationId);
        }
      }
      sendResponse(publicState(tabId, site));
    }).catch(function () {
      sendResponse(publicState(tabId, null));
    });
    return true;
  }

  if (type === "panel-set-auto") {
    const tabId = Number(message.tabId);
    siteForTab(tabId).then(function (site) {
      const state = setAuto(tabId, Boolean(message.autoOn), message.conversationId, site);
      sendResponse(state);
    });
    return true;
  }

  if (type === "panel-set-conversation") {
    const tabId = Number(message.tabId);
    const state = stateFor(tabId);
    state.conversationId = message.conversationId === "" || message.conversationId === null
      ? null
      : String(message.conversationId);
    siteForTab(tabId).then(function (site) {
      sendToTab(tabId, {
        type: "relay-state",
        autoOn: Boolean(state.autoOn),
        conversationId: state.conversationId,
        autoStartedAt: state.autoStartedAt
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

  if (type === "panel-open-tab") {
    return false;
  }

  return false;
});

chrome.tabs.onRemoved.addListener(function (tabId) {
  tabStates.delete(Number(tabId));
});

chrome.tabs.onUpdated.addListener(function (tabId, changeInfo) {
  if (changeInfo && changeInfo.url) {
    const state = stateFor(tabId);
    state.autoOn = false;
    state.autoStartedAt = 0;
    state.stoppedReason = "";
    clearBadge(tabId);
  }
});

chrome.runtime.onInstalled.addListener(function () {
  loadSelectors();
});
