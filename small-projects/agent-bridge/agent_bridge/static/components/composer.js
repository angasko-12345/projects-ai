// Agent Bridge composer component.
// Owns: per-conversation drafts, compose send, kickoff copy,
// delete chat, and the launch agent session block.
// ES module. Talks only to the locked lib contract plus window registries.
import { api, copyText } from "../lib/api.mjs";
import { setNote, setFeedback, showFeedback, rebuildSelect, buildAgentLabelMap, participantLabel } from "../lib/dom.mjs";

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

// ---------- Pure helpers: mentions, slash commands, attachments (PR2) ----------
const ATTACHMENT_EXTENSIONS = new Set([
  ".md", ".txt", ".json", ".js", ".py", ".html", ".css", ".csv", ".log", ".toml", ".yml", ".yaml"
]);
const ATTACHMENT_MAX_CHARS = 20000;
const ATTACHMENT_MAX_FILES = 3;

export function findMentionQuery(text, caret) {
  const value = String(text || "");
  let end = Number(caret);
  if (!Number.isFinite(end)) end = value.length;
  end = Math.max(0, Math.min(value.length, Math.floor(end)));
  const before = value.slice(0, end);
  let start = before.length;
  while (start > 0 && !/\s/.test(before[start - 1])) start -= 1;
  const token = before.slice(start);
  if (!token || token[0] !== "@") return null;
  return { start: start, query: token.slice(1), end: end };
}

export function parseSlashCommand(text) {
  const trimmed = String(text || "").trim();
  if (!trimmed.startsWith("/")) return null;
  const parts = trimmed.slice(1).split(/\s+/).filter(Boolean);
  const name = (parts[0] || "").toLowerCase();
  const args = parts.slice(1);
  if (name === "turns") {
    if (args.length !== 1) {
      return { name: "turns", turns: null, error: "Use /turns followed by one number from 1 to 50, for example /turns 10." };
    }
    const value = Number(args[0]);
    if (!Number.isInteger(value) || value < 1 || value > 50) {
      return { name: "turns", turns: null, error: "Turns must be a whole number from 1 to 50. Nothing was sent." };
    }
    return { name: "turns", turns: value, error: null };
  }
  if (name === "pause") return { name: "pause", error: null };
  if (name === "export") return { name: "export", error: null };
  return {
    name: "unknown",
    command: name,
    error: "Unknown command /" + name + ". Nothing was sent. Try /turns 10, /pause, or /export."
  };
}

function attachmentExtension(name) {
  const text = String(name || "").toLowerCase();
  const dot = text.lastIndexOf(".");
  return dot >= 0 ? text.slice(dot) : "";
}

export function validateAttachmentFile(name, type, text) {
  const value = String(text || "");
  const mime = String(type || "").toLowerCase();
  const ext = attachmentExtension(name);
  const allowedByType = mime.startsWith("text/");
  const allowedByExt = ATTACHMENT_EXTENSIONS.has(ext);
  if (!allowedByType && !allowedByExt) {
    return { ok: false, error: "that file type is not a text file", truncated: false, text: value };
  }
  if (value.slice(0, 1024).indexOf("\u0000") !== -1) {
    return { ok: false, error: "that file looks like binary data, not text", truncated: false, text: value };
  }
  const truncated = value.length > ATTACHMENT_MAX_CHARS;
  return { ok: true, error: "", truncated: truncated, text: truncated ? value.slice(0, ATTACHMENT_MAX_CHARS) : value };
}

function agentLabels() {
  const state = resolveState();
  try { return buildAgentLabelMap(state.agents); } catch { return buildAgentLabelMap(); }
}
function mentionLabelsFor(conversation) {
  const entries = conversation && Array.isArray(conversation.participants) ? conversation.participants : [];
  const labels = agentLabels();
  const seen = new Set();
  const out = [];
  for (const entry of entries) {
    let label = participantLabel(entry, labels);
    const rawId = typeof entry === "string" ? entry : entry && (entry.participant_id || entry.id || entry.name || "");
    if (!label) label = "Chat tab";
    if (label === String(rawId || "") && label.indexOf("tab:") === 0) label = "Chat tab";
    if (label.indexOf("tab:") === 0 && labels.has(label)) label = labels.get(label);
    if (!label || seen.has(label)) continue;
    seen.add(label);
    out.push(label);
  }
  return out;
}
function wrapIndex(sel, delta, count) {
  if (!count || count < 1) return -1;
  const current = Number.isInteger(sel) && sel >= 0 && sel < count ? sel : (delta < 0 ? 0 : -1);
  return ((current + delta) % count + count) % count;
}

// ---------- Mentions popup ----------
const mentionState = { open: false, items: [], labels: [], selected: 0, start: -1, query: "" };

function hideMentionPopup() {
  mentionState.open = false;
  mentionState.items = [];
  mentionState.selected = 0;
  const list = el("mentionList");
  if (list) {
    list.hidden = true;
    try { while (list.firstChild) list.removeChild(list.firstChild); } catch { list.textContent = ""; }
  }
}

function renderMentionPopup() {
  const list = el("mentionList");
  if (!list) return;
  try { while (list.firstChild) list.removeChild(list.firstChild); } catch { list.textContent = ""; }
  if (!mentionState.open || !mentionState.items.length) {
    list.hidden = true;
    return;
  }
  list.hidden = false;
  mentionState.items.forEach(function (label, index) {
    const item = document.createElement("li");
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", index === mentionState.selected ? "true" : "false");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mention-item" + (index === mentionState.selected ? " is-selected" : "");
    button.dataset.index = String(index);
    button.textContent = "@" + label;
    item.appendChild(button);
    list.appendChild(item);
  });
}

function updateMentionPopup() {
  const bodyEl = el("composeBody");
  if (!bodyEl) return;
  const caret = typeof bodyEl.selectionStart === "number" ? bodyEl.selectionStart : bodyEl.value.length;
  const found = findMentionQuery(bodyEl.value || "", caret);
  if (!found) {
    hideMentionPopup();
    return;
  }
  const conversation = selectedConversation();
  mentionState.labels = mentionLabelsFor(conversation);
  mentionState.start = found.start;
  mentionState.query = found.query;
  const needle = found.query.toLowerCase();
  mentionState.items = mentionState.labels.filter(function (label) {
    return label.toLowerCase().includes(needle);
  });
  if (!mentionState.items.length) {
    hideMentionPopup();
    return;
  }
  if (mentionState.selected >= mentionState.items.length) mentionState.selected = 0;
  if (mentionState.selected < 0) mentionState.selected = 0;
  mentionState.open = true;
  renderMentionPopup();
}

function insertMention(label) {
  const bodyEl = el("composeBody");
  if (!bodyEl || !label) return;
  const caret = typeof bodyEl.selectionStart === "number" ? bodyEl.selectionStart : bodyEl.value.length;
  const found = findMentionQuery(bodyEl.value || "", caret) || { start: mentionState.start >= 0 ? mentionState.start : caret, end: caret };
  const value = bodyEl.value || "";
  let tokenEnd = caret;
  while (tokenEnd < value.length && !/\s/.test(value[tokenEnd])) tokenEnd += 1;
  const before = value.slice(0, found.start);
  const after = value.slice(tokenEnd);
  const insertion = "@" + label + " ";
  bodyEl.value = before + insertion + after;
  const nextCaret = before.length + insertion.length;
  try { bodyEl.setSelectionRange(nextCaret, nextCaret); } catch { void 0; }
  hideMentionPopup();
  saveComposerDraft();
  if (typeof bodyEl.focus === "function") bodyEl.focus();
}

function handleMentionKeydown(event) {
  if (!mentionState.open || !mentionState.items.length) return false;
  const key = String(event.key || "");
  if (key === "ArrowDown") {
    event.preventDefault();
    mentionState.selected = wrapIndex(mentionState.selected, 1, mentionState.items.length);
    renderMentionPopup();
    return true;
  }
  if (key === "ArrowUp") {
    event.preventDefault();
    mentionState.selected = wrapIndex(mentionState.selected, -1, mentionState.items.length);
    renderMentionPopup();
    return true;
  }
  if (key === "Tab" || key === "Enter") {
    event.preventDefault();
    insertMention(mentionState.items[mentionState.selected]);
    return true;
  }
  if (key === "Escape") {
    event.preventDefault();
    hideMentionPopup();
    return true;
  }
  return false;
}

// ---------- Attachments (drag and drop) ----------
let attachments = [];
let attachmentConversationId = null;

function renderAttachmentChips() {
  const container = el("attachmentChips");
  if (!container) return;
  try { while (container.firstChild) container.removeChild(container.firstChild); } catch { container.textContent = ""; }
  container.hidden = attachments.length === 0;
  attachments.forEach(function (attachment, index) {
    const chip = document.createElement("span");
    chip.className = "attachment-chip";
    const nameNode = document.createElement("span");
    nameNode.textContent = attachment.name + (attachment.truncated ? " (shortened)" : "");
    chip.appendChild(nameNode);
    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "button secondary small attachment-remove";
    removeBtn.textContent = "Remove";
    removeBtn.setAttribute("aria-label", "Remove attached file " + attachment.name);
    removeBtn.addEventListener("click", function () {
      attachments.splice(index, 1);
      if (!attachments.length) attachmentConversationId = null;
      renderAttachmentChips();
    });
    chip.appendChild(removeBtn);
    container.appendChild(chip);
  });
}

function clearAttachments() {
  attachments = [];
  attachmentConversationId = null;
  renderAttachmentChips();
}

function readDroppedFile(file) {
  if (file && typeof file.text === "function") return file.text().then(function (text) { return String(text || ""); });
  if (file && typeof file.arrayBuffer === "function" && typeof TextDecoder !== "undefined") {
    return file.arrayBuffer().then(function (buffer) { return new TextDecoder().decode(buffer); });
  }
  return Promise.resolve("");
}

async function addDroppedFiles(fileList) {
  const files = Array.from(fileList || []);
  const fb = el("composeFeedback");
  if (!files.length) return;
  const conversation = selectedConversation();
  const convId = conversation ? conversation.id : null;
  if (attachments.length && String(attachmentConversationId) !== String(convId)) clearAttachments();
  attachmentConversationId = convId;
  const notes = [];
  let added = 0;
  let tooMany = false;
  for (const file of files) {
    if (attachments.length >= ATTACHMENT_MAX_FILES) {
      tooMany = true;
      continue;
    }
    const name = String((file && file.name) || "file");
    let text = "";
    try {
      text = await readDroppedFile(file);
    } catch {
      notes.push(name + " was not attached because it could not be read.");
      continue;
    }
    const verdict = validateAttachmentFile(name, file && file.type ? file.type : "", text);
    if (!verdict.ok) {
      notes.push(name + " was not attached: " + verdict.error + ".");
      continue;
    }
    attachments.push({ name: name, text: verdict.text, truncated: verdict.truncated });
    added += 1;
    if (verdict.truncated) notes.push(name + " was shortened to the first 20,000 characters.");
  }
  if (tooMany) notes.push("Only 3 files can be attached at a time. Extra files were skipped.");
  renderAttachmentChips();
  if (fb) {
    if (added > 0) {
      setFeedback(fb, added + " file(s) attached. They will be added to your next message." + (notes.length ? " " + notes.join(" ") : ""), "is-success");
    } else if (notes.length) {
      setFeedback(fb, notes.join(" "), "is-error");
    }
  }
}

function attachmentPrefix() {
  return attachments.map(function (attachment) {
    return "Attached context (" + attachment.name + "):\n" + attachment.text + "\n\n";
  }).join("");
}

async function postAutoSlash(patch, successText, fb) {
  const post = ab("postConversationAuto");
  if (post) {
    const ok = await post(patch, successText);
    if (ok && fb) setFeedback(fb, successText + " This was a composer command, so no message was sent.", "is-success");
    return ok;
  }
  const conversation = selectedConversation();
  if (!conversation) return false;
  await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/auto", { method: "POST", body: patch });
  if (fb) setFeedback(fb, successText + " This was a composer command, so no message was sent.", "is-success");
  return true;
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
  if (attachments.length && String(attachmentConversationId) !== String(state.selectedConversationId)) {
    clearAttachments();
  }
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
  const slash = parseSlashCommand(bodyEl ? bodyEl.value : "");
  if (slash) {
    if (slash.error) {
      if (fb) setFeedback(fb, slash.error, "is-error");
      if (bodyEl) bodyEl.focus();
      return;
    }
    const submitSlash = el("composeSubmit");
    if (submitSlash) submitSlash.disabled = true;
    try {
      if (slash.name === "turns") {
        const ok = await postAutoSlash({ max_turns: slash.turns }, "Max turns set to " + slash.turns + ".", fb);
        if (ok && bodyEl) bodyEl.value = "";
      } else if (slash.name === "pause") {
        const ok = await postAutoSlash({ auto_relay: false }, "Auto-Talk paused. The turn counter is kept.", fb);
        if (ok && bodyEl) bodyEl.value = "";
      } else if (slash.name === "export") {
        const copySummary = ab("copyMarkdownSummary");
        if (!copySummary) throw new Error("The summary copy action is not available.");
        await copySummary();
        if (bodyEl) bodyEl.value = "";
        if (fb) setFeedback(fb, "Markdown summary copied. This was a composer command, so no message was sent.", "is-success");
      }
      saveComposerDraft();
      hideMentionPopup();
    } catch (error) {
      if (fb) setFeedback(fb, "That command did not run. Cause: " + error.message + " Next action: check the server connection in the header, then try again.", "is-error");
    } finally {
      if (submitSlash) submitSlash.disabled = !selectedConversation();
    }
    return;
  }
  if (!body && !attachments.length) {
    if (fb) setFeedback(fb, "Write a message body first, then select Send message.", "is-error");
    if (bodyEl) bodyEl.focus();
    return;
  }
  hideMentionPopup();
  const kindEl = el("composeKind");
  const recipientEl = el("composeRecipient");
  const payload = {
    sender: identity(),
    kind: kindEl ? kindEl.value || "message" : "message",
    body: attachmentPrefix() + (bodyEl ? bodyEl.value : body)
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
    clearAttachments();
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
// ---------- Launch agent session: recent folders and Git attach ----------
function recentFolderPaths(projects) {
  const seen = new Set();
  const out = [];
  for (const project of (Array.isArray(projects) ? projects : [])) {
    const value = project && project.root_path !== undefined && project.root_path !== null
      ? String(project.root_path).trim()
      : "";
    if (!value || seen.has(value)) continue;
    seen.add(value);
    out.push(value);
  }
  return out;
}

function populateRecentFolders() {
  const select = el("launchRecentFolders");
  if (!select) return;
  const state = resolveState();
  const paths = recentFolderPaths(state.projects);
  const options = [{ value: "", label: "Choose a recent folder" }].concat(
    paths.map(function (path) { return { value: path, label: path }; })
  );
  try {
    rebuildSelect(select, options, true);
  } catch { void 0; }
  const input = el("launchProjectInput");
  const current = input ? String(input.value || "").trim() : "";
  if (current && paths.includes(current)) {
    try { select.value = current; } catch { void 0; }
  }
}

function launchFolderValue() {
  const input = el("launchProjectInput");
  return input ? String(input.value || "").trim() : "";
}

function gitCount(value) {
  if (Array.isArray(value)) return value.length;
  const count = Number(value);
  return Number.isFinite(count) && count > 0 ? Math.floor(count) : 0;
}

function summarizeGitStatus(data) {
  const branch = data && data.branch ? String(data.branch) : "";
  const changed = gitCount(data && data.changed);
  const staged = gitCount(data && data.staged);
  const untracked = gitCount(data && data.untracked);
  const parts = [];
  if (branch) parts.push("Branch " + branch);
  if ((data && data.clean) || (!changed && !staged && !untracked)) {
    parts.push("clean");
    return parts.join(" \u00b7 ");
  }
  parts.push(changed + " changed");
  parts.push(staged + " staged");
  if (untracked) parts.push(untracked + " untracked");
  return parts.join(" \u00b7 ");
}

function updateLaunchControls() {
  const state = resolveState();
  const hasConversation = Boolean(selectedConversation());
  const button = el("launchAgentButton");
  if (button) button.disabled = !hasConversation || Boolean(state.launchBusy);
  populateRecentFolders();
  const folder = launchFolderValue();
  const gitDisabled = !hasConversation || !folder || Boolean(state.gitBusy);
  const statusButton = el("gitStatusButton");
  if (statusButton) statusButton.disabled = gitDisabled;
  const diffButton = el("gitDiffButton");
  if (diffButton) diffButton.disabled = gitDisabled;
}

function gitFeedbackNode() {
  return el("launchFeedback");
}

async function requestGitStatus() {
  const state = resolveState();
  if (state.gitBusy) return false;
  const fb = gitFeedbackNode();
  const conversation = selectedConversation();
  if (!conversation) {
    if (fb) showFeedback(fb, "Select a conversation first, then select Git status again.", "is-error");
    updateLaunchControls();
    return false;
  }
  const folder = launchFolderValue();
  if (!folder) {
    if (fb) showFeedback(fb, "Type or pick a project folder first. Cause: the project folder box is empty. Next action: type a folder on this machine or choose a recent folder, then select Git status again.", "is-error");
    const input = el("launchProjectInput");
    if (input && typeof input.focus === "function") input.focus();
    return false;
  }
  patchState({ gitBusy: true });
  updateLaunchControls();
  const statusButton = el("gitStatusButton");
  if (statusButton) statusButton.disabled = true;
  const diffButton = el("gitDiffButton");
  if (diffButton) diffButton.disabled = true;
  try {
    const data = await api("/api/git/status", { method: "POST", body: { project_dir: folder } });
    const summary = summarizeGitStatus(data);
    if (fb) showFeedback(fb, summary, "is-success");
    return true;
  } catch (error) {
    if (fb) showFeedback(fb, "Git status was not loaded. Cause: " + error.message + " Next action: check the server connection in the header and that the project folder is on this machine, then select Git status again.", "is-error");
    return false;
  } finally {
    patchState({ gitBusy: false });
    updateLaunchControls();
  }
}

async function requestGitDiff() {
  const state = resolveState();
  if (state.gitBusy) return false;
  const fb = gitFeedbackNode();
  const composeFb = el("composeFeedback");
  const conversation = selectedConversation();
  if (!conversation) {
    if (fb) showFeedback(fb, "Select a conversation first, then select Git diff again.", "is-error");
    updateLaunchControls();
    return false;
  }
  const folder = launchFolderValue();
  if (!folder) {
    if (fb) showFeedback(fb, "Type or pick a project folder first. Cause: the project folder box is empty. Next action: type a folder on this machine or choose a recent folder, then select Git diff again.", "is-error");
    const input = el("launchProjectInput");
    if (input && typeof input.focus === "function") input.focus();
    return false;
  }
  patchState({ gitBusy: true });
  updateLaunchControls();
  const statusButton = el("gitStatusButton");
  if (statusButton) statusButton.disabled = true;
  const diffButton = el("gitDiffButton");
  if (diffButton) diffButton.disabled = true;
  try {
    const data = await api("/api/git/diff", { method: "POST", body: { project_dir: folder } });
    const text = data && data.text ? String(data.text) : "";
    if (!text.trim()) {
      const note = "Git diff is empty for this folder. Nothing was attached. Next action: make a change in the folder, then select Git diff again if you want to attach it.";
      if (fb) showFeedback(fb, note, "is-approval");
      if (composeFb) setFeedback(composeFb, note, "is-approval");
      return false;
    }
    let body = "Git diff (" + folder + "):\n" + text;
    if (data && data.truncated) body += "\n\n(Diff truncated by the server.)";
    await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/messages", {
      method: "POST",
      body: { sender: "user", kind: "context", body: body }
    });
    const doneText = "Git diff attached to this conversation." + (data && data.truncated ? " The diff was truncated by the server." : "");
    if (fb) showFeedback(fb, doneText, "is-success");
    if (composeFb) setFeedback(composeFb, doneText, "is-success");
    const loadThread = ab("loadThread");
    if (loadThread) await loadThread({ quiet: true });
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
    const updateChrome = ab("updateThreadChrome");
    if (updateChrome) {
      const fresh = selectedConversation();
      if (fresh) updateChrome(fresh);
    }
    return true;
  } catch (error) {
    const message = "Git diff was not attached. Cause: " + error.message + " Next action: check the server connection in the header and that the project folder is on this machine, then select Git diff again.";
    if (fb) showFeedback(fb, message, "is-error");
    if (composeFb) setFeedback(composeFb, message, "is-error");
    return false;
  } finally {
    patchState({ gitBusy: false });
    updateLaunchControls();
  }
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
  if (bodyEl) {
    bodyEl.addEventListener("input", function () { saveComposerDraft(); updateMentionPopup(); });
    bodyEl.addEventListener("keydown", function (event) { handleMentionKeydown(event); });
    bodyEl.addEventListener("keyup", function () { updateMentionPopup(); });
    bodyEl.addEventListener("click", function () { updateMentionPopup(); });
    bodyEl.addEventListener("blur", function () {
      setTimeout(function () { hideMentionPopup(); }, 150);
    });
  }
  const mentionList = el("mentionList");
  if (mentionList) {
    mentionList.addEventListener("mousedown", function (event) {
      const target = event.target && event.target.closest ? event.target.closest("button[data-index]") : null;
      if (target) event.preventDefault();
    });
    mentionList.addEventListener("click", function (event) {
      const target = event.target && event.target.closest ? event.target.closest("button[data-index]") : null;
      if (!target) return;
      insertMention(mentionState.items[Number(target.dataset.index)]);
    });
  }
  if (form) {
    form.addEventListener("dragover", function (event) {
      event.preventDefault();
      form.classList.add("composer-drop-active");
    });
    form.addEventListener("dragenter", function (event) {
      event.preventDefault();
      form.classList.add("composer-drop-active");
    });
    form.addEventListener("dragleave", function () {
      form.classList.remove("composer-drop-active");
    });
    form.addEventListener("drop", function (event) {
      event.preventDefault();
      form.classList.remove("composer-drop-active");
      const files = event.dataTransfer && event.dataTransfer.files ? event.dataTransfer.files : [];
      addDroppedFiles(files);
    });
  }
  renderAttachmentChips();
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
  const launchProject = el("launchProjectInput");
  if (launchProject) launchProject.addEventListener("input", function () { updateLaunchControls(); });
  const recentFolders = el("launchRecentFolders");
  if (recentFolders) {
    recentFolders.addEventListener("change", function () {
      const value = recentFolders.value ? String(recentFolders.value).trim() : "";
      if (!value) return;
      const input = el("launchProjectInput");
      if (input) input.value = value;
      updateLaunchControls();
    });
  }
  const gitStatusBtn = el("gitStatusButton");
  if (gitStatusBtn) gitStatusBtn.addEventListener("click", function () { requestGitStatus(); });
  const gitDiffBtn = el("gitDiffButton");
  if (gitDiffBtn) gitDiffBtn.addEventListener("click", function () { requestGitDiff(); });
  const composerStore = ctx.store || (typeof window !== "undefined" && window.AB && window.AB.store);
  if (composerStore && typeof composerStore.subscribe === "function") {
    composerStore.subscribe(function () { populateRecentFolders(); });
  }
  populateRecentFolders();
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
    stopLaunchSession: stopLaunchSession,
    recentFolderPaths: recentFolderPaths,
    populateRecentFolders: populateRecentFolders,
    summarizeGitStatus: summarizeGitStatus,
    requestGitStatus: requestGitStatus,
    loadGitStatus: requestGitStatus,
    requestGitDiff: requestGitDiff,
    loadGitDiff: requestGitDiff,
    findMentionQuery: findMentionQuery,
    parseSlashCommand: parseSlashCommand,
    validateAttachmentFile: validateAttachmentFile,
    addDroppedFiles: addDroppedFiles,
    clearAttachments: clearAttachments,
    updateMentionPopup: updateMentionPopup,
    insertMention: insertMention
  };
  register(apiObj);
  return apiObj;
}

export {
  saveComposerDraft, restoreComposerDraft, composerDraftKey, submitComposer,
  copyKickoffPrompt, deleteSelectedChat, resetDeleteChatButton,
  updateLaunchControls, setLaunchDecisionVisible, showLaunchSession,
  proposeLaunch, decideLaunch, stopLaunchSession,
  recentFolderPaths, populateRecentFolders, summarizeGitStatus,
  requestGitStatus, requestGitDiff,
  addDroppedFiles, clearAttachments, renderAttachmentChips,
  updateMentionPopup, insertMention, hideMentionPopup
};
