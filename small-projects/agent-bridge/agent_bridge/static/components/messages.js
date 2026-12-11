// Agent Bridge messages component.
// Owns: markdown message rendering, patch cards and routing, fork buttons,
// and memory pin buttons. Split out of chat-stage.js with no behavior change;
// chat-stage.js calls initMessages from initChatStage, re-exports these names,
// and keeps thread chrome, auto controls, routing and roles controls.
// ES module. Talks only to the locked lib contract plus window registries.
import { api, copyText } from "../lib/api.mjs";
import { renderMarkdown } from "../lib/markdown.mjs";
import {
  make, clearNode, setFeedback, showFeedback, rebuildSelect,
  formatTime, friendlySender, buildAgentLabelMap, participantLabel
} from "../lib/dom.mjs";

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
function patchState(patch) {
  const state = resolveState();
  const store = ctx.store || (typeof window !== "undefined" && window.AB && window.AB.store);
  if (store && typeof store.set === "function" && store.state === state) store.set(patch);
  else Object.assign(state, patch);
}
function el(id) {
  if (ctx.els && ctx.els[id]) return ctx.els[id];
  return byId(id);
}
function identity() {
  if (ctx.deps && typeof ctx.deps.identity === "function") return ctx.deps.identity();
  const input = el("identityInput");
  const value = input ? String(input.value || "").trim() : "";
  return value || "user";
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
  const fn = ab("selectedConversation");
  // Prefer the sidebar registry copy; it reads the same live state.
  const state = resolveState();
  const list = Array.isArray(state.conversations) ? state.conversations : [];
  const found = list.find(function (item) { return String(item.id) === String(state.selectedConversationId); }) || null;
  if (found) return found;
  void fn;
  return null;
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
function conversationParticipantEntries(conversation) {
  return conversation && Array.isArray(conversation.participants) ? conversation.participants : [];
}

function parsePatchBody(text) {
  if (typeof text !== "string") return null;
  const trimmed = text.trim();
  if (!trimmed) return null;
  let parsed;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
  if (typeof parsed.title !== "string") return null;
  if (typeof parsed.diff !== "string") return null;
  if (!parsed.diff) return null;
  return { title: parsed.title, diff: parsed.diff };
}

async function routePatch(messageId, select, button) {
  const fb = el("composeFeedback");
  const target = select && select.value ? String(select.value) : "";
  if (!target) {
    if (fb) setFeedback(fb, "Choose an agent first. Cause: no agent is selected on this patch. Next action: pick an agent in Route to Agent, then select Route again.", "is-error");
    return false;
  }
  if (messageId === undefined || messageId === null || String(messageId) === "") {
    if (fb) setFeedback(fb, "This patch cannot be routed. Cause: the patch message has no id. Next action: reload the conversation, then select Route again.", "is-error");
    return false;
  }
  let label = target;
  try {
    const option = select && select.options && select.selectedIndex !== undefined
      ? select.options[select.selectedIndex]
      : null;
    if (option && option.textContent) label = String(option.textContent);
  } catch { void 0; }
  if (button) button.disabled = true;
  if (select) select.disabled = true;
  try {
    await api("/api/patches/route", {
      method: "POST",
      body: { message_id: messageId, to_participant: target }
    });
    if (fb) setFeedback(fb, "Patch routed to " + label + ".", "is-success");
    const loadThreadFn = ab("loadThread");
    if (loadThreadFn) await loadThreadFn({ quiet: true });
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
    return true;
  } catch (error) {
    if (fb) setFeedback(fb, "Patch was not routed. Cause: " + error.message + " Next action: check the server connection in the header, then select Route again.", "is-error");
    return false;
  } finally {
    if (button) button.disabled = false;
    if (select) select.disabled = false;
  }
}

function renderPatchCard(message, parsed) {
  const card = make("div", "patch-card card");
  const titleText = parsed.title && parsed.title.trim() ? parsed.title : "Patch";
  card.appendChild(make("p", "patch-title", titleText));
  const pre = document.createElement("pre");
  pre.className = "patch-diff";
  pre.textContent = parsed.diff;
  card.appendChild(pre);
  const actions = make("div", "patch-actions button-row");
  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "button secondary small patch-copy-button";
  copyBtn.textContent = "Copy Diff";
  copyBtn.setAttribute("aria-label", "Copy Diff");
  copyBtn.addEventListener("click", async function () {
    const fb = el("composeFeedback");
    if (fb) {
      await copyText(parsed.diff, fb, "Diff copied.", el("composeBody"));
    } else {
      try { await navigator.clipboard.writeText(parsed.diff); } catch { void 0; }
    }
  });
  actions.appendChild(copyBtn);
  const routeLabel = make("label", "patch-route-label", "Route to Agent");
  const routeSelect = document.createElement("select");
  routeSelect.className = "patch-route-select";
  routeSelect.setAttribute("aria-label", "Route to Agent");
  const conversation = selectedConversation();
  const entries = conversationParticipantEntries(conversation);
  const labels = agentLabels();
  const options = entries.map(function (entry) {
    return { value: participantEntryId(entry), label: participantEntryLabel(entry, labels) };
  }).filter(function (item) { return item.value; });
  if (options.length) {
    rebuildSelect(routeSelect, options, false);
    routeSelect.value = options[0].value;
  } else {
    const emptyOption = make("option", "", "No agents available");
    emptyOption.value = "";
    routeSelect.appendChild(emptyOption);
  }
  routeLabel.appendChild(routeSelect);
  actions.appendChild(routeLabel);
  const routeBtn = document.createElement("button");
  routeBtn.type = "button";
  routeBtn.className = "button primary small patch-route-button";
  routeBtn.textContent = "Route";
  routeBtn.setAttribute("aria-label", "Route");
  routeBtn.disabled = options.length === 0;
  routeBtn.addEventListener("click", function () {
    routePatch(message.id, routeSelect, routeBtn);
  });
  actions.appendChild(routeBtn);
  card.appendChild(actions);
  return card;
}

function isLongReply(bodyText) {
  const text = String(bodyText || "");
  const totalLines = text ? text.split("\n").length : 0;
  if (totalLines > 25) return true;
  const fenceParts = text.split("```");
  for (let i = 1; i < fenceParts.length; i += 2) {
    if (fenceParts[i].split("\n").length > 15) return true;
  }
  return false;
}

function renderMessageBody(message) {
  const wrap = make("div", "bubble-body msg-md");
  const bodyText = message.body || "";
  let rendered = null;
  try {
    if (typeof renderMarkdown === "function") {
      rendered = renderMarkdown(String(bodyText), {
        onCopy: function (code) {
          return copyText(String(code), el("codeCopyFeedback"), "Code copied.", el("composeBody"));
        }
      });
    }
  } catch { rendered = null; }
  if (rendered && typeof rendered === "object") {
    wrap.appendChild(rendered);
  } else {
    wrap.textContent = String(bodyText);
  }
  if (isLongReply(bodyText)) {
    wrap.classList.add("collapsed");
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "button secondary small msg-expand";
    toggle.textContent = "Expand";
    toggle.setAttribute("aria-expanded", "false");
    toggle.addEventListener("click", function () {
      const collapsed = wrap.classList.toggle("collapsed");
      toggle.textContent = collapsed ? "Expand" : "Collapse";
      toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
    });
    const holder = make("div", "msg-collapse-holder");
    holder.appendChild(wrap);
    holder.appendChild(toggle);
    return holder;
  }
  return wrap;
}

async function forkFromMessage(uptoMessageId, button, feedbackNode) {
  const conversation = selectedConversation();
  const fb = feedbackNode || el("autoFeedback") || el("routingFeedback");
  if (!conversation) {
    if (fb) showFeedback(fb, "Select a conversation first, then fork it.", "is-error");
    return false;
  }
  if (uptoMessageId === undefined || uptoMessageId === null || String(uptoMessageId) === "") {
    if (fb) showFeedback(fb, "This message cannot be used as the fork point. Pick a different message.", "is-error");
    return false;
  }
  if (button) {
    button.disabled = true;
    button.textContent = "Forking";
  }
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/fork", {
      method: "POST",
      body: { upto_message_id: uptoMessageId }
    });
    const created = data && data.conversation ? data.conversation : data;
    const newId = created && created.id !== undefined ? created.id : null;
    if (newId === null) throw new Error("The server reply did not include the new chat.");
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
    patchState({ selectedConversationId: newId });
    const renderConvs = ab("renderConversations");
    if (renderConvs) renderConvs();
    const loadThread = ab("loadThread");
    if (loadThread) await loadThread({ quiet: false });
    if (fb) showFeedback(fb, "Fork created and selected.", "is-success");
    if (button) {
      button.textContent = "Fork";
      button.disabled = false;
      button.classList.remove("is-armed");
    }
    return true;
  } catch (error) {
    if (fb) showFeedback(fb, "Fork was not created. Cause: " + error.message + " Next action: check the server connection in the header, then select Fork again and confirm.", "is-error");
    if (button) {
      button.textContent = "Fork";
      button.disabled = false;
      button.classList.remove("is-armed");
    }
    return false;
  }
}

function wireForkButton(button, uptoMessageId, feedbackNode) {
  if (!button) return;
  let armed = false;
  let timerId = null;
  function disarm() {
    armed = false;
    if (timerId) {
      clearTimeout(timerId);
      timerId = null;
    }
    button.textContent = "Fork";
    button.classList.remove("is-armed");
    button.setAttribute("aria-pressed", "false");
  }
  button.addEventListener("click", function () {
    const fb = typeof feedbackNode === "function" ? feedbackNode() : (feedbackNode || el("autoFeedback") || el("routingFeedback"));
    if (!armed) {
      armed = true;
      button.textContent = "Click again to fork";
      button.classList.add("is-armed");
      button.setAttribute("aria-pressed", "true");
      if (fb) showFeedback(fb, "Chat not forked yet. Select Fork again within 5 seconds to create a copy up to this message.", "is-approval");
      timerId = setTimeout(function () {
        if (armed) disarm();
      }, 5000);
      return;
    }
    armed = false;
    if (timerId) {
      clearTimeout(timerId);
      timerId = null;
    }
    button.classList.remove("is-armed");
    forkFromMessage(uptoMessageId, button, fb);
  });
}

// ---------- Memory pins ----------
// Pinned state is refreshed once per thread load: the packs list gives
// pack names, then each pack detail gives the pinned message ids for
// those packs. Buttons already on screen are updated in place so the
// thread does not lose its scroll position.

let pinnedMessageIds = new Set();
let memoryPackNamesCache = [];
let memoryPacksListCache = [];

function sanitizePinId(value) {
  return String(value === undefined || value === null ? "" : value).replace(/[^A-Za-z0-9_-]/g, "-");
}

async function fetchMemoryPacks() {
  try {
    const data = await api("/api/memory/packs");
    const packs = data && Array.isArray(data.packs) ? data.packs : [];
    memoryPacksListCache = packs;
    memoryPackNamesCache = packs.map(function (pack) { return String(pack && pack.pack_name || ""); }).filter(Boolean);
    return packs;
  } catch {
    return memoryPacksListCache;
  }
}

function updatePinButton(button, pinned) {
  if (!button) return;
  try {
    if (button.classList && typeof button.classList.toggle === "function") button.classList.toggle("is-pinned", Boolean(pinned));
    else if (button.classList && pinned) button.classList.add("is-pinned");
  } catch { void 0; }
  try { button.setAttribute("aria-pressed", pinned ? "true" : "false"); } catch { void 0; }
  button.title = pinned ? "Pin to Memory (pinned)" : "Pin to Memory";
}

function updatePinButtonsInDom() {
  if (typeof document === "undefined" || !document || typeof document.querySelectorAll !== "function") return;
  try {
    const buttons = document.querySelectorAll(".pin-button");
    for (const button of Array.from(buttons || [])) {
      const id = button && button.dataset ? String(button.dataset.messageId || "") : "";
      if (id) updatePinButton(button, pinnedMessageIds.has(id));
    }
  } catch { void 0; }
}

async function refreshPinnedMessageIds() {
  const packs = await fetchMemoryPacks();
  const ids = new Set();
  if (Array.isArray(packs) && packs.length) {
    const results = await Promise.allSettled(packs.map(async function (pack) {
      const name = String(pack && pack.pack_name || "");
      if (!name) return null;
      return api("/api/memory/packs/" + encodeURIComponent(name));
    }));
    for (const result of results) {
      if (!result || result.status !== "fulfilled" || !result.value) continue;
      const items = Array.isArray(result.value.items) ? result.value.items : [];
      for (const item of items) {
        if (item && item.message_id !== undefined && item.message_id !== null && String(item.message_id) !== "") {
          ids.add(String(item.message_id));
        }
      }
    }
  }
  pinnedMessageIds = ids;
  updatePinButtonsInDom();
  return ids;
}

function populatePinDatalist(datalist) {
  if (!datalist) return;
  clearNode(datalist);
  for (const name of memoryPackNamesCache) {
    const option = make("option", "", name);
    option.value = name;
    datalist.appendChild(option);
  }
}

function createPinPicker(message, pinButton) {
  const picker = make("div", "pin-picker", "");
  picker.hidden = true;
  const field = make("label", "pin-pack-field", "Memory pack");
  const input = document.createElement("input");
  input.type = "text";
  input.className = "pin-pack-input";
  input.value = "Favorites";
  input.setAttribute("aria-label", "Memory pack name");
  input.setAttribute("autocomplete", "off");
  const listId = "memory-pack-names-" + sanitizePinId(message && message.id);
  input.setAttribute("list", listId);
  field.appendChild(input);
  picker.appendChild(field);
  const datalist = document.createElement("datalist");
  datalist.id = listId;
  populatePinDatalist(datalist);
  picker.appendChild(datalist);
  const saveBtn = make("button", "button primary small pin-save-button", "Save");
  saveBtn.type = "button";
  const cancelBtn = make("button", "button secondary small pin-cancel-button", "Cancel");
  cancelBtn.type = "button";
  const feedbackEl = make("span", "pin-feedback", "");
  feedbackEl.setAttribute("role", "status");
  picker.appendChild(saveBtn);
  picker.appendChild(cancelBtn);
  picker.appendChild(feedbackEl);
  cancelBtn.addEventListener("click", function () {
    picker.hidden = true;
  });
  saveBtn.addEventListener("click", async function () {
    const packName = String(input.value || "").trim() || "Favorites";
    saveBtn.disabled = true;
    feedbackEl.textContent = "";
    try {
      await api("/api/memory/pins", { method: "POST", body: { message_id: message.id, pack_name: packName } });
      pinnedMessageIds.add(String(message.id));
      updatePinButton(pinButton, true);
      feedbackEl.textContent = "Pinned to " + packName + ".";
      void fetchMemoryPacks().then(function () { populatePinDatalist(datalist); });
      const refreshPacks = ab("refreshMemoryPacks");
      if (refreshPacks) {
        try { void refreshPacks(true); } catch { void 0; }
      }
    } catch (error) {
      feedbackEl.textContent = "Pin was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then enter the pack name and select Save again.";
    } finally {
      saveBtn.disabled = false;
    }
  });
  if (pinButton) {
    pinButton.addEventListener("click", function () {
      picker.hidden = false;
      input.value = "Favorites";
      populatePinDatalist(datalist);
      void fetchMemoryPacks().then(function () { populatePinDatalist(datalist); });
      try {
        if (typeof input.focus === "function") input.focus();
        if (typeof input.select === "function") input.select();
      } catch { void 0; }
    });
  }
  return picker;
}

function renderMessages(messages) {
  const list = Array.isArray(messages) ? messages.slice() : [];
  patchState({ threadMessages: list });
  const container = el("threadMessages");
  if (!container) return;
  clearNode(container);
  const agentLabelsMap = agentLabels();
  const conversation = selectedConversation();
  const me = identity();
  const senders = [];
  for (const message of list) {
    const senderName = message.sender || "";
    if (senderName && !senders.includes(senderName)) senders.push(senderName);
    const mine = senderName === me || senderName === "user";
    const item = document.createElement("li");
    item.className = "bubble-row" + (mine ? " is-mine" : "");
    if (message.id !== undefined && message.id !== null && String(message.id) !== "") {
      item.dataset.messageId = String(message.id);
      item.id = "message-" + String(message.id);
    }
    let pinPicker = null;
    const bubble = make("div", "bubble");
    const head = make("p", "bubble-head");
    head.appendChild(make("span", "sender-pill", friendlySender(senderName, agentLabelsMap)));
    if (message.recipient) head.appendChild(make("span", "bubble-time", "to " + friendlySender(message.recipient, agentLabelsMap)));
    if (message.created_at) head.appendChild(make("span", "bubble-time", formatTime(message.created_at)));
    if (message.id !== undefined && message.id !== null && String(message.id) !== "" && conversation) {
      const forkBtn = document.createElement("button");
      forkBtn.type = "button";
      forkBtn.className = "button secondary small fork-button";
      forkBtn.textContent = "Fork";
      forkBtn.title = "Fork chat from here";
      forkBtn.setAttribute("aria-label", "Fork chat from here");
      forkBtn.setAttribute("aria-pressed", "false");
      wireForkButton(forkBtn, message.id, function () { return el("autoFeedback") || el("routingFeedback"); });
      head.appendChild(forkBtn);
      const pinBtn = document.createElement("button");
      pinBtn.type = "button";
      pinBtn.className = "button secondary small pin-button";
      pinBtn.textContent = "Pin";
      pinBtn.title = "Pin to Memory";
      pinBtn.setAttribute("aria-label", "Pin to Memory");
      pinBtn.dataset.messageId = String(message.id);
      updatePinButton(pinBtn, pinnedMessageIds.has(String(message.id)));
      pinPicker = createPinPicker(message, pinBtn);
      head.appendChild(pinBtn);
    }
    bubble.appendChild(head);
    if (pinPicker) bubble.appendChild(pinPicker);
    const patch = message.kind === "patch" ? parsePatchBody(message.body || "") : null;
    if (patch) {
      bubble.appendChild(renderPatchCard(message, patch));
    } else {
      bubble.appendChild(renderMessageBody(message));
    }
    if (message.approval_state === "pending_approval") {
      bubble.appendChild(make("span", "ok-badge", "Waiting for your OK"));
    }
    item.appendChild(bubble);
    container.appendChild(item);
  }
  const renderPills = ab("renderParticipantPills");
  if (renderPills && conversation && Array.isArray(conversation.participants) && conversation.participants.length) {
    renderPills(conversation, null, agentLabelsMap);
  } else if (renderPills && el("participantList")) {
    renderPills(conversation, senders.map(function (senderName) {
      return friendlySender(senderName, agentLabelsMap);
    }), agentLabelsMap);
  }
}

export function initMessages(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const apiObj = {
    renderMessages: renderMessages,
    forkFromMessage: forkFromMessage,
    wireForkButton: wireForkButton,
    fetchMemoryPacks: fetchMemoryPacks,
    refreshPinnedMessageIds: refreshPinnedMessageIds,
    createPinPicker: createPinPicker,
    parsePatchBody: parsePatchBody,
    routePatch: routePatch,
    routePatchMessage: routePatch,
    renderPatchCard: renderPatchCard
  };
  register(apiObj);
  return apiObj;
}

export {
  renderMessages, forkFromMessage, wireForkButton, fetchMemoryPacks,
  refreshPinnedMessageIds, createPinPicker, isLongReply,
  parsePatchBody, routePatch, renderPatchCard
};
