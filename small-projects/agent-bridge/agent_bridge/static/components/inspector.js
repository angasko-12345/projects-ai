// Agent Bridge inspector drawer component (PR2).
// Owns: Details drawer for the selected conversation: participant roles,
// attached context messages, and a short routing history. Reads thread
// messages from shared state when present, otherwise fetches them once.
// ES module. Talks only to the locked lib contract plus window registries.
import { api } from "../lib/api.mjs";
import {
  make, clearNode, setFeedback, showFeedback, rebuildSelect,
  formatTime, friendlySender, buildAgentLabelMap, participantLabel
} from "../lib/dom.mjs";

const ROLE_OPTIONS = [
  { value: "", label: "None" },
  { value: "architect", label: "Architect" },
  { value: "critic", label: "Critic" },
  { value: "coder", label: "Coder" },
  { value: "fact_checker", label: "Fact-Checker" },
  { value: "judge", label: "Judge" }
];
const INSPECTOR_STORAGE_KEY = "agentBridgeInspectorOpen";
const CONTEXT_PREVIEW_CHARS = 300;

let ctx = { els: {}, deps: {}, store: null, state: null };

function byId(id) {
  return typeof document !== "undefined" ? document.getElementById(id) : null;
}

function resolveState() {
  if (ctx.state) return ctx.state;
  if (ctx.store && ctx.store.state) return ctx.store.state;
  if (typeof window !== "undefined" && window.AB) {
    if (window.AB.state) return window.AB.state;
    if (window.AB.store && window.AB.store.state) return window.AB.store.state;
  }
  return {};
}
function el(id) {
  if (ctx.els && ctx.els[id]) return ctx.els[id];
  return byId(id);
}
function ab(name) {
  if (typeof window !== "undefined" && window.ABComponents && typeof window.ABComponents[name] === "function") return window.ABComponents[name];
  if (ctx.deps && typeof ctx.deps[name] === "function") return ctx.deps[name];
  if (typeof window !== "undefined" && window.AB && typeof window.AB[name] === "function") return window.AB[name];
  return null;
}
function register(apiObj) {
  if (typeof window !== "undefined") window.ABComponents = Object.assign({}, window.ABComponents || {}, apiObj);
}
function agentLabels() {
  const state = resolveState();
  try { return buildAgentLabelMap(state.agents); } catch { return buildAgentLabelMap(); }
}
function selectedConversation() {
  const state = resolveState();
  const list = Array.isArray(state.conversations) ? state.conversations : [];
  return list.find(function (item) { return String(item.id) === String(state.selectedConversationId); }) || null;
}
function participantEntryId(entry) {
  if (typeof entry === "string") return entry;
  if (!entry) return "";
  return String(entry.participant_id || entry.id || entry.name || "");
}
function participantEntryLabel(entry, labelMap) {
  const labels = labelMap instanceof Map ? labelMap : agentLabels();
  const label = participantLabel(entry, labels);
  const id = participantEntryId(entry);
  if (!label) return "Chat tab";
  if (label === id && label.indexOf("tab:") === 0) return "Chat tab";
  if (label.indexOf("tab:") === 0 && labels.has(label)) return labels.get(label);
  return label;
}
// Pure formatter for inserting a memory pack into the composer.
// Accepts a pack detail object ({ pack_name, items }) or a pack name
// plus an items array as the second argument. Overlong packs are
// shortened so the result stays within 20000 characters, with a note.
export function formatPackForComposer(pack, itemsArg) {
  let name = "Pack";
  let items = [];
  if (typeof pack === "string") {
    name = pack || "Pack";
    items = Array.isArray(itemsArg) ? itemsArg : [];
  } else if (pack && typeof pack === "object") {
    name = String(pack.pack_name || pack.name || "Pack");
    items = Array.isArray(pack.items) ? pack.items : (Array.isArray(itemsArg) ? itemsArg : []);
  }
  const lines = [];
  for (const item of items) {
    if (!item) continue;
    const sender = String(item.sender || "").trim() || "Unknown sender";
    lines.push("[" + sender + "]: " + String(item.body || ""));
  }
  const header = "Memory Pack (" + name + "):";
  const full = lines.length ? header + "\n" + lines.join("\n") : header;
  const limit = 20000;
  if (full.length > limit) {
    const note = "\n[Truncated: this memory pack was shortened to 20000 characters.]";
    return full.slice(0, Math.max(0, limit - note.length)) + note;
  }
  return full;
}

function firstWords(text, count) {
  const words = String(text || "").trim().split(/\s+/).filter(Boolean).slice(0, count || 6);
  const joined = words.join(" ");
  return joined.length > 80 ? joined.slice(0, 80) : joined;
}
function routingModeText(mode) {
  if (mode === "mention") return "Hub: replies go to the first chat";
  if (mode === "judge") return "Everyone replies, judge combines";
  if (mode === "consensus") return "Consensus: everyone replies, [DONE] ends, judge wraps up";
  return "Take turns (round-robin)";
}
function patchState(patch) {
  const state = resolveState();
  const store = ctx.store || (typeof window !== "undefined" && window.AB && window.AB.store);
  if (store && typeof store.set === "function" && store.state === state) store.set(patch);
  else Object.assign(state, patch);
}
function relativeTime(value, nowMs) {
  if (!value) return "never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const now = typeof nowMs === "number" ? nowMs : Date.now();
  let seconds = Math.floor((now - date.getTime()) / 1000);
  if (seconds < 0) seconds = 0;
  if (seconds < 5) return "just now";
  if (seconds < 60) return seconds + "s ago";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return minutes + "m ago";
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours + "h ago";
  const days = Math.floor(hours / 24);
  return days + "d ago";
}
function formatGapSeconds(value) {
  if (value === null || value === undefined || value === "") return "n/a";
  const n = Number(value);
  if (!Number.isFinite(n)) return "n/a";
  return String(Math.round(n * 10) / 10) + "s";
}
function metricsLineText(metric, label) {
  const name = label || metric.display_label || metric.participant_id || "Chat tab";
  const count = metric.message_count !== undefined && metric.message_count !== null ? Number(metric.message_count) : 0;
  const last = metric.last_reply_at ? relativeTime(metric.last_reply_at) : "never";
  return String(name) + " \u00b7 " + count + " replies \u00b7 last " + last + " \u00b7 avg gap " + formatGapSeconds(metric.avg_reply_gap_seconds);
}

// ---------- Drawer state ----------
let inspectorIsOpen = false;
let lastRenderKey = "";
let renderingInspector = false;
let launchOutputTimerId = null;
let launchOutputSessionId = null;
let launchOutputInFlight = false;
let launchOutputRunning = true;
const inspectorCache = { conversationId: null, messages: [], fetched: false };
let metricsCache = { conversationId: null, participants: [] };
let inspectorForkArmed = false;
let inspectorForkTimerId = null;
let memoryPacksCache = [];
let memoryPackDetails = {};
let memoryPacksLoaded = false;
let memoryPacksInFlight = null;
let memoryExpandedPack = null;
let memoryDeleteArmedPack = null;
let memoryDeleteTimerId = null;

function persistInspectorOpen(open) {
  try { localStorage.setItem(INSPECTOR_STORAGE_KEY, open ? "1" : "0"); } catch { void 0; }
}
function savedInspectorOpen() {
  try { return localStorage.getItem(INSPECTOR_STORAGE_KEY) === "1"; } catch { return false; }
}

export function isInspectorOpen() {
  return inspectorIsOpen;
}

function currentLaunchSessionId() {
  const state = resolveState();
  if (state.launchSessionId !== undefined && state.launchSessionId !== null && String(state.launchSessionId) !== "") {
    return state.launchSessionId;
  }
  const session = state.launchSession;
  if (session && session.session_id !== undefined && session.session_id !== null && String(session.session_id) !== "") {
    return session.session_id;
  }
  return null;
}

function stopInspectorLaunchOutputPolling() {
  if (launchOutputTimerId !== null && launchOutputTimerId !== undefined) {
    try { clearInterval(launchOutputTimerId); } catch { void 0; }
  }
  launchOutputTimerId = null;
}

async function fetchInspectorLaunchOutput() {
  const section = el("inspectorLaunchOutput");
  const pre = el("inspectorLaunchOutputText");
  const statusEl = el("inspectorLaunchStatus");
  const stopBtn = el("inspectorLaunchStopButton");
  const sessionId = currentLaunchSessionId();
  if (!section || !pre || !sessionId || !inspectorIsOpen) return false;
  if (launchOutputInFlight) return false;
  launchOutputInFlight = true;
  try {
    const data = await api("/api/launch/sessions/" + encodeURIComponent(sessionId) + "/output");
    if (String(currentLaunchSessionId() || "") !== String(sessionId)) return false;
    section.hidden = false;
    pre.textContent = data && data.text ? String(data.text) : "";
    const statusText = data && data.status ? String(data.status) : "";
    const normalized = statusText.toLowerCase();
    launchOutputRunning = !statusText || normalized === "running" || normalized === "active" || normalized === "started";
    if (statusEl) statusEl.textContent = statusText ? "Session status: " + statusText : "Session running.";
    if (stopBtn) stopBtn.disabled = !launchOutputRunning;
    if (!launchOutputRunning) stopInspectorLaunchOutputPolling();
    return true;
  } catch (error) {
    if (statusEl) statusEl.textContent = "Output could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header. Loading will try again.";
    return false;
  } finally {
    launchOutputInFlight = false;
  }
}

function updateInspectorLaunchOutput() {
  const section = el("inspectorLaunchOutput");
  if (!section) return;
  const sessionId = currentLaunchSessionId();
  const conversation = selectedConversation();
  if (!inspectorIsOpen || !sessionId || !conversation) {
    section.hidden = true;
    stopInspectorLaunchOutputPolling();
    if (!sessionId) launchOutputSessionId = null;
    return;
  }
  section.hidden = false;
  if (String(launchOutputSessionId || "") !== String(sessionId)) {
    launchOutputSessionId = sessionId;
    launchOutputRunning = true;
    const pre = el("inspectorLaunchOutputText");
    if (pre) pre.textContent = "";
    stopInspectorLaunchOutputPolling();
    fetchInspectorLaunchOutput();
    launchOutputTimerId = setInterval(function () {
      if (!inspectorIsOpen || !currentLaunchSessionId()) {
        updateInspectorLaunchOutput();
        return;
      }
      if (!launchOutputRunning) {
        stopInspectorLaunchOutputPolling();
        return;
      }
      fetchInspectorLaunchOutput();
    }, 3000);
    return;
  }
  if (launchOutputTimerId === null && launchOutputRunning) {
    launchOutputTimerId = setInterval(function () {
      if (!inspectorIsOpen || !currentLaunchSessionId()) {
        updateInspectorLaunchOutput();
        return;
      }
      if (!launchOutputRunning) {
        stopInspectorLaunchOutputPolling();
        return;
      }
      fetchInspectorLaunchOutput();
    }, 3000);
    fetchInspectorLaunchOutput();
  }
}

async function handleInspectorLaunchStop() {
  const sessionId = currentLaunchSessionId();
  const feedback = el("inspectorFeedback");
  if (!sessionId) {
    if (feedback) showFeedback(feedback, "No agent session is running here to stop. Launch a session first, then select Stop agent session.", "is-error");
    updateInspectorLaunchOutput();
    return false;
  }
  const shared = ab("stopLaunchSession");
  if (shared) {
    const result = await shared();
    updateInspectorLaunchOutput();
    return result !== false;
  }
  const stopBtn = el("inspectorLaunchStopButton");
  if (stopBtn) stopBtn.disabled = true;
  try {
    await api("/api/launch/stop", { method: "POST", body: { session_id: sessionId } });
    patchState({ launchSessionId: null });
    if (feedback) showFeedback(feedback, "Agent session stopped.", "is-success");
    return true;
  } catch (error) {
    if (feedback) showFeedback(feedback, "Agent session did not stop. Cause: " + error.message + " Next action: check the server connection in the header, then select Stop agent session again.", "is-error");
    return false;
  } finally {
    if (stopBtn) stopBtn.disabled = false;
    updateInspectorLaunchOutput();
  }
}

export function openInspector() {
  const drawer = el("inspectorDrawer");
  if (!drawer) return false;
  inspectorIsOpen = true;
  drawer.hidden = false;
  drawer.setAttribute("data-open", "true");
  const toggle = el("inspectorToggle");
  if (toggle) toggle.setAttribute("aria-expanded", "true");
  persistInspectorOpen(true);
  renderInspector(false);
  void refreshMemoryPacks(true);
  return true;
}

export function closeInspector() {
  const drawer = el("inspectorDrawer");
  inspectorIsOpen = false;
  stopInspectorLaunchOutputPolling();
  if (drawer) {
    drawer.hidden = true;
    drawer.setAttribute("data-open", "false");
  }
  const toggle = el("inspectorToggle");
  if (toggle) toggle.setAttribute("aria-expanded", "false");
  persistInspectorOpen(false);
  return true;
}

export function toggleInspector() {
  return inspectorIsOpen ? closeInspector() : openInspector();
}

// ---------- Data ----------
async function inspectorMessages(conversation, forceFetch) {
  const state = resolveState();
  const fromState = Array.isArray(state.threadMessages) ? state.threadMessages : null;
  if (!forceFetch && fromState && fromState.length && String(inspectorCache.conversationId) !== String(conversation.id)) {
    inspectorCache.conversationId = conversation.id;
    inspectorCache.messages = fromState;
    inspectorCache.fetched = false;
    return fromState;
  }
  if (!forceFetch && fromState && fromState.length) {
    inspectorCache.conversationId = conversation.id;
    inspectorCache.messages = fromState;
    return fromState;
  }
  if (!forceFetch && inspectorCache.fetched && String(inspectorCache.conversationId) === String(conversation.id)) {
    return inspectorCache.messages;
  }
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/messages?since_id=0");
    const messages = data && Array.isArray(data.messages) ? data.messages : [];
    inspectorCache.conversationId = conversation.id;
    inspectorCache.messages = messages;
    inspectorCache.fetched = true;
    return messages;
  } catch {
    return fromState || [];
  }
}

async function loadInspectorMetrics(conversation) {
  if (!conversation || conversation.id === undefined || conversation.id === null) return [];
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/metrics");
    const participants = Array.isArray(data) ? data : (data && Array.isArray(data.participants) ? data.participants : []);
    metricsCache = { conversationId: conversation.id, participants: participants };
    return participants;
  } catch {
    metricsCache = { conversationId: conversation.id, participants: [] };
    return [];
  }
}
function lastInspectorMessage(conversation) {
  const state = resolveState();
  if (Array.isArray(state.threadMessages) && state.threadMessages.length) return state.threadMessages[state.threadMessages.length - 1];
  if (conversation && String(inspectorCache.conversationId) === String(conversation.id) && inspectorCache.messages.length) {
    return inspectorCache.messages[inspectorCache.messages.length - 1];
  }
  return null;
}
function updateInspectorForkButton() {
  const button = el("inspectorForkButton");
  if (!button) return;
  const conversation = selectedConversation();
  const last = conversation ? lastInspectorMessage(conversation) : null;
  const ready = Boolean(conversation && last && last.id !== undefined && last.id !== null && String(last.id) !== "");
  button.disabled = !ready;
  if (ready) button.title = "Fork chat from here";
}
function resetInspectorForkButton() {
  inspectorForkArmed = false;
  if (inspectorForkTimerId) {
    clearTimeout(inspectorForkTimerId);
    inspectorForkTimerId = null;
  }
  const button = el("inspectorForkButton");
  if (button) {
    button.textContent = "Fork";
    button.classList.remove("is-armed");
  }
}
async function forkFromLastInspectorMessage(button) {
  const conversation = selectedConversation();
  const feedback = el("inspectorFeedback");
  const last = conversation ? lastInspectorMessage(conversation) : null;
  if (!conversation || !last || last.id === undefined || last.id === null || String(last.id) === "") {
    if (feedback) showFeedback(feedback, "Open a conversation with messages first, then fork it.", "is-error");
    return false;
  }
  const shared = ab("forkFromMessage");
  if (shared) return shared(last.id, button, feedback);
  if (button) {
    button.disabled = true;
    button.textContent = "Forking";
  }
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/fork", {
      method: "POST",
      body: { upto_message_id: last.id }
    });
    const created = data && data.conversation ? data.conversation : data;
    const newId = created && created.id !== undefined ? created.id : null;
    if (newId === null) throw new Error("The server reply did not include the new chat.");
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
    patchState({ selectedConversationId: newId });
    const loadThread = ab("loadThread");
    if (loadThread) await loadThread({ quiet: false });
    if (feedback) showFeedback(feedback, "Fork created and selected.", "is-success");
    return true;
  } catch (error) {
    if (feedback) showFeedback(feedback, "Fork was not created. Cause: " + error.message + " Next action: check the server connection in the header, then select Fork again and confirm.", "is-error");
    return false;
  } finally {
    if (button) {
      button.textContent = "Fork";
      button.disabled = false;
      button.classList.remove("is-armed");
    }
  }
}
async function handleInspectorForkClick() {
  const button = el("inspectorForkButton");
  const feedback = el("inspectorFeedback");
  if (!button || button.disabled) return false;
  if (!inspectorForkArmed) {
    inspectorForkArmed = true;
    button.textContent = "Click again to fork";
    button.classList.add("is-armed");
    if (feedback) showFeedback(feedback, "Chat not forked yet. Select Fork again within 5 seconds to create a copy up to the last message.", "is-approval");
    inspectorForkTimerId = setTimeout(function () { resetInspectorForkButton(); }, 5000);
    return false;
  }
  if (inspectorForkTimerId) {
    clearTimeout(inspectorForkTimerId);
    inspectorForkTimerId = null;
  }
  inspectorForkArmed = false;
  button.classList.remove("is-armed");
  return forkFromLastInspectorMessage(button);
}
// ---------- Memory packs ----------
function loadMemoryPacks() {
  if (memoryPacksInFlight) return memoryPacksInFlight;
  memoryPacksInFlight = (async function () {
    try {
      const data = await api("/api/memory/packs");
      memoryPacksCache = data && Array.isArray(data.packs) ? data.packs : [];
      memoryPacksLoaded = true;
      return memoryPacksCache;
    } catch (error) {
      const feedback = el("inspectorFeedback");
      if (feedback) showFeedback(feedback, "Memory packs could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then reopen Details.", "is-error");
      return memoryPacksCache;
    } finally {
      memoryPacksInFlight = null;
    }
  })();
  return memoryPacksInFlight;
}

async function loadMemoryPackDetail(name) {
  const packName = String(name || "");
  if (!packName) return { pack_name: packName, items: [] };
  try {
    const data = await api("/api/memory/packs/" + encodeURIComponent(packName));
    const detail = {
      pack_name: String(data && data.pack_name || packName),
      items: data && Array.isArray(data.items) ? data.items : []
    };
    memoryPackDetails[packName] = detail;
    return detail;
  } catch (error) {
    const feedback = el("inspectorFeedback");
    if (feedback) showFeedback(feedback, "Memory Pack (" + packName + ") could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then select the pack again.", "is-error");
    return memoryPackDetails[packName] || { pack_name: packName, items: [] };
  }
}

function appendPackToComposer(pack) {
  const composer = el("composeBody");
  const feedback = el("inspectorFeedback");
  const packName = pack && typeof pack === "object" ? String(pack.pack_name || pack.name || "Pack") : "Pack";
  if (!composer) {
    if (feedback) showFeedback(feedback, "The composer could not be found, so this pack was not inserted. Next action: reopen the Chats tab, then select Insert into composer again.", "is-error");
    return false;
  }
  const text = formatPackForComposer(pack);
  const existing = String(composer.value || "");
  if (!existing) composer.value = text;
  else if (existing.endsWith("\n\n")) composer.value = existing + text;
  else if (existing.endsWith("\n")) composer.value = existing + "\n" + text;
  else composer.value = existing + "\n\n" + text;
  try {
    if (typeof composer.dispatchEvent === "function" && typeof Event !== "undefined") {
      composer.dispatchEvent(new Event("input", { bubbles: true }));
    }
  } catch { void 0; }
  const save = ab("saveComposerDraft");
  try { if (save) save(); } catch { void 0; }
  try { if (typeof composer.focus === "function") composer.focus(); } catch { void 0; }
  if (feedback) showFeedback(feedback, "Inserted Memory Pack (" + packName + ") into the composer.", "is-success");
  return true;
}

function resetMemoryDeleteArm() {
  memoryDeleteArmedPack = null;
  if (memoryDeleteTimerId) {
    clearTimeout(memoryDeleteTimerId);
    memoryDeleteTimerId = null;
  }
}

async function deleteMemoryPack(name, button) {
  const packName = String(name || "");
  const feedback = el("inspectorFeedback");
  if (!packName) return false;
  if (memoryDeleteArmedPack !== packName) {
    memoryDeleteArmedPack = packName;
    if (button) {
      button.textContent = "Click again to delete";
      button.classList.add("is-armed");
      button.setAttribute("aria-pressed", "true");
    }
    if (feedback) showFeedback(feedback, "Pack not deleted yet. Select Delete pack again within 5 seconds to delete Memory Pack (" + packName + ").", "is-approval");
    if (memoryDeleteTimerId) clearTimeout(memoryDeleteTimerId);
    memoryDeleteTimerId = setTimeout(function () {
      resetMemoryDeleteArm();
      renderMemoryPacks();
    }, 5000);
    return false;
  }
  resetMemoryDeleteArm();
  if (button) button.disabled = true;
  try {
    await api("/api/memory/packs/" + encodeURIComponent(packName), { method: "DELETE" });
    delete memoryPackDetails[packName];
    memoryPacksCache = memoryPacksCache.filter(function (pack) { return String(pack && pack.pack_name || "") !== packName; });
    if (memoryExpandedPack === packName) memoryExpandedPack = null;
    memoryPacksLoaded = false;
    await loadMemoryPacks();
    renderMemoryPacks();
    if (feedback) showFeedback(feedback, "Deleted Memory Pack (" + packName + ").", "is-success");
    const refreshPins = ab("refreshPinnedMessageIds");
    if (refreshPins) {
      try { void refreshPins(); } catch { void 0; }
    }
    return true;
  } catch (error) {
    if (feedback) showFeedback(feedback, "Memory Pack (" + packName + ") was not deleted. Cause: " + error.message + " Next action: check the server connection in the header, then select Delete pack again.", "is-error");
    renderMemoryPacks();
    return false;
  }
}

function renderMemoryPacks() {
  const container = el("inspectorMemoryPacks");
  if (!container) return;
  clearNode(container);
  if (!memoryPacksCache.length) {
    container.appendChild(make("p", "empty-note", "No memory packs yet. Pin a message with Pin to Memory to create one."));
    return;
  }
  const list = make("ul", "simple-list memory-pack-list");
  for (const pack of memoryPacksCache) {
    const name = String(pack && pack.pack_name || "");
    if (!name) continue;
    const count = pack && pack.count !== undefined && pack.count !== null ? Number(pack.count) : 0;
    const row = make("li", "memory-pack-item");
    const top = make("div", "memory-pack-top");
    const nameBtn = make("button", "button secondary small memory-pack-name", name);
    nameBtn.type = "button";
    nameBtn.dataset.packName = name;
    nameBtn.setAttribute("aria-expanded", memoryExpandedPack === name ? "true" : "false");
    nameBtn.title = name;
    nameBtn.addEventListener("click", async function () {
      if (memoryExpandedPack === name) {
        memoryExpandedPack = null;
        renderMemoryPacks();
        return;
      }
      memoryExpandedPack = name;
      renderMemoryPacks();
      await loadMemoryPackDetail(name);
      if (memoryExpandedPack === name) renderMemoryPacks();
    });
    top.appendChild(nameBtn);
    top.appendChild(make("span", "memory-pack-count entry-meta", count === 1 ? "1 message" : String(count) + " messages"));
    row.appendChild(top);
    if (memoryExpandedPack === name) {
      const detailBox = make("div", "memory-pack-detail");
      const detail = memoryPackDetails[name];
      if (!detail) {
        detailBox.appendChild(make("p", "empty-note", "Loading this pack."));
      } else if (!detail.items.length) {
        detailBox.appendChild(make("p", "empty-note", "This pack has no messages yet."));
      } else {
        const itemsList = make("ul", "simple-list memory-pack-items");
        for (const item of detail.items) {
          if (!item) continue;
          const itemRow = make("li", "memory-pack-row-item");
          const sender = String(item.sender || "").trim() || "Unknown sender";
          itemRow.appendChild(make("p", "entry-title", sender));
          itemRow.appendChild(make("p", "entry-body memory-pack-body", String(item.body || "")));
          itemsList.appendChild(itemRow);
        }
        detailBox.appendChild(itemsList);
      }
      const actions = make("div", "button-row memory-pack-actions");
      const insertBtn = make("button", "button primary small", "Insert into composer");
      insertBtn.type = "button";
      insertBtn.dataset.packName = name;
      insertBtn.addEventListener("click", async function () {
        let packDetail = memoryPackDetails[name];
        if (!packDetail) packDetail = await loadMemoryPackDetail(name);
        if (memoryExpandedPack === name) renderMemoryPacks();
        appendPackToComposer(packDetail);
      });
      actions.appendChild(insertBtn);
      const deleteBtn = make("button", "button danger small" + (memoryDeleteArmedPack === name ? " is-armed" : ""), memoryDeleteArmedPack === name ? "Click again to delete" : "Delete pack");
      deleteBtn.type = "button";
      deleteBtn.dataset.packName = name;
      deleteBtn.setAttribute("aria-pressed", memoryDeleteArmedPack === name ? "true" : "false");
      deleteBtn.addEventListener("click", function () { deleteMemoryPack(name, deleteBtn); });
      actions.appendChild(deleteBtn);
      detailBox.appendChild(actions);
      row.appendChild(detailBox);
    }
    list.appendChild(row);
  }
  container.appendChild(list);
}

async function refreshMemoryPacks(force) {
  const container = el("inspectorMemoryPacks");
  if (!container) return memoryPacksCache;
  if (force || !memoryPacksLoaded) await loadMemoryPacks();
  renderMemoryPacks();
  return memoryPacksCache;
}

export function handleInspectorLiveEvent(payload) {
  if (!inspectorIsOpen) return false;
  if (!payload || typeof payload.type !== "string") return false;
  if (payload.type !== "conversation" && payload.type !== "message" && payload.type !== "relay") return false;
  const conversation = selectedConversation();
  if (!conversation) return false;
  const targetId = payload.conversation_id !== undefined ? payload.conversation_id
    : payload.conversationId !== undefined ? payload.conversationId
    : payload.conversation && payload.conversation.id !== undefined ? payload.conversation.id
    : null;
  if (targetId !== null && targetId !== undefined && String(targetId) !== String(conversation.id)) return false;
  renderInspector(true);
  return true;
}
async function postInspectorRole(participantId, label, select) {
  const feedback = el("inspectorFeedback");
  const shared = ab("postParticipantRole");
  let ok = false;
  if (shared) {
    ok = await shared(participantId, select);
    if (ok && feedback) setFeedback(feedback, "Role saved for " + label + ".", "is-success");
    if (!ok && feedback) setFeedback(feedback, "Role was not saved. See the Roles panel message, then pick the role again.", "is-error");
  } else {
    const conversation = selectedConversation();
    if (!conversation) return false;
    const previous = select.dataset.previousRole || "";
    select.disabled = true;
    try {
      const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/participants/" + encodeURIComponent(participantId) + "/role", {
        method: "POST",
        body: { role: select.value ? select.value : null }
      });
      const list = Array.isArray(data) ? data : (data && Array.isArray(data.participants) ? data.participants : null);
      if (list) conversation.participants = list;
      ok = true;
      if (feedback) setFeedback(feedback, "Role saved for " + label + ".", "is-success");
    } catch (error) {
      select.value = previous;
      ok = false;
      if (feedback) setFeedback(feedback, "Role was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then pick the role again.", "is-error");
    } finally {
      select.disabled = false;
    }
  }
  lastRenderKey = "";
  if (ok) renderInspector(false);
  return ok;
}

// ---------- Rendering ----------
function renderInspectorParticipants(conversation, container, labels, metrics) {
  const entries = conversation && Array.isArray(conversation.participants) ? conversation.participants : [];
  if (!entries.length) {
    clearNode(container);
    container.appendChild(make("p", "empty-note", "No participants in this conversation yet."));
    return;
  }
  // Do not rebuild the selects while the user is choosing a role in here.
  if (typeof document !== "undefined" && document.activeElement && container.contains(document.activeElement)) return;
  clearNode(container);
  for (const entry of entries) {
    const participantId = participantEntryId(entry);
    if (!participantId) continue;
    const label = participantEntryLabel(entry, labels);
    const row = make("div", "role-row");
    row.appendChild(make("span", "role-name", label));
    const select = document.createElement("select");
    const safeId = "inspector-role-for-" + participantId.replace(/[^A-Za-z0-9_-]/g, "-");
    select.id = safeId;
    select.setAttribute("aria-label", "Role for " + label);
    select.dataset.participantId = participantId;
    select.dataset.label = label;
    rebuildSelect(select, ROLE_OPTIONS, false);
    const roleValue = entry && typeof entry === "object" && entry.role ? String(entry.role) : "";
    select.value = ROLE_OPTIONS.some(function (item) { return item.value === roleValue; }) ? roleValue : "";
    select.dataset.previousRole = select.value;
    select.addEventListener("change", function () { postInspectorRole(participantId, label, select); });
    row.appendChild(select);
    container.appendChild(row);
    const metric = (Array.isArray(metrics) ? metrics : []).find(function (item) {
      return String(item.participant_id || item.id || "") === String(participantId);
    });
    if (metric) {
      container.appendChild(make("p", "entry-meta inspector-metric-line", metricsLineText(metric, metric.display_label || label)));
    }
  }
  if (!container.children.length) {
    container.appendChild(make("p", "empty-note", "No participants in this conversation yet."));
  }
}

function renderInspectorContext(messages, container, labels) {
  clearNode(container);
  const contextMessages = (Array.isArray(messages) ? messages : []).filter(function (message) {
    return message && message.kind === "context";
  });
  if (!contextMessages.length) {
    container.appendChild(make("p", "empty-note", "No attached context in this conversation yet."));
    return;
  }
  for (const message of contextMessages) {
    const item = make("div", "inspector-context-item");
    const headParts = [friendlySender(message.sender || "", labels)];
    if (message.created_at) headParts.push(formatTime(message.created_at));
    item.appendChild(make("p", "entry-title", headParts.join(". ")));
    const fullText = String(message.body || "");
    const truncated = fullText.length > CONTEXT_PREVIEW_CHARS;
    const bodyNode = make("p", "entry-body inspector-context-body", truncated ? fullText.slice(0, CONTEXT_PREVIEW_CHARS) : fullText);
    item.appendChild(bodyNode);
    if (truncated) {
      const toggleBtn = make("button", "button secondary small", "Show more");
      toggleBtn.type = "button";
      toggleBtn.setAttribute("aria-expanded", "false");
      let expanded = false;
      toggleBtn.addEventListener("click", function () {
        expanded = !expanded;
        bodyNode.textContent = expanded ? fullText : fullText.slice(0, CONTEXT_PREVIEW_CHARS);
        toggleBtn.textContent = expanded ? "Show less" : "Show more";
        toggleBtn.setAttribute("aria-expanded", expanded ? "true" : "false");
      });
      item.appendChild(toggleBtn);
    }
    container.appendChild(item);
  }
}

function renderInspectorRouting(conversation, messages, container, labels) {
  clearNode(container);
  const mode = conversation && conversation.routing_mode ? String(conversation.routing_mode) : "round_robin";
  const summary = make("p", "entry-meta", "How replies work: " + routingModeText(mode) + ".");
  container.appendChild(summary);
  const judgeId = conversation && conversation.judge_participant ? String(conversation.judge_participant) : "";
  const judgeLabel = judgeId ? participantEntryLabel(judgeId, labels) : "None set";
  container.appendChild(make("p", "entry-meta", "Judge: " + judgeLabel + "."));
  const routed = (Array.isArray(messages) ? messages : []).filter(function (message) {
    return message && (message.to_participant || message.recipient);
  }).slice(-20);
  if (!routed.length) {
    container.appendChild(make("p", "empty-note", "No routed messages yet. Messages with a target will be listed here."));
    return;
  }
  const list = make("ul", "simple-list inspector-routing-list");
  for (const message of routed) {
    const targetRaw = String(message.to_participant || message.recipient || "");
    const target = participantLabel(targetRaw, labels) || friendlySender(targetRaw, labels);
    const sender = friendlySender(message.sender || "", labels);
    const preview = firstWords(message.body || "", 6);
    const text = sender + " -> " + target + (preview ? " (" + preview + ")" : "");
    const item = make("li");
    item.appendChild(make("p", "entry-body", text));
    list.appendChild(item);
  }
  container.appendChild(list);
}

export async function renderInspector(forceFetch) {
  const drawer = el("inspectorDrawer");
  const participantsBox = el("inspectorParticipants");
  const contextBox = el("inspectorContext");
  const routingBox = el("inspectorRouting");
  if (!drawer || !participantsBox || !contextBox || !routingBox) return;
  updateInspectorLaunchOutput();
  if (renderingInspector) return;
  const conversation = selectedConversation();
  const labels = agentLabels();
  if (!conversation) {
    clearNode(participantsBox);
    participantsBox.appendChild(make("p", "empty-note", "Select a conversation to see its details."));
    clearNode(contextBox);
    contextBox.appendChild(make("p", "empty-note", "No attached context yet."));
    clearNode(routingBox);
    routingBox.appendChild(make("p", "empty-note", "No routing information yet."));
    metricsCache = { conversationId: null, participants: [] };
    updateInspectorForkButton();
    renderMemoryPacks();
    void refreshMemoryPacks(false);
    lastRenderKey = "none";
    return;
  }
  const state = resolveState();
  const threadTail = Array.isArray(state.threadMessages) && state.threadMessages.length
    ? state.threadMessages[state.threadMessages.length - 1]
    : null;
  const renderKey = [
    conversation.id,
    forceFetch ? "force" : "live",
    conversation.routing_mode || "",
    conversation.judge_participant || "",
    (Array.isArray(conversation.participants) ? conversation.participants : []).map(function (entry) {
      return participantEntryId(entry) + ":" + (entry && typeof entry === "object" ? String(entry.role || "") : "");
    }).join(","),
    Array.isArray(state.threadMessages) ? state.threadMessages.length : 0,
    threadTail && threadTail.id !== undefined ? threadTail.id : ""
  ].join("|");
  if (!forceFetch && renderKey === lastRenderKey) return;
  lastRenderKey = renderKey;
  renderingInspector = true;
  try {
    const messages = await inspectorMessages(conversation, Boolean(forceFetch));
    if (String((selectedConversation() || {}).id || "") !== String(conversation.id)) return;
    const metrics = await loadInspectorMetrics(conversation);
    if (String((selectedConversation() || {}).id || "") !== String(conversation.id)) return;
    renderInspectorParticipants(conversation, participantsBox, labels, metrics);
    renderInspectorContext(messages, contextBox, labels);
    renderInspectorRouting(conversation, messages, routingBox, labels);
    updateInspectorForkButton();
    renderMemoryPacks();
    void refreshMemoryPacks(false);
  } finally {
    renderingInspector = false;
  }
}

function handleInspectorKeydown(event) {
  if (!inspectorIsOpen) return;
  if (String(event.key || "") === "Escape") {
    event.preventDefault();
    closeInspector();
  }
}

export function initInspector(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const toggle = el("inspectorToggle");
  if (toggle) toggle.addEventListener("click", function () { toggleInspector(); });
  const closeBtn = el("inspectorClose");
  if (closeBtn) closeBtn.addEventListener("click", function () { closeInspector(); });
  const forkBtn = el("inspectorForkButton");
  if (forkBtn) forkBtn.addEventListener("click", function () { handleInspectorForkClick(); });
  const launchStopBtn = el("inspectorLaunchStopButton");
  if (launchStopBtn) launchStopBtn.addEventListener("click", function () { handleInspectorLaunchStop(); });
  updateInspectorLaunchOutput();
  updateInspectorForkButton();
  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("keydown", handleInspectorKeydown);
  }
  const store = ctx.store || (typeof window !== "undefined" && window.AB && window.AB.store);
  if (store && typeof store.subscribe === "function") {
    store.subscribe(function () {
      if (inspectorIsOpen) renderInspector(false);
    });
  }
  const drawer = el("inspectorDrawer");
  if (drawer) drawer.hidden = !savedInspectorOpen();
  if (toggle) toggle.setAttribute("aria-expanded", savedInspectorOpen() ? "true" : "false");
  if (savedInspectorOpen()) openInspector();
  const apiObj = {
    initInspector: initInspector,
    openInspector: openInspector,
    closeInspector: closeInspector,
    toggleInspector: toggleInspector,
    isInspectorOpen: isInspectorOpen,
    renderInspector: renderInspector,
    handleInspectorLiveEvent: handleInspectorLiveEvent,
    updateInspectorLaunchOutput: updateInspectorLaunchOutput,
    fetchInspectorLaunchOutput: fetchInspectorLaunchOutput,
    stopInspectorLaunchOutputPolling: stopInspectorLaunchOutputPolling,
    handleInspectorLaunchStop: handleInspectorLaunchStop,
    loadInspectorMetrics: loadInspectorMetrics,
    formatPackForComposer: formatPackForComposer,
    loadMemoryPacks: loadMemoryPacks,
    loadMemoryPackDetail: loadMemoryPackDetail,
    renderMemoryPacks: renderMemoryPacks,
    refreshMemoryPacks: refreshMemoryPacks,
    appendPackToComposer: appendPackToComposer,
    insertPackIntoComposer: appendPackToComposer,
    deleteMemoryPack: deleteMemoryPack,
    relativeTime: relativeTime,
    metricsLineText: metricsLineText,
    routingModeText: routingModeText
  };
  register(apiObj);
  void showFeedback;
  return apiObj;
}

export { relativeTime, metricsLineText, routingModeText, loadInspectorMetrics, updateInspectorLaunchOutput, fetchInspectorLaunchOutput, stopInspectorLaunchOutputPolling, handleInspectorLaunchStop, loadMemoryPacks, loadMemoryPackDetail, renderMemoryPacks, refreshMemoryPacks, appendPackToComposer, deleteMemoryPack };

export default initInspector;
