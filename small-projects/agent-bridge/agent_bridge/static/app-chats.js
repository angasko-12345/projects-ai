"use strict";

function composerDraftKey(id) {
  return id === null || id === undefined || id === "" ? "" : String(id);
}

function saveComposerDraft() {
  if (!elements.composeBody) return;
  if (!state.composerDrafts) state.composerDrafts = {};
  state.composerDrafts[composerDraftKey(state.selectedConversationId)] = elements.composeBody.value;
}

function restoreComposerDraft() {
  if (!elements.composeBody) return;
  if (!state.composerDrafts) state.composerDrafts = {};
  elements.composeBody.value = state.composerDrafts[composerDraftKey(state.selectedConversationId)] || "";
}

function populatePairSelects() {
  if (!elements.pairLeft || !elements.pairRight) return;
  const tabs = (Array.isArray(state.agents) ? state.agents : []).filter(function (agent) {
    return agent.kind === "browser" && agent.participant_id;
  });
  const options = [{ value: "", label: "Choose a tab" }].concat(tabs.map(function (agent) {
    return {
      value: String(agent.participant_id),
      label: agent.display_label ? String(agent.display_label) : (agent.name ? String(agent.name) : "Chat tab")
    };
  }));
  rebuildSelect(elements.pairLeft, options, true);
  rebuildSelect(elements.pairRight, options, true);
}

function pairSelectionValues() {
  return {
    left: elements.pairLeft ? String(elements.pairLeft.value || "") : "",
    right: elements.pairRight ? String(elements.pairRight.value || "") : ""
  };
}

function pairLabelForValue(value) {
  const tabId = String(value || "");
  if (!tabId) return "";
  const agents = Array.isArray(state.agents) ? state.agents : [];
  for (const agent of agents) {
    if (agent.participant_id && String(agent.participant_id) === tabId) {
      return agent.display_label ? String(agent.display_label) : (agent.name ? String(agent.name) : "Chat tab");
    }
  }
  const labels = buildAgentLabelMap();
  return labels.has(tabId) ? labels.get(tabId) : "Chat tab";
}

function pairDefaultTitle(left, right) {
  const first = pairLabelForValue(left);
  const second = pairLabelForValue(right);
  if (!first || !second) return "";
  return first + " <-> " + second;
}

function clearPairFeedback() {
  if (!elements.pairFeedback) return;
  setFeedback(elements.pairFeedback, "", "");
  elements.pairFeedback.hidden = true;
}

function validatePairSelection() {
  const selection = pairSelectionValues();
  if (selection.left && selection.right && selection.left === selection.right) {
    const text = "Pick two different tabs. You picked the same tab twice.";
    if (elements.pairFeedback) {
      elements.pairFeedback.hidden = false;
      setFeedback(elements.pairFeedback, text, "is-error");
    }
    return false;
  }
  clearPairFeedback();
  return true;
}

function hubAgentLabel(agent) {
  if (agent.display_label) return String(agent.display_label);
  if (agent.name) return String(agent.name);
  return agent.kind === "browser" ? "Chat tab" : "Helper";
}

function hubKindText(agent) {
  return agent.kind === "browser" ? "Chat tab" : "Helper";
}

function hubAvailableAgents() {
  const agents = Array.isArray(state.agents) ? state.agents : [];
  return agents.filter(function (agent) {
    if (!agent.participant_id) return false;
    if (!agent.kind) return true;
    return agent.kind === "browser" || agent.kind === "coding" || agent.kind === "api";
  });
}

function hubCheckedList() {
  if (!elements.hubParticipantList) return [];
  const inputs = elements.hubParticipantList.querySelectorAll("input[data-participant-id]");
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
  if (!elements.hubJudgeSelect) return;
  const picked = hubCheckedList();
  const source = picked.length ? picked : hubAvailableAgents().map(function (agent) {
    return { id: String(agent.participant_id), label: hubAgentLabel(agent) };
  });
  rebuildSelect(elements.hubJudgeSelect, source.map(function (entry) {
    return { value: entry.id, label: entry.label || "Chat tab" };
  }), true);
  if (source.length && !elements.hubJudgeSelect.value) {
    elements.hubJudgeSelect.value = source[0].id;
  }
  if (elements.hubJudgeField) {
    const mode = elements.hubRoutingMode ? elements.hubRoutingMode.value : "round_robin";
    elements.hubJudgeField.hidden = mode !== "judge";
  }
}

function updateHubPickCount() {
  const picked = hubCheckedList();
  if (elements.hubPickCount) {
    elements.hubPickCount.textContent = picked.length + " of 5 picked";
  }
  if (elements.hubParticipantList) {
    const inputs = elements.hubParticipantList.querySelectorAll("input[data-participant-id]");
    for (const input of inputs) {
      input.disabled = picked.length >= 5 && !input.checked;
    }
  }
  if (elements.hubTitle) {
    const autoTitle = hubDefaultTitle(picked);
    const current = elements.hubTitle.value.trim();
    if (autoTitle && (!current || current === state.hubAutoTitle)) {
      elements.hubTitle.value = autoTitle;
    }
    state.hubAutoTitle = autoTitle;
  }
  rebuildHubJudgeOptions();
}

function renderHubParticipants() {
  if (!elements.hubParticipantList) return;
  const previouslyChecked = new Set(hubCheckedList().map(function (entry) { return entry.id; }));
  clearNode(elements.hubParticipantList);
  const agents = hubAvailableAgents();
  if (elements.hubEmpty) elements.hubEmpty.hidden = agents.length !== 0;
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
    elements.hubParticipantList.appendChild(row);
  }
  updateHubPickCount();
}

function participantEntryId(entry) {
  if (typeof entry === "string") return entry;
  if (!entry) return "";
  return String(entry.participant_id || entry.id || entry.name || "");
}

function participantEntryLabel(entry, labelMap) {
  const labels = labelMap instanceof Map ? labelMap : buildAgentLabelMap();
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

async function postParticipantRole(participantId, select) {
  const conversation = selectedConversation();
  if (!conversation || !select) return false;
  const previous = select.dataset.previousRole || "";
  const roleValue = select.value ? select.value : null;
  const label = select.dataset.label || "";
  select.disabled = true;
  if (elements.rolesFeedback) setFeedback(elements.rolesFeedback, "", "");
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/participants/" + encodeURIComponent(participantId) + "/role", {
      method: "POST",
      body: { role: roleValue }
    });
    const list = Array.isArray(data) ? data : (data && Array.isArray(data.participants) ? data.participants : null);
    if (list) {
      conversation.participants = list;
      renderConversations();
      if (Array.isArray(conversation.participants) && conversation.participants.length) {
        renderParticipantPills(conversation, null, buildAgentLabelMap());
      }
    }
    select.dataset.previousRole = select.value;
    if (elements.rolesFeedback) {
      setFeedback(elements.rolesFeedback, label ? "Role saved for " + label + "." : "Role saved.", "is-success");
    }
    return true;
  } catch (error) {
    select.value = previous;
    if (elements.rolesFeedback) {
      setFeedback(elements.rolesFeedback, "Role was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then pick the role again.", "is-error");
    }
    return false;
  } finally {
    select.disabled = false;
  }
}

function renderRolesPanel(conversation) {
  if (!elements.rolesPanel || !elements.rolesList) return;
  const entries = conversationParticipantEntries(conversation);
  if (!conversation || !entries.length) {
    elements.rolesPanel.hidden = true;
    clearNode(elements.rolesList);
    return;
  }
  elements.rolesPanel.hidden = false;
  if (elements.rolesList.contains(document.activeElement)) return;
  clearNode(elements.rolesList);
  const labels = buildAgentLabelMap();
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
    select.addEventListener("change", function () {
      postParticipantRole(participantId, select);
    });
    row.appendChild(select);
    elements.rolesList.appendChild(row);
  }
  elements.rolesPanel.hidden = elements.rolesList.children.length === 0;
}

function renderRoutingControls(conversation) {
  if (elements.copySummaryButton) elements.copySummaryButton.disabled = !conversation;
  if (elements.composeHint) {
    elements.composeHint.hidden = !(conversation && conversationParticipantEntries(conversation).length >= 2);
  }
  if (!elements.routingModeSelect) {
    renderRolesPanel(conversation);
    return;
  }
  const has = Boolean(conversation);
  const mode = conversation && conversation.routing_mode ? String(conversation.routing_mode) : "round_robin";
  elements.routingModeSelect.disabled = !has;
  if (document.activeElement !== elements.routingModeSelect && ROUTING_OPTIONS.some(function (item) { return item.value === mode; })) {
    elements.routingModeSelect.value = mode;
  }
  const effectiveMode = elements.routingModeSelect.value || mode;
  if (elements.chatJudgeSelect && document.activeElement !== elements.chatJudgeSelect) {
    const entries = conversationParticipantEntries(conversation);
    const labels = buildAgentLabelMap();
    const preferred = conversation && conversation.judge_participant ? String(conversation.judge_participant) : elements.chatJudgeSelect.value;
    rebuildSelect(elements.chatJudgeSelect, entries.map(function (entry) {
      return { value: participantEntryId(entry), label: participantEntryLabel(entry, labels) };
    }).filter(function (item) { return item.value; }), false);
    if (preferred && Array.from(elements.chatJudgeSelect.options).some(function (item) { return item.value === preferred; })) {
      elements.chatJudgeSelect.value = preferred;
    } else if (entries.length) {
      elements.chatJudgeSelect.value = elements.chatJudgeSelect.options[0] ? elements.chatJudgeSelect.options[0].value : "";
    }
    elements.chatJudgeSelect.disabled = !has;
  }
  if (elements.chatJudgeField) {
    elements.chatJudgeField.hidden = !(has && effectiveMode === "judge");
  }
  renderRolesPanel(conversation);
}

async function postRoutingMode() {
  const conversation = selectedConversation();
  if (!conversation || !elements.routingModeSelect) return false;
  const mode = elements.routingModeSelect.value || "round_robin";
  let judgeId = null;
  if (mode === "judge") {
    judgeId = elements.chatJudgeSelect && elements.chatJudgeSelect.value ? String(elements.chatJudgeSelect.value) : "";
    if (!judgeId) {
      showFeedback(elements.routingFeedback, "Choose who combines the replies first, then pick Everyone replies, judge combines.", "is-error");
      return false;
    }
  }
  const body = { routing_mode: mode };
  if (mode === "judge") body.judge_participant = judgeId;
  if (elements.routingModeSelect) elements.routingModeSelect.disabled = true;
  if (elements.chatJudgeSelect) elements.chatJudgeSelect.disabled = true;
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/routing", { method: "POST", body: body });
    const updated = data && data.conversation ? data.conversation : data;
    if (updated && updated.id !== undefined) {
      applyConversationUpdate(updated);
    } else {
      await loadConversations({ quiet: true });
    }
    if (mode === "judge" && judgeId) {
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
        showFeedback(elements.routingFeedback, "How replies work saved, but the Judge role could not be set. Cause: " + roleError.message + " Next action: open Roles below and set that chat to Judge.", "is-error");
        renderRoutingControls(selectedConversation());
        return true;
      }
    }
    showFeedback(elements.routingFeedback, "How replies work saved.", "is-success");
    renderRoutingControls(selectedConversation());
    return true;
  } catch (error) {
    showFeedback(elements.routingFeedback, "How replies work was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then pick the setting again.", "is-error");
    renderRoutingControls(selectedConversation());
    return false;
  } finally {
    if (elements.routingModeSelect) elements.routingModeSelect.disabled = !selectedConversation();
    if (elements.chatJudgeSelect) elements.chatJudgeSelect.disabled = !selectedConversation();
  }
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
  if (state.hubBusy) return;
  const picked = hubCheckedList();
  if (picked.length < 2) {
    showFeedback(elements.hubFeedback, "Pick at least 2 chats or helpers first.", "is-error");
    return;
  }
  const mode = elements.hubRoutingMode ? elements.hubRoutingMode.value || "round_robin" : "round_robin";
  let judgeId = null;
  if (mode === "judge") {
    judgeId = elements.hubJudgeSelect && elements.hubJudgeSelect.value ? String(elements.hubJudgeSelect.value) : "";
    if (!picked.some(function (entry) { return entry.id === judgeId; })) {
      judgeId = picked[0].id;
      if (elements.hubJudgeSelect) elements.hubJudgeSelect.value = judgeId;
    }
  }
  const maxTurnsRaw = elements.hubMaxTurns ? Number.parseInt(elements.hubMaxTurns.value, 10) : 5;
  if (!Number.isInteger(maxTurnsRaw) || maxTurnsRaw < 1 || maxTurnsRaw > 50) {
    showFeedback(elements.hubFeedback, "Max turns must be a whole number from 1 to 50. Fix that field, then select Start Auto-Talk chat again.", "is-error");
    if (elements.hubMaxTurns) elements.hubMaxTurns.focus();
    return;
  }
  const title = elements.hubTitle && elements.hubTitle.value.trim() ? elements.hubTitle.value.trim() : hubDefaultTitle(picked);
  const payload = {
    title: title,
    channel: "shared",
    pair_participants: picked.map(function (entry) { return entry.id; }),
    routing_mode: mode,
    max_turns: maxTurnsRaw,
    created_by: identity()
  };
  if (mode === "judge" && judgeId) {
    payload.judge_participant = judgeId;
    payload.member_roles = {};
    payload.member_roles[judgeId] = "judge";
  }
  state.hubBusy = true;
  if (elements.hubStartButton) elements.hubStartButton.disabled = true;
  if (elements.hubFeedback) setFeedback(elements.hubFeedback, "", "");
  let truncated = false;
  let attachFailed = false;
  try {
    const data = await api("/api/conversations", { method: "POST", body: payload });
    const created = data && data.conversation ? data.conversation : data;
    const newId = created && created.id !== undefined ? created.id : null;
    if (newId === null) throw new Error("The server reply did not include the new chat.");
    const file = elements.hubContextFile && elements.hubContextFile.files && elements.hubContextFile.files[0] ? elements.hubContextFile.files[0] : null;
    if (file) {
      try {
        let text = await readAttachedFile(file);
        if (text.length > 20000) {
          truncated = true;
          text = text.slice(0, 20000);
        }
        await postContextMessage(newId, "Attached context (" + String(file.name || "file") + "):\n" + text);
      } catch {
        attachFailed = true;
      }
    }
    if (elements.hubAttachDiff && elements.hubAttachDiff.checked && elements.hubDiffText && elements.hubDiffText.value.trim()) {
      try {
        let diffText = elements.hubDiffText.value;
        if (diffText.length > 20000) {
          truncated = true;
          diffText = diffText.slice(0, 20000);
        }
        await postContextMessage(newId, "Attached context (git diff):\n" + diffText);
      } catch {
        attachFailed = true;
      }
    }
    await loadConversations({ quiet: true });
    state.selectedConversationId = newId;
    renderConversations();
    await loadThread({ quiet: false });
    if (elements.hubContextFile) elements.hubContextFile.value = "";
    if (elements.hubAttachDiff) elements.hubAttachDiff.checked = false;
    if (elements.hubDiffField) elements.hubDiffField.hidden = true;
    if (elements.hubDiffText) elements.hubDiffText.value = "";
    let feedbackText = "Chat created. Open both tabs and turn Auto-relay on in each.";
    if (truncated) feedbackText += " Long attached text was shortened to the first 20,000 characters.";
    if (attachFailed) feedbackText += " Attached text could not be added. Add it in the chat below.";
    showFeedback(elements.hubFeedback, feedbackText, "is-success");
  } catch (error) {
    showFeedback(elements.hubFeedback, "Chat was not started. Cause: " + error.message + " Next action: pick at least 2 chats or helpers, check the server connection in the header, then select Start Auto-Talk chat again.", "is-error");
  } finally {
    state.hubBusy = false;
    if (elements.hubStartButton) elements.hubStartButton.disabled = false;
  }
}

function buildMarkdownSummary(conversation) {
  const title = conversation && conversation.title ? String(conversation.title) : "Conversation";
  const labels = buildAgentLabelMap();
  const lines = messagesToMarkdown(title, labels);
  return lines;
}

function messagesToMarkdown(title, labels) {
  const messages = Array.isArray(state.threadMessages) ? state.threadMessages : [];
  let out = "# " + title + "\n\n";
  const parts = [];
  for (const message of messages) {
    parts.push("**" + friendlySender(message.sender || "", labels) + ":** " + String(message.body || ""));
  }
  out += parts.join("\n\n");
  return out;
}

async function copyMarkdownSummary() {
  const conversation = selectedConversation();
  if (!conversation) {
    setFeedback(elements.copySummaryFeedback, "Select a conversation first, then copy the summary.", "is-error");
    return;
  }
  if (!Array.isArray(state.threadMessages) || !state.threadMessages.length) {
    setFeedback(elements.copySummaryFeedback, "No messages to copy yet. Open a conversation with messages first.", "is-error");
    return;
  }
  const markdown = buildMarkdownSummary(conversation);
  await copyText(markdown, elements.copySummaryFeedback, "Summary copied.", elements.composeBody);
}

async function loadConversations(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("conversations");
  if (!quiet) setNote(elements.conversationListStatus, "Loading conversations.", false);
  const focusKey = captureFocusKey(elements.conversationList);
  try {
    const data = await api("/api/conversations?status=open");
    if (!loaderIsCurrent("conversations", seq)) return;
    state.conversations = Array.isArray(data.conversations) ? data.conversations : [];
    if (elements.conversationsErrorBanner) elements.conversationsErrorBanner.hidden = true;
    renderConversations();
    restoreFocusKey(elements.conversationList, focusKey);
    populateConversationSelects();
    const stillThere = state.selectedConversationId !== null && state.conversations.some(function (item) {
      return String(item.id) === String(state.selectedConversationId);
    });
    if (state.selectedConversationId !== null && !stillThere) {
      state.selectedConversationId = null;
      renderThreadEmpty("The previously selected conversation is no longer in the open list. Select a conversation to read its messages.");
    }
    if (!quiet || elements.conversationListStatus.classList.contains("is-error")) {
      setNote(elements.conversationListStatus, state.conversations.length + " open conversations loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("conversations", seq)) return;
    setNote(elements.conversationListStatus, "Conversations could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
    if (elements.conversationsErrorBanner) {
      elements.conversationsErrorText.textContent = "Conversations could not be loaded. Cause: " + error.message + " Next action: check the server, then select Retry.";
      elements.conversationsErrorBanner.hidden = false;
    }
  }
}

function autoStatusOf(conversation) {
  if (!conversation) return { word: "Idle", dot: "gray" };
  const stateName = String(conversation.auto_state || "off").toLowerCase();
  if (stateName === "on") return { word: "Auto ON", dot: "green" };
  if (stateName === "paused") return { word: "Paused", dot: "amber" };
  return { word: "Idle", dot: "gray" };
}

function renderConversations() {
  clearNode(elements.conversationList);
  const query = String(state.conversationSearchQuery || "").trim().toLowerCase();
  const visible = query
    ? state.conversations.filter(function (item) {
        return String(item.title || ("Conversation " + item.id)).toLowerCase().includes(query);
      })
    : state.conversations;
  elements.conversationListEmpty.hidden = visible.length !== 0;
  if (elements.conversationListEmpty) {
    elements.conversationListEmpty.textContent = query && state.conversations.length
      ? "No conversations match your search."
      : "No conversations yet. Create one below.";
  }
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
    const pairText = conversationPairText(conversation, buildAgentLabelMap());
    if (pairText && String(conversation.channel || "") === "shared") metaParts.push(pairText);
    else if (conversation.channel) metaParts.push(friendlyChannel(conversation.channel));
    if (typeof conversation.message_count === "number") metaParts.push(conversation.message_count + " messages");
    if (conversation.auto_state === "on") {
      metaParts.push("Turn " + Number(conversation.auto_turns_used || 0) + "/" + Number(conversation.max_turns || 5));
    }
    if (metaParts.length) button.appendChild(make("span", "conv-preview", metaParts.join(". ")));
    const status = autoStatusOf(conversation);
    const statusNode = make("span", "conv-state");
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
    elements.conversationList.appendChild(item);
  }
}

function populateConversationSelects() {
  rebuildSelect(elements.taskConversation, [
    { value: "", label: "No conversation" }
  ].concat(state.conversations.map(function (conversation) {
    return { value: conversation.id, label: conversation.title || ("Conversation " + conversation.id) };
  })), true);
}

function selectedConversation() {
  return state.conversations.find(function (item) {
    return String(item.id) === String(state.selectedConversationId);
  }) || null;
}

function renderThreadEmpty(message) {
  state.threadMessages = [];
  elements.threadTitle.textContent = "No conversation selected";
  elements.threadMeta.textContent = "Select a conversation from the list to read its messages.";
  clearNode(elements.threadMessages);
  if (elements.participantList) {
    clearNode(elements.participantList);
    elements.participantList.hidden = true;
  }
  renderAutoControls(null);
  renderRoutingControls(null);
  updateLaunchControls();
  setNote(elements.threadStatus, message || "No thread loaded yet.", false);
  elements.composeSubmit.disabled = true;
  elements.composeNote.textContent = "Select a conversation before sending.";
  elements.apiSendContext.textContent = "No conversation selected, so this send will not be attached to a thread.";
}

function updateThreadChrome(conversation) {
  elements.threadTitle.textContent = conversation.title || ("Conversation " + conversation.id);
  const parts = [];
  if (conversation.channel) parts.push(friendlyChannel(conversation.channel));
  if (conversation.project_id !== undefined && conversation.project_id !== null && conversation.project_id !== "") {
    parts.push("Project: " + conversation.project_id);
  }
  const updated = conversation.updated_at || conversation.created_at;
  if (updated) parts.push("Updated: " + formatTime(updated));
  elements.threadMeta.textContent = parts.join(". ");
  elements.composeSubmit.disabled = false;
  elements.composeNote.textContent = "Sending as " + identity() + " in the selected conversation."
    + (conversation.kickoff_first && Array.isArray(conversation.participants) && conversation.participants.length
      ? " Your messages go to " + participantEntryLabel(conversation.participants[0], buildAgentLabelMap()) + " first, then they take turns."
      : "");
  elements.apiSendContext.textContent = "Selected conversation: " + (conversation.title || conversation.id) + ". The API reply will be attached to this thread if the server returns one.";
  if (Array.isArray(conversation.participants) && conversation.participants.length) {
    renderParticipantPills(conversation, null, buildAgentLabelMap());
  }
  renderAutoControls(conversation);
  renderRoutingControls(conversation);
  updateLaunchControls();
}

function renderAutoControls(conversation) {
  const has = Boolean(conversation);
  const autoState = conversation ? String(conversation.auto_state || "off").toLowerCase() : "off";
  const maxTurns = conversation ? Number(conversation.max_turns || 5) : 5;
  const used = conversation ? Number(conversation.auto_turns_used || 0) : 0;
  if (elements.autoToggle) {
    elements.autoToggle.checked = Boolean(conversation && conversation.auto_relay);
    elements.autoToggle.disabled = !has;
  }
  if (elements.kickoffFirstToggle) {
    elements.kickoffFirstToggle.checked = Boolean(conversation && conversation.kickoff_first);
    elements.kickoffFirstToggle.disabled = !has;
  }
  if (elements.maxTurnsInput) {
    elements.maxTurnsInput.disabled = !has;
    if (document.activeElement !== elements.maxTurnsInput) {
      elements.maxTurnsInput.value = String(maxTurns);
    }
  }
  if (elements.turnCounter) {
    elements.turnCounter.textContent = "Turn " + used + "/" + maxTurns;
  }
  if (elements.stopAutoButton) {
    elements.stopAutoButton.hidden = !(has && (autoState === "on" || autoState === "paused"));
    elements.stopAutoButton.disabled = !has;
  }
  if (elements.deleteChatButton) {
    const armedForThis = has && state.deleteArmed
      && String(state.deleteConversationId) === String(conversation.id);
    if (!has || (state.deleteArmed && !armedForThis)) resetDeleteChatButton();
    elements.deleteChatButton.disabled = !has || state.deleteBusy;
  }
  if (elements.kickoffButton) elements.kickoffButton.disabled = !has;
  if (elements.pauseBanner) {
    elements.pauseBanner.hidden = !(has && autoState === "paused");
  }
  if (elements.pauseBannerText) {
    elements.pauseBannerText.textContent = "Auto-Talk paused at the turn limit (" + used + "/" + maxTurns + "). Continue to restart the counter, or Stop to end it.";
  }
}

function applyConversationUpdate(conversation) {
  if (!conversation) return;
  const index = state.conversations.findIndex(function (item) {
    return String(item.id) === String(conversation.id);
  });
  if (index >= 0) state.conversations[index] = conversation;
  renderConversations();
  populateConversationSelects();
  if (String(state.selectedConversationId) === String(conversation.id)) {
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
  if (!conversation) {
    showFeedback(elements.autoFeedback, "Select a conversation first, then change Auto-Talk.", "is-error");
    return false;
  }
  return postAutoForConversation(conversation.id, patch, elements.autoFeedback, successText);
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
  await stopAutoForConversation(conversation.id, elements.autoFeedback);
}

function resetDeleteChatButton() {
  if (state.deleteTimerId) {
    clearTimeout(state.deleteTimerId);
    state.deleteTimerId = null;
  }
  state.deleteArmed = false;
  state.deleteConversationId = null;
  const button = elements.deleteChatButton;
  if (!button) return;
  button.textContent = "Delete chat";
  button.classList.remove("is-armed");
}

async function deleteSelectedChat() {
  const button = elements.deleteChatButton;
  if (!button || button.disabled) return;
  const conversation = selectedConversation();
  if (!conversation) {
    showFeedback(elements.autoFeedback, "Select a conversation first, then delete it.", "is-error");
    return;
  }
  if (!state.deleteArmed || String(state.deleteConversationId) !== String(conversation.id)) {
    state.deleteArmed = true;
    state.deleteConversationId = conversation.id;
    button.textContent = "Click again to delete";
    button.classList.add("is-armed");
    showFeedback(elements.autoFeedback, "Chat not deleted yet. Select Delete chat again within 5 seconds to delete it.", "is-approval");
    state.deleteTimerId = setTimeout(function () {
      resetDeleteChatButton();
      if (elements.autoFeedback && String(elements.autoFeedback.textContent || "").indexOf("Chat not deleted yet.") === 0) {
        setFeedback(elements.autoFeedback, "", "");
      }
      renderAutoControls(selectedConversation());
    }, 5000);
    return;
  }
  if (state.deleteTimerId) {
    clearTimeout(state.deleteTimerId);
    state.deleteTimerId = null;
  }
  state.deleteArmed = false;
  state.deleteConversationId = null;
  state.deleteBusy = true;
  button.disabled = true;
  button.textContent = "Deleting chat";
  button.classList.remove("is-armed");
  try {
    await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/delete", { method: "POST", body: {} });
    state.selectedConversationId = null;
    renderThreadEmpty();
    await loadConversations({ quiet: true });
    showFeedback(elements.autoFeedback, "Chat deleted.", "is-success");
  } catch (error) {
    showFeedback(elements.autoFeedback, "Chat was not deleted. Cause: " + error.message + " Next action: check the server connection in the header, then select Delete chat again and confirm.", "is-error");
  } finally {
    state.deleteBusy = false;
    resetDeleteChatButton();
    renderAutoControls(selectedConversation());
  }
}

async function copyKickoffPrompt() {
  const conversation = selectedConversation();
  if (!conversation) {
    setFeedback(elements.kickoffFeedback, "Select a conversation first, then copy the kickoff prompt.", "is-error");
    return;
  }
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/kickoff");
    const prompt = data && data.prompt ? String(data.prompt) : "";
    if (!prompt) throw new Error("The server returned no prompt.");
    await copyText(prompt, elements.kickoffFeedback, "Kickoff copied. Paste it to your coding agent to start the loop.", elements.composeBody);
  } catch (error) {
    setFeedback(elements.kickoffFeedback, "Kickoff prompt could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then try again.", "is-error");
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
  if (!quiet) setNote(elements.threadStatus, "Loading messages.", false);
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/messages?since_id=0");
    if (!loaderIsCurrent("thread", seq)) return;
    const messages = Array.isArray(data.messages) ? data.messages : [];
    renderMessages(messages);
    if (!quiet || elements.threadStatus.classList.contains("is-error")) {
      setNote(elements.threadStatus, messages.length ? messages.length + " messages loaded." : "No messages in this conversation yet. Send the first message with the form below.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("thread", seq)) return;
    setNote(elements.threadStatus, "Messages could not be loaded. Cause: " + error.message + " Next action: check the server connection, then select this conversation again or wait for the next automatic refresh.", true);
  }
}

function renderMessages(messages) {
  state.threadMessages = Array.isArray(messages) ? messages.slice() : [];
  clearNode(elements.threadMessages);
  const agentLabels = buildAgentLabelMap();
  const conversation = selectedConversation();
  const me = identity();
  const senders = [];
  for (const message of messages) {
    const senderName = message.sender || "";
    if (senderName && !senders.includes(senderName)) senders.push(senderName);
    const mine = senderName === me || senderName === "user";
    const item = document.createElement("li");
    item.className = "bubble-row" + (mine ? " is-mine" : "");
    const bubble = make("div", "bubble");
    const head = make("p", "bubble-head");
    head.appendChild(make("span", "sender-pill", friendlySender(senderName, agentLabels)));
    if (message.recipient) head.appendChild(make("span", "bubble-time", "to " + friendlySender(message.recipient, agentLabels)));
    if (message.created_at) head.appendChild(make("span", "bubble-time", formatTime(message.created_at)));
    bubble.appendChild(head);
    bubble.appendChild(make("p", "bubble-body", message.body || ""));
    if (message.approval_state === "pending_approval") {
      bubble.appendChild(make("span", "ok-badge", "Waiting for your OK"));
    }
    item.appendChild(bubble);
    elements.threadMessages.appendChild(item);
  }
  if (conversation && Array.isArray(conversation.participants) && conversation.participants.length) {
    renderParticipantPills(conversation, null, agentLabels);
  } else if (elements.participantList) {
    renderParticipantPills(conversation, senders.map(function (senderName) {
      return friendlySender(senderName, agentLabels);
    }), agentLabels);
  }
}

async function selectConversation(id, focusThread) {
  saveComposerDraft();
  if (state.activeTab !== "chats") activateTab("chats", { focusTab: false, load: false });
  state.selectedConversationId = id;
  restoreComposerDraft();
  renderConversations();
  populateConversationSelects();
  await loadThread({ quiet: false });
  if (focusThread) elements.conversationsHeading.focus();
}
