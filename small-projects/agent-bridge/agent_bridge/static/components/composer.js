// Agent Bridge composer component.
// Owns: per-conversation drafts, compose send, kickoff copy,
// delete chat, and the launch agent session block.
// ES module. Talks only to the locked lib contract plus window registries.
import { api, copyText } from "../lib/api.mjs";
import { setNote, setFeedback, showFeedback } from "../lib/dom.mjs";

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
function selectedConversation() {
  const fn = ab("selectedConversation");
  const state = resolveState();
  const list = Array.isArray(state.conversations) ? state.conversations : [];
  const found = list.find(function (item) { return String(item.id) === String(state.selectedConversationId); }) || null;
  if (found) return found;
  void fn;
  return null;
}
function shortId(value) {
  const text = String(value === undefined || value === null ? "" : value);
  return text.length > 8 ? text.slice(0, 8) : text;
}

// ---------- Drafts ----------
function composerDraftKey(id) {
  return id === null || id === undefined || id === "" ? "" : String(id);
}
function saveComposerDraft() {
  const bodyEl = el("composeBody");
  if (!bodyEl) return;
  const state = resolveState();
  if (!state.composerDrafts) patchState({ composerDrafts: {} });
  const fresh = resolveState();
  if (!fresh.composerDrafts) fresh.composerDrafts = {};
  fresh.composerDrafts[composerDraftKey(fresh.selectedConversationId)] = bodyEl.value;
}
function restoreComposerDraft() {
  const bodyEl = el("composeBody");
  if (!bodyEl) return;
  const state = resolveState();
  if (!state.composerDrafts) patchState({ composerDrafts: {} });
  const fresh = resolveState();
  bodyEl.value = (fresh.composerDrafts && fresh.composerDrafts[composerDraftKey(fresh.selectedConversationId)]) || "";
}

// ---------- Compose send ----------
async function submitComposer(event) {
  if (event && typeof event.preventDefault === "function") event.preventDefault();
  const conversation = selectedConversation();
  const fb = el("composeFeedback");
  const bodyEl = el("composeBody");
  if (!conversation) {
    if (fb) setFeedback(fb, "Select a conversation before sending a message.", "is-error");
    return;
  }
  const body = bodyEl ? bodyEl.value.trim() : "";
  if (!body) {
    if (fb) setFeedback(fb, "Write a message body first, then select Send message.", "is-error");
    if (bodyEl) bodyEl.focus();
    return;
  }
  const kindEl = el("composeKind");
  const recipientEl = el("composeRecipient");
  const payload = {
    sender: identity(),
    kind: kindEl ? kindEl.value || "message" : "message",
    body: bodyEl ? bodyEl.value : body
  };
  if (recipientEl && recipientEl.value) payload.recipient = recipientEl.value;
  const submit = el("composeSubmit");
  if (submit) submit.disabled = true;
  try {
    await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/messages", {
      method: "POST",
      body: payload
    });
    if (fb) setFeedback(fb, "Message sent to this conversation.", "is-success");
    if (bodyEl) bodyEl.value = "";
    saveComposerDraft();
    const loadThread = ab("loadThread");
    if (loadThread) await loadThread({ quiet: true });
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
    const updateChrome = ab("updateThreadChrome");
    if (updateChrome) {
      const fresh = selectedConversation();
      if (fresh) updateChrome(fresh);
    }
  } catch (error) {
    if (fb) setFeedback(fb, "Message was not sent. Cause: " + error.message + " Next action: check the server connection, then select Send message again. Your text is still in the box.", "is-error");
  } finally {
    if (submit) submit.disabled = !selectedConversation();
  }
}
// ---------- Kickoff copy ----------
async function copyKickoffPrompt() {
  const conversation = selectedConversation();
  const fb = el("kickoffFeedback");
  if (!conversation) {
    if (fb) setFeedback(fb, "Select a conversation first, then copy the kickoff prompt.", "is-error");
    return;
  }
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/kickoff");
    const prompt = data && data.prompt ? String(data.prompt) : "";
    if (!prompt) throw new Error("The server returned no prompt.");
    await copyText(prompt, fb, "Kickoff copied. Paste it to your coding agent to start the loop.", el("composeBody"));
  } catch (error) {
    if (fb) setFeedback(fb, "Kickoff prompt could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then try again.", "is-error");
  }
}
// ---------- Delete chat ----------
function resetDeleteChatButton() {
  const state = resolveState();
  if (state.deleteTimerId) {
    clearTimeout(state.deleteTimerId);
    patchState({ deleteTimerId: null });
  }
  patchState({ deleteArmed: false, deleteConversationId: null });
  const button = el("deleteChatButton");
  if (!button) return;
  button.textContent = "Delete chat";
  button.classList.remove("is-armed");
}
async function deleteSelectedChat() {
  const button = el("deleteChatButton");
  if (!button || button.disabled) return;
  const conversation = selectedConversation();
  const fb = el("autoFeedback");
  if (!conversation) {
    showFeedback(fb, "Select a conversation first, then delete it.", "is-error");
    return;
  }
  const state = resolveState();
  if (!state.deleteArmed || String(state.deleteConversationId) !== String(conversation.id)) {
    patchState({ deleteArmed: true, deleteConversationId: conversation.id });
    button.textContent = "Click again to delete";
    button.classList.add("is-armed");
    showFeedback(fb, "Chat not deleted yet. Select Delete chat again within 5 seconds to delete it.", "is-approval");
    const timerId = setTimeout(function () {
      resetDeleteChatButton();
      const feedbackNode = el("autoFeedback");
      if (feedbackNode && String(feedbackNode.textContent || "").indexOf("Chat not deleted yet.") === 0) {
        setFeedback(feedbackNode, "", "");
      }
      const renderAuto = ab("renderAutoControls");
      if (renderAuto) renderAuto(selectedConversation());
    }, 5000);
    patchState({ deleteTimerId: timerId });
    return;
  }
  const fresh = resolveState();
  if (fresh.deleteTimerId) {
    clearTimeout(fresh.deleteTimerId);
    patchState({ deleteTimerId: null });
  }
  patchState({ deleteArmed: false, deleteConversationId: null, deleteBusy: true });
  button.disabled = true;
  button.textContent = "Deleting chat";
  button.classList.remove("is-armed");
  try {
    await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/delete", { method: "POST", body: {} });
    patchState({ selectedConversationId: null });
    const renderEmpty = ab("renderThreadEmpty");
    if (renderEmpty) renderEmpty();
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
    showFeedback(fb, "Chat deleted.", "is-success");
  } catch (error) {
    showFeedback(fb, "Chat was not deleted. Cause: " + error.message + " Next action: check the server connection in the header, then select Delete chat again and confirm.", "is-error");
  } finally {
    patchState({ deleteBusy: false });
    resetDeleteChatButton();
    const renderAuto = ab("renderAutoControls");
    if (renderAuto) renderAuto(selectedConversation());
  }
}
// ---------- Launch agent session ----------
function updateLaunchControls() {
  const button = el("launchAgentButton");
  if (!button) return;
  const state = resolveState();
  const hasConversation = Boolean(selectedConversation());
  button.disabled = !hasConversation || Boolean(state.launchBusy);
}
function setLaunchDecisionVisible(visible) {
  const approve = el("launchApproveButton");
  const reject = el("launchRejectButton");
  if (approve) approve.hidden = !visible;
  if (reject) reject.hidden = !visible;
}
function showLaunchSession(session) {
  const sessionId = session && session.session_id !== undefined ? session.session_id : null;
  if (sessionId === null || sessionId === "") return false;
  patchState({ launchSessionId: sessionId, launchApprovalId: null });
  setLaunchDecisionVisible(false);
  const stopBtn = el("launchStopButton");
  if (stopBtn) {
    stopBtn.hidden = false;
    stopBtn.disabled = false;
  }
  const fb = el("launchFeedback");
  if (fb) showFeedback(fb, "Agent session running (id " + shortId(sessionId) + ")", "is-success");
  return true;
}
async function loadApprovalBadgeQuiet() {
  const fn = ab("loadApprovalBadge");
  if (fn) {
    try { await fn(); } catch { void 0; }
  }
}
async function proposeLaunch() {
  const state = resolveState();
  if (state.launchBusy) return;
  const fb = el("launchFeedback");
  if (!fb) return;
  const conversation = selectedConversation();
  if (!conversation) {
    showFeedback(fb, "Select a conversation first, then select Launch agent session again.", "is-error");
    updateLaunchControls();
    return;
  }
  const agentEl = el("launchAgentSelect");
  const agent = agentEl ? String(agentEl.value || "codex") : "codex";
  const projectEl = el("launchProjectInput");
  const projectDir = projectEl ? projectEl.value.trim() : "";
  patchState({ launchBusy: true });
  updateLaunchControls();
  setLaunchDecisionVisible(false);
  const stopBtn = el("launchStopButton");
  if (stopBtn) stopBtn.hidden = true;
  patchState({ launchApprovalId: null });
  setFeedback(fb, "", "");
  try {
    const data = await api("/api/launch", {
      method: "POST",
      body: { agent: agent, project_dir: projectDir, conversation_id: conversation.id }
    });
    const approval = data && data.approval ? data.approval : data;
    const approvalId = approval && approval.id !== undefined ? approval.id : null;
    if (approvalId === null || approvalId === "") throw new Error("The reply did not include an approval number.");
    patchState({ launchApprovalId: approvalId });
    setLaunchDecisionVisible(true);
    showFeedback(fb, "Approval created (#" + approvalId + "). Approve it here, or in Waiting on You, to start the agent session.", "is-approval");
    await loadApprovalBadgeQuiet();
  } catch (error) {
    showFeedback(fb, "Agent session was not started. Cause: " + error.message + " Next action: check the server connection in the header and that the project folder is on this machine, then select Launch agent session again.", "is-error");
  } finally {
    patchState({ launchBusy: false });
    updateLaunchControls();
  }
}
async function decideLaunch(decision) {
  const state = resolveState();
  if (state.launchBusy) return;
  const fb = el("launchFeedback");
  if (!fb) return;
  const approvalId = state.launchApprovalId;
  if (approvalId === null || approvalId === undefined || approvalId === "") {
    showFeedback(fb, "No launch request is waiting here. Select a conversation, then select Launch agent session first.", "is-error");
    return;
  }
  patchState({ launchBusy: true });
  updateLaunchControls();
  const approveBtn = el("launchApproveButton");
  const rejectBtn = el("launchRejectButton");
  if (approveBtn) approveBtn.disabled = true;
  if (rejectBtn) rejectBtn.disabled = true;
  try {
    const data = await api("/api/launch/decide", {
      method: "POST",
      body: { approval_id: approvalId, decision: decision }
    });
    patchState({ launchApprovalId: null });
    setLaunchDecisionVisible(false);
    if (decision === "reject") {
      showFeedback(fb, "Launch request rejected. Nothing was started. Select Launch agent session again if you want to try again.", "is-approval");
    } else {
      const session = data && data.session ? data.session : null;
      if (!showLaunchSession(session)) {
        showFeedback(fb, "Approval recorded, but no agent session came back. Next action: open Waiting on You to check, or select Launch agent session again to ask again.", "is-approval");
      }
    }
    await loadApprovalBadgeQuiet();
  } catch (error) {
    showFeedback(fb, "The launch decision was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then select Approve or Reject again, or decide in Waiting on You.", "is-error");
  } finally {
    patchState({ launchBusy: false });
    updateLaunchControls();
    if (approveBtn) approveBtn.disabled = false;
    if (rejectBtn) rejectBtn.disabled = false;
  }
}
async function stopLaunchSession() {
  const state = resolveState();
  if (state.launchBusy) return;
  const fb = el("launchFeedback");
  if (!fb) return;
  const sessionId = state.launchSessionId;
  if (sessionId === null || sessionId === undefined || sessionId === "") {
    showFeedback(fb, "No agent session is running here to stop. Launch a session first, then select Stop agent session.", "is-error");
    return;
  }
  patchState({ launchBusy: true });
  updateLaunchControls();
  const stopBtn = el("launchStopButton");
  if (stopBtn) stopBtn.disabled = true;
  try {
    const data = await api("/api/launch/stop", {
      method: "POST",
      body: { session_id: sessionId }
    });
    const stoppedId = data && data.session_id !== undefined ? data.session_id : sessionId;
    patchState({ launchSessionId: null });
    if (stopBtn) stopBtn.hidden = true;
    showFeedback(fb, "Agent session stopped (id " + shortId(stoppedId) + ").", "is-success");
  } catch (error) {
    showFeedback(fb, "Agent session did not stop. Cause: " + error.message + " Next action: check the server connection in the header, then select Stop agent session again.", "is-error");
  } finally {
    patchState({ launchBusy: false });
    updateLaunchControls();
    if (stopBtn) stopBtn.disabled = false;
  }
}
export function initComposer(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const form = el("composeForm");
  if (form) form.addEventListener("submit", function (event) { submitComposer(event); });
  const bodyEl = el("composeBody");
  if (bodyEl) bodyEl.addEventListener("input", function () { saveComposerDraft(); });
  const kickBtn = el("kickoffButton");
  if (kickBtn) kickBtn.addEventListener("click", function () { copyKickoffPrompt(); });
  const deleteBtn = el("deleteChatButton");
  if (deleteBtn) deleteBtn.addEventListener("click", function () { deleteSelectedChat(); });
  const launchBtn = el("launchAgentButton");
  if (launchBtn) launchBtn.addEventListener("click", function () { proposeLaunch(); });
  const launchApprove = el("launchApproveButton");
  if (launchApprove) launchApprove.addEventListener("click", function () { decideLaunch("approve"); });
  const launchReject = el("launchRejectButton");
  if (launchReject) launchReject.addEventListener("click", function () { decideLaunch("reject"); });
  const launchStop = el("launchStopButton");
  if (launchStop) launchStop.addEventListener("click", function () { stopLaunchSession(); });
  updateLaunchControls();
  const apiObj = {
    saveComposerDraft: saveComposerDraft,
    restoreComposerDraft: restoreComposerDraft,
    composerDraftKey: composerDraftKey,
    submitComposer: submitComposer,
    copyKickoffPrompt: copyKickoffPrompt,
    deleteSelectedChat: deleteSelectedChat,
    resetDeleteChatButton: resetDeleteChatButton,
    updateLaunchControls: updateLaunchControls,
    setLaunchDecisionVisible: setLaunchDecisionVisible,
    showLaunchSession: showLaunchSession,
    proposeLaunch: proposeLaunch,
    decideLaunch: decideLaunch,
    stopLaunchSession: stopLaunchSession
  };
  register(apiObj);
  return apiObj;
}

export {
  saveComposerDraft, restoreComposerDraft, composerDraftKey, submitComposer,
  copyKickoffPrompt, deleteSelectedChat, resetDeleteChatButton,
  updateLaunchControls, setLaunchDecisionVisible, showLaunchSession,
  proposeLaunch, decideLaunch, stopLaunchSession
};
