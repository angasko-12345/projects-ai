// Agent Bridge chat stage component.
// Owns: thread chrome, markdown message rendering, auto controls,
// turn progress, routing and roles controls.
// ES module. Talks only to the locked lib contract plus window registries.
import { api, copyText } from "../lib/api.mjs";
import { nextLoaderSeq, loaderIsCurrent } from "../lib/state.mjs";
import { renderMarkdown } from "../lib/markdown.mjs";
import {
  make, clearNode, setNote, setFeedback, showFeedback, rebuildSelect,
  formatTime, friendlyChannel, friendlySender, buildAgentLabelMap,
  participantLabel, renderParticipantPills as libRenderParticipantPills
} from "../lib/dom.mjs";

const ROLE_OPTIONS = [
  { value: "", label: "None" },
  { value: "architect", label: "Architect" },
  { value: "critic", label: "Critic" },
  { value: "coder", label: "Coder" },
  { value: "fact_checker", label: "Fact-Checker" },
  { value: "judge", label: "Judge" }
];
const ROUTING_OPTIONS = [
  { value: "round_robin", label: "Take turns (round-robin)" },
  { value: "mention", label: "Hub: replies go to the first chat" },
  { value: "judge", label: "Everyone replies, judge combines" },
  { value: "consensus", label: "Consensus: everyone replies, [DONE] ends, judge wraps up" }
];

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
function routingBadgeText(mode) {
  if (mode === "mention") return "Hub";
  if (mode === "judge") return "Judge combines";
  if (mode === "consensus") return "Consensus";
  return "Taking turns";
}
function updateRoutingBadge(mode) {
  const node = el("routingBadge");
  if (!node) return;
  node.textContent = routingBadgeText(mode);
}
function updateTurnProgress(conversation) {
  const bar = el("turnProgress");
  const fill = el("turnProgressFill");
  const has = Boolean(conversation);
  if (bar) bar.hidden = !has;
  if (!has) return;
  const max = Number(conversation.max_turns || 5);
  const used = Number(conversation.auto_turns_used || 0);
  const pct = max > 0 ? Math.max(0, Math.min(100, Math.round((used / max) * 100))) : 0;
  if (fill) fill.style.width = pct + "%";
  if (bar) {
    bar.setAttribute("aria-valuenow", String(used));
    bar.setAttribute("aria-valuemax", String(max));
    bar.setAttribute("aria-label", "Turn " + used + " of " + max);
  }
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
function agentOnlineForText(text) {
  const state = resolveState();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  const wanted = String(text || "").trim().toLowerCase();
  if (!wanted) return null;
  for (const agent of agents) {
    const candidates = [
      agent.display_label, agent.name, agent.participant_id
    ].filter(Boolean).map(function (v) { return String(v).toLowerCase(); });
    if (candidates.includes(wanted)) {
      if (typeof agent.online === "boolean") return agent.online;
      return null;
    }
  }
  return null;
}
function augmentPillsWithPresence(container) {
  if (!container || !container.children) return;
  for (const pill of Array.from(container.children)) {
    const text = String(pill.textContent || "").trim();
    const online = agentOnlineForText(text);
    if (online === null) continue;
    if (pill.querySelector && pill.querySelector(".participant-dot")) continue;
    const dot = make("span", "dot participant-dot " + (online ? "dot-green" : "dot-gray"));
    dot.setAttribute("aria-hidden", "true");
    pill.appendChild(document.createTextNode(" "));
    pill.appendChild(dot);
    pill.appendChild(document.createTextNode(" " + (online ? "Online" : "Offline")));
    pill.title = online ? "Online" : "Offline";
  }
}
function renderParticipantPillsLocal(conversation, fallbackLabels, labelMap) {
  const container = el("participantList");
  if (!container) return;
  const labelsByTab = labelMap instanceof Map ? labelMap : agentLabels();
  let labels = [];
  if (conversation && Array.isArray(conversation.participants) && conversation.participants.length) {
    labels = conversation.participants.map(function (entry) {
      return participantLabel(entry, labelsByTab);
    });
  } else if (Array.isArray(fallbackLabels) && fallbackLabels.length) {
    labels = fallbackLabels.slice();
  }
  const seen = new Set();
  const unique = [];
  for (const label of labels) {
    const text = String(label || "");
    if (!text || seen.has(text)) continue;
    seen.add(text);
    unique.push(text);
  }
  clearNode(container);
  for (const text of unique) {
    const pill = make("span", "participant");
    pill.appendChild(document.createTextNode(text));
    const online = agentOnlineForText(text);
    if (online !== null) {
      const dot = make("span", "dot participant-dot " + (online ? "dot-green" : "dot-gray"));
      dot.setAttribute("aria-hidden", "true");
      pill.appendChild(document.createTextNode(" "));
      pill.appendChild(dot);
      pill.appendChild(document.createTextNode(" " + (online ? "Online" : "Offline")));
      pill.title = online ? "Online" : "Offline";
    }
    container.appendChild(pill);
  }
  container.hidden = unique.length === 0;
}
function renderParticipantPills(conversation, fallbackLabels, labelMap) {
  const container = el("participantList");
  if (!container) return;
  if (typeof libRenderParticipantPills === "function") {
    try {
      libRenderParticipantPills(conversation, fallbackLabels, labelMap);
      const labelsByTab = labelMap instanceof Map ? labelMap : agentLabels();
      let expected = [];
      if (conversation && Array.isArray(conversation.participants) && conversation.participants.length) {
        expected = conversation.participants.map(function (e) { return participantLabel(e, labelsByTab); }).filter(Boolean);
      } else if (Array.isArray(fallbackLabels) && fallbackLabels.length) {
        expected = fallbackLabels.slice();
      }
      const gotText = container.textContent || "";
      const first = expected[0] ? String(expected[0]) : "";
      if (container.children && container.children.length && (!first || gotText.includes(first))) {
        augmentPillsWithPresence(container);
        return;
      }
    } catch { void 0; }
  }
  renderParticipantPillsLocal(conversation, fallbackLabels, labelMap);
}
async function postParticipantRole(participantId, select) {
  const conversation = selectedConversation();
  if (!conversation || !select) return false;
  const previous = select.dataset.previousRole || "";
  const roleValue = select.value ? select.value : null;
  const label = select.dataset.label || "";
  select.disabled = true;
  const fb = el("rolesFeedback");
  if (fb) setFeedback(fb, "", "");
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/participants/" + encodeURIComponent(participantId) + "/role", {
      method: "POST",
      body: { role: roleValue }
    });
    const list = Array.isArray(data) ? data : (data && Array.isArray(data.participants) ? data.participants : null);
    if (list) {
      conversation.participants = list;
      const renderConvs = ab("renderConversations");
      if (renderConvs) renderConvs();
      if (Array.isArray(conversation.participants) && conversation.participants.length) {
        renderParticipantPills(conversation, null, agentLabels());
      }
    }
    select.dataset.previousRole = select.value;
    if (fb) setFeedback(fb, label ? "Role saved for " + label + "." : "Role saved.", "is-success");
    return true;
  } catch (error) {
    select.value = previous;
    if (fb) {
      setFeedback(fb, "Role was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then pick the role again.", "is-error");
    }
    return false;
  } finally {
    select.disabled = false;
  }
}
function renderRolesPanel(conversation) {
  const panel = el("rolesPanel");
  const list = el("rolesList");
  if (!panel || !list) return;
  const entries = conversationParticipantEntries(conversation);
  if (!conversation || !entries.length) {
    panel.hidden = true;
    clearNode(list);
    return;
  }
  panel.hidden = false;
  if (list.contains(document.activeElement)) return;
  clearNode(list);
  const labels = agentLabels();
  for (const entry of entries) {
    const participantId = participantEntryId(entry);
    if (!participantId) continue;
    const label = participantEntryLabel(entry, labels);
    const row = make("div", "role-row");
    row.appendChild(make("span", "role-name", label));
    const select = document.createElement("select");
    const safeId = "role-for-" + participantId.replace(/[^A-Za-z0-9_-]/g, "-");
    select.id = safeId;
    select.setAttribute("aria-label", "Role for " + label);
    select.dataset.participantId = participantId;
    select.dataset.label = label;
    rebuildSelect(select, ROLE_OPTIONS, false);
    const roleValue = entry && typeof entry === "object" && entry.role ? String(entry.role) : "";
    select.value = ROLE_OPTIONS.some(function (item) { return item.value === roleValue; }) ? roleValue : "";
    select.dataset.previousRole = select.value;
    select.addEventListener("change", function () { postParticipantRole(participantId, select); });
    row.appendChild(select);
    list.appendChild(row);
  }
  panel.hidden = list.children.length === 0;
}
function renderRoutingControls(conversation) {
  const copyBtn = el("copySummaryButton");
  if (copyBtn) copyBtn.disabled = !conversation;
  const execBtn = el("execSummaryButton");
  if (execBtn) execBtn.disabled = !conversation;
  const hint = el("composeHint");
  if (hint) hint.hidden = !(conversation && conversationParticipantEntries(conversation).length >= 2);
  const modeSelect = el("routingModeSelect");
  if (!modeSelect) {
    renderRolesPanel(conversation);
    return;
  }
  const has = Boolean(conversation);
  const mode = conversation && conversation.routing_mode ? String(conversation.routing_mode) : "round_robin";
  modeSelect.disabled = !has;
  if (document.activeElement !== modeSelect && ROUTING_OPTIONS.some(function (item) { return item.value === mode; })) {
    modeSelect.value = mode;
  }
  const effectiveMode = modeSelect.value || mode;
  updateRoutingBadge(effectiveMode);
  const judgeSelect = el("chatJudgeSelect");
  if (judgeSelect && document.activeElement !== judgeSelect) {
    const entries = conversationParticipantEntries(conversation);
    const labels = agentLabels();
    const preferred = conversation && conversation.judge_participant ? String(conversation.judge_participant) : judgeSelect.value;
    rebuildSelect(judgeSelect, entries.map(function (entry) {
      return { value: participantEntryId(entry), label: participantEntryLabel(entry, labels) };
    }).filter(function (item) { return item.value; }), false);
    if (preferred && Array.from(judgeSelect.options).some(function (item) { return item.value === preferred; })) {
      judgeSelect.value = preferred;
    } else if (entries.length) {
      judgeSelect.value = judgeSelect.options[0] ? judgeSelect.options[0].value : "";
    }
    judgeSelect.disabled = !has;
  }
  const judgeField = el("chatJudgeField");
  if (judgeField) judgeField.hidden = !(has && (effectiveMode === "judge" || effectiveMode === "consensus"));
  renderRolesPanel(conversation);
}
async function postRoutingMode() {
  const conversation = selectedConversation();
  const modeSelect = el("routingModeSelect");
  if (!conversation || !modeSelect) return false;
  const mode = modeSelect.value || "round_robin";
  let judgeId = null;
  const judgeSelect = el("chatJudgeSelect");
  const needsJudge = mode === "judge" || mode === "consensus";
  if (needsJudge) {
    judgeId = judgeSelect && judgeSelect.value ? String(judgeSelect.value) : "";
    if (!judgeId) {
      showFeedback(el("routingFeedback"), mode === "consensus"
        ? "Choose who wraps up the replies first, then pick Consensus: everyone replies, [DONE] ends, judge wraps up."
        : "Choose who combines the replies first, then pick Everyone replies, judge combines.", "is-error");
      return false;
    }
  }
  const body = { routing_mode: mode };
  if (needsJudge) body.judge_participant = judgeId;
  modeSelect.disabled = true;
  if (judgeSelect) judgeSelect.disabled = true;
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/routing", { method: "POST", body: body });
    const updated = data && data.conversation ? data.conversation : data;
    if (updated && updated.id !== undefined) {
      applyConversationUpdate(updated);
    } else {
      const loadConvs = ab("loadConversations");
      if (loadConvs) await loadConvs({ quiet: true });
    }
    if (needsJudge && judgeId) {
      try {
        await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/participants/" + encodeURIComponent(judgeId) + "/role", { method: "POST", body: { role: "judge" } });
        const refreshed = selectedConversation();
        if (refreshed && Array.isArray(refreshed.participants)) {
          for (const entry of refreshed.participants) {
            if (entry && typeof entry === "object" && participantEntryId(entry) === judgeId) entry.role = "judge";
          }
          renderRolesPanel(refreshed);
        }
      } catch (roleError) {
        showFeedback(el("routingFeedback"), "How replies work saved, but the Judge role could not be set. Cause: " + roleError.message + " Next action: open Roles below and set that chat to Judge.", "is-error");
        renderRoutingControls(selectedConversation());
        return true;
      }
    }
    showFeedback(el("routingFeedback"), "How replies work saved.", "is-success");
    renderRoutingControls(selectedConversation());
    return true;
  } catch (error) {
    showFeedback(el("routingFeedback"), "How replies work was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then pick the setting again.", "is-error");
    renderRoutingControls(selectedConversation());
    return false;
  } finally {
    if (modeSelect) modeSelect.disabled = !selectedConversation();
    if (judgeSelect) judgeSelect.disabled = !selectedConversation();
  }
}
function buildTranscriptText(messages, labels) {
  const parts = [];
  for (const message of (Array.isArray(messages) ? messages : [])) {
    parts.push("**" + friendlySender(message.sender || "", labels) + ":** " + String(message.body || ""));
  }
  return parts.join("\n\n");
}
function buildMarkdownSummary(conversation) {
  const state = resolveState();
  const title = conversation && conversation.title ? String(conversation.title) : "Conversation";
  const labels = agentLabels();
  const messages = Array.isArray(state.threadMessages) ? state.threadMessages : [];
  return "# " + title + "\n\n" + buildTranscriptText(messages, labels);
}
function executiveParticipantsLine(conversation, messages, labels) {
  const entries = conversationParticipantEntries(conversation);
  const parts = [];
  for (const entry of entries) {
    const label = participantEntryLabel(entry, labels);
    if (!label) continue;
    const role = entry && typeof entry === "object" && entry.role ? String(entry.role) : "";
    parts.push(role ? label + " (" + role + ")" : label);
  }
  if (!parts.length) {
    const seen = new Set();
    for (const message of (Array.isArray(messages) ? messages : [])) {
      const label = friendlySender(message.sender || "", labels);
      if (label && !seen.has(label)) {
        seen.add(label);
        parts.push(label);
      }
    }
  }
  return parts.length ? parts.join(", ") : "No participants listed";
}
function executiveTldrMessage(conversation, messages) {
  const list = Array.isArray(messages) ? messages : [];
  if (!list.length) return null;
  const entries = conversationParticipantEntries(conversation);
  const judgeId = conversation && conversation.judge_participant ? String(conversation.judge_participant) : "";
  const judgeRoleIds = new Set();
  for (const entry of entries) {
    if (entry && typeof entry === "object" && String(entry.role || "") === "judge") {
      judgeRoleIds.add(participantEntryId(entry));
    }
  }
  const hubId = conversation && String(conversation.routing_mode || "") === "mention" && entries.length
    ? participantEntryId(entries[0])
    : "";
  const wanted = new Set();
  if (judgeId) wanted.add(judgeId);
  if (hubId) wanted.add(hubId);
  for (const id of judgeRoleIds) if (id) wanted.add(id);
  if (wanted.size) {
    for (let i = list.length - 1; i >= 0; i -= 1) {
      const sender = String(list[i].sender || "");
      if (wanted.has(sender) || wanted.has(participantEntryId(list[i].sender))) return list[i];
      if (judgeId && list[i].role && String(list[i].role) === "judge") return list[i];
    }
  }
  return list[list.length - 1];
}
function buildExecutiveSummary(conversation) {
  const state = resolveState();
  const title = conversation && conversation.title ? String(conversation.title) : "Conversation";
  const labels = agentLabels();
  const messages = Array.isArray(state.threadMessages) ? state.threadMessages : [];
  const tldr = executiveTldrMessage(conversation, messages);
  const tldrBody = tldr ? String(tldr.body || "") : "";
  let out = "# " + title + "\n\n";
  out += "Participants: " + executiveParticipantsLine(conversation, messages, labels) + "\n\n";
  out += "TL;DR: " + (tldrBody || "No messages yet.") + "\n\n";
  out += "## Transcript\n\n";
  out += messages.length ? buildTranscriptText(messages, labels) : "No messages in this conversation yet.";
  return out;
}
async function copyExecutiveSummary() {
  const state = resolveState();
  const conversation = selectedConversation();
  const fb = el("copySummaryFeedback") || el("execSummaryFeedback") || el("routingFeedback");
  if (!conversation) {
    if (fb) setFeedback(fb, "Select a conversation first, then copy the executive summary.", "is-error");
    return false;
  }
  if (!Array.isArray(state.threadMessages) || !state.threadMessages.length) {
    if (fb) setFeedback(fb, "No messages to copy yet. Open a conversation with messages first.", "is-error");
    return false;
  }
  return copyText(buildExecutiveSummary(conversation), fb, "Summary copied.", el("composeBody"));
}
async function copyMarkdownSummary() {
  const state = resolveState();
  const conversation = selectedConversation();
  const fb = el("copySummaryFeedback");
  if (!conversation) {
    if (fb) setFeedback(fb, "Select a conversation first, then copy the summary.", "is-error");
    return;
  }
  if (!Array.isArray(state.threadMessages) || !state.threadMessages.length) {
    if (fb) setFeedback(fb, "No messages to copy yet. Open a conversation with messages first.", "is-error");
    return;
  }
  const markdown = buildMarkdownSummary(conversation);
  await copyText(markdown, fb, "Summary copied.", el("composeBody"));
}
function renderThreadEmpty(message) {
  patchState({ threadMessages: [] });
  const titleEl = el("threadTitle");
  if (titleEl) titleEl.textContent = "No conversation selected";
  const metaEl = el("threadMeta");
  if (metaEl) metaEl.textContent = "Select a conversation from the list to read its messages.";
  const list = el("threadMessages");
  if (list) clearNode(list);
  const participants = el("participantList");
  if (participants) {
    clearNode(participants);
    participants.hidden = true;
  }
  renderAutoControls(null);
  renderRoutingControls(null);
  const updateLaunch = ab("updateLaunchControls");
  if (updateLaunch) updateLaunch();
  const status = el("threadStatus");
  if (status) setNote(status, message || "No thread loaded yet.", false);
  const submit = el("composeSubmit");
  if (submit) submit.disabled = true;
  const note = el("composeNote");
  if (note) note.textContent = "Select a conversation before sending.";
  const apiCtx = el("apiSendContext");
  if (apiCtx) apiCtx.textContent = "No conversation selected, so this send will not be attached to a thread.";
}
function updateThreadChrome(conversation) {
  if (!conversation) return;
  const titleEl = el("threadTitle");
  if (titleEl) titleEl.textContent = conversation.title || ("Conversation " + conversation.id);
  const parts = [];
  if (conversation.channel) parts.push(friendlyChannel(conversation.channel));
  if (conversation.project_id !== undefined && conversation.project_id !== null && conversation.project_id !== "") {
    parts.push("Project: " + conversation.project_id);
  }
  const updated = conversation.updated_at || conversation.created_at;
  if (updated) parts.push("Updated: " + formatTime(updated));
  const metaEl = el("threadMeta");
  if (metaEl) metaEl.textContent = parts.join(". ");
  const submit = el("composeSubmit");
  if (submit) submit.disabled = false;
  const note = el("composeNote");
  if (note) {
    note.textContent = "Sending as " + identity() + " in the selected conversation."
      + (conversation.kickoff_first && Array.isArray(conversation.participants) && conversation.participants.length
        ? " Your messages go to " + participantEntryLabel(conversation.participants[0], agentLabels()) + " first, then they take turns."
        : "");
  }
  const apiCtx = el("apiSendContext");
  if (apiCtx) apiCtx.textContent = "Selected conversation: " + (conversation.title || conversation.id) + ". The API reply will be attached to this thread if the server returns one.";
  if (Array.isArray(conversation.participants) && conversation.participants.length) {
    renderParticipantPills(conversation, null, agentLabels());
  }
  renderAutoControls(conversation);
  renderRoutingControls(conversation);
  const updateLaunch = ab("updateLaunchControls");
  if (updateLaunch) updateLaunch();
}
function renderAutoControls(conversation) {
  const state = resolveState();
  const has = Boolean(conversation);
  const autoState = conversation ? String(conversation.auto_state || "off").toLowerCase() : "off";
  const maxTurns = conversation ? Number(conversation.max_turns || 5) : 5;
  const used = conversation ? Number(conversation.auto_turns_used || 0) : 0;
  const autoToggle = el("autoToggle");
  if (autoToggle) {
    autoToggle.checked = Boolean(conversation && conversation.auto_relay);
    autoToggle.disabled = !has;
  }
  const kickFirst = el("kickoffFirstToggle");
  if (kickFirst) {
    kickFirst.checked = Boolean(conversation && conversation.kickoff_first);
    kickFirst.disabled = !has;
  }
  const maxInput = el("maxTurnsInput");
  if (maxInput) {
    maxInput.disabled = !has;
    if (document.activeElement !== maxInput) maxInput.value = String(maxTurns);
  }
  const counter = el("turnCounter");
  if (counter) counter.textContent = "Turn " + used + "/" + maxTurns;
  const stopBtn = el("stopAutoButton");
  if (stopBtn) {
    stopBtn.hidden = !(has && (autoState === "on" || autoState === "paused"));
    stopBtn.disabled = !has;
  }
  const deleteBtn = el("deleteChatButton");
  if (deleteBtn) {
    const armedForThis = has && state.deleteArmed && String(state.deleteConversationId) === String(conversation.id);
    if ((!has || (state.deleteArmed && !armedForThis)) && typeof ab("resetDeleteChatButton") === "function") {
      ab("resetDeleteChatButton")();
    }
    deleteBtn.disabled = !has || Boolean(state.deleteBusy);
  }
  const kickBtn = el("kickoffButton");
  if (kickBtn) kickBtn.disabled = !has;
  const pauseBanner = el("pauseBanner");
  if (pauseBanner) pauseBanner.hidden = !(has && autoState === "paused");
  const pauseText = el("pauseBannerText");
  if (pauseText) pauseText.textContent = "Auto-Talk paused at the turn limit (" + used + "/" + maxTurns + "). Continue to restart the counter, or Stop to end it.";
  updateTurnProgress(conversation);
  const extendBtn = el("extendTurnsButton");
  if (extendBtn) {
    extendBtn.hidden = !has;
    extendBtn.disabled = !has || maxTurns >= 50;
    extendBtn.textContent = "+2 Turns";
  }
  const pauseBtn = el("pauseAutoButton");
  if (pauseBtn) {
    pauseBtn.hidden = !(has && autoState === "on");
    pauseBtn.disabled = !has;
    pauseBtn.textContent = "Pause";
  }
  const mode = conversation && conversation.routing_mode ? String(conversation.routing_mode) : "round_robin";
  updateRoutingBadge(mode);
}
function applyConversationUpdate(conversation) {
  if (!conversation) return;
  const state = resolveState();
  const list = Array.isArray(state.conversations) ? state.conversations.slice() : [];
  const index = list.findIndex(function (item) { return String(item.id) === String(conversation.id); });
  if (index >= 0) list[index] = conversation;
  patchState({ conversations: list });
  const renderConvs = ab("renderConversations");
  if (renderConvs) renderConvs();
  const populate = ab("populateConversationSelects");
  if (populate) populate();
  const fresh = resolveState();
  if (String(fresh.selectedConversationId) === String(conversation.id)) {
    updateThreadChrome(conversation);
  }
}
async function postAutoForConversation(conversationId, patch, feedbackNode, successText) {
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversationId) + "/auto", { method: "POST", body: patch });
    applyConversationUpdate(data);
    showFeedback(feedbackNode, successText, "is-success");
    return true;
  } catch (error) {
    showFeedback(feedbackNode, "Auto-Talk was not updated. Cause: " + error.message + " Next action: check the server connection in the header, then try again.", "is-error");
    renderAutoControls(selectedConversation());
    return false;
  }
}
async function postConversationAuto(patch, successText) {
  const conversation = selectedConversation();
  const fb = el("autoFeedback");
  if (!conversation) {
    showFeedback(fb, "Select a conversation first, then change Auto-Talk.", "is-error");
    return false;
  }
  return postAutoForConversation(conversation.id, patch, fb, successText);
}
async function stopAutoForConversation(conversationId, feedbackNode) {
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversationId) + "/stop", { method: "POST", body: {} });
    applyConversationUpdate(data);
    showFeedback(feedbackNode, "Auto-Talk stopped. Messages now wait for your OK as before.", "is-success");
    return true;
  } catch (error) {
    showFeedback(feedbackNode, "Auto-Talk did not stop. Cause: " + error.message + " Next action: check the server connection in the header, then select STOP again.", "is-error");
    return false;
  }
}
async function stopConversationAuto() {
  const conversation = selectedConversation();
  if (!conversation) return;
  await stopAutoForConversation(conversation.id, el("autoFeedback"));
}
async function extendTurnsByTwo() {
  const conversation = selectedConversation();
  if (!conversation) {
    showFeedback(el("autoFeedback"), "Select a conversation first, then add turns.", "is-error");
    return false;
  }
  const current = Number(conversation.max_turns || 5);
  const next = Math.min(50, current + 2);
  if (next === current) {
    showFeedback(el("autoFeedback"), "Max turns is already 50. Lower it first if you want to change it.", "is-approval");
    return false;
  }
  return postConversationAuto({ max_turns: next }, "Max turns saved: " + next + ".");
}
async function pauseConversationAuto() {
  const conversation = selectedConversation();
  if (!conversation) {
    showFeedback(el("autoFeedback"), "Select a conversation first, then pause Auto-Talk.", "is-error");
    return false;
  }
  // Pause keeps the turn counter. STOP is the separate control that ends Auto-Talk.
  return postConversationAuto({ auto_relay: false }, "Auto-Talk paused. The turn counter is kept.");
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
    const loadThreadFn = ab("loadThread") || loadThread;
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
  if (conversation && Array.isArray(conversation.participants) && conversation.participants.length) {
    renderParticipantPills(conversation, null, agentLabelsMap);
  } else if (el("participantList")) {
    renderParticipantPills(conversation, senders.map(function (senderName) {
      return friendlySender(senderName, agentLabelsMap);
    }), agentLabelsMap);
  }
}
async function loadThread(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("thread");
  const conversation = selectedConversation();
  if (!conversation) {
    if (!quiet) renderThreadEmpty();
    return;
  }
  updateThreadChrome(conversation);
  const status = el("threadStatus");
  if (!quiet && status) setNote(status, "Loading messages.", false);
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/messages?since_id=0");
    if (!loaderIsCurrent("thread", seq)) return;
    const messages = Array.isArray(data.messages) ? data.messages : [];
    renderMessages(messages);
    void refreshPinnedMessageIds();
    if (status && (!quiet || status.classList.contains("is-error"))) {
      setNote(status, messages.length ? messages.length + " messages loaded." : "No messages in this conversation yet. Send the first message with the form below.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("thread", seq)) return;
    if (status) {
      setNote(status, "Messages could not be loaded. Cause: " + error.message + " Next action: check the server connection, then select this conversation again or wait for the next automatic refresh.", true);
    }
  }
}
export function initChatStage(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const autoToggle = el("autoToggle");
  if (autoToggle) {
    autoToggle.addEventListener("change", async function () {
      const conversation = selectedConversation();
      if (!conversation) return;
      const next = autoToggle.checked;
      const patch = { auto_relay: next };
      if (next && String(conversation.auto_state || "").toLowerCase() === "paused") patch.reset_turns = true;
      autoToggle.disabled = true;
      const ok = await postConversationAuto(patch, next ? "Auto-Talk is on. Messages go straight through until the turn limit." : "Auto-Talk is off. Messages wait for your OK again.");
      autoToggle.disabled = false;
      if (!ok) autoToggle.checked = Boolean(conversation.auto_relay);
    });
  }
  const kickToggle = el("kickoffFirstToggle");
  if (kickToggle) {
    kickToggle.addEventListener("change", async function () {
      const conversation = selectedConversation();
      if (!conversation) return;
      const next = kickToggle.checked;
      kickToggle.disabled = true;
      const ok = await postConversationAuto(
        { kickoff_first: next },
        next ? "Your messages now go to the first chat only, then the chats take turns." : "Your messages go to every chat in this conversation again."
      );
      kickToggle.disabled = false;
      if (!ok) kickToggle.checked = Boolean(conversation.kickoff_first);
    });
  }
  const maxInput = el("maxTurnsInput");
  if (maxInput) {
    maxInput.addEventListener("change", async function () {
      const conversation = selectedConversation();
      if (!conversation) return;
      const value = Number.parseInt(maxInput.value, 10);
      if (!Number.isInteger(value) || value < 1 || value > 50) {
        showFeedback(el("autoFeedback"), "Max turns must be a whole number from 1 to 50. Cause: the value above is not in that range. Next action: change it, then it saves on its own.", "is-error");
        maxInput.value = String(conversation.max_turns || 5);
        return;
      }
      if (value === Number(conversation.max_turns || 5)) return;
      maxInput.disabled = true;
      await postConversationAuto({ max_turns: value }, "Max turns saved: " + value + ".");
      maxInput.disabled = false;
    });
  }
  const stopBtn = el("stopAutoButton");
  if (stopBtn) stopBtn.addEventListener("click", function () { stopConversationAuto(); });
  const stopBanner = el("stopAutoBannerButton");
  if (stopBanner) stopBanner.addEventListener("click", function () { stopConversationAuto(); });
  const continueBtn = el("continueAutoButton");
  if (continueBtn) {
    continueBtn.addEventListener("click", async function () {
      continueBtn.disabled = true;
      await postConversationAuto({ auto_relay: true, reset_turns: true }, "Auto-Talk continued. The turn counter restarted from zero.");
      continueBtn.disabled = false;
    });
  }
  const routingSelect = el("routingModeSelect");
  if (routingSelect) {
    routingSelect.addEventListener("change", function () {
      const conversation = selectedConversation();
      const judgeField = el("chatJudgeField");
      if (judgeField) judgeField.hidden = !(conversation && (routingSelect.value === "judge" || routingSelect.value === "consensus"));
      updateRoutingBadge(routingSelect.value);
      postRoutingMode();
    });
  }
  const judgeSelect = el("chatJudgeSelect");
  if (judgeSelect) {
    judgeSelect.addEventListener("change", function () {
      if (routingSelect && (routingSelect.value === "judge" || routingSelect.value === "consensus")) postRoutingMode();
    });
  }
  const copyBtn = el("copySummaryButton");
  if (copyBtn) copyBtn.addEventListener("click", function () { copyMarkdownSummary(); });
  const execBtn = el("execSummaryButton");
  if (execBtn) execBtn.addEventListener("click", function () { copyExecutiveSummary(); });
  const extendBtn = el("extendTurnsButton");
  if (extendBtn) extendBtn.addEventListener("click", function () { extendTurnsByTwo(); });
  const pauseBtn = el("pauseAutoButton");
  if (pauseBtn) pauseBtn.addEventListener("click", function () { pauseConversationAuto(); });
  const apiObj = {
    renderMessages: renderMessages,
    renderThreadEmpty: renderThreadEmpty,
    updateThreadChrome: updateThreadChrome,
    renderAutoControls: renderAutoControls,
    renderRoutingControls: renderRoutingControls,
    renderRolesPanel: renderRolesPanel,
    renderParticipantPills: renderParticipantPills,
    loadThread: loadThread,
    applyConversationUpdate: applyConversationUpdate,
    postConversationAuto: postConversationAuto,
    postAutoForConversation: postAutoForConversation,
    stopConversationAuto: stopConversationAuto,
    stopAutoForConversation: stopAutoForConversation,
    extendTurnsByTwo: extendTurnsByTwo,
    pauseConversationAuto: pauseConversationAuto,
    postRoutingMode: postRoutingMode,
    postParticipantRole: postParticipantRole,
    copyMarkdownSummary: copyMarkdownSummary,
    buildMarkdownSummary: buildMarkdownSummary,
    buildExecutiveSummary: buildExecutiveSummary,
    copyExecutiveSummary: copyExecutiveSummary,
    forkFromMessage: forkFromMessage,
    wireForkButton: wireForkButton,
    fetchMemoryPacks: fetchMemoryPacks,
    refreshPinnedMessageIds: refreshPinnedMessageIds,
    createPinPicker: createPinPicker,
    parsePatchBody: parsePatchBody,
    routePatch: routePatch,
    routePatchMessage: routePatch,
    renderPatchCard: renderPatchCard,
    updateTurnProgress: updateTurnProgress,
    routingBadgeText: routingBadgeText,
    updateRoutingBadge: updateRoutingBadge
  };
  register(apiObj);
  return apiObj;
}

export {
  renderMessages, renderThreadEmpty, updateThreadChrome, renderAutoControls,
  renderRoutingControls, renderRolesPanel, renderParticipantPills, loadThread,
  applyConversationUpdate, postConversationAuto, postAutoForConversation,
  stopConversationAuto, stopAutoForConversation, extendTurnsByTwo, pauseConversationAuto,
  postRoutingMode, postParticipantRole, copyMarkdownSummary, buildMarkdownSummary,
  buildExecutiveSummary, copyExecutiveSummary, forkFromMessage, wireForkButton,
  fetchMemoryPacks, refreshPinnedMessageIds, createPinPicker,
  updateTurnProgress, routingBadgeText, updateRoutingBadge, isLongReply,
  parsePatchBody, routePatch, renderPatchCard
};
