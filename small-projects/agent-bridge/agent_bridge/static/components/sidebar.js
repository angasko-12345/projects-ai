// Agent Bridge sidebar component.
// Owns: conversation list, search, collapsible sidebar, quick-start presets,
// Quick Pair hub, pair selects, and the new conversation form.
// ES module. Talks only to the locked lib contract and window.AB /
// window.ABComponents for core actions owned by other lanes.
import { api } from "../lib/api.mjs";
import { buildPlaybookDraft, PLAYBOOKS } from "../lib/playbooks.mjs";
import { nextLoaderSeq, loaderIsCurrent, captureFocusKey, restoreFocusKey } from "../lib/state.mjs";
import {
  make, clearNode, setNote, setFeedback, showFeedback, rebuildSelect,
  formatTime, idValue, friendlyChannel, buildAgentLabelMap, participantLabel,
  conversationPairText
} from "../lib/dom.mjs";

let ctx = { els: {}, deps: {}, store: null, state: null };
let hubDraft = { routing_mode: null, judge_participant: null, member_roles: {}, kickoff_first: false };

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
  const state = resolveState();
  const list = Array.isArray(state.conversations) ? state.conversations : [];
  return list.find(function (item) { return String(item.id) === String(state.selectedConversationId); }) || null;
}
function copyHubDraft(draft) {
  const source = draft && typeof draft === "object" ? draft : {};
  return {
    routing_mode: source.routing_mode || source.routingMode || null,
    judge_participant: source.judge_participant || source.judgeId || null,
    member_roles: Object.assign({}, source.member_roles || source.memberRoles || {}),
    kickoff_first: Boolean(source.kickoff_first || source.kickoffFirst)
  };
}
function setHubDraft(draft) {
  hubDraft = copyHubDraft(draft);
  patchState({ hubDraft: copyHubDraft(hubDraft) });
  return copyHubDraft(hubDraft);
}
function getHubDraft() {
  return copyHubDraft(hubDraft);
}
function pruneHubDraftToPicked(picked) {
  const ids = new Set((picked || []).map(function (entry) { return String(entry.id); }));
  const roles = {};
  for (const id of Object.keys(hubDraft.member_roles || {})) {
    if (ids.has(String(id))) roles[id] = hubDraft.member_roles[id];
  }
  hubDraft = copyHubDraft({
    routing_mode: hubDraft.routing_mode,
    judge_participant: hubDraft.judge_participant,
    member_roles: roles,
    kickoff_first: hubDraft.kickoff_first
  });
  patchState({ hubDraft: copyHubDraft(hubDraft) });
}

// ---------- Collapsible sidebar ----------
function applySidebarCollapsed(collapsed) {
  const body = typeof document !== "undefined" ? document.body : null;
  if (!body) return;
  body.classList.toggle("gui-collapsed", Boolean(collapsed));
  const toggle = el("sidebarToggle");
  if (toggle) {
    toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
    toggle.textContent = collapsed ? "Show chats" : "Hide chats";
    toggle.setAttribute("aria-label", collapsed ? "Show conversation list" : "Hide conversation list");
  }
  try { localStorage.setItem("agentBridgeSidebarCollapsed", collapsed ? "1" : "0"); } catch { void 0; }
}
function isSidebarCollapsed() {
  try { return localStorage.getItem("agentBridgeSidebarCollapsed") === "1"; } catch { return false; }
}
function toggleSidebar() {
  const body = typeof document !== "undefined" ? document.body : null;
  const next = !(body && body.classList.contains("gui-collapsed"));
  applySidebarCollapsed(next);
  return next;
}

// ---------- Theme ----------
function applyTheme(theme) {
  const root = typeof document !== "undefined" ? document.documentElement : null;
  if (!root) return theme;
  const next = theme === "light" ? "light" : "dark";
  if (next === "light") root.setAttribute("data-theme", "light");
  else root.removeAttribute("data-theme");
  try { localStorage.setItem("agentBridgeTheme", next); } catch { void 0; }
  const toggle = el("themeToggleButton");
  if (toggle) {
    toggle.setAttribute("aria-pressed", next === "light" ? "true" : "false");
    toggle.setAttribute("aria-label", next === "light" ? "Switch to dark theme" : "Switch to light theme");
    toggle.textContent = next === "light" ? "Dark theme" : "Light theme";
  }
  return next;
}
function toggleTheme() {
  const root = typeof document !== "undefined" ? document.documentElement : null;
  const current = root && root.getAttribute("data-theme") === "light" ? "light" : "dark";
  return applyTheme(current === "light" ? "dark" : "light");
}
function initTheme() {
  let saved = "dark";
  try { saved = localStorage.getItem("agentBridgeTheme") || "dark"; } catch { saved = "dark"; }
  applyTheme(saved === "light" ? "light" : "dark");
  const toggle = el("themeToggleButton");
  if (toggle) toggle.addEventListener("click", function () { toggleTheme(); });
}

// ---------- Pair selects (inside the new conversation form) ----------
function browserTabs() {
  const state = resolveState();
  return (Array.isArray(state.agents) ? state.agents : []).filter(function (agent) {
    return agent.kind === "browser" && agent.participant_id;
  });
}
function populatePairSelects() {
  const left = el("pairLeft");
  const right = el("pairRight");
  if (!left || !right) return;
  const options = [{ value: "", label: "Choose a tab" }].concat(browserTabs().map(function (agent) {
    return {
      value: String(agent.participant_id),
      label: agent.display_label ? String(agent.display_label) : (agent.name ? String(agent.name) : "Chat tab")
    };
  }));
  rebuildSelect(left, options, true);
  rebuildSelect(right, options, true);
}
function pairSelectionValues() {
  const left = el("pairLeft");
  const right = el("pairRight");
  return {
    left: left ? String(left.value || "") : "",
    right: right ? String(right.value || "") : ""
  };
}
function pairLabelForValue(value) {
  const tabId = String(value || "");
  if (!tabId) return "";
  const state = resolveState();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  for (const agent of agents) {
    if (agent.participant_id && String(agent.participant_id) === tabId) {
      return agent.display_label ? String(agent.display_label) : (agent.name ? String(agent.name) : "Chat tab");
    }
  }
  const labels = agentLabels();
  return labels.has(tabId) ? labels.get(tabId) : "Chat tab";
}
function pairDefaultTitle(left, right) {
  const first = pairLabelForValue(left);
  const second = pairLabelForValue(right);
  if (!first || !second) return "";
  return first + " <-> " + second;
}
function clearPairFeedback() {
  const node = el("pairFeedback");
  if (!node) return;
  setFeedback(node, "", "");
  node.hidden = true;
}
function validatePairSelection() {
  const selection = pairSelectionValues();
  if (selection.left && selection.right && selection.left === selection.right) {
    const text = "Pick two different tabs. You picked the same tab twice.";
    const node = el("pairFeedback");
    if (node) {
      node.hidden = false;
      setFeedback(node, text, "is-error");
    }
    return false;
  }
  clearPairFeedback();
  return true;
}

// ---------- Quick Pair hub ----------
function hubAgentLabel(agent) {
  if (agent.display_label) return String(agent.display_label);
  if (agent.name) return String(agent.name);
  return agent.kind === "browser" ? "Chat tab" : "Helper";
}
function hubKindText(agent) {
  return agent.kind === "browser" ? "Chat tab" : "Helper";
}
function hubAvailableAgents() {
  const state = resolveState();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  return agents.filter(function (agent) {
    if (!agent.participant_id) return false;
    if (!agent.kind) return true;
    return agent.kind === "browser" || agent.kind === "coding" || agent.kind === "api";
  });
}
function hubCheckedList() {
  const list = el("hubParticipantList");
  if (!list) return [];
  const inputs = list.querySelectorAll("input[data-participant-id]");
  const picked = [];
  for (const input of inputs) {
    if (!input.checked) continue;
    picked.push({
      id: String(input.value || input.dataset.participantId || ""),
      label: String(input.dataset.label || "")
    });
  }
  return picked.filter(function (entry) { return entry.id; });
}
function hubDefaultTitle(picked) {
  const labels = picked.map(function (entry) { return entry.label; }).filter(Boolean);
  if (labels.length < 2) return "";
  return labels.length === 2 ? labels.join(" <-> ") : labels.join(" + ");
}
function rebuildHubJudgeOptions() {
  const select = el("hubJudgeSelect");
  if (!select) return;
  const picked = hubCheckedList();
  const source = picked.length ? picked : hubAvailableAgents().map(function (agent) {
    return { id: String(agent.participant_id), label: hubAgentLabel(agent) };
  });
  rebuildSelect(select, source.map(function (entry) {
    return { value: entry.id, label: entry.label || "Chat tab" };
  }), true);
  if (source.length && !select.value) select.value = source[0].id;
  const field = el("hubJudgeField");
  if (field) {
    const modeEl = el("hubRoutingMode");
    const mode = modeEl ? modeEl.value : "round_robin";
    field.hidden = mode !== "judge" && mode !== "consensus";
  }
}
function updateHubPickCount() {
  const state = resolveState();
  const picked = hubCheckedList();
  if (hubDraft.member_roles && Object.keys(hubDraft.member_roles).length) pruneHubDraftToPicked(picked);
  const countNode = el("hubPickCount");
  if (countNode) countNode.textContent = picked.length + " of 5 picked";
  const list = el("hubParticipantList");
  if (list) {
    const inputs = list.querySelectorAll("input[data-participant-id]");
    for (const input of inputs) {
      input.disabled = picked.length >= 5 && !input.checked;
    }
  }
  const title = el("hubTitle");
  if (title) {
    const autoTitle = hubDefaultTitle(picked);
    const current = title.value.trim();
    if (autoTitle && (!current || current === state.hubAutoTitle)) title.value = autoTitle;
    patchState({ hubAutoTitle: autoTitle });
  }
  rebuildHubJudgeOptions();
}
function renderHubParticipants() {
  const list = el("hubParticipantList");
  if (!list) return;
  const previouslyChecked = new Set(hubCheckedList().map(function (entry) { return entry.id; }));
  clearNode(list);
  const agents = hubAvailableAgents();
  const empty = el("hubEmpty");
  if (empty) empty.hidden = agents.length !== 0;
  for (const agent of agents) {
    const id = String(agent.participant_id);
    const label = hubAgentLabel(agent);
    const row = make("label", "hub-row");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = id;
    input.dataset.participantId = id;
    input.dataset.label = label;
    input.checked = previouslyChecked.has(id);
    input.setAttribute("aria-label", label);
    row.appendChild(input);
    row.appendChild(make("span", "", label));
    row.appendChild(make("span", "hub-kind", hubKindText(agent)));
    list.appendChild(row);
  }
  updateHubPickCount();
}
function setHubSelection(ids, titleText) {
  const list = el("hubParticipantList");
  if (!list) return false;
  const wanted = new Set((ids || []).map(function (id) { return String(id); }));
  const inputs = list.querySelectorAll("input[data-participant-id]");
  let checked = 0;
  for (const input of inputs) {
    const on = wanted.has(String(input.value || input.dataset.participantId || ""));
    input.checked = on;
    if (on) checked += 1;
  }
  updateHubPickCount();
  if (titleText) {
    const title = el("hubTitle");
    if (title) title.value = titleText;
    patchState({ hubAutoTitle: titleText });
  }
  const panel = el("quickPairPanel");
  if (panel) panel.open = true;
  const feedback = el("hubFeedback");
  if (checked >= 2) {
    if (feedback) showFeedback(feedback, checked + " chats/helpers picked. Check the title, then select Start Auto-Talk chat when ready.", "is-success");
  } else if (feedback) {
    showFeedback(feedback, "Not enough chats are connected yet. Open at least 2 chat tabs, then select a preset again.", "is-error");
  }
  return checked;
}
function agentSearchText(agent) {
  return [agent.display_label, agent.name, agent.channel, agent.participant_id, agent.kind]
    .filter(Boolean).join(" ").toLowerCase();
}
function findAgents(predicate, pool) {
  return (pool || []).filter(predicate);
}
function applyPresetNewWebDebate() {
  const pool = hubAvailableAgents();
  const browsers = pool.filter(function (a) { return a.kind === "browser"; });
  const chatgpt = browsers.find(function (a) { return agentSearchText(a).includes("chatgpt"); });
  const gemini = browsers.find(function (a) { return agentSearchText(a).includes("gemini"); });
  let picked = [];
  if (chatgpt && gemini) picked = [chatgpt, gemini];
  else picked = browsers.slice(0, 2);
  if (picked.length < 2) picked = pool.slice(0, 2);
  const ids = picked.map(function (a) { return String(a.participant_id); });
  const title = picked.length >= 2
    ? hubAgentLabel(picked[0]) + " <-> " + hubAgentLabel(picked[1])
    : "";
  if (picked.length < 2) {
    setHubSelection(ids, title);
    return;
  }
  setHubSelection(ids, title || "New Web Debate");
}
function applyPresetWebCodingAgent() {
  const pool = hubAvailableAgents();
  const browsers = pool.filter(function (a) { return a.kind === "browser"; });
  const coding = pool.filter(function (a) { return a.kind === "coding"; });
  const codex = coding.find(function (a) { return agentSearchText(a).includes("codex"); }) || coding[0];
  const firstTab = browsers[0];
  const picked = [firstTab, codex].filter(Boolean);
  const ids = picked.map(function (a) { return String(a.participant_id); });
  const title = picked.length >= 2
    ? hubAgentLabel(picked[0]) + " <-> " + hubAgentLabel(picked[1])
    : "";
  if (picked.length < 2) {
    setHubSelection(ids, title);
    return;
  }
  setHubSelection(ids, title || "Web + Coding Agent");
}
function applyPresetNWayGroup() {
  const pool = hubAvailableAgents();
  const picked = pool.slice(0, 3);
  const ids = picked.map(function (a) { return String(a.participant_id); });
  const title = picked.length >= 2
    ? picked.map(hubAgentLabel).join(" + ")
    : "";
  if (picked.length < 2) {
    setHubSelection(ids, title);
    return;
  }
  setHubSelection(ids, title || "N-Way Group");
}
function playbookFeedbackText(name, ready) {
  const key = String(name || "").trim().toLowerCase();
  if (key.includes("code") && key.includes("review")) {
    return ready
      ? "Parallel Code Review playbook ready - review and Start."
      : "Parallel Code Review needs a browser tab and a coding helper such as Codex. Connect them, then select the playbook again.";
  }
  if (key.includes("spec")) {
    return ready
      ? "Spec-to-Build playbook ready - review and Start."
      : "Spec-to-Build needs a browser tab and a coding helper. Connect them, then select the playbook again.";
  }
  return ready
    ? "Debate playbook ready - review and Start."
    : "Debate playbook needs at least 2 open browser tabs. Open 2 tabs, then select Adversarial Debate again.";
}
function applyPlaybook(name) {
  const feedback = el("hubFeedback");
  const draft = buildPlaybookDraft(name, hubAvailableAgents());
  const key = String(name || "").trim().toLowerCase();
  const ready = Array.isArray(draft.selectedIds) && draft.selectedIds.length >= 2
    && (draft.routingMode !== "judge" || Boolean(draft.judgeId));
  setHubDraft({
    routing_mode: draft.routingMode,
    judge_participant: draft.judgeId,
    member_roles: draft.memberRoles,
    kickoff_first: Boolean(draft.kickoffFirst)
  });
  const routingEl = el("hubRoutingMode");
  if (routingEl && draft.routingMode) routingEl.value = draft.routingMode;
  const checked = setHubSelection(draft.selectedIds, draft.title || "");
  if (routingEl && draft.routingMode) routingEl.value = draft.routingMode;
  rebuildHubJudgeOptions();
  if (draft.judgeId) {
    const judgeSelect = el("hubJudgeSelect");
    if (judgeSelect) judgeSelect.value = String(draft.judgeId);
  }
  // buildPlaybookDraft treats code review as judge mode even when the
  // coding helper is missing. Keep the picked roles in sync either way.
  void key;
  void checked;
  if (feedback) {
    if (ready) showFeedback(feedback, playbookFeedbackText(name, true), "is-success");
    else showFeedback(feedback, playbookFeedbackText(name, false), "is-error");
  }
  const panel = el("quickPairPanel");
  if (panel) panel.open = true;
  return draft;
}
async function postContextMessage(conversationId, body) {
  await api("/api/conversations/" + encodeURIComponent(conversationId) + "/messages", {
    method: "POST",
    body: { sender: "user", kind: "context", body: body }
  });
}
async function readAttachedFile(file) {
  if (!file) return "";
  if (typeof file.text === "function") return String(await file.text());
  if (typeof file.arrayBuffer === "function" && typeof TextDecoder !== "undefined") {
    return new TextDecoder().decode(await file.arrayBuffer());
  }
  return "";
}
async function startHubChat() {
  const state = resolveState();
  if (state.hubBusy) return;
  const picked = hubCheckedList();
  const feedback = el("hubFeedback");
  if (picked.length < 2) {
    showFeedback(feedback, "Pick at least 2 chats or helpers first.", "is-error");
    return;
  }
  const routingEl = el("hubRoutingMode");
  const draft = copyHubDraft(hubDraft.routing_mode || hubDraft.judge_participant || (hubDraft.member_roles && Object.keys(hubDraft.member_roles).length) || hubDraft.kickoff_first ? hubDraft : (resolveState().hubDraft || {}));
  const mode = routingEl ? routingEl.value || draft.routing_mode || "round_robin" : draft.routing_mode || "round_robin";
  let judgeId = null;
  const judgeSelect = el("hubJudgeSelect");
  if (mode === "judge" || mode === "consensus") {
    judgeId = judgeSelect && judgeSelect.value ? String(judgeSelect.value) : (draft.judge_participant ? String(draft.judge_participant) : "");
    if (!picked.some(function (entry) { return entry.id === judgeId; })) {
      if (draft.judge_participant && picked.some(function (entry) { return entry.id === String(draft.judge_participant); })) {
        judgeId = String(draft.judge_participant);
      } else {
        judgeId = picked[0].id;
      }
      if (judgeSelect) judgeSelect.value = judgeId;
    }
  }
  const maxEl = el("hubMaxTurns");
  const maxTurnsRaw = maxEl ? Number.parseInt(maxEl.value, 10) : 5;
  if (!Number.isInteger(maxTurnsRaw) || maxTurnsRaw < 1 || maxTurnsRaw > 50) {
    showFeedback(feedback, "Max turns must be a whole number from 1 to 50. Fix that field, then select Start Auto-Talk chat again.", "is-error");
    if (maxEl) maxEl.focus();
    return;
  }
  const titleEl = el("hubTitle");
  const title = titleEl && titleEl.value.trim() ? titleEl.value.trim() : hubDefaultTitle(picked);
  const payload = {
    title: title,
    channel: "shared",
    pair_participants: picked.map(function (entry) { return entry.id; }),
    routing_mode: mode,
    max_turns: maxTurnsRaw,
    created_by: identity()
  };
  const draftRoles = draft.member_roles || {};
  const memberRoles = {};
  for (const entry of picked) {
    if (draftRoles[entry.id]) memberRoles[entry.id] = draftRoles[entry.id];
  }
  if ((mode === "judge" || mode === "consensus") && judgeId) {
    payload.judge_participant = judgeId;
    memberRoles[judgeId] = "judge";
  }
  if (Object.keys(memberRoles).length) payload.member_roles = memberRoles;
  if (draft.kickoff_first) payload.kickoff_first = true;
  patchState({ hubBusy: true });
  const startBtn = el("hubStartButton");
  if (startBtn) startBtn.disabled = true;
  if (feedback) setFeedback(feedback, "", "");
  let truncated = false;
  let attachFailed = false;
  try {
    const data = await api("/api/conversations", { method: "POST", body: payload });
    const created = data && data.conversation ? data.conversation : data;
    const newId = created && created.id !== undefined ? created.id : null;
    if (newId === null) throw new Error("The server reply did not include the new chat.");
    const fileEl = el("hubContextFile");
    const file = fileEl && fileEl.files && fileEl.files[0] ? fileEl.files[0] : null;
    if (file) {
      try {
        let text = await readAttachedFile(file);
        if (text.length > 20000) {
          truncated = true;
          text = text.slice(0, 20000);
        }
        await postContextMessage(newId, "Attached context (" + String(file.name || "file") + "):\n" + text);
      } catch { attachFailed = true; }
    }
    const attachDiff = el("hubAttachDiff");
    const diffTextEl = el("hubDiffText");
    if (attachDiff && attachDiff.checked && diffTextEl && diffTextEl.value.trim()) {
      try {
        let diffText = diffTextEl.value;
        if (diffText.length > 20000) {
          truncated = true;
          diffText = diffText.slice(0, 20000);
        }
        await postContextMessage(newId, "Attached context (git diff):\n" + diffText);
      } catch { attachFailed = true; }
    }
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
    patchState({ selectedConversationId: newId });
    renderConversations();
    const loadThread = ab("loadThread");
    if (loadThread) await loadThread({ quiet: false });
    if (fileEl) fileEl.value = "";
    if (attachDiff) attachDiff.checked = false;
    const diffField = el("hubDiffField");
    if (diffField) diffField.hidden = true;
    if (diffTextEl) diffTextEl.value = "";
    setHubDraft({ routing_mode: null, judge_participant: null, member_roles: {}, kickoff_first: false });
    let feedbackText = "Chat created. Open both tabs and turn Auto-relay on in each.";
    if (truncated) feedbackText += " Long attached text was shortened to the first 20,000 characters.";
    if (attachFailed) feedbackText += " Attached text could not be added. Add it in the chat below.";
    showFeedback(feedback, feedbackText, "is-success");
  } catch (error) {
    showFeedback(feedback, "Chat was not started. Cause: " + error.message + " Next action: pick at least 2 chats or helpers, check the server connection in the header, then select Start Auto-Talk chat again.", "is-error");
  } finally {
    patchState({ hubBusy: false });
    if (startBtn) startBtn.disabled = false;
  }
}

// ---------- Conversation list ----------
function pendingCountFor(conversation) {
  if (!conversation) return null;
  const direct = conversation.pending_count !== undefined ? conversation.pending_count
    : conversation.pending_approval_count !== undefined ? conversation.pending_approval_count
    : conversation.pending_relay_count;
  if (direct !== undefined && direct !== null && direct !== "") {
    const n = Number(direct);
    if (!Number.isNaN(n)) return n;
  }
  const state = resolveState();
  const byConv = state.pendingRelayByConversation;
  if (byConv && byConv[conversation.id] !== undefined) return Number(byConv[conversation.id]) || 0;
  if (Array.isArray(state.relayMessages) && state.relayMessages.length) {
    return state.relayMessages.filter(function (m) {
      return String(m.conversation_id) === String(conversation.id);
    }).length;
  }
  return null;
}
function autoStatusOf(conversation) {
  if (!conversation) return { word: "Idle", dot: "gray", badgeClass: "badge-idle" };
  const stateName = String(conversation.auto_state || "off").toLowerCase();
  const used = Number(conversation.auto_turns_used || 0);
  const max = Number(conversation.max_turns || 5);
  const pending = pendingCountFor(conversation);
  if (stateName === "on") return { word: "Running " + used + "/" + max, dot: "green", badgeClass: "badge-running" };
  if (stateName === "paused") {
    return { word: pending !== null ? "Waiting " + pending : "Waiting", dot: "amber", badgeClass: "badge-waiting" };
  }
  if (pending !== null && pending > 0) return { word: "Waiting " + pending, dot: "amber", badgeClass: "badge-waiting" };
  return { word: "Idle", dot: "gray", badgeClass: "badge-idle" };
}
function renderConversations() {
  const list = el("conversationList");
  if (!list) return;
  const state = resolveState();
  clearNode(list);
  const query = String(state.conversationSearchQuery || "").trim().toLowerCase();
  const all = Array.isArray(state.conversations) ? state.conversations : [];
  const visible = query
    ? all.filter(function (item) {
        return String(item.title || ("Conversation " + item.id)).toLowerCase().includes(query);
      })
    : all;
  const empty = el("conversationListEmpty");
  if (empty) {
    empty.hidden = visible.length !== 0;
    empty.textContent = query && all.length
      ? "No conversations match your search."
      : "No conversations yet. Create one below.";
  }
  const labels = agentLabels();
  for (const conversation of visible) {
    const item = make("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "conv-row";
    button.dataset.conversationId = String(conversation.id);
    button.dataset.focusKey = "conv-" + conversation.id;
    const title = conversation.title || ("Conversation " + conversation.id);
    const top = make("span", "conv-top");
    top.appendChild(make("span", "conv-title", title));
    const updated = conversation.updated_at || conversation.created_at;
    if (updated) top.appendChild(make("span", "conv-time", formatTime(updated)));
    button.appendChild(top);
    const metaParts = [];
    const pairText = conversationPairText(conversation, labels);
    if (pairText && String(conversation.channel || "") === "shared") metaParts.push(pairText);
    else if (conversation.channel) metaParts.push(friendlyChannel(conversation.channel));
    if (typeof conversation.message_count === "number") metaParts.push(conversation.message_count + " messages");
    if (conversation.auto_state === "on") {
      metaParts.push("Turn " + Number(conversation.auto_turns_used || 0) + "/" + Number(conversation.max_turns || 5));
    }
    if (metaParts.length) button.appendChild(make("span", "conv-preview", metaParts.join(". ")));
    const status = autoStatusOf(conversation);
    const statusNode = make("span", "conv-state conv-badge " + status.badgeClass);
    statusNode.appendChild(make("span", "dot dot-" + status.dot));
    statusNode.appendChild(document.createTextNode(status.word));
    button.appendChild(statusNode);
    if (String(conversation.id) === String(state.selectedConversationId)) {
      button.setAttribute("aria-current", "true");
    }
    button.addEventListener("click", function () {
      selectConversation(conversation.id, true);
    });
    item.appendChild(button);
    list.appendChild(item);
  }
}
function populateConversationSelects() {
  const state = resolveState();
  const taskSelect = el("taskConversation");
  if (!taskSelect) return;
  rebuildSelect(taskSelect, [
    { value: "", label: "No conversation" }
  ].concat((Array.isArray(state.conversations) ? state.conversations : []).map(function (conversation) {
    return { value: conversation.id, label: conversation.title || ("Conversation " + conversation.id) };
  })), true);
}
async function loadConversations(options) {
  const quiet = Boolean(options && options.quiet);
  const state = resolveState();
  const seq = nextLoaderSeq("conversations");
  const statusNode = el("conversationListStatus");
  if (!quiet && statusNode) setNote(statusNode, "Loading conversations.", false);
  const list = el("conversationList");
  const focusKey = list ? captureFocusKey(list) : "";
  try {
    const data = await api("/api/conversations?status=open");
    if (!loaderIsCurrent("conversations", seq)) return;
    patchState({ conversations: Array.isArray(data.conversations) ? data.conversations : [] });
    const banner = el("conversationsErrorBanner");
    if (banner) banner.hidden = true;
    renderConversations();
    if (list) restoreFocusKey(list, focusKey);
    populateConversationSelects();
    const nowState = resolveState();
    const stillThere = nowState.selectedConversationId !== null && nowState.selectedConversationId !== undefined
      && (Array.isArray(nowState.conversations) ? nowState.conversations : []).some(function (item) {
        return String(item.id) === String(nowState.selectedConversationId);
      });
    if (nowState.selectedConversationId !== null && nowState.selectedConversationId !== undefined && !stillThere) {
      patchState({ selectedConversationId: null });
      const fn = ab("renderThreadEmpty");
      if (fn) fn("The previously selected conversation is no longer in the open list. Select a conversation to read its messages.");
    }
    if (statusNode && (!quiet || statusNode.classList.contains("is-error"))) {
      const fresh = resolveState();
      setNote(statusNode, (Array.isArray(fresh.conversations) ? fresh.conversations.length : 0) + " open conversations loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("conversations", seq)) return;
    if (statusNode) {
      setNote(statusNode, "Conversations could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
    }
    const banner = el("conversationsErrorBanner");
    const bannerText = el("conversationsErrorText");
    if (banner && bannerText) {
      bannerText.textContent = "Conversations could not be loaded. Cause: " + error.message + " Next action: check the server, then select Retry.";
      banner.hidden = false;
    }
    void state;
  }
}
async function selectConversation(id, focusThread) {
  const save = ab("saveComposerDraft");
  if (save) save();
  const activate = ab("activateTab");
  const state = resolveState();
  if (activate && state.activeTab !== "chats") activate("chats", { focusTab: false, load: false });
  patchState({ selectedConversationId: id });
  const restore = ab("restoreComposerDraft");
  if (restore) restore();
  renderConversations();
  populateConversationSelects();
  const loadThread = ab("loadThread");
  if (loadThread) await loadThread({ quiet: false });
  if (focusThread) {
    const heading = el("conversationsHeading");
    if (heading && typeof heading.focus === "function") heading.focus();
  }
}
async function submitNewConversation(event) {
  const state = resolveState();
  if (state.newConversationBusy) return;
  if (!validatePairSelection()) {
    const fb = el("newConversationFeedback");
    if (fb) setFeedback(fb, "Pick two different tabs. You picked the same tab twice. Next action: choose a different second tab, or clear one tab, then select Create conversation again.", "is-error");
    const right = el("pairRight");
    if (right) right.focus();
    return;
  }
  const pair = pairSelectionValues();
  const titleEl = el("newConvTitle");
  let title = titleEl ? titleEl.value.trim() : "";
  let pairParticipants = null;
  if (pair.left && pair.right) {
    pairParticipants = [pair.left, pair.right];
    if (!title) {
      title = pairDefaultTitle(pair.left, pair.right);
      if (titleEl) titleEl.value = title;
    }
  }
  if (!title) {
    const fb = el("newConversationFeedback");
    if (fb) setFeedback(fb, "Give the conversation a title first, then select Create conversation.", "is-error");
    if (titleEl) titleEl.focus();
    return;
  }
  const channelEl = el("newConvChannel");
  const payload = {
    title: title,
    channel: channelEl ? channelEl.value : "shared",
    created_by: identity()
  };
  if (pairParticipants) payload.pair_participants = pairParticipants;
  const projectEl = el("newConvProject");
  if (projectEl && projectEl.value) payload.project_id = idValue(projectEl.value);
  patchState({ newConversationBusy: true });
  const submitBtn = event && event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
  if (submitBtn) submitBtn.disabled = true;
  const fb = el("newConversationFeedback");
  try {
    const data = await api("/api/conversations", { method: "POST", body: payload });
    const created = data.conversation || data;
    if (fb) setFeedback(fb, "Conversation created. It is now selected below.", "is-success");
    if (titleEl) titleEl.value = "";
    const leftEl = el("pairLeft");
    const rightEl = el("pairRight");
    if (leftEl) leftEl.value = "";
    if (rightEl) rightEl.value = "";
    clearPairFeedback();
    await loadConversations({ quiet: true });
    const fresh = resolveState();
    const newId = created && created.id !== undefined ? created.id
      : (Array.isArray(fresh.conversations) && fresh.conversations.length ? fresh.conversations[0].id : null);
    if (newId !== null && newId !== undefined) {
      patchState({ selectedConversationId: newId });
      renderConversations();
      const loadThread = ab("loadThread");
      if (loadThread) await loadThread({ quiet: false });
    }
  } catch (error) {
    if (fb) setFeedback(fb, "Conversation was not created. Cause: " + error.message + " Next action: check the server connection and the form fields, then select Create conversation again.", "is-error");
  } finally {
    patchState({ newConversationBusy: false });
    if (submitBtn) submitBtn.disabled = false;
  }
}

export function initSidebar(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  initTheme();
  applySidebarCollapsed(isSidebarCollapsed());
  const toggle = el("sidebarToggle");
  if (toggle) toggle.addEventListener("click", function () { toggleSidebar(); });
  const search = el("conversationSearch");
  if (search) {
    search.addEventListener("input", function () {
      patchState({ conversationSearchQuery: search.value });
      renderConversations();
    });
  }
  const retry = el("conversationRetryButton");
  if (retry) retry.addEventListener("click", function () { loadConversations({ quiet: false }); });
  const hubList = el("hubParticipantList");
  if (hubList) hubList.addEventListener("change", function () { updateHubPickCount(); });
  const hubRouting = el("hubRoutingMode");
  if (hubRouting) hubRouting.addEventListener("change", function () {
    setHubDraft({
      routing_mode: hubRouting.value || null,
      judge_participant: hubDraft.judge_participant,
      member_roles: hubDraft.member_roles,
      kickoff_first: hubDraft.kickoff_first
    });
    rebuildHubJudgeOptions();
  });
  const hubJudge = el("hubJudgeSelect");
  if (hubJudge) hubJudge.addEventListener("change", function () {
    setHubDraft({
      routing_mode: hubDraft.routing_mode,
      judge_participant: hubJudge.value ? String(hubJudge.value) : null,
      member_roles: hubDraft.member_roles,
      kickoff_first: hubDraft.kickoff_first
    });
  });
  const hubDiff = el("hubAttachDiff");
  if (hubDiff) hubDiff.addEventListener("change", function () {
    const field = el("hubDiffField");
    if (field) field.hidden = !hubDiff.checked;
  });
  const hubStart = el("hubStartButton");
  if (hubStart) hubStart.addEventListener("click", function () { startHubChat(); });
  const presetDebate = el("presetNewWebDebate");
  if (presetDebate) presetDebate.addEventListener("click", function () { applyPresetNewWebDebate(); });
  const presetCoding = el("presetWebCodingAgent");
  if (presetCoding) presetCoding.addEventListener("click", function () { applyPresetWebCodingAgent(); });
  const presetGroup = el("presetNWayGroup");
  if (presetGroup) presetGroup.addEventListener("click", function () { applyPresetNWayGroup(); });
  const playbookDebate = el("playbookAdversarialDebate");
  if (playbookDebate) playbookDebate.addEventListener("click", function () { applyPlaybook("debate"); });
  const playbookCodeReview = el("playbookParallelCodeReview");
  if (playbookCodeReview) playbookCodeReview.addEventListener("click", function () { applyPlaybook("code-review"); });
  const playbookSpecToBuild = el("playbookSpecToBuild");
  if (playbookSpecToBuild) playbookSpecToBuild.addEventListener("click", function () { applyPlaybook("spec-to-build"); });
  const pairPresets = [
    ["pairPresetChatGptClaude", "ChatGPT <-> Claude"],
    ["pairPresetGeminiClaude", "Gemini <-> Claude"],
    ["pairPresetChatGptGemini", "ChatGPT <-> Gemini"]
  ];
  for (const preset of pairPresets) {
    const button = el(preset[0]);
    if (!button) continue;
    button.addEventListener("click", function () {
      const titleEl = el("newConvTitle");
      if (titleEl) titleEl.value = preset[1];
      const channelEl = el("newConvChannel");
      if (channelEl) channelEl.value = "shared";
    });
  }
  for (const pairSelect of [el("pairLeft"), el("pairRight")]) {
    if (!pairSelect) continue;
    pairSelect.addEventListener("change", function () {
      if (!validatePairSelection()) return;
      const selection = pairSelectionValues();
      const titleEl = el("newConvTitle");
      if (selection.left && selection.right && titleEl && !titleEl.value.trim()) {
        titleEl.value = pairDefaultTitle(selection.left, selection.right);
      }
    });
  }
  const form = el("newConversationForm");
  if (form) {
    form.addEventListener("submit", function (event) { event.preventDefault(); submitNewConversation(event); });
  }
  const apiObj = {
    renderConversations: renderConversations,
    loadConversations: loadConversations,
    populateConversationSelects: populateConversationSelects,
    populatePairSelects: populatePairSelects,
    selectedConversation: selectedConversation,
    selectConversation: selectConversation,
    renderHubParticipants: renderHubParticipants,
    updateHubPickCount: updateHubPickCount,
    rebuildHubJudgeOptions: rebuildHubJudgeOptions,
    startHubChat: startHubChat,
    hubCheckedList: hubCheckedList,
    setHubSelection: setHubSelection,
    applyPresetNewWebDebate: applyPresetNewWebDebate,
    applyPresetWebCodingAgent: applyPresetWebCodingAgent,
    applyPresetNWayGroup: applyPresetNWayGroup,
    applyPlaybook: applyPlaybook,
    playbooks: PLAYBOOKS,
    getHubDraft: getHubDraft,
    setHubDraft: setHubDraft,
    validatePairSelection: validatePairSelection,
    pairSelectionValues: pairSelectionValues,
    pairDefaultTitle: pairDefaultTitle,
    autoStatusOf: autoStatusOf,
    toggleSidebar: toggleSidebar,
    applySidebarCollapsed: applySidebarCollapsed,
    isSidebarCollapsed: isSidebarCollapsed,
    submitNewConversation: submitNewConversation,
    applyTheme: applyTheme,
    toggleTheme: toggleTheme,
    initTheme: initTheme
  };
  register(apiObj);
  return apiObj;
}

export {
  renderConversations, loadConversations, populateConversationSelects, populatePairSelects,
  selectedConversation, selectConversation, renderHubParticipants, updateHubPickCount,
  rebuildHubJudgeOptions, startHubChat, hubCheckedList, setHubSelection,
  applyPresetNewWebDebate, applyPresetWebCodingAgent, applyPresetNWayGroup, applyPlaybook,
  getHubDraft, setHubDraft,
  validatePairSelection, pairSelectionValues, pairDefaultTitle, autoStatusOf,
  toggleSidebar, applySidebarCollapsed, isSidebarCollapsed, submitNewConversation,
  applyTheme, toggleTheme, initTheme
};
