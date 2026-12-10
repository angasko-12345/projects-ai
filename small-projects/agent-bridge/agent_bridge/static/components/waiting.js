// Agent Bridge waiting component.
// Owns: relay pending messages, approvals, decide handlers, waiting badge.
// Contract for core (app.js) integration:
//   import { initWaiting } from "./components/waiting.js";
//   const waiting = initWaiting(elements, { store, state });
// Core loaders may keep fetching and then call waiting.renderRelayMessages(messages),
// waiting.renderApprovals(approvals), or window.ABComponents.renderRelayMessages(messages).
// This component also registers renderRelay as an alias for convenience.
// ES module. Talks only to the locked lib contract plus window registries.
import { api } from "../lib/api.mjs";
import { nextLoaderSeq, loaderIsCurrent, captureFocusKey, restoreFocusKey } from "../lib/state.mjs";
import {
  make, clearNode, setNote, setFeedback, showFeedback,
  formatTime, friendlySender, buildAgentLabelMap
} from "../lib/dom.mjs";

const COMPAT_AGENT_LABELS = {
  opencode: "OpenCode",
  codex: "Codex",
  agy: "Antigravity CLI",
  claude: "Claude Code",
  gemini: "Gemini CLI",
  cursor: "Cursor",
  windsurf: "Windsurf",
  cline: "Cline",
  roo: "Roo Code",
  kilo: "Kilo Code",
  goose: "Goose",
  "copilot-cli": "Copilot CLI",
  "copilot-vscode": "Copilot (VS Code)",
  "antigravity-ide": "Antigravity IDE"
};

let ctx = { els: {}, deps: {}, store: null, state: null };

function byId(id) {
  return typeof document !== "undefined" ? document.getElementById(id) : null;
}
let singleton = null;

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
  if (typeof window !== "undefined" && window.ABComponents && typeof window.ABComponents[name] === "function" && window.ABComponents[name] !== ab[name]) return window.ABComponents[name];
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
function compatAgentLabel(value) {
  const key = String(value || "");
  const fn = ab("compatAgentLabel");
  if (fn && fn !== compatAgentLabel) {
    try { const label = fn(value); if (label) return label; } catch { void 0; }
  }
  return COMPAT_AGENT_LABELS[key] || key;
}

// ---------- Waiting badge ----------
function updateWaitingBadge() {
  const badge = el("approvalsBadge");
  if (!badge) return;
  const state = resolveState();
  const waitingTab = byId("tab-waiting");
  if (!state.approvalsCountKnown || !state.relayCountKnown) {
    badge.textContent = "0";
    badge.hidden = true;
    if (waitingTab) waitingTab.setAttribute("aria-label", "Waiting on You, pending count unavailable");
    return;
  }
  const total = Number(state.pendingApprovalsCount || 0) + Number(state.pendingRelayCount || 0);
  badge.textContent = String(total);
  badge.hidden = total === 0;
  if (waitingTab) {
    waitingTab.setAttribute("aria-label", total === 1 ? "Waiting on You, 1 item waiting" : "Waiting on You, " + total + " items waiting");
  }
}
function updateApprovalsBadge(count) {
  patchState({ pendingApprovalsCount: Number(count) || 0, approvalsCountKnown: true });
  updateWaitingBadge();
}
function updateRelayBadge(count) {
  patchState({ pendingRelayCount: Number(count) || 0, relayCountKnown: true });
  updateWaitingBadge();
}
function setApprovalBadgeUnavailable() {
  patchState({ approvalsCountKnown: false });
  updateWaitingBadge();
}
function setRelayBadgeUnavailable() {
  patchState({ relayCountKnown: false });
  updateWaitingBadge();
}
async function loadApprovalBadge() {
  const seq = nextLoaderSeq("approvalBadge");
  const results = await Promise.allSettled([
    api("/api/approvals?status=pending"),
    api("/api/relay/pending")
  ]);
  if (!loaderIsCurrent("approvalBadge", seq)) return;
  const patch = {};
  if (results[0].status === "fulfilled") {
    patch.pendingApprovalsCount = Array.isArray(results[0].value.approvals) ? results[0].value.approvals.length : 0;
    patch.approvalsCountKnown = true;
  } else {
    patch.approvalsCountKnown = false;
  }
  if (results[1].status === "fulfilled") {
    patch.pendingRelayCount = Array.isArray(results[1].value.messages) ? results[1].value.messages.length : 0;
    patch.relayCountKnown = true;
    patch.relayMessages = Array.isArray(results[1].value.messages) ? results[1].value.messages : resolveState().relayMessages;
  } else {
    patch.relayCountKnown = false;
  }
  patchState(patch);
  updateWaitingBadge();
}

// ---------- Approvals ----------
function approvalTitle(approval) {
  if (approval && approval.action === "compat_apply_batch") return "Connect coding agents";
  if (approval && approval.action === "launch_agent") return "Launch agent session";
  if (approval && approval.action) return String(approval.action);
  const id = approval && approval.id !== undefined ? approval.id : "";
  return "Approval " + id;
}
function approvalReadableParts(approval) {
  const parts = [];
  const payload = approval && approval.payload && typeof approval.payload === "object" ? approval.payload : null;
  if (!payload) return parts;
  if (Array.isArray(payload.agents) && payload.agents.length) {
    parts.push("Connect: " + payload.agents.map(function (value) { return compatAgentLabel(value); }).join(", "));
  }
  if (payload.agent) parts.push("Agent: " + compatAgentLabel(payload.agent));
  if (payload.scope === "project") parts.push("Where: This project");
  else if (payload.scope === "user") parts.push("Where: This computer");
  const folder = payload.project || payload.project_dir || "";
  if (folder) parts.push("Project folder: " + String(folder));
  return parts;
}
function renderApprovals(approvals) {
  const list = Array.isArray(approvals) ? approvals : [];
  updateApprovalsBadge(list.length);
  const container = el("approvalList");
  if (!container) return;
  clearNode(container);
  const empty = el("approvalsEmpty");
  if (empty) empty.hidden = list.length !== 0;
  for (const approval of list) {
    const item = make("li");
    item.appendChild(make("p", "entry-title", approvalTitle(approval)));
    const metaParts = [];
    if (approval.id !== undefined) metaParts.push("Approval id: " + approval.id);
    const readable = approvalReadableParts(approval);
    if (readable.length) {
      for (const part of readable) metaParts.push(part);
    } else if (approval.summary) {
      metaParts.push(approval.summary);
    }
    if (approval.requested_by) metaParts.push("Requested by: " + friendlySender(approval.requested_by, agentLabels()));
    if (approval.created_at) metaParts.push(formatTime(approval.created_at));
    if (approval.status) metaParts.push("Status: " + approval.status);
    item.appendChild(make("p", "entry-meta", metaParts.join(". ")));
    const row = make("div", "button-row");
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "button primary small";
    approve.dataset.focusKey = "approval-" + approval.id + "-approved";
    approve.textContent = "Approve request";
    approve.addEventListener("click", function () {
      decideApproval(approval.id, "approved", approve, approval.action || "");
    });
    const reject = document.createElement("button");
    reject.type = "button";
    reject.className = "button secondary small";
    reject.dataset.focusKey = "approval-" + approval.id + "-rejected";
    reject.textContent = "Reject request";
    reject.addEventListener("click", function () {
      decideApproval(approval.id, "rejected", reject, approval.action || "");
    });
    row.appendChild(approve);
    row.appendChild(reject);
    item.appendChild(row);
    container.appendChild(item);
  }
}
async function loadApprovals(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("approvals");
  const status = el("approvalsStatus");
  if (!quiet && status) setNote(status, "Loading pending approvals.", false);
  const container = el("approvalList");
  const focusKey = container ? captureFocusKey(container) : "";
  try {
    const data = await api("/api/approvals?status=pending");
    if (!loaderIsCurrent("approvals", seq)) return;
    const approvals = Array.isArray(data.approvals) ? data.approvals : [];
    renderApprovals(approvals);
    if (container) restoreFocusKey(container, focusKey);
    if (status && (!quiet || status.classList.contains("is-error"))) {
      setNote(status, approvals.length ? approvals.length + " pending approvals loaded." : "No pending approvals right now.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("approvals", seq)) return;
    setApprovalBadgeUnavailable();
    if (status) {
      setNote(status, "Approvals could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
    }
  }
}
async function decideApproval(approvalId, decision, button, action) {
  const row = button && button.parentNode ? button.parentNode : null;
  const buttons = row ? row.querySelectorAll("button") : [button];
  for (const item of buttons) item.disabled = true;
  const shortDecision = decision === "approved" ? "approve" : "reject";
  try {
    let data = null;
    if (action === "compat_apply_batch") {
      data = await api("/api/compat/batch/decide", {
        method: "POST",
        body: { approval_id: approvalId, decision: shortDecision }
      });
      const results = data && Array.isArray(data.results) ? data.results : [];
      const renderResults = ab("renderCompatResults");
      if (results.length && renderResults) renderResults(results);
      const compatFeedback = el("compatFeedback");
      if (compatFeedback) {
        if (results.length) {
          showFeedback(compatFeedback, "Connecting finished. See the result for each agent below.", "is-success");
        } else if (decision === "rejected") {
          showFeedback(compatFeedback, "Connection request rejected. Nothing was connected.", "is-approval");
        }
      }
      const state = resolveState();
      if (String(state.compatApprovalId) === String(approvalId)) {
        patchState({ compatApprovalId: null });
        const hide = ab("setCompatDecisionVisible");
        if (hide) hide(false);
      }
    } else if (action === "launch_agent") {
      data = await api("/api/launch/decide", {
        method: "POST",
        body: { approval_id: approvalId, decision: shortDecision }
      });
      const session = data && data.session ? data.session : null;
      if (session && decision === "approved") {
        const showSession = ab("showLaunchSession");
        if (showSession) showSession(session);
      }
      const state = resolveState();
      if (String(state.launchApprovalId) === String(approvalId)) {
        patchState({ launchApprovalId: null });
        if (decision !== "approved" || !session) {
          const hide = ab("setLaunchDecisionVisible");
          if (hide) hide(false);
        }
      }
    } else {
      data = await api("/api/approvals/" + encodeURIComponent(approvalId) + "/decide", {
        method: "POST",
        body: { decision: decision, decided_by: identity() }
      });
    }
    void data;
    const status = el("approvalsStatus");
    if (status) setNote(status, "Approval " + approvalId + " " + (decision === "approved" ? "approved" : "rejected") + " by " + identity() + ".", false);
    await loadApprovals({ quiet: true });
  } catch (error) {
    for (const item of buttons) item.disabled = false;
    const status = el("approvalsStatus");
    if (status) setNote(status, "Decision failed. Cause: " + error.message + " Next action: check the server connection, then try Approve request or Reject request again.", true);
  }
}

// ---------- Relay ----------
async function loadRelaySettings() {
  const seq = nextLoaderSeq("relaySettings");
  try {
    const data = await api("/api/relay/settings");
    if (!loaderIsCurrent("relaySettings", seq)) return;
    const mode = data.mode === "direct" ? "direct" : "pending_approval";
    patchState({ relayMode: mode });
    const select = el("relayMode");
    if (select && document.activeElement !== select) select.value = mode;
  } catch (error) {
    if (!loaderIsCurrent("relaySettings", seq)) return;
    setFeedback(el("relaySettingsFeedback"), "Relay mode could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Waiting on You tab or reload the page.", "is-error");
  }
}
function harvestRelayDrafts() {
  const drafts = {};
  const list = el("relayList");
  if (!list) return drafts;
  for (const item of list.children) {
    const id = item.dataset ? item.dataset.relayId : "";
    if (!id) continue;
    const editBox = item.querySelector(".relay-edit-box");
    const guidanceBox = item.querySelector(".relay-guidance-box");
    const feedback = item.querySelector(".relay-feedback");
    drafts[id] = {
      edit: editBox ? editBox.value : null,
      guidance: guidanceBox ? guidanceBox.value : null,
      feedbackText: feedback ? feedback.textContent : "",
      feedbackKind: feedback && feedback.classList.contains("is-error") ? "is-error" : (feedback && feedback.classList.contains("is-success") ? "is-success" : "")
    };
  }
  return drafts;
}
function currentRelayIds() {
  const list = el("relayList");
  if (!list) return [];
  return Array.from(list.children).map(function (item) {
    return item.dataset && item.dataset.relayId ? item.dataset.relayId : "";
  });
}
async function loadRelayPending(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("relayPending");
  const status = el("relayStatus");
  if (!quiet && status) setNote(status, "Loading relay messages.", false);
  const container = el("relayList");
  const focusKey = container ? captureFocusKey(container) : "";
  try {
    const data = await api("/api/relay/pending");
    if (!loaderIsCurrent("relayPending", seq)) return;
    const messages = Array.isArray(data.messages) ? data.messages : [];
    patchState({ relayMessages: messages });
    updateRelayBadge(messages.length);
    const incomingIds = messages.map(function (message) { return String(message.id); });
    if (incomingIds.join("|") !== currentRelayIds().join("|")) {
      renderRelayMessages(messages);
      if (container) restoreFocusKey(container, focusKey);
    }
    if (status && (!quiet || status.classList.contains("is-error"))) {
      setNote(status, messages.length ? messages.length + " relay messages waiting for a decision." : "No relay messages are waiting for a decision right now.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("relayPending", seq)) return;
    setRelayBadgeUnavailable();
    if (status) {
      setNote(status, "Relay messages could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
    }
  }
}
function renderRelayMessages(messages) {
  const list = Array.isArray(messages) ? messages : [];
  updateRelayBadge(list.length);
  const container = el("relayList");
  if (!container) return;
  const state = resolveState();
  const drafts = harvestRelayDrafts();
  clearNode(container);
  const empty = el("relayEmpty");
  if (empty) empty.hidden = list.length !== 0;
  const agentLabelsMap = agentLabels();
  const conversations = Array.isArray(state.conversations) ? state.conversations : [];
  list.forEach(function (message, index) {
    const item = make("li");
    item.dataset.relayId = String(message.id);
    item.appendChild(make("p", "entry-title", friendlySender(message.sender, agentLabelsMap)));
    const metaParts = [];
    if (message.sender) metaParts.push("from " + friendlySender(message.sender, agentLabelsMap));
    const relayConversation = conversations.find(function (entry) {
      return String(entry.id) === String(message.conversation_id);
    });
    if (relayConversation) {
      metaParts.push("Conversation: " + (relayConversation.title || ("Conversation " + relayConversation.id)));
    } else if (message.conversation_id !== undefined && message.conversation_id !== null) {
      metaParts.push("Conversation: " + message.conversation_id);
    }
    if (message.recipient) metaParts.push("To: " + friendlySender(message.recipient, agentLabelsMap));
    if (message.created_at) metaParts.push(formatTime(message.created_at));
    item.appendChild(make("p", "entry-meta", metaParts.join(". ")));
    if (relayConversation && String(relayConversation.auto_state || "").toLowerCase() === "paused") {
      item.appendChild(make("p", "entry-meta", "Auto-Talk paused at the turn limit in this conversation."));
    }
    if (message.body) item.appendChild(make("p", "entry-body", message.body));
    const draft = drafts[String(message.id)];
    const safeId = String(message.id !== undefined ? message.id : index).replace(/[^A-Za-z0-9_-]/g, "-");
    const editField = make("div", "field relay-field");
    const editLabel = document.createElement("label");
    const editId = "relay-edit-" + safeId + "-" + index;
    editLabel.htmlFor = editId;
    editLabel.textContent = "Edit before sending (optional)";
    const editBox = document.createElement("textarea");
    editBox.id = editId;
    editBox.className = "relay-edit-box";
    editBox.rows = 3;
    editBox.value = draft && draft.edit !== null ? draft.edit : (message.body || "");
    editBox.dataset.focusKey = "relay-" + message.id + "-edit";
    editField.appendChild(editLabel);
    editField.appendChild(editBox);
    item.appendChild(editField);
    const guidanceField = make("div", "field relay-field");
    const guidanceLabel = document.createElement("label");
    const guidanceId = "relay-guidance-" + safeId + "-" + index;
    guidanceLabel.htmlFor = guidanceId;
    guidanceLabel.textContent = "Guidance for the receiving session (optional)";
    const guidanceBox = document.createElement("textarea");
    guidanceBox.id = guidanceId;
    guidanceBox.className = "relay-guidance-box";
    guidanceBox.rows = 2;
    guidanceBox.value = draft && draft.guidance !== null ? draft.guidance : "";
    guidanceBox.dataset.focusKey = "relay-" + message.id + "-guidance";
    guidanceField.appendChild(guidanceLabel);
    guidanceField.appendChild(guidanceBox);
    item.appendChild(guidanceField);
    const feedback = make("p", "feedback relay-feedback");
    feedback.setAttribute("role", "status");
    feedback.setAttribute("aria-live", "polite");
    if (draft && draft.feedbackText) setFeedback(feedback, draft.feedbackText, draft.feedbackKind || "");
    item.appendChild(feedback);
    const row = make("div", "button-row");
    const approveButton = document.createElement("button");
    approveButton.type = "button";
    approveButton.className = "button primary small";
    approveButton.dataset.focusKey = "relay-" + message.id + "-approve";
    approveButton.setAttribute("data-relay-approve", "true");
    approveButton.textContent = "Approve";
    const rejectButton = document.createElement("button");
    rejectButton.type = "button";
    rejectButton.className = "button secondary small";
    rejectButton.dataset.focusKey = "relay-" + message.id + "-reject";
    rejectButton.textContent = "Reject";
    const editButton = document.createElement("button");
    editButton.type = "button";
    editButton.className = "button secondary small";
    editButton.dataset.focusKey = "relay-" + message.id + "-edit-approve";
    editButton.textContent = "Approve with edits";
    editButton.disabled = !editBox.value.trim();
    row.appendChild(approveButton);
    row.appendChild(rejectButton);
    row.appendChild(editButton);
    if (relayConversation && String(relayConversation.auto_state || "").toLowerCase() === "paused") {
      const continueButton = document.createElement("button");
      continueButton.type = "button";
      continueButton.className = "button primary small";
      continueButton.textContent = "Continue Auto-Talk";
      continueButton.addEventListener("click", async function () {
        continueButton.disabled = true;
        const postAuto = ab("postAutoForConversation");
        let ok = false;
        if (postAuto) ok = await postAuto(relayConversation.id, { auto_relay: true, reset_turns: true }, feedback, "Auto-Talk continued. The turn counter restarted from zero.");
        continueButton.disabled = false;
        if (ok) await loadRelayPending({ quiet: true });
      });
      const stopButton = document.createElement("button");
      stopButton.type = "button";
      stopButton.className = "button danger small";
      stopButton.textContent = "Stop";
      stopButton.addEventListener("click", async function () {
        stopButton.disabled = true;
        const stopAuto = ab("stopAutoForConversation");
        let ok = false;
        if (stopAuto) ok = await stopAuto(relayConversation.id, feedback);
        stopButton.disabled = false;
        if (ok) await loadRelayPending({ quiet: true });
      });
      row.appendChild(continueButton);
      row.appendChild(stopButton);
    }
    item.appendChild(row);
    const controls = {
      editBox: editBox,
      guidanceBox: guidanceBox,
      feedback: feedback,
      buttons: [approveButton, rejectButton, editButton],
      editButton: editButton,
      itemIndex: index
    };
    editBox.addEventListener("input", function () {
      editButton.disabled = !editBox.value.trim();
      if (!editBox.value.trim()) return;
      if (feedback.classList.contains("is-error")) setFeedback(feedback, "", "");
    });
    approveButton.addEventListener("click", function () { decideRelay(message, "approve", controls); });
    rejectButton.addEventListener("click", function () { decideRelay(message, "reject", controls); });
    editButton.addEventListener("click", function () { decideRelay(message, "edit", controls); });
    container.appendChild(item);
  });
}
async function decideRelay(message, decision, controls) {
  const editBox = controls.editBox;
  const guidanceBox = controls.guidanceBox;
  const feedback = controls.feedback;
  if (decision === "edit" && !editBox.value.trim()) {
    setFeedback(feedback, "Edited message is empty. Type the message to send in Edit before sending, or select Approve to send the original text.", "is-error");
    editBox.focus();
    return;
  }
  const payload = {
    decision: decision,
    decided_by: identity()
  };
  if (decision === "edit") {
    payload.body = editBox.value;
    if (guidanceBox.value.trim()) payload.guidance = guidanceBox.value;
  }
  for (const button of controls.buttons) button.disabled = true;
  setFeedback(feedback, "", "");
  let succeeded = false;
  try {
    const data = await api("/api/relay/" + encodeURIComponent(message.id) + "/decide", {
      method: "POST",
      body: payload
    });
    succeeded = true;
    let text;
    if (decision === "reject") {
      text = "Relay message " + message.id + " rejected by " + identity() + ".";
    } else if (decision === "edit") {
      text = "Relay message " + message.id + " approved with edits by " + identity() + ".";
    } else {
      text = "Relay message " + message.id + " approved by " + identity() + ".";
    }
    if (data && data.guidance_message && data.guidance_message.id !== undefined) {
      text += " Guidance message " + data.guidance_message.id + " was created.";
    }
    const status = el("relayStatus");
    if (status) setNote(status, text, false);
    await loadRelayPending({ quiet: true });
    const container = el("relayList");
    const remaining = container ? container.querySelectorAll("[data-relay-approve]") : [];
    if (remaining.length) {
      const target = remaining[Math.min(controls.itemIndex, remaining.length - 1)];
      if (target && target.focus) target.focus();
    } else {
      const heading = el("relayHeading");
      if (heading) heading.focus();
    }
  } catch (error) {
    setFeedback(feedback, "Relay decision was not sent. Cause: " + error.message + " Next action: check the server connection, then try again. Your edits are still in the boxes above.", "is-error");
    const status = el("relayStatus");
    if (status) setNote(status, "Relay decision for message " + message.id + " was not sent. Cause: " + error.message + " Next action: check the server connection in the header, then select Approve, Reject, or Approve with edits again.", true);
  } finally {
    if (!succeeded) {
      for (const button of controls.buttons) button.disabled = false;
      controls.editButton.disabled = !editBox.value.trim();
    }
  }
}
export function initWaiting(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const relayMode = el("relayMode");
  if (relayMode) {
    relayMode.addEventListener("change", async function () {
      const state = resolveState();
      const previousMode = state.relayMode;
      const nextMode = relayMode.value === "direct" ? "direct" : "pending_approval";
      relayMode.disabled = true;
      setFeedback(el("relaySettingsFeedback"), "", "");
      try {
        const data = await api("/api/relay/settings", {
          method: "POST",
          body: { mode: nextMode }
        });
        const savedMode = data.mode === "direct" ? "direct" : nextMode;
        patchState({ relayMode: savedMode });
        relayMode.value = savedMode;
        setFeedback(el("relaySettingsFeedback"), savedMode === "direct" ? "Targeted session messages will be sent directly." : "Targeted session messages will wait for your approval.", "is-success");
        await loadRelayPending({ quiet: true });
      } catch (error) {
        relayMode.value = previousMode;
        setFeedback(el("relaySettingsFeedback"), "Relay mode was not changed. Cause: " + error.message + " Next action: check the server connection in the header, then select the mode again.", "is-error");
      } finally {
        relayMode.disabled = false;
      }
    });
  }
  singleton = {
    renderRelayMessages: renderRelayMessages,
    renderRelay: renderRelayMessages,
    renderApprovals: renderApprovals,
    decideRelay: decideRelay,
    decideApproval: decideApproval,
    loadRelayPending: loadRelayPending,
    loadRelaySettings: loadRelaySettings,
    loadApprovals: loadApprovals,
    loadApprovalBadge: loadApprovalBadge,
    updateWaitingBadge: updateWaitingBadge,
    updateApprovalsBadge: updateApprovalsBadge,
    updateRelayBadge: updateRelayBadge,
    setApprovalBadgeUnavailable: setApprovalBadgeUnavailable,
    setRelayBadgeUnavailable: setRelayBadgeUnavailable
  };
  register(singleton);
  return singleton;
}

export {
  renderRelayMessages, renderApprovals, decideRelay, decideApproval,
  loadRelayPending, loadRelaySettings, loadApprovals, loadApprovalBadge,
  updateWaitingBadge, updateApprovalsBadge, updateRelayBadge,
  setApprovalBadgeUnavailable, setRelayBadgeUnavailable, harvestRelayDrafts
};
