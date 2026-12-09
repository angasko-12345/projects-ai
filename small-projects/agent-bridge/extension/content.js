"use strict";

(function () {
  const POLL_INTERVAL_MS = 5000;
  const SEND_COOLDOWN_MS = 5000;
  const DEBOUNCE_MS = 1200;
  const STREAM_CHECK_MS = 1500;
  const ASSISTANT_GRACE_MS = 45000;
  const CONFIG_RETRY_MS = 2000;
  const CONFIG_MAX_ATTEMPTS = 8;

  const state = {
    ready: false,
    autoOn: false,
    conversationId: null,
    autoStartedAt: 0,
    channel: "",
    label: "",
    selectors: null,
    serverUrl: "",
    token: "",
    lastReportedHash: "",
    idleHash: "",
    idleSeenAt: 0,
    stopReason: "",
    reportInFlight: false,
    sinceId: 0,
    lastSendAt: 0,
    pollTimer: null,
    checkTimer: null,
    debounceTimer: null,
    generation: 0,
    configAttempts: 0,
    pendingState: null
  };

  function sendRuntime(message) {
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

  function clearTimers() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    if (state.checkTimer) {
      clearTimeout(state.checkTimer);
      state.checkTimer = null;
    }
    if (state.debounceTimer) {
      clearTimeout(state.debounceTimer);
      state.debounceTimer = null;
    }
  }

  function isVisible(element) {
    if (!element || !element.isConnected) return false;
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = window.getComputedStyle(element);
    if (style.visibility === "hidden" || style.display === "none") return false;
    return Number(style.opacity || "1") > 0.05;
  }

  function candidateList(name) {
    const list = state.selectors && state.selectors[name];
    return Array.isArray(list) ? list : [];
  }

  function firstVisible(name) {
    for (const selector of candidateList(name)) {
      let nodes;
      try {
        nodes = document.querySelectorAll(selector);
      } catch {
        continue;
      }
      for (const node of nodes) {
        if (isVisible(node)) return node;
      }
    }
    return null;
  }

  function lastMatching(name) {
    for (const selector of candidateList(name)) {
      let nodes;
      try {
        nodes = document.querySelectorAll(selector);
      } catch {
        continue;
      }
      if (nodes.length) return nodes[nodes.length - 1];
    }
    return null;
  }

  function anyVisible(name) {
    return Boolean(firstVisible(name));
  }

  function readText(element) {
    if (!element) return "";
    const value = element.innerText || element.textContent || "";
    return String(value).trim();
  }

  function hashText(text) {
    let hash = 0x811c9dc5;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 0x01000193);
    }
    return (hash >>> 0).toString(16) + ":" + text.length;
  }

  function markerReason() {
    if (anyVisible("captchaMarker")) return "This site is showing a CAPTCHA check. Auto-relay stopped.";
    if (anyVisible("loginMarker")) return "This site is asking you to sign in. Auto-relay stopped.";
    return "";
  }

  function findEnabledSendButton() {
    for (const selector of candidateList("sendButton")) {
      let nodes;
      try {
        nodes = document.querySelectorAll(selector);
      } catch {
        continue;
      }
      for (const node of nodes) {
        if (!isVisible(node)) continue;
        if (node.disabled) continue;
        if (node.getAttribute("aria-disabled") === "true") continue;
        return node;
      }
    }
    return null;
  }

  function verifyPage() {
    const marker = markerReason();
    if (marker) {
      stopRelay(marker);
      return false;
    }
    if (!firstVisible("composer")) {
      stopRelay("The message box was not found on this page. Auto-relay stopped.");
      return false;
    }
    if (!firstVisible("sendButton") && !findEnabledSendButton()) {
      stopRelay("The Send button was not found on this page. Auto-relay stopped.");
      return false;
    }
    if (!lastMatching("assistantMessage") && Date.now() - state.autoStartedAt > ASSISTANT_GRACE_MS) {
      stopRelay("No reply area was found on this page. Auto-relay stopped.");
      return false;
    }
    return true;
  }

  function stopRelay(reason) {
    if (state.stopReason) return;
    state.stopReason = String(reason || "Auto-relay stopped for safety.");
    state.autoOn = false;
    state.pendingState = null;
    clearTimers();
    sendRuntime({ type: "relay-stopped", reason: state.stopReason, hostname: window.location.hostname });
  }

  function setNativeValue(element, text) {
    const isArea = element.tagName === "TEXTAREA";
    const prototype = isArea ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(prototype, "value");
    if (descriptor && descriptor.set) descriptor.set.call(element, text);
    else element.value = text;
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function fillComposer(element, text) {
    if (!element) return false;
    if (element.tagName === "TEXTAREA" || element.tagName === "INPUT") {
      element.focus();
      setNativeValue(element, text);
      return true;
    }
    if (element.isContentEditable) {
      element.focus();
      try {
        const selection = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(element);
        selection.removeAllRanges();
        selection.addRange(range);
        const inserted = document.execCommand("insertText", false, text);
        if (inserted) return true;
      } catch {
        // Fall through to the direct text fallback below.
      }
      element.textContent = text;
      try {
        element.dispatchEvent(new InputEvent("input", { bubbles: true, data: text, inputType: "insertText" }));
      } catch {
        element.dispatchEvent(new Event("input", { bubbles: true }));
      }
      return true;
    }
    return false;
  }

  async function refreshConversation() {
    if (!state.conversationId) return false;
    const response = await sendRuntime({
      type: "relay-api",
      method: "GET",
      path: "/api/conversations/" + encodeURIComponent(state.conversationId)
    });
    if (!response) return false;
    if (response.status === 404) {
      stopRelay("The selected conversation no longer exists in Agent Bridge.");
      return false;
    }
    if (!response.ok) return false;
    const conversation = response.data || {};
    if (conversation.auto_relay === false) {
      stopRelay("Auto-relay was turned off in Agent Bridge.");
      return false;
    }
    if (String(conversation.auto_state || "").toLowerCase() === "paused") {
      stopRelay("Auto-relay is paused in Agent Bridge. Resume it there, then turn auto-relay on again here.");
      return false;
    }
    return true;
  }

  const seenMessageIds = new Set();

  function isEligibleMessage(message) {
    if (!message) return false;
    const id = Number(message.id);
    if (!Number.isFinite(id) || seenMessageIds.has(id)) return false;
    const sender = String(message.sender || "");
    if (sender === state.channel) return false;
    if (state.label && sender === state.label) return false;
    if (String(message.conversation_id) !== String(state.conversationId)) return false;
    const createdAt = Date.parse(message.created_at || "");
    if (Number.isFinite(createdAt) && createdAt < state.autoStartedAt - 2000) return false;
    return true;
  }

  async function sendBridgeMessage(message) {
    if (!state.autoOn) return false;
    const stillAllowed = await refreshConversation();
    if (!stillAllowed || !state.autoOn) return false;
    const marker = markerReason();
    if (marker) {
      stopRelay(marker);
      return false;
    }
    const body = String(message.body || "").trim();
    if (!body) {
      seenMessageIds.add(Number(message.id));
      return true;
    }
    const composer = firstVisible("composer");
    if (!composer) {
      stopRelay("The message box was not found on this page. Auto-relay stopped.");
      return false;
    }
    const filled = fillComposer(composer, body);
    if (!filled) {
      stopRelay("The message box could not be filled. Auto-relay stopped.");
      return false;
    }
    const sendButton = findEnabledSendButton();
    if (!sendButton) {
      stopRelay("The Send button was not found on this page. Auto-relay stopped.");
      return false;
    }
    try {
      sendButton.click();
    } catch {
      stopRelay("The Send button could not be pressed. Auto-relay stopped.");
      return false;
    }
    state.lastSendAt = Date.now();
    state.idleHash = "";
    seenMessageIds.add(Number(message.id));
    return true;
  }

  async function pollTick() {
    if (!state.autoOn || !state.conversationId) return;
    if (!verifyPage()) return;
    const response = await sendRuntime({
      type: "relay-api",
      method: "POST",
      path: "/api/messages/poll",
      body: { agent: state.channel, since_id: state.sinceId }
    });
    if (!response || !response.ok || !state.autoOn) return;
    const messages = response.data && Array.isArray(response.data.messages) ? response.data.messages : [];
    if (!messages.length) return;
    let maxId = state.sinceId;
    for (const message of messages) {
      const id = Number(message.id);
      if (Number.isFinite(id) && id > maxId) maxId = id;
    }
    const candidate = messages.find(isEligibleMessage);
    if (!candidate) {
      state.sinceId = maxId;
      return;
    }
    if (Date.now() - state.lastSendAt < SEND_COOLDOWN_MS) return;
    const sent = await sendBridgeMessage(candidate);
    if (sent) {
      state.sinceId = Math.max(state.sinceId, Number(candidate.id) || 0);
    }
  }

  function startPolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(function () {
      pollTick().catch(function () {});
    }, POLL_INTERVAL_MS);
    pollTick().catch(function () {});
  }

  async function primeCursor() {
    if (!state.conversationId) return;
    const response = await sendRuntime({
      type: "relay-api",
      method: "GET",
      path: "/api/conversations/" + encodeURIComponent(state.conversationId) + "/messages?since_id=0&limit=200"
    });
    if (!response || !response.ok) return;
    const messages = response.data && Array.isArray(response.data.messages) ? response.data.messages : [];
    let maxId = 0;
    for (const message of messages) {
      const id = Number(message.id);
      if (Number.isFinite(id) && id > maxId) maxId = id;
    }
    state.sinceId = maxId;
  }

  function primeReportBaseline() {
    const element = lastMatching("assistantMessage");
    if (!element) {
      state.lastReportedHash = "";
      return;
    }
    const text = readText(element);
    state.lastReportedHash = text ? hashText(text) : "";
  }

  function scheduleCheck(delayMs) {
    if (state.checkTimer) clearTimeout(state.checkTimer);
    const generation = state.generation;
    state.checkTimer = setTimeout(function () {
      state.checkTimer = null;
      if (generation !== state.generation || !state.autoOn) return;
      runResponseCheck();
    }, delayMs);
  }

  async function postReport(text, hash) {
    if (state.reportInFlight || !state.autoOn || !state.conversationId) return;
    state.reportInFlight = true;
    try {
      const response = await sendRuntime({
        type: "relay-api",
        method: "POST",
        path: "/api/conversations/" + encodeURIComponent(state.conversationId) + "/messages",
        body: { sender: state.label, body: text }
      });
      if (response && response.ok) {
        state.lastReportedHash = hash;
      } else if (response && response.status === 404) {
        stopRelay("The selected conversation no longer exists in Agent Bridge.");
      }
    } finally {
      state.reportInFlight = false;
    }
  }

  function runResponseCheck() {
    if (!state.autoOn) return;
    if (!verifyPage()) return;
    const element = lastMatching("assistantMessage");
    if (!element) return;
    const text = readText(element);
    if (!text) {
      state.idleHash = "";
      return;
    }
    const hash = hashText(text);
    if (hash === state.lastReportedHash) return;
    if (anyVisible("streamingIndicator")) {
      state.idleHash = "";
      state.idleSeenAt = 0;
      scheduleCheck(STREAM_CHECK_MS);
      return;
    }
    if (state.idleHash === hash) {
      if (Date.now() - state.idleSeenAt >= STREAM_CHECK_MS) {
        postReport(text, hash).catch(function () {});
        return;
      }
      scheduleCheck(STREAM_CHECK_MS);
      return;
    }
    state.idleHash = hash;
    state.idleSeenAt = Date.now();
    scheduleCheck(STREAM_CHECK_MS);
  }

  function scheduleResponseCheck() {
    if (!state.autoOn) return;
    if (state.debounceTimer) clearTimeout(state.debounceTimer);
    state.debounceTimer = setTimeout(function () {
      state.debounceTimer = null;
      runResponseCheck();
    }, DEBOUNCE_MS);
  }

  function enableRelay(startedAt) {
    state.generation += 1;
    state.autoOn = true;
    state.autoStartedAt = Number(startedAt) || Date.now();
    state.stopReason = "";
    state.idleHash = "";
    state.lastReportedHash = "";
    state.sinceId = 0;
    state.lastSendAt = 0;
    seenMessageIds.clear();
    if (!verifyPage()) return;
    primeReportBaseline();
    primeCursor().then(function () {
      if (state.autoOn) startPolling();
    }).catch(function () {
      if (state.autoOn) startPolling();
    });
  }

  function disableRelay() {
    state.generation += 1;
    state.autoOn = false;
    state.idleHash = "";
    clearTimers();
  }

  function applyRelayState(message) {
    if (!message) return;
    if (!state.ready) {
      state.pendingState = message;
      return;
    }
    const nextConversation = message.conversationId === undefined || message.conversationId === null
      ? state.conversationId
      : String(message.conversationId);
    const conversationChanged = nextConversation !== state.conversationId;
    state.conversationId = nextConversation;
    if (message.autoOn) {
      if (!state.autoOn || conversationChanged) {
        enableRelay(message.autoStartedAt);
      }
    } else {
      disableRelay();
    }
  }

  function selectorsComplete(selectors) {
    if (!selectors) return false;
    const names = ["assistantMessage", "composer", "sendButton", "streamingIndicator", "loginMarker", "captchaMarker"];
    for (const name of names) {
      if (!Array.isArray(selectors[name]) || selectors[name].length === 0) return false;
    }
    return true;
  }

  async function loadConfig() {
    const response = await sendRuntime({ type: "relay-get-config", hostname: window.location.hostname });
    if (!response || response.ok !== true) {
      state.configAttempts += 1;
      if (state.configAttempts < CONFIG_MAX_ATTEMPTS) {
        setTimeout(loadConfig, CONFIG_RETRY_MS);
      }
      return;
    }
    state.serverUrl = String(response.serverUrl || "");
    state.token = String(response.token || "");
    state.channel = String(response.channel || "");
    state.label = String(response.label || "");
    state.selectors = response.selectors || null;
    state.ready = true;
    if (!selectorsComplete(state.selectors)) {
      if (response.autoOn) {
        stopRelay("The saved page settings for this site are missing. Reload the extension, then turn auto-relay on again.");
      }
      return;
    }
    if (state.pendingState) {
      const pending = state.pendingState;
      state.pendingState = null;
      applyRelayState(pending);
      return;
    }
    if (response.autoOn) {
      state.conversationId = response.conversationId === null || response.conversationId === undefined
        ? null
        : String(response.conversationId);
      enableRelay(response.autoStartedAt);
    }
  }

  chrome.runtime.onMessage.addListener(function (message) {
    if (!message || message.type !== "relay-state") return;
    applyRelayState(message);
  });

  if (chrome.storage && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener(function (changes) {
      if (!changes) return;
      if (changes.serverUrl || changes.token) {
        state.ready = false;
        state.configAttempts = 0;
        loadConfig();
      }
    });
  }

  function start() {
    const observer = new MutationObserver(function () {
      scheduleResponseCheck();
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    loadConfig();
  }

  if (document.body) {
    start();
  } else {
    document.addEventListener("DOMContentLoaded", start, { once: true });
  }
})();
