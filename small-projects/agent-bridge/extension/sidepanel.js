"use strict";

const DEFAULT_SERVER = "http://127.0.0.1:6767";
const API_TIMEOUT_MS = 20000;
const UNSUPPORTED_TEXT = "No supported chat in this tab. Open ChatGPT, Claude, AI Studio, or Gemini.";

const elements = {};
const state = {
  tabId: null,
  site: null,
  autoOn: false,
  conversationId: null,
  conversations: [],
  connected: null,
  counterTimer: null,
  tabKey: "",
  label: "",
  teachActive: false,
  pairingInFlight: false,
  pairBusy: false,
  resumeMarker: null,
  refreshGenerations: {}
};

function byId(id) {
  return document.getElementById(id);
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function makeOption(value, text) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = text;
  return option;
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

function serverBase() {
  return normalizeServerUrl(elements.serverUrlInput.value) || DEFAULT_SERVER;
}

function tokenValue() {
  return elements.tokenInput.value.trim();
}

function displayBase() {
  try {
    return new URL(serverBase()).host;
  } catch {
    return serverBase();
  }
}

function setMessage(text, isError) {
  elements.relayMessage.textContent = text || "";
  elements.relayMessage.classList.toggle("is-error", Boolean(isError));
  elements.relayMessage.hidden = !text;
}

function setFeedback(node, text, kind) {
  node.textContent = text || "";
  node.classList.remove("is-success", "is-error");
  if (kind) node.classList.add(kind);
}

function setTeachResult(text, kind) {
  if (!elements.teachResult) return;
  elements.teachResult.textContent = text || "";
  elements.teachResult.classList.remove("is-success", "is-error");
  if (kind) elements.teachResult.classList.add(kind);
  elements.teachResult.hidden = !text;
}

function testCount(data, field) {
  if (!data) return 0;
  const counts = data.counts && typeof data.counts === "object" ? data.counts : {};
  if (typeof counts[field] === "number") return counts[field];
  if (typeof data[field] === "number") return data[field];
  return 0;
}

function renderTestLines(lines) {
  if (!elements.testTabResult) return;
  clearNode(elements.testTabResult);
  for (const line of lines) {
    const row = document.createElement("p");
    row.className = "test-result-line";
    row.textContent = line;
    elements.testTabResult.appendChild(row);
  }
  elements.testTabResult.hidden = lines.length === 0;
}

function renderTestResult(data) {
  if (!data || data.ok === false) {
    const detail = data && data.error ? String(data.error) : "This tab did not answer. Reload this chat tab, then try Test this tab again.";
    renderTestLines([detail, "Nothing was sent."]);
    return;
  }
  const composerVisible = data.composerVisible === true || data.visibleComposer === true || testCount(data, "composer") > 0;
  const highlighted = (data.highlighted && typeof data.highlighted === "object" ? data.highlighted : (data.flashed && typeof data.flashed === "object" ? data.flashed : {}));
  const hint = function (field) { return highlighted[field] ? " (highlighted)" : ""; };
  renderTestLines([
    composerVisible ? "Message box: found" + hint("composer") : "Message box: not found yet",
    testCount(data, "sendButton") > 0 ? "Send button: found" + hint("sendButton") : "Send button: not found yet (it may appear after typing)",
    testCount(data, "assistantMessage") > 0 ? "Reply area: found" + hint("assistantMessage") : "Reply area: not found yet",
    testCount(data, "loginMarker") > 0 ? "Sign-in check: a sign-in prompt was found on this page" : "Sign-in check: clear",
    testCount(data, "captchaMarker") > 0 ? "CAPTCHA check: a check was found on this page" : "CAPTCHA check: clear",
    testCount(data, "streamingIndicator") > 0 ? "Reply in progress: shown" : "Reply in progress: not shown",
    "Nothing was sent."
  ]);
}

async function testThisTab() {
  if (!elements.testTabButton) return;
  if (!state.site || state.tabId === null || state.tabId === undefined) {
    renderTestLines(["Open a supported chat tab first, then select Test this tab again.", "Nothing was sent."]);
    return;
  }
  elements.testTabButton.disabled = true;
  renderTestLines(["Testing this tab. Nothing will be sent."]);
  try {
    const response = await sendToBackground({ type: "panel-test-tab", tabId: state.tabId });
    renderTestResult(response);
  } catch (error) {
    renderTestResult({ ok: false, error: "This tab did not answer. Reload this chat tab, then try Test this tab again." });
  } finally {
    elements.testTabButton.disabled = !state.site;
  }
}

async function teachThisSite() {
  if (!elements.teachButton) return;
  if (!state.site || state.tabId === null || state.tabId === undefined) {
    setTeachResult("Open a supported chat tab first, then select Click-to-Teach again.", "is-error");
    return;
  }
  elements.teachButton.disabled = true;
  try {
    const response = await sendToBackground({ type: "panel-teach-start", tabId: state.tabId });
    if (!response || response.ok === false) {
      state.teachActive = false;
      elements.teachButton.disabled = false;
      setTeachResult(response && response.error ? String(response.error) : "Click-to-Teach could not start in this tab. Reload this chat tab, then try again.", "is-error");
      return;
    }
    state.teachActive = true;
    setTeachResult("Click-to-Teach is on in the tab. Click the message box there, then follow the steps. Press Escape to stop.", "");
  } catch (error) {
    state.teachActive = false;
    elements.teachButton.disabled = false;
    setTeachResult("Click-to-Teach could not start in this tab. Reload this chat tab, then try again.", "is-error");
  }
}

async function parseJson(response) {
  const text = await response.text();
  if (!text) return {};
  try {
    return JSON.parse(text);
  } catch {
    return { error: "The server sent a reply the panel could not read." };
  }
}

function fetchWithTimeout(url, options, timeoutMs) {
  let controller = null;
  let timer = null;
  if (typeof AbortController !== "undefined") {
    controller = new AbortController();
    timer = setTimeout(function () {
      try { controller.abort(); } catch { /* already settled */ }
    }, timeoutMs || API_TIMEOUT_MS);
  }
  const finalOptions = Object.assign({}, options || {}, {
    signal: controller ? controller.signal : undefined
  });
  let pending;
  try {
    pending = fetch(url, finalOptions);
  } catch (error) {
    if (timer) clearTimeout(timer);
    throw error;
  }
  return Promise.resolve(pending).then(
    function (value) {
      if (timer) clearTimeout(timer);
      return value;
    },
    function (error) {
      if (timer) clearTimeout(timer);
      throw error;
    }
  );
}

async function api(path, options) {
  const settings = options || {};
  const headers = { "Content-Type": "application/json" };
  const token = tokenValue();
  if (token) headers["X-Agent-Bridge-Token"] = token;
  const response = await fetchWithTimeout(serverBase() + path, {
    method: settings.method || "GET",
    headers: headers,
    // The token header must not be carried to a redirect target.
    redirect: "error",
    body: settings.body === undefined ? undefined : JSON.stringify(settings.body)
  }, settings.timeoutMs);
  const data = await parseJson(response);
  if (!response.ok) {
    throw new Error(data.error || ("Request failed with status " + response.status + "."));
  }
  return data;
}

function migrateLegacyServerUrl(value) {
  if (!value) return "";
  try {
    const parsed = new URL(value);
    const loopback = parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
    if (loopback && parsed.port === "8765") return DEFAULT_SERVER;
  } catch {
    return "";
  }
  return "";
}

function storageGet(callback) {
  if (!chrome.storage || !chrome.storage.local) {
    callback(new Error("Extension storage is not available in this context."));
    return;
  }
  chrome.storage.local.get(["serverUrl", "token", "relayCooldownSec"], function (items) {
    const lastError = chrome.runtime && chrome.runtime.lastError;
    if (lastError) {
      callback(new Error(lastError.message || "Stored settings could not be read."));
      return;
    }
    callback(null, items || {});
  });
}

function storageSet(values, callback) {
  if (!chrome.storage || !chrome.storage.local) {
    callback(new Error("Extension storage is not available in this context."));
    return;
  }
  chrome.storage.local.set(values, function () {
    const lastError = chrome.runtime && chrome.runtime.lastError;
    if (lastError) {
      callback(new Error(lastError.message || "Settings could not be saved."));
      return;
    }
    callback(null);
  });
}

function sendToBackground(message) {
  return new Promise(function (resolve) {
    try {
      chrome.runtime.sendMessage(message, function (response) {
        void chrome.runtime.lastError;
        resolve(response || null);
      });
    } catch {
      resolve(null);
    }
  });
}

function siteForHostname(hostname) {
  const host = String(hostname || "").toLowerCase();
  for (const entry of HOST_CHANNELS) {
    if (host === entry[0] || host.endsWith("." + entry[0])) {
      return { key: entry[0], channel: entry[1], label: entry[2] };
    }
  }
  return null;
}

function updateTabChip() {
  if (!elements.tabChip) return;
  elements.tabChip.textContent = state.tabKey ? "This tab: " + state.tabKey : "This tab: not assigned yet.";
  if (elements.tabLabelInput && document.activeElement !== elements.tabLabelInput) {
    elements.tabLabelInput.value = state.label || "";
  }
}

function updateStatus() {
  const connectionText = state.connected === null
    ? "Checking the server."
    : state.connected
      ? "Connected to " + displayBase() + "."
      : "Server not reachable at " + displayBase() + ".";
  const siteText = state.site ? "Detected chat: " + state.site.label + "." : UNSUPPORTED_TEXT;
  elements.statusLine.textContent = connectionText + " " + siteText;
  updateTabChip();
}

function clampCooldown(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return 8;
  return Math.min(60, Math.max(5, Math.round(number)));
}

function conversationIncludesTab(conversation) {
  if (!state.tabKey || !conversation || !Array.isArray(conversation.participants)) return false;
  for (const participant of conversation.participants) {
    if (typeof participant === "string" && participant === state.tabKey) return true;
    if (participant && typeof participant === "object") {
      const values = [participant.participant_id, participant.id, participant.agent, participant.name];
      for (const value of values) {
        if (String(value || "") === state.tabKey) return true;
      }
    }
  }
  return false;
}

async function checkHealth() {
  elements.connectionStatus.textContent = "Checking connection to " + displayBase() + ".";
  try {
    await api("/api/health");
    state.connected = true;
    elements.connectionStatus.textContent = "Connected to " + displayBase() + ".";
  } catch (error) {
    state.connected = false;
    elements.connectionStatus.textContent = "Server not reachable at " + displayBase() + ". " + error.message;
  }
  updateStatus();
  return state.connected;
}

async function redeemPairingCode() {
  if (!elements.pairCodeInput || !elements.pairFeedback) return;
  const code = elements.pairCodeInput.value.trim();
  if (!code) {
    setFeedback(elements.pairFeedback, "Paste the code from Agent Bridge first, then select Pair. Next action: open Agent Bridge GUI Connections, select Allow Extension, then paste that code here.", "is-error");
    elements.pairCodeInput.focus();
    return;
  }
  if (state.pairingInFlight) return;
  state.pairingInFlight = true;
  if (elements.pairSubmitButton) elements.pairSubmitButton.disabled = true;
  try {
    const response = await fetchWithTimeout(serverBase() + "/api/pairing/redeem", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      redirect: "error",
      body: JSON.stringify({ code: code })
    });
    const data = await parseJson(response);
    if (!response.ok) {
      throw new Error(data.error || ("Pairing failed with status " + response.status + "."));
    }
    const token = data && data.token ? String(data.token) : "";
    if (!token) {
      throw new Error("The server reply did not include a token.");
    }
    await new Promise(function (resolve, reject) {
      storageSet({ serverUrl: serverBase(), token: token }, function (error) {
        if (error) {
          reject(error);
          return;
        }
        resolve();
      });
    });
    elements.tokenInput.value = token;
    elements.pairCodeInput.value = "";
    await checkHealth();
    setFeedback(elements.pairFeedback, "Paired. Token saved on this computer.", "is-success");
  } catch (error) {
    setFeedback(elements.pairFeedback, "Pairing did not finish. Cause: " + error.message + " Next action: open Agent Bridge GUI Connections, select Allow Extension again, paste the new code here within 2 minutes, then select Pair.", "is-error");
  } finally {
    state.pairingInFlight = false;
    if (elements.pairSubmitButton) elements.pairSubmitButton.disabled = false;
  }
}

async function detectTab() {
  let tabs = null;
  try {
    if (!chrome.tabs || !chrome.tabs.query) throw new Error("Tab access is not available here.");
    tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  } catch {
    return { tabId: null, site: null };
  }
  const tab = tabs && tabs[0];
  if (!tab || !tab.url) return { tabId: null, site: null };
  let hostname = "";
  try {
    hostname = new URL(tab.url).hostname;
  } catch {
    return { tabId: tab.id, site: null };
  }
  return { tabId: tab.id, site: siteForHostname(hostname) };
}

async function syncBackgroundState() {
  if (state.tabId === null || state.tabId === undefined) return;
  const response = await sendToBackground({
    type: "panel-get-state",
    tabId: state.tabId,
    conversationId: state.conversationId
  });
  if (!response) return;
  state.autoOn = Boolean(response.autoOn);
  if (response.tabKey !== undefined) state.tabKey = String(response.tabKey || "");
  if (response.label !== undefined) state.label = String(response.label || "");
  updateTabChip();
  if (response.conversationId !== undefined) {
    state.conversationId = response.conversationId === null ? null : String(response.conversationId);
  }
  if (response.stoppedReason && !state.autoOn) setMessage(response.stoppedReason, true);
}

function hideResumeBanner() {
  state.resumeMarker = null;
  if (elements.resumeBanner) elements.resumeBanner.hidden = true;
}

async function checkResumePrompt() {
  if (!elements.resumeBanner) return null;
  if (!state.site || state.tabId === null || state.tabId === undefined || state.autoOn) {
    hideResumeBanner();
    return null;
  }
  let response = null;
  try {
    response = await sendToBackground({
      type: "panel-resume-check",
      tabId: state.tabId,
      tabKey: state.tabKey || "",
      host: state.site && state.site.key ? String(state.site.key) : ""
    });
  } catch {
    response = null;
  }
  const marker = response && response.marker ? response.marker : null;
  if (!marker || state.autoOn) {
    hideResumeBanner();
    return null;
  }
  if (marker.tabKey && state.tabKey && String(marker.tabKey) !== String(state.tabKey)) {
    hideResumeBanner();
    return null;
  }
  if (!marker.conversationId) {
    hideResumeBanner();
    return null;
  }
  state.resumeMarker = marker;
  elements.resumeBanner.hidden = false;
  return marker;
}

async function resumeAutoRelay() {
  const marker = state.resumeMarker;
  if (!marker || !marker.conversationId || !state.site || state.tabId === null || state.tabId === undefined) {
    hideResumeBanner();
    return;
  }
  const conversationId = String(marker.conversationId);
  if (elements.resumeYesButton) elements.resumeYesButton.disabled = true;
  try {
    try {
      const current = await api("/api/conversations/" + encodeURIComponent(conversationId));
      const payload = { auto_relay: true };
      if (current && String(current.auto_state || "").toLowerCase() === "paused") payload.reset_turns = true;
      await api("/api/conversations/" + encodeURIComponent(conversationId) + "/auto", { method: "POST", body: payload });
    } catch (error) {
      setMessage("Auto-relay did not start on the server. Check the connection in Settings, then try again. " + error.message, true);
      return;
    }
    const response = await sendToBackground({
      type: "panel-set-auto",
      tabId: state.tabId,
      autoOn: true,
      conversationId: conversationId
    });
    if (!response || response.autoOn !== true) {
      const detail = response && response.error ? String(response.error) : "Auto-relay did not start. Reload this chat tab, then try again.";
      setMessage(detail, true);
      return;
    }
    state.autoOn = true;
    state.conversationId = conversationId;
    if (response.tabKey !== undefined) state.tabKey = String(response.tabKey || state.tabKey);
    if (elements.autoToggle) elements.autoToggle.checked = true;
    hideResumeBanner();
    if (elements.conversationSelect) {
      const exists = Array.from(elements.conversationSelect.options || []).some(function (item) { return String(item.value) === conversationId; });
      if (!exists && elements.conversationSelect.appendChild) {
        elements.conversationSelect.appendChild(makeOption(conversationId, "Conversation " + conversationId));
      }
      try { elements.conversationSelect.value = conversationId; } catch { /* select is best effort here */ }
    }
    setMessage("Auto-relay is on for this tab.", false);
    updateRelayControls();
    if (state.autoOn) startCounter();
  } finally {
    if (elements.resumeYesButton) elements.resumeYesButton.disabled = false;
  }
}

async function dismissResumePrompt() {
  const marker = state.resumeMarker;
  try {
    if (state.tabId !== null && state.tabId !== undefined) {
      await sendToBackground({
        type: "panel-resume-dismiss",
        tabId: state.tabId,
        tabKey: (marker && marker.tabKey) || state.tabKey || "",
        host: (marker && marker.host) || (state.site && state.site.key ? String(state.site.key) : "")
      });
    }
  } catch {
    // Hiding below still applies for this panel session.
  } finally {
    hideResumeBanner();
  }
}

async function loadConversations() {
  const previous = elements.conversationSelect.value;
  if (!state.site) {
    elements.conversationSelect.disabled = true;
    return;
  }
  let filtered = [];
  try {
    const data = await api("/api/conversations?status=open");
    const all = Array.isArray(data.conversations) ? data.conversations : [];
    filtered = all.filter(function (item) {
      return item.channel === state.site.channel || conversationIncludesTab(item);
    });
  } catch (error) {
    elements.conversationSelect.disabled = true;
    setMessage("Conversations could not be loaded. Check the server and token in Settings. " + error.message, true);
    return;
  }
  clearNode(elements.conversationSelect);
  elements.conversationSelect.appendChild(makeOption("", "Choose a conversation"));
  state.conversations = filtered;
  for (const conversation of state.conversations) {
    const title = conversation.title || ("Conversation " + conversation.id);
    elements.conversationSelect.appendChild(makeOption(String(conversation.id), title));
  }
  elements.conversationSelect.disabled = state.conversations.length === 0;
  const wanted = state.conversationId || previous;
  if (wanted && state.conversations.some(function (item) { return String(item.id) === String(wanted); })) {
    elements.conversationSelect.value = String(wanted);
    state.conversationId = String(wanted);
  } else {
    elements.conversationSelect.value = "";
    if (state.conversationId) {
      state.conversationId = null;
      await sendToBackground({ type: "panel-set-conversation", tabId: state.tabId, conversationId: "" });
    }
  }
  if (!state.conversations.length) {
    setMessage("No conversations for " + state.site.label + " yet. Create one in Agent Bridge first.", false);
  }
}

function updateRelayControls() {
  elements.autoToggle.checked = state.autoOn;
  elements.autoToggle.disabled = !state.site || state.conversations.length === 0;
  elements.stopButton.disabled = !state.autoOn;
  if (elements.testTabButton) elements.testTabButton.disabled = !state.site;
  if (elements.teachButton) elements.teachButton.disabled = !state.site || state.teachActive;
}

function stopCounter() {
  if (state.counterTimer) {
    clearInterval(state.counterTimer);
    state.counterTimer = null;
  }
}

function pickNumber(source, keys) {
  for (const key of keys) {
    if (!source || source[key] === undefined || source[key] === null || source[key] === "") continue;
    const value = Number(source[key]);
    if (Number.isFinite(value)) return value;
  }
  return null;
}

async function refreshTurnCounter() {
  if (!state.autoOn || !state.conversationId) {
    elements.turnCounter.textContent = "Turn count shows while auto-relay is on.";
    return;
  }
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(state.conversationId));
    const turn = pickNumber(data, ["auto_turns_used", "turn_count", "turns", "auto_turn", "current_turn"]);
    const max = pickNumber(data, ["max_turns", "auto_max_turns", "turn_limit"]);
    if (turn === null) {
      elements.turnCounter.textContent = "Turn count is not available from the server yet.";
    } else {
      elements.turnCounter.textContent = "Turn " + turn + " / " + (max === null ? 5 : max);
    }
  } catch {
    elements.turnCounter.textContent = "Turn count is not available right now.";
  }
}

function startCounter() {
  stopCounter();
  refreshTurnCounter();
  state.counterTimer = setInterval(function () {
    refreshTurnCounter();
  }, 5000);
}

async function refresh() {
  const detected = await detectTab();
  const genKey = detected.tabId === null || detected.tabId === undefined ? "none" : String(detected.tabId);
  const generation = (state.refreshGenerations[genKey] || 0) + 1;
  state.refreshGenerations[genKey] = generation;
  const isCurrent = function () {
    return state.refreshGenerations[genKey] === generation && state.tabId === detected.tabId;
  };
  state.tabId = detected.tabId;
  state.site = detected.site;
  state.teachActive = false;
  if (!state.site) {
    state.autoOn = false;
    state.conversationId = null;
    state.tabKey = "";
    state.label = "";
    stopCounter();
  }
  await syncBackgroundState();
  if (!isCurrent()) return;
  updateStatus();
  await checkHealth();
  if (!isCurrent()) return;
  await loadConversations();
  if (!isCurrent()) return;
  updateRelayControls();
  if (state.autoOn) startCounter();
  else stopCounter();
  await checkResumePrompt();
  if (!isCurrent()) return;
  loadRadarTabs();
}

async function refreshOpenTabs() {
  if (!elements.openTabsList) return;
  clearNode(elements.openTabsList);
  if (elements.openTabsEmpty) elements.openTabsEmpty.hidden = true;
  if (elements.pairTabsFeedback) setFeedback(elements.pairTabsFeedback, "", "");
  if (!state.site) {
    if (elements.pairTabsFeedback) {
      setFeedback(elements.pairTabsFeedback, "Open this panel from a supported chat tab first, then select Refresh open chats.", "is-error");
    }
    return;
  }
  let tabs = null;
  try {
    if (!chrome.tabs || !chrome.tabs.query) throw new Error("Tab access is not available here.");
    const urlPatterns = [];
    for (const entry of HOST_CHANNELS) {
      urlPatterns.push("*://" + entry[0] + "/*");
      urlPatterns.push("*://*." + entry[0] + "/*");
    }
    tabs = await chrome.tabs.query({ url: urlPatterns });
  } catch (error) {
    if (elements.pairTabsFeedback) {
      setFeedback(elements.pairTabsFeedback, "Open chats could not be listed. Cause: " + error.message + " Next action: reload this chat tab, then select Refresh open chats again.", "is-error");
    }
    return;
  }
  const others = [];
  for (const tab of tabs || []) {
    if (!tab || !tab.url || tab.id === state.tabId) continue;
    let hostname = "";
    try {
      hostname = new URL(tab.url).hostname;
    } catch {
      continue;
    }
    const site = siteForHostname(hostname);
    if (!site) continue;
    others.push({ tab: tab, site: site });
  }
  if (!others.length) {
    if (elements.openTabsEmpty) elements.openTabsEmpty.hidden = false;
    return;
  }
  for (const entry of others) {
    const item = document.createElement("li");
    item.className = "open-tab-row";
    const labelBox = document.createElement("span");
    labelBox.className = "open-tab-label";
    labelBox.textContent = entry.site.label;
    if (entry.tab.title && entry.tab.title !== entry.site.label) {
      const titleLine = document.createElement("span");
      titleLine.className = "open-tab-title";
      titleLine.textContent = String(entry.tab.title).slice(0, 80);
      labelBox.appendChild(titleLine);
    }
    item.appendChild(labelBox);
    const addButton = document.createElement("button");
    addButton.type = "button";
    addButton.className = "button secondary";
    addButton.textContent = "Add";
    addButton.dataset.tabId = String(entry.tab.id);
    addButton.dataset.label = entry.site.label;
    addButton.setAttribute("aria-label", "Add " + entry.site.label);
    item.appendChild(addButton);
    elements.openTabsList.appendChild(item);
  }
}

async function pairWithOpenTab(otherTabId, otherLabel, button) {
  if (state.pairBusy) return;
  if (elements.pairTabsFeedback) setFeedback(elements.pairTabsFeedback, "", "");
  if (!state.site || state.tabId === null || state.tabId === undefined) {
    if (elements.pairTabsFeedback) {
      setFeedback(elements.pairTabsFeedback, "Open this panel from a supported chat tab first, then pick Add next to another chat.", "is-error");
    }
    return;
  }
  state.pairBusy = true;
  if (button) button.disabled = true;
  try {
    let thisResponse = await sendToBackground({ type: "panel-ensure-tabkey", tabId: state.tabId });
    if (thisResponse && thisResponse.tabKey !== undefined) {
      state.tabKey = String(thisResponse.tabKey || "");
      if (thisResponse.label !== undefined) state.label = String(thisResponse.label || "");
      updateTabChip();
    }
    if (!state.tabKey) {
      await syncBackgroundState();
    }
    const thisKey = state.tabKey;
    if (!thisKey) throw new Error("This tab could not be registered yet. Reload this chat tab, then try Add again.");
    thisResponse = thisResponse || {};
    const otherResponse = await sendToBackground({ type: "panel-ensure-tabkey", tabId: Number(otherTabId) });
    const otherKey = otherResponse && otherResponse.tabKey ? String(otherResponse.tabKey) : "";
    if (!otherKey) throw new Error("That tab could not be registered yet. Open that tab once, then select Refresh open chats and try Add again.");
    const thisLabel = String(thisResponse.label || state.label || state.site.label || "This chat");
    const otherResolvedLabel = String((otherResponse && otherResponse.label) || otherLabel || "Other chat");
    const title = thisLabel + " + " + otherResolvedLabel;
    const data = await api("/api/conversations", {
      method: "POST",
      body: { title: title, channel: "shared", pair_participants: [thisKey, otherKey] }
    });
    const created = data && data.conversation ? data.conversation : data;
    const newId = created && created.id !== undefined ? created.id : null;
    if (newId === null || newId === undefined) throw new Error("The server reply did not include the new chat.");
    const newIdText = String(newId);
    await sendToBackground({ type: "panel-set-conversation", tabId: state.tabId, conversationId: newIdText });
    state.conversationId = newIdText;
    try {
      await api("/api/conversations/" + encodeURIComponent(newIdText) + "/auto", { method: "POST", body: { auto_relay: true } });
    } catch {
      // The panel switch below still turns auto-relay on for this tab.
    }
    const autoResponse = await sendToBackground({
      type: "panel-set-auto",
      tabId: state.tabId,
      autoOn: true,
      conversationId: newIdText
    });
    state.autoOn = autoResponse && autoResponse.autoOn !== undefined ? Boolean(autoResponse.autoOn) : true;
    if (elements.conversationSelect) {
      const exists = Array.from(elements.conversationSelect.options).some(function (item) { return item.value === newIdText; });
      if (!exists) elements.conversationSelect.appendChild(makeOption(newIdText, title));
      elements.conversationSelect.value = newIdText;
      elements.conversationSelect.disabled = false;
    }
    if (!state.conversations.some(function (item) { return String(item.id) === newIdText; })) {
      state.conversations.push({ id: newId, title: title, channel: "shared" });
    }
    if (elements.autoToggle) elements.autoToggle.checked = state.autoOn;
    updateRelayControls();
    if (state.autoOn) startCounter();
    const doneText = "Paired. Turn Auto-relay on in the other tab too.";
    if (elements.pairTabsFeedback) setFeedback(elements.pairTabsFeedback, doneText, "is-success");
    setMessage(doneText, false);
  } catch (error) {
    if (elements.pairTabsFeedback) {
      setFeedback(elements.pairTabsFeedback, "Pairing did not finish. Cause: " + error.message + " Next action: check the server and token in Settings, open the other tab once, then select Refresh open chats and try Add again.", "is-error");
    }
  } finally {
    state.pairBusy = false;
    if (button) button.disabled = false;
  }
}

function radarRowTabId(row) {
  if (!row) return "";
  if (row.dataset && row.dataset.tabId !== undefined && row.dataset.tabId !== null && String(row.dataset.tabId) !== "") {
    return String(row.dataset.tabId);
  }
  const queue = row.children ? Array.prototype.slice.call(row.children) : [];
  while (queue.length) {
    const node = queue.shift();
    if (!node) continue;
    if (node.dataset && node.dataset.tabId !== undefined && node.dataset.tabId !== null && String(node.dataset.tabId) !== "") {
      return String(node.dataset.tabId);
    }
    if (node.children) {
      for (const child of node.children) queue.push(child);
    }
  }
  return "";
}

function removeRadarTabRow(tabId) {
  if (!elements.radarList || tabId === null || tabId === undefined) return false;
  const wanted = String(tabId);
  const rows = elements.radarList.children ? Array.prototype.slice.call(elements.radarList.children) : [];
  for (const row of rows) {
    if (radarRowTabId(row) !== wanted) continue;
    try {
      if (row.parentNode && typeof row.parentNode.removeChild === "function") {
        row.parentNode.removeChild(row);
      } else if (typeof elements.radarList.removeChild === "function") {
        elements.radarList.removeChild(row);
      } else if (typeof row.remove === "function") {
        row.remove();
      } else {
        continue;
      }
    } catch {
      return false;
    }
    if (elements.radarEmpty && elements.radarList.children && elements.radarList.children.length === 0) {
      elements.radarEmpty.hidden = false;
    }
    return true;
  }
  return false;
}

async function loadRadarTabs() {
  if (!elements.radarList) return;
  if (elements.radarFeedback) setFeedback(elements.radarFeedback, "", "");
  const response = await sendToBackground({ type: "panel-radar-tabs" });
  const tabs = response && Array.isArray(response.tabs) ? response.tabs : [];
  clearNode(elements.radarList);
  if (elements.radarEmpty) elements.radarEmpty.hidden = tabs.length !== 0;
  if (!tabs.length) {
    if (elements.radarFeedback) {
      setFeedback(elements.radarFeedback, response && response.ok === false ? "Radar tabs could not be listed. Reload this chat tab, then select Refresh radar again." : "No open chat tabs found.", "is-error");
    }
    return;
  }
  for (const entry of tabs) {
    if (!entry || entry.tabId === undefined || entry.tabId === null) continue;
    const item = document.createElement("li");
    item.className = "open-tab-row";
    item.dataset.tabId = String(entry.tabId);
    const labelBox = document.createElement("span");
    labelBox.className = "open-tab-label";
    const labelText = String(entry.label || entry.host || "Chat tab");
    labelBox.textContent = Number(entry.tabId) === Number(state.tabId) ? labelText + " (this tab)" : labelText;
    const metaParts = [];
    if (entry.host) metaParts.push(String(entry.host));
    if (entry.title) metaParts.push(String(entry.title).slice(0, 80));
    if (entry.tabKey) metaParts.push(String(entry.tabKey));
    metaParts.push(entry.autoOn ? "Auto-relay on" : "Auto-relay off");
    const metaLine = document.createElement("span");
    metaLine.className = "open-tab-title";
    metaLine.textContent = metaParts.join(" - ");
    labelBox.appendChild(metaLine);
    item.appendChild(labelBox);
    const actions = document.createElement("span");
    actions.className = "radar-actions";
    const testButton = document.createElement("button");
    testButton.type = "button";
    testButton.className = "button secondary";
    testButton.textContent = "Test";
    testButton.dataset.radarAction = "test";
    testButton.dataset.tabId = String(entry.tabId);
    testButton.dataset.label = labelText;
    testButton.setAttribute("aria-label", "Test " + labelText);
    actions.appendChild(testButton);
    const teachButton = document.createElement("button");
    teachButton.type = "button";
    teachButton.className = "button secondary";
    teachButton.textContent = "Teach";
    teachButton.dataset.radarAction = "teach";
    teachButton.dataset.tabId = String(entry.tabId);
    teachButton.dataset.label = labelText;
    teachButton.setAttribute("aria-label", "Teach " + labelText);
    actions.appendChild(teachButton);
    item.appendChild(actions);
    elements.radarList.appendChild(item);
  }
  if (elements.radarFeedback) {
    setFeedback(elements.radarFeedback, tabs.length + " open chat tab(s) listed.", "is-success");
  }
}

async function testRadarTab(tabId, label, button) {
  if (button) button.disabled = true;
  if (elements.radarFeedback) setFeedback(elements.radarFeedback, "", "");
  try {
    const response = await sendToBackground({ type: "panel-test-tab", tabId: Number(tabId) });
    renderTestResult(response);
    if (elements.radarFeedback) {
      if (response && response.ok === false) {
        setFeedback(elements.radarFeedback, "Test for " + label + " did not finish: " + (response.error || "that tab did not answer. Reload it, then try Test again."), "is-error");
      } else {
        setFeedback(elements.radarFeedback, "Test finished for " + label + ". See the details in Relay above.", "is-success");
      }
    }
  } catch {
    if (elements.radarFeedback) setFeedback(elements.radarFeedback, "Test for " + label + " did not finish. Reload that tab, then try Test again.", "is-error");
  } finally {
    if (button) button.disabled = false;
  }
}

async function teachRadarTab(tabId, label, button) {
  if (button) button.disabled = true;
  if (elements.radarFeedback) setFeedback(elements.radarFeedback, "", "");
  try {
    const response = await sendToBackground({ type: "panel-teach-start", tabId: Number(tabId) });
    if (!response || response.ok === false) {
      setTeachResult(response && response.error ? String(response.error) : "Click-to-Teach could not start in the " + label + " tab. Reload that tab, then try Teach again.", "is-error");
      if (elements.radarFeedback) setFeedback(elements.radarFeedback, "Teach did not start for " + label + ".", "is-error");
      return;
    }
    setTeachResult("Click-to-Teach is on in the " + label + " tab. Click the message box there, then follow the steps. Press Escape to stop.", "");
    if (elements.radarFeedback) setFeedback(elements.radarFeedback, "Teach is on in the " + label + " tab.", "is-success");
  } catch {
    setTeachResult("Click-to-Teach could not start in the " + label + " tab. Reload that tab, then try Teach again.", "is-error");
  } finally {
    if (button) button.disabled = false;
  }
}

function bindEvents() {
  if (typeof window !== "undefined" && window.addEventListener) {
    window.addEventListener("pagehide", function () {
      if (state.teachActive && state.tabId !== null && state.tabId !== undefined) {
        sendToBackground({ type: "panel-teach-cancel", tabId: state.tabId });
      }
    });
  }
  elements.settingsForm.addEventListener("submit", function (event) {
    event.preventDefault();
    const raw = elements.serverUrlInput.value.trim();
    const normalized = raw ? normalizeServerUrl(raw) : DEFAULT_SERVER;
    if (!normalized) {
      setFeedback(elements.settingsFeedback, "Settings were not saved. Server URL must be https://... or http:// on this computer (127.0.0.1, localhost, or ::1), with no username or password.", "is-error");
      elements.serverUrlInput.focus();
      return;
    }
    elements.serverUrlInput.value = normalized;
    storageSet({ serverUrl: elements.serverUrlInput.value.trim(), token: tokenValue() }, async function (error) {
      if (error) {
        setFeedback(elements.settingsFeedback, "Settings were not saved. " + error.message, "is-error");
        return;
      }
      setFeedback(elements.settingsFeedback, "Settings saved on this computer.", "is-success");
      await refresh();
    });
  });

  elements.checkConnectionButton.addEventListener("click", function () {
    checkHealth();
  });

  if (elements.pairButton && elements.pairSection) {
    elements.pairButton.addEventListener("click", function () {
      elements.pairSection.hidden = false;
      if (elements.pairCodeInput) elements.pairCodeInput.focus();
    });
  }

  if (elements.pairSubmitButton) {
    elements.pairSubmitButton.addEventListener("click", function () {
      redeemPairingCode();
    });
  }

  if (elements.pairCodeInput) {
    elements.pairCodeInput.addEventListener("keydown", function (event) {
      if (event.key !== "Enter") return;
      event.preventDefault();
      redeemPairingCode();
    });
  }

  elements.conversationSelect.addEventListener("change", async function () {
    state.conversationId = elements.conversationSelect.value || null;
    await sendToBackground({
      type: "panel-set-conversation",
      tabId: state.tabId,
      conversationId: state.conversationId || ""
    });
    if (!state.conversationId && state.autoOn) {
      state.autoOn = false;
      elements.autoToggle.checked = false;
      stopCounter();
      await sendToBackground({ type: "panel-set-auto", tabId: state.tabId, autoOn: false });
      setMessage("Auto-relay is off because no conversation is selected.", false);
    }
    updateRelayControls();
    if (state.autoOn) refreshTurnCounter();
  });

  elements.autoToggle.addEventListener("change", async function () {
    if (elements.autoToggle.checked) {
      const conversationId = elements.conversationSelect.value;
      if (!conversationId) {
        elements.autoToggle.checked = false;
        setMessage("Choose a conversation first, then turn on auto-relay.", true);
        return;
      }
      elements.autoToggle.disabled = true;
      try {
        const current = await api("/api/conversations/" + encodeURIComponent(conversationId));
        const payload = { auto_relay: true };
        if (String(current.auto_state || "").toLowerCase() === "paused") payload.reset_turns = true;
        await api("/api/conversations/" + encodeURIComponent(conversationId) + "/auto", { method: "POST", body: payload });
      } catch (error) {
        elements.autoToggle.checked = false;
        elements.autoToggle.disabled = false;
        setMessage("Auto-relay did not start on the server. Check the connection in Settings, then try again. " + error.message, true);
        return;
      }
      elements.autoToggle.disabled = false;
      const response = await sendToBackground({
        type: "panel-set-auto",
        tabId: state.tabId,
        autoOn: true,
        conversationId: conversationId
      });
      if (!response || response.autoOn !== true) {
        elements.autoToggle.checked = false;
        setMessage("Auto-relay did not start. Reload this chat tab, then try again.", true);
        return;
      }
      state.autoOn = true;
      state.conversationId = conversationId;
      setMessage("Auto-relay is on for this tab.", false);
      startCounter();
    } else {
      if (state.conversationId) {
        try {
          await api("/api/conversations/" + encodeURIComponent(state.conversationId) + "/stop", { method: "POST", body: {} });
        } catch {
          // Local stop still applies; the STOP button retries the server call.
        }
      }
      await sendToBackground({ type: "panel-set-auto", tabId: state.tabId, autoOn: false });
      state.autoOn = false;
      stopCounter();
      setMessage("Auto-relay is off for this tab.", false);
    }
    updateRelayControls();
  });

  elements.stopButton.addEventListener("click", async function () {
    elements.stopButton.disabled = true;
    const conversationId = state.conversationId || elements.conversationSelect.value;
    let warning = "";
    if (conversationId) {
      try {
        await api("/api/conversations/" + encodeURIComponent(conversationId) + "/stop", {
          method: "POST",
          body: {}
        });
      } catch (error) {
        warning = " The server did not confirm a stop, so pause it in Agent Bridge too. " + error.message;
      }
    }
    await sendToBackground({ type: "panel-stop", tabId: state.tabId });
    state.autoOn = false;
    elements.autoToggle.checked = false;
    stopCounter();
    setMessage("Auto-relay is off." + warning, Boolean(warning));
    updateRelayControls();
  });

  if (elements.saveLabelButton) {
    elements.saveLabelButton.addEventListener("click", async function () {
      const label = elements.tabLabelInput.value.trim();
      if (!label) {
        setMessage("Type a name for this tab first.", true);
        return;
      }
      elements.saveLabelButton.disabled = true;
      const response = await sendToBackground({
        type: "panel-set-label",
        tabId: state.tabId,
        label: label
      });
      elements.saveLabelButton.disabled = false;
      if (!response) {
        setMessage("Name could not be saved. Reload this chat tab, then try again.", true);
        return;
      }
      if (response.tabKey !== undefined) state.tabKey = String(response.tabKey || "");
      if (response.label !== undefined) state.label = String(response.label || label);
      updateTabChip();
      setMessage("Name saved for this tab.", false);
    });
  }

  if (elements.cooldownInput) {
    elements.cooldownInput.addEventListener("change", function () {
      const value = clampCooldown(elements.cooldownInput.value);
      elements.cooldownInput.value = String(value);
      storageSet({ relayCooldownSec: value }, function (error) {
        if (error) {
          setMessage("Seconds between sends could not be saved. " + error.message, true);
        } else {
          setMessage("Seconds between sends saved.", false);
        }
      });
    });
  }

  if (elements.testTabButton) {
    elements.testTabButton.addEventListener("click", function () {
      testThisTab();
    });
  }

  if (elements.teachButton) {
    elements.teachButton.addEventListener("click", function () {
      teachThisSite();
    });
  }

  if (elements.resumeYesButton) {
    elements.resumeYesButton.addEventListener("click", function () {
      resumeAutoRelay();
    });
  }

  if (elements.resumeDismissButton) {
    elements.resumeDismissButton.addEventListener("click", function () {
      dismissResumePrompt();
    });
  }

  if (elements.killAllButton) {
    elements.killAllButton.addEventListener("click", async function () {
      elements.killAllButton.disabled = true;
      const response = await sendToBackground({ type: "panel-kill-all" });
      const stoppedTabs = response && Number.isFinite(Number(response.stoppedTabs)) ? Number(response.stoppedTabs) : 0;
      await refresh();
      state.autoOn = false;
      elements.autoToggle.checked = false;
      stopCounter();
      updateRelayControls();
      elements.killAllButton.disabled = false;
      setMessage("Auto-relay stopped for " + stoppedTabs + " tab(s).", false);
    });
  }

  if (elements.refreshTabsButton) {
    elements.refreshTabsButton.addEventListener("click", function () {
      refreshOpenTabs();
    });
  }

  if (elements.refreshRadarButton) {
    elements.refreshRadarButton.addEventListener("click", function () {
      loadRadarTabs();
    });
  }

  if (elements.radarList) {
    elements.radarList.addEventListener("click", function (event) {
      const target = event.target && event.target.closest ? event.target.closest("button[data-radar-action]") : null;
      if (!target) return;
      if (target.dataset.radarAction === "test") {
        testRadarTab(target.dataset.tabId, target.dataset.label || "that tab", target);
      } else if (target.dataset.radarAction === "teach") {
        teachRadarTab(target.dataset.tabId, target.dataset.label || "that tab", target);
      }
    });
  }

  if (elements.openTabsList) {
    elements.openTabsList.addEventListener("click", function (event) {
      const target = event.target && event.target.closest ? event.target.closest("button[data-tab-id]") : null;
      if (!target) return;
      pairWithOpenTab(target.dataset.tabId, target.dataset.label || "", target);
    });
  }

  if (chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener(function (message) {
      if (!message) return;
      if (message.type === "radar-tab-closed") {
        removeRadarTabRow(message.tabId);
        return;
      }
      if (message.tabId !== state.tabId) return;
      if (message.type === "relay-stopped-panel") {
        state.autoOn = false;
        elements.autoToggle.checked = false;
        stopCounter();
        hideResumeBanner();
        setMessage(String(message.reason || "Auto-relay stopped for safety."), true);
        updateRelayControls();
      } else if (message.type === "relay-state-changed") {
        state.autoOn = Boolean(message.state && message.state.autoOn);
        if (message.state && message.state.tabKey !== undefined) state.tabKey = String(message.state.tabKey || "");
        if (message.state && message.state.label !== undefined) state.label = String(message.state.label || "");
        updateTabChip();
        elements.autoToggle.checked = state.autoOn;
        if (state.autoOn) startCounter();
        else stopCounter();
        updateRelayControls();
        checkResumePrompt();
      } else if (message.type === "teach-saved") {
        state.teachActive = false;
        if (elements.teachButton) elements.teachButton.disabled = !state.site;
        setTeachResult("Saved. This site now uses your taught selectors. Reload the extension once, then this tab is ready.", "is-success");
      } else if (message.type === "teach-cancelled") {
        state.teachActive = false;
        if (elements.teachButton) elements.teachButton.disabled = !state.site;
        setTeachResult("Teach cancelled.", "");
      } else if (message.type === "teach-failed") {
        state.teachActive = false;
        if (elements.teachButton) elements.teachButton.disabled = !state.site;
        setTeachResult("Those clicks could not be saved. Check the server in Settings, then try Click-to-Teach again.", "is-error");
      }
    });
  }

  if (chrome.tabs) {
    chrome.tabs.onActivated.addListener(function () {
      refresh();
    });
    chrome.tabs.onUpdated.addListener(function (tabId, changeInfo) {
      if (changeInfo && changeInfo.url && tabId === state.tabId) refresh();
    });
  }
}

function init() {
  const ids = [
    "statusLine", "conversationSelect", "autoToggle", "turnCounter", "relayMessage", "stopButton",
    "settingsForm", "serverUrlInput", "tokenInput", "settingsFeedback", "checkConnectionButton",
    "connectionStatus", "tabChip", "tabLabelInput", "saveLabelButton", "cooldownInput", "killAllButton",
    "pairButton", "pairSection", "pairCodeInput", "pairSubmitButton", "pairFeedback",
    "pairTabsPanel", "refreshTabsButton", "openTabsList", "openTabsEmpty", "pairTabsFeedback",
    "testTabButton", "testTabResult", "teachButton", "teachResult",
    "radarList", "radarEmpty", "radarFeedback", "refreshRadarButton",
    "resumeBanner", "resumeYesButton", "resumeDismissButton"
  ];
  for (const id of ids) elements[id] = byId(id);
  setMessage("", false);
  bindEvents();

  storageGet(function (error, items) {
    if (error) {
      setFeedback(elements.settingsFeedback, "Saved settings could not be loaded. " + error.message, "is-error");
    } else if (items) {
      const migrated = migrateLegacyServerUrl(items.serverUrl ? String(items.serverUrl) : "");
      if (migrated) {
        storageSet({ serverUrl: migrated }, function () {});
        elements.serverUrlInput.value = migrated;
      } else if (items.serverUrl) {
        elements.serverUrlInput.value = normalizeServerUrl(String(items.serverUrl)) || DEFAULT_SERVER;
      }
      if (items.token) elements.tokenInput.value = String(items.token);
      if (elements.cooldownInput) {
        elements.cooldownInput.value = String(clampCooldown(items.relayCooldownSec === undefined ? 8 : items.relayCooldownSec));
      }
    }
    refresh();
  });
}

document.addEventListener("DOMContentLoaded", init);
