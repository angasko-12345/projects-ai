"use strict";

(function () {
  if (globalThis.__agentBridgeContentLoaded) return;
  globalThis.__agentBridgeContentLoaded = true;
  const DEBOUNCE_MS = 1200;
  const STREAM_CHECK_MS = 1500;
  const ASSISTANT_GRACE_MS = 45000;
  const CONFIG_RETRY_MS = 2000;
  const CONFIG_MAX_ATTEMPTS = 8;
  const RUNTIME_TIMEOUT_MS = 10000;
  const TEACH_TIMEOUT_MS = 60000;
  const TEST_FLASH_MS = 4000;

  const state = {
    ready: false,
    autoOn: false,
    conversationId: null,
    autoStartedAt: 0,
    channel: "",
    label: "",
    tabKey: "",
    selectors: null,
    serverUrl: "",
    lastReportedHash: "",
    idleHash: "",
    idleSeenAt: 0,
    stopReason: "",
    reportInFlight: false,
    lastSendAt: 0,
    checkTimer: null,
    debounceTimer: null,
    generation: 0,
    configAttempts: 0,
    pendingState: null
  };

  let pageObserver = null;

  function sendRuntime(message) {
    return new Promise(function (resolve) {
      let settled = false;
      const timer = setTimeout(function () {
        if (!settled) {
          settled = true;
          resolve(null);
        }
      }, RUNTIME_TIMEOUT_MS);
      try {
        chrome.runtime.sendMessage(message, function (response) {
          void chrome.runtime.lastError;
          if (settled) return;
          settled = true;
          clearTimeout(timer);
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

  function setPageObserverActive(active) {
    if (active && !pageObserver && typeof MutationObserver !== "undefined") {
      pageObserver = new MutationObserver(function () {
        scheduleResponseCheck();
      });
    }
    if (!pageObserver) return;
    if (active) {
      if (document.body) {
        pageObserver.observe(document.body, { childList: true, subtree: true, characterData: true });
      }
    } else {
      pageObserver.disconnect();
    }
  }

  function clearTimers() {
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

  function isCodeEditor(node) {
    if (!node) return true;
    const lang = String(node.getAttribute("data-language") || "").toLowerCase();
    if (lang === "python" || lang === "javascript" || lang === "typescript" || lang === "java" || lang === "cpp" || lang === "c" || lang === "go" || lang === "rust" || lang === "ruby" || lang === "php" || lang === "sql" || lang === "bash" || lang === "json" || lang === "html" || lang === "css") return true;
    let el = node;
    for (let depth = 0; el && depth < 6; depth += 1) {
      const cls = String(el.className || "");
      if (/(^|\s)(cm-editor|CodeMirror|monaco-editor|ace_editor|highlight|code-block|codeblock)(\s|$)/.test(cls)) return true;
      if (el.getAttribute && el.getAttribute("data-testid") === "code-block") return true;
      el = el.parentElement;
    }
    return false;
  }

  function lowestComposer(candidates) {
    let best = null;
    let bestTop = -1;
    for (const node of candidates) {
      const rect = node.getBoundingClientRect();
      if (rect.top > bestTop) {
        bestTop = rect.top;
        best = node;
      }
    }
    return best;
  }

  function composerElement() {
    const usable = [];
    for (const selector of candidateList("composer")) {
      let nodes;
      try {
        nodes = document.querySelectorAll(selector);
      } catch {
        continue;
      }
      for (const node of nodes) {
        if (!node.isConnected || isCodeEditor(node)) continue;
        const style = window.getComputedStyle(node);
        if (style.display === "none" || style.visibility === "hidden") continue;
        const rect = node.getBoundingClientRect();
        if (rect.width > 0) usable.push(node);
      }
    }
    return lowestComposer(usable);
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

  function anyVisibleSized(name, minWidth, minHeight) {
    for (const selector of candidateList(name)) {
      let nodes;
      try {
        nodes = document.querySelectorAll(selector);
      } catch {
        continue;
      }
      for (const node of nodes) {
        if (!isVisible(node)) continue;
        const rect = node.getBoundingClientRect();
        if (rect.width >= minWidth && rect.height >= minHeight) return true;
      }
    }
    return false;
  }

  function markerReason() {
    if (anyVisibleSized("captchaMarker", 150, 40)) return "This site is showing a CAPTCHA check. Auto-relay stopped.";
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
    if (!composerElement()) {
      state.composerMisses = (state.composerMisses || 0) + 1;
      if (state.composerMisses >= 3) {
        stopRelay("The message box was not found on this page. Auto-relay stopped.");
        return false;
      }
      return true;
    }
    state.composerMisses = 0;
    if (!lastMatching("assistantMessage") && Date.now() - state.autoStartedAt > ASSISTANT_GRACE_MS) {
      stopRelay("No reply area was found on this page. Auto-relay stopped.");
      return false;
    }
    return true;
  }

  function markerOnlyOk() {
    const marker = markerReason();
    if (marker) {
      stopRelay(marker);
      return false;
    }
    return true;
  }

  async function waitForSendButton(timeoutMs) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() <= deadline) {
      const button = findEnabledSendButton();
      if (button) return button;
      await new Promise(function (resolve) { setTimeout(resolve, 250); });
    }
    return null;
  }

  function stopRelay(reason) {
    if (state.stopReason) return;
    state.stopReason = String(reason || "Auto-relay stopped for safety.");
    state.autoOn = false;
    state.pendingState = null;
    setPageObserverActive(false);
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

  const seenMessageIds = new Set();

  async function handleInjectMessage(message) {
    if (!message || message.autoSend !== true) return { ok: false, reason: 'Auto-send was not authorized for this message.' };
    if (!state.autoOn) return { ok: false, reason: 'Auto-relay is off for this tab.' };
    const marker = markerReason();
    if (marker) {
      stopRelay(marker);
      return { ok: false, reason: marker };
    }
    const body = String((message && message.body) || '').trim();
    const messageId = Number(message && message.id);
    if (!body) {
      if (Number.isFinite(messageId)) seenMessageIds.add(messageId);
      return { ok: true };
    }
    if (Number.isFinite(messageId) && seenMessageIds.has(messageId)) return { ok: true };
    const composer = composerElement();
    if (!composer) {
      const reason = 'The message box was not found on this page. Auto-relay stopped.';
      stopRelay(reason);
      return { ok: false, reason: reason };
    }
    const filled = fillComposer(composer, body);
    if (!filled) {
      const reason2 = 'The message box could not be filled. Auto-relay stopped.';
      stopRelay(reason2);
      return { ok: false, reason: reason2 };
    }
    const sendButton = await waitForSendButton(3000);
    if (!sendButton) {
      const reason3 = 'The Send button was not found on this page. Auto-relay stopped.';
      stopRelay(reason3);
      return { ok: false, reason: reason3 };
    }
    try {
      sendButton.click();
    } catch {
      const reason4 = 'The Send button could not be pressed. Auto-relay stopped.';
      stopRelay(reason4);
      return { ok: false, reason: reason4 };
    }
    state.lastSendAt = Date.now();
    state.lastInjectedText = body;
    state.idleHash = '';
    if (Number.isFinite(messageId)) seenMessageIds.add(messageId);
    return { ok: true };
  }

  function primeReportBaseline() {
    const element = lastMatching("assistantMessage");
    if (!element) {
      state.lastReportedHash = "";
      return;
    }
    const text = cleanReplySlice(readText(element));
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

  function scopedPageText() {
    const scope = document.querySelector("main") || document.querySelector('[role="main"]') || document.body;
    return scope ? (scope.innerText || "") : "";
  }

  async function postReport(text, hash) {
    if (state.reportInFlight || !state.autoOn || !state.conversationId) return;
    state.reportInFlight = true;
    try {
      const response = await sendRuntime({
        type: "relay-api",
        method: "POST",
        path: "/api/conversations/" + encodeURIComponent(state.conversationId) + "/messages",
        body: { sender: state.tabKey || state.label, body: text }
      });
      if (response && response.ok) {
        state.lastReportedHash = hash;
        state.baselineBodyText = scopedPageText() || state.baselineBodyText;
      } else if (response && response.status === 404) {
        stopRelay("The selected conversation no longer exists in Agent Bridge.");
      }
    } finally {
      state.reportInFlight = false;
    }
  }

  function bodyTextMiddle(baseline, current) {
    if (!baseline || !current || baseline === current) return "";
    let prefix = 0;
    const maxPrefix = Math.min(baseline.length, current.length);
    while (prefix < maxPrefix && baseline[prefix] === current[prefix]) prefix += 1;
    if (prefix < 100) return "";
    let suffix = 0;
    while (
      suffix < baseline.length - prefix
      && suffix < current.length - prefix
      && baseline[baseline.length - 1 - suffix] === current[current.length - 1 - suffix]
    ) suffix += 1;
    const middle = current.slice(prefix, current.length - suffix).trim();
    return middle;
  }

  function cleanReplySlice(text) {
    let out = String(text || "");
    const tailMarkers = ["\nAsk anything", "\nMessage ChatGPT", "\nChatGPT can make mistakes", "\nGemini can make mistakes"];
    for (const marker of tailMarkers) {
      const at = out.indexOf(marker);
      if (at > 0) out = out.slice(0, at);
    }
    const lines = out.split("\n");
    const labelRe = /^\s*(You said:|ChatGPT said:|Gemini said:|Assistant said:|Today\b.*|Yesterday\b.*|\d{1,2}:\d{2}\s*(AM|PM)?)\s*:?\s*$/i;
    while (lines.length && (lines[0].trim() === "" || labelRe.test(lines[0]))) lines.shift();
    return lines.join("\n").trim();
  }

  function anchoredReply(current) {
    const injected = state.lastInjectedText || "";
    if (injected.length < 12) return "";
    const at = current.indexOf(injected);
    if (at < 0) return "";
    return cleanReplySlice(current.slice(at + injected.length));
  }

  function runBodyTextFallback() {
    if (!state.lastSendAt || Date.now() - state.lastSendAt > 600000) return;
    if (anyVisible("streamingIndicator")) {
      state.idleBodyText = "";
      state.idleBodySeenAt = 0;
      scheduleCheck(STREAM_CHECK_MS);
      return;
    }
    const current = scopedPageText();
    if (!current) return;
    if (!state.baselineBodyText) {
      state.baselineBodyText = current;
      return;
    }
    if (state.idleBodyText !== current) {
      state.idleBodyText = current;
      state.idleBodySeenAt = Date.now();
      scheduleCheck(STREAM_CHECK_MS);
      return;
    }
    if (Date.now() - (state.idleBodySeenAt || 0) < STREAM_CHECK_MS) {
      scheduleCheck(STREAM_CHECK_MS);
      return;
    }
    const anchored = anchoredReply(current);
    const middle = anchored || bodyTextMiddle(state.baselineBodyText, current);
    if (middle.length < 30 || middle.length > 15000) return;
    const cleaned = anchored ? middle : cleanReplySlice(middle);
    if (cleaned.length < 30) return;
    const hash = hashText(cleaned);
    if (hash === state.lastReportedHash) return;
    postReport(cleaned, hash).catch(function () {});
  }

  function runResponseCheck() {
    if (!state.autoOn) return;
    if (!markerOnlyOk()) return;
    const element = lastMatching("assistantMessage");
    if (!element) {
      runBodyTextFallback();
      return;
    }
    const text = cleanReplySlice(readText(element));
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
    state.lastSendAt = 0;
    state.composerMisses = 0;
    state.baselineBodyText = scopedPageText();
    state.idleBodyText = "";
    state.idleBodySeenAt = 0;
    seenMessageIds.clear();
    if (!verifyPage()) return;
    primeReportBaseline();
    setPageObserverActive(true);
  }

  function disableRelay() {
    state.generation += 1;
    state.autoOn = false;
    state.idleHash = "";
    setPageObserverActive(false);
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
    state.channel = String(response.channel || "");
    state.label = String(response.label || "");
    state.tabKey = String(response.tabKey || "");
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

  const SELECTOR_FIELDS = ["assistantMessage", "composer", "sendButton", "streamingIndicator", "loginMarker", "captchaMarker"];

  const TEST_FLASH_MAX = 3;
  const testFlashOverlays = [];

  function removeTestFlash(overlay) {
    const at = testFlashOverlays.indexOf(overlay);
    if (at !== -1) testFlashOverlays.splice(at, 1);
    try {
      if (overlay.parentNode && typeof overlay.parentNode.removeChild === "function") {
        overlay.parentNode.removeChild(overlay);
      } else if (typeof overlay.remove === "function") {
        overlay.remove();
      }
    } catch { /* overlay is already gone */ }
  }

  function collectTestFlashes() {
    const ordered = [];
    try {
      const nodes = document.querySelectorAll(".ab-test-flash");
      if (nodes) {
        for (const node of nodes) {
          if (ordered.indexOf(node) === -1) ordered.push(node);
        }
      }
    } catch { /* fall back to the tracked overlays below */ }
    for (const overlay of testFlashOverlays) {
      if (ordered.indexOf(overlay) === -1) ordered.push(overlay);
    }
    return ordered;
  }

  function pruneTestFlashes() {
    const ordered = collectTestFlashes();
    while (ordered.length > TEST_FLASH_MAX) {
      removeTestFlash(ordered.shift());
    }
  }

  function removeAllTestFlashes() {
    for (const overlay of collectTestFlashes()) removeTestFlash(overlay);
    testFlashOverlays.length = 0;
  }

  function addTestFlashCleanupListener(type) {
    try {
      if (typeof window !== "undefined" && window && typeof window.addEventListener === "function") {
        window.addEventListener(type, removeAllTestFlashes);
      }
    } catch { /* navigation cleanup is best effort */ }
    try {
      if (typeof document !== "undefined" && document && typeof document.addEventListener === "function") {
        document.addEventListener(type, removeAllTestFlashes);
      }
    } catch { /* navigation cleanup is best effort */ }
  }

  addTestFlashCleanupListener("pagehide");
  addTestFlashCleanupListener("beforeunload");

  function flashTestElement(element, ok) {
    if (!element || typeof element.getBoundingClientRect !== "function") return false;
    let rect;
    try {
      rect = element.getBoundingClientRect();
    } catch {
      return false;
    }
    if (!rect || !(Number(rect.width) > 0) || !(Number(rect.height) > 0)) return false;
    const host = document.body || document.documentElement;
    if (!host || typeof host.appendChild !== "function") return false;
    let overlay;
    try {
      overlay = document.createElement("div");
    } catch {
      return false;
    }
    if (!overlay || !overlay.style) return false;
    overlay.className = "ab-test-flash";
    try {
      if (typeof overlay.setAttribute === "function") overlay.setAttribute("aria-hidden", "true");
    } catch { /* attribute is decorative only */ }
    const scrollX = Number(window.scrollX || 0) || 0;
    const scrollY = Number(window.scrollY || 0) || 0;
    overlay.style.position = "absolute";
    overlay.style.left = String(Math.max(0, Number(rect.left || 0) + scrollX - 3)) + "px";
    overlay.style.top = String(Math.max(0, Number(rect.top || 0) + scrollY - 3)) + "px";
    overlay.style.width = String(Number(rect.width) + 6) + "px";
    overlay.style.height = String(Number(rect.height) + 6) + "px";
    overlay.style.border = "3px solid " + (ok ? "green" : "red");
    overlay.style.pointerEvents = "none";
    overlay.style.zIndex = "2147483647";
    overlay.style.boxSizing = "border-box";
    try {
      host.appendChild(overlay);
    } catch {
      return false;
    }
    testFlashOverlays.push(overlay);
    pruneTestFlashes();
    setTimeout(function () {
      removeTestFlash(overlay);
    }, TEST_FLASH_MS);
    return true;
  }

  function runSelectorTest() {
    const counts = {};
    for (const field of SELECTOR_FIELDS) {
      let total = 0;
      for (const selector of candidateList(field)) {
        try {
          total += document.querySelectorAll(selector).length;
        } catch {
          // Skip a selector this page does not accept.
        }
      }
      counts[field] = total;
    }
    const composerVisible = Boolean(firstVisible("composer"));
    const highlighted = { composer: false, sendButton: false, assistantMessage: false };
    const composerElementForFlash = firstVisible("composer");
    if (composerElementForFlash) {
      highlighted.composer = flashTestElement(composerElementForFlash, true);
    }
    const sendVisible = firstVisible("sendButton");
    const sendTarget = sendVisible || lastMatching("sendButton");
    if (sendTarget) {
      highlighted.sendButton = flashTestElement(sendTarget, Boolean(sendVisible));
    }
    const assistantElementForFlash = lastMatching("assistantMessage");
    if (assistantElementForFlash) {
      highlighted.assistantMessage = flashTestElement(assistantElementForFlash, isVisible(assistantElementForFlash));
    }
    const result = { ok: true, counts: counts, composerVisible: composerVisible, highlighted: highlighted, flashed: highlighted };
    for (const field of SELECTOR_FIELDS) {
      result[field] = counts[field];
    }
    return result;
  }

  const TEACH_STEPS = [
    { field: "composer", text: "Click-to-Teach: click the MESSAGE BOX" },
    { field: "sendButton", text: "Click-to-Teach: now click the SEND BUTTON" },
    { field: "assistantMessage", text: "Click-to-Teach: now click a REPLY from the AI" }
  ];
  let teachState = null;

  function escapeSelectorValue(value) {
    return String(value).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
  }

  function isCssIdent(name) {
    return /^[A-Za-z_][A-Za-z0-9_-]*$/.test(String(name || ""));
  }

  function selectorCandidatesFor(element) {
    const candidates = [];
    const broadCandidates = [];
    if (!element || typeof element.tagName !== "string") return candidates;
    function isDuplicate(candidate) {
      return candidates.indexOf(candidate) !== -1 || broadCandidates.indexOf(candidate) !== -1;
    }
    function consider(candidate) {
      if (!candidate || isDuplicate(candidate)) return;
      let nodes;
      try {
        nodes = document.querySelectorAll(candidate);
      } catch {
        return;
      }
      let matchesElement = false;
      for (const node of nodes) {
        if (node === element) {
          matchesElement = true;
          break;
        }
      }
      if (!matchesElement) return;
      if (nodes.length === 1 && candidates.length < 2) {
        candidates.push(candidate);
      } else if (broadCandidates.length < 2) {
        broadCandidates.push(candidate);
      }
    }
    const tag = element.tagName.toLowerCase();
    const id = String(element.id || "").trim();
    if (id && isCssIdent(id)) {
      try {
        if (document.querySelectorAll("#" + id).length === 1 && !isDuplicate("#" + id)) candidates.push("#" + id);
      } catch {
        // Fall through to the other candidates below.
      }
    }
    const testid = element.getAttribute ? element.getAttribute("data-testid") : "";
    if (testid) consider('[data-testid="' + escapeSelectorValue(testid) + '"]');
    const ariaLabel = element.getAttribute ? element.getAttribute("aria-label") : "";
    if (ariaLabel) consider(tag + '[aria-label="' + escapeSelectorValue(ariaLabel) + '"]');
    const placeholder = element.getAttribute ? element.getAttribute("placeholder") : "";
    if (placeholder) {
      const shortPlaceholder = String(placeholder).trim().split(/\s+/).slice(0, 4).join(" ");
      if (shortPlaceholder) consider(tag + '[placeholder*="' + escapeSelectorValue(shortPlaceholder) + '" i]');
    }
    const role = element.getAttribute ? element.getAttribute("role") : "";
    if (role) consider(tag + '[role="' + escapeSelectorValue(role) + '"]');
    if (typeof element.className === "string") {
      const classes = element.className.split(/\s+/).filter(isCssIdent).slice(0, 2);
      if (classes.length) consider(tag + "." + classes.join("."));
    }
    if (!candidates.length && !broadCandidates.length) consider(tag);
    if (candidates.length) return candidates.slice(0, 2);
    return broadCandidates.slice(0, 2);
  }

  function cleanupTeach() {
    if (!teachState) return;
    if (teachState.bannerObserver) {
      try { teachState.bannerObserver.disconnect(); } catch { /* already gone */ }
    }
    if (teachState.timeoutTimer) clearTimeout(teachState.timeoutTimer);
    document.removeEventListener("click", teachClickHandler, true);
    document.removeEventListener("keydown", teachKeyHandler, true);
    if (teachState.banner && teachState.banner.parentNode) {
      teachState.banner.parentNode.removeChild(teachState.banner);
    }
    teachState = null;
  }

  function cancelTeach() {
    if (!teachState) return;
    cleanupTeach();
    sendRuntime({ type: "teach-cancelled", hostname: window.location.hostname });
  }

  function finishTeach() {
    if (!teachState) return;
    const selectors = {
      composer: teachState.collected.composer || [],
      sendButton: teachState.collected.sendButton || [],
      assistantMessage: teachState.collected.assistantMessage || []
    };
    cleanupTeach();
    sendRuntime({ type: "teach-done", hostname: window.location.hostname, selectors: selectors });
  }

  function teachClickHandler(event) {
    if (!teachState) return;
    const target = event.target;
    if (teachState.banner && (target === teachState.banner || teachState.banner.contains(target))) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.stopImmediatePropagation) event.stopImmediatePropagation();
    if (!target || typeof target.tagName !== "string") return;
    const step = TEACH_STEPS[teachState.stepIndex];
    if (!step) return;
    teachState.collected[step.field] = selectorCandidatesFor(target);
    teachState.stepIndex += 1;
    if (teachState.stepIndex >= TEACH_STEPS.length) {
      finishTeach();
      return;
    }
    teachState.bannerTextNode.textContent = TEACH_STEPS[teachState.stepIndex].text;
  }

  function teachKeyHandler(event) {
    if (!event || event.key !== "Escape") return;
    event.preventDefault();
    cancelTeach();
  }

  function startTeach() {
    if (teachState) cleanupTeach();
    const host = document.body || document.documentElement;
    if (!host) return { ok: false };
    const banner = document.createElement("div");
    banner.id = "ab-teach-banner";
    banner.style.cssText = "position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;background:#111827;color:#ffffff;padding:10px 14px;border-radius:8px;font:600 14px system-ui,sans-serif;box-shadow:0 4px 18px rgba(0,0,0,0.35);display:flex;gap:10px;align-items:center;max-width:90vw;";
    const text = document.createElement("span");
    text.textContent = TEACH_STEPS[0].text;
    banner.appendChild(text);
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = "Cancel teach";
    cancel.style.cssText = "background:#ffffff;color:#111827;border:0;border-radius:6px;padding:4px 8px;font:600 12px system-ui,sans-serif;cursor:pointer;";
    cancel.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      cancelTeach();
    });
    banner.appendChild(cancel);
    host.appendChild(banner);
    teachState = {
      stepIndex: 0,
      collected: { composer: [], sendButton: [], assistantMessage: [] },
      banner: banner,
      bannerTextNode: text,
      timeoutTimer: null,
      bannerObserver: null
    };
    teachState.timeoutTimer = setTimeout(function () {
      cancelTeach();
    }, TEACH_TIMEOUT_MS);
    try {
      if (typeof MutationObserver !== "undefined") {
        teachState.bannerObserver = new MutationObserver(function () {
          if (teachState && teachState.banner && !teachState.banner.isConnected) {
            cancelTeach();
          }
        });
        teachState.bannerObserver.observe(host, { childList: true });
      }
    } catch {
      teachState.bannerObserver = null;
    }
    document.addEventListener("click", teachClickHandler, true);
    document.addEventListener("keydown", teachKeyHandler, true);
    return { ok: true };
  }

  chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
    if (!message) return false;
    if (message.type === "test-selectors") {
      (async function () {
        if (!state.selectors) {
          try {
            await loadConfig();
          } catch {
            // The counts below still report what this page shows.
          }
        }
        sendResponse(runSelectorTest());
      })();
      return true;
    }
    if (message.type === "teach-stop") {
      cleanupTeach();
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "teach-start") {
      sendResponse(startTeach());
      return false;
    }
    if (message.type === "relay-ping") {
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "inject-message") {
      handleInjectMessage(message.message || {}).then(function (result) {
        sendResponse(result);
      }).catch(function (error) {
        sendResponse({ ok: false, reason: error && error.message ? error.message : "This tab could not send that message." });
      });
      return true;
    }
    if (message.type !== "relay-state") return false;
    if (message.tabKey) state.tabKey = String(message.tabKey);
    if (message.label) state.label = String(message.label);
    if (message.fromTeachRefresh) {
      state.configAttempts = 0;
      loadConfig();
      return false;
    }
    applyRelayState(message);
    return false;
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
    loadConfig();
  }

  if (document.body) {
    start();
  } else {
    document.addEventListener("DOMContentLoaded", start, { once: true });
  }
})();
