"use strict";

const HOST_CHANNELS = [
  ["chatgpt.com", "consumer:chatgpt"],
  ["claude.ai", "consumer:claude"],
  ["gemini.google.com", "consumer:gemini"],
  ["aistudio.google.com", "consumer:aistudio"]
];
const DEFAULT_SERVER = "http://127.0.0.1:6767";
const UNSUPPORTED_TEXT = "Open ChatGPT, Claude, Gemini, or AI Studio in this tab. The companion does not read page content.";

const elements = {};
const state = {
  channel: null,
  hostname: "",
  conversations: [],
  lastCopiedSenderByConversation: {}
};

function byId(id) {
  return document.getElementById(id);
}

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function serverBase() {
  const value = elements.serverUrlInput.value.trim().replace(/\/+$/, "");
  return value || DEFAULT_SERVER;
}

function tokenValue() {
  return elements.tokenInput.value.trim();
}

function displayBase() {
  try {
    const url = new URL(serverBase());
    return url.host;
  } catch {
    return serverBase();
  }
}

function setNote(node, text, isError) {
  node.textContent = text;
  node.classList.toggle("is-error", Boolean(isError));
  node.hidden = !text;
}

function setFeedback(node, text, kind) {
  node.textContent = text || "";
  node.classList.remove("is-success");
  node.classList.remove("is-error");
  if (kind) node.classList.add(kind);
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString();
}

async function parseJson(response) {
  const text = await response.text();
  if (!text) return {};
  try {
    return JSON.parse(text);
  } catch {
    return { error: "Server returned a response that was not valid JSON." };
  }
}

async function api(path, options) {
  const settings = options || {};
  const headers = { "Content-Type": "application/json" };
  const token = tokenValue();
  if (token) headers["X-Agent-Bridge-Token"] = token;
  const response = await fetch(serverBase() + path, {
    method: settings.method || "GET",
    headers: headers,
    body: settings.body === undefined ? undefined : JSON.stringify(settings.body)
  });
  const data = await parseJson(response);
  if (!response.ok) {
    throw new Error(data.error || ("Request failed with status " + response.status + "."));
  }
  return data;
}

function migrateLegacyServerUrl(value) {
  if (!value) return "";
  try {
    const parsed = new URL(value);
    const loopback = parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
    if (loopback && parsed.port === "8765") return DEFAULT_SERVER;
  } catch (error) {
    return "";
  }
  return "";
}

function storageGet(callback) {
  if (!chrome.storage || !chrome.storage.local) {
    callback(new Error("Extension storage is not available in this context."));
    return;
  }
  chrome.storage.local.get(["serverUrl", "token"], function (items) {
    const lastError = chrome.runtime && chrome.runtime.lastError;
    if (lastError) {
      callback(new Error(lastError.message || "Stored settings could not be read."));
      return;
    }
    callback(null, items || {});
  });
}

function storageSet(values, callback) {
  if (!chrome.storage || !chrome.storage.local) {
    callback(new Error("Extension storage is not available in this context."));
    return;
  }
  chrome.storage.local.set(values, function () {
    const lastError = chrome.runtime && chrome.runtime.lastError;
    if (lastError) {
      callback(new Error(lastError.message || "Settings could not be saved."));
      return;
    }
    callback(null);
  });
}

async function checkConnection() {
  setNote(elements.connectionStatus, "Checking connection to " + serverBase() + ".", false);
  try {
    const data = await api("/api/health");
    const serviceText = data.service ? ". Service: " + data.service : "";
    setNote(elements.connectionStatus, "Connected to " + serverBase() + serviceText + ".", false);
    return true;
  } catch (error) {
    setNote(elements.connectionStatus, "Server unreachable at " + displayBase() + ". Cause: " + error.message + " Start it with: python -m agent_bridge serve. Then select Check connection again.", true);
    return false;
  }
}

function channelForHostname(hostname) {
  const host = String(hostname || "").toLowerCase();
  for (const pair of HOST_CHANNELS) {
    const domain = pair[0];
    if (host === domain || host.endsWith("." + domain)) return pair[1];
  }
  return null;
}

function setNoChannel(message) {
  state.channel = null;
  state.hostname = "";
  state.conversations = [];
  clearNode(elements.pendingList);
  elements.pendingEmpty.hidden = true;
  elements.refreshMessagesButton.disabled = true;
  populateReplySelect([], message || UNSUPPORTED_TEXT);
  elements.replySubmit.disabled = true;
}

function populateReplySelect(conversations, placeholderText) {
  const previous = elements.replyConversation.value;
  clearNode(elements.replyConversation);
  const placeholder = make("option", "", placeholderText || "Select a conversation");
  placeholder.value = "";
  elements.replyConversation.appendChild(placeholder);
  for (const conversation of conversations) {
    const label = conversation.title || ("Conversation " + conversation.id);
    const option = make("option", "", label + " (" + conversation.id + ")");
    option.value = String(conversation.id);
    elements.replyConversation.appendChild(option);
  }
  if (previous && conversations.some(function (item) { return String(item.id) === previous; })) {
    elements.replyConversation.value = previous;
  }
  updateReplySubmitState();
}

function updateReplySubmitState() {
  elements.replySubmit.disabled = !state.channel || !elements.replyConversation.value;
}

async function detectChannel() {
  setNote(elements.channelStatus, "Detecting the channel in this tab.", false);
  let tabs = null;
  try {
    if (!chrome.tabs || !chrome.tabs.query) throw new Error("Tab access is not available in this context.");
    tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  } catch (error) {
    setNoChannel(UNSUPPORTED_TEXT);
    setNote(elements.channelStatus, UNSUPPORTED_TEXT + " Cause: " + error.message + " Next action: focus a supported chat tab, then select Detect channel in this tab again.", true);
    setNote(elements.pendingStatus, "No channel detected yet. Open a supported chat in this tab, then select Detect channel in this tab.", false);
    setNote(elements.replyStatus, "No channel detected yet. Open a supported chat in this tab, then select Detect channel in this tab.", false);
    return null;
  }
  const tab = tabs && tabs[0];
  if (!tab || !tab.url) {
    setNoChannel(UNSUPPORTED_TEXT);
    setNote(elements.channelStatus, UNSUPPORTED_TEXT + " Next action: open a supported chat in this tab, then select Detect channel in this tab again.", false);
    setNote(elements.pendingStatus, "No channel detected yet. Open a supported chat in this tab, then select Detect channel in this tab.", false);
    setNote(elements.replyStatus, "No channel detected yet. Open a supported chat in this tab, then select Detect channel in this tab.", false);
    return null;
  }
  let hostname = "";
  try {
    hostname = new URL(tab.url).hostname;
  } catch {
    setNoChannel(UNSUPPORTED_TEXT);
    setNote(elements.channelStatus, UNSUPPORTED_TEXT + " Next action: open a supported chat in this tab, then select Detect channel in this tab again.", false);
    return null;
  }
  const channel = channelForHostname(hostname);
  if (!channel) {
    setNoChannel(UNSUPPORTED_TEXT);
    setNote(elements.channelStatus, UNSUPPORTED_TEXT, false);
    setNote(elements.pendingStatus, "No messages are loaded because no supported channel is open in this tab. Open ChatGPT, Claude, Gemini, or AI Studio, then select Detect channel in this tab.", false);
    setNote(elements.replyStatus, "No conversation is selected. Open a supported chat in this tab, then select Detect channel in this tab again.", false);
    return null;
  }
  state.channel = channel;
  state.hostname = hostname;
  elements.refreshMessagesButton.disabled = false;
  setNote(elements.channelStatus, "Detected channel: " + channel + " (hostname " + hostname + "). Loading conversations and messages for this channel.", false);
  await loadChannelData();
  return channel;
}

function messageSortValue(message) {
  const time = message.created_at ? Date.parse(message.created_at) : 0;
  const numericId = Number(message.id);
  return {
    time: Number.isNaN(time) ? 0 : time,
    id: Number.isNaN(numericId) ? 0 : numericId
  };
}

function sortMessages(messages) {
  return messages.slice().sort(function (left, right) {
    const a = messageSortValue(left);
    const b = messageSortValue(right);
    if (a.time !== b.time) return a.time - b.time;
    return a.id - b.id;
  });
}

async function loadChannelData() {
  if (!state.channel) return;
  const channel = state.channel;
  setNote(elements.pendingStatus, "Loading conversations and messages for " + channel + ".", false);
  setNote(elements.replyStatus, "Loading conversations for " + channel + ".", false);
  clearNode(elements.pendingList);
  elements.pendingEmpty.hidden = true;

  let registerError = "";
  try {
    await api("/api/agents", {
      method: "POST",
      body: { name: "browser-companion", kind: "browser", capabilities: [channel] }
    });
  } catch (error) {
    registerError = error.message;
  }

  let conversations = [];
  let conversationsError = "";
  try {
    const data = await api("/api/conversations?status=open");
    const all = Array.isArray(data.conversations) ? data.conversations : [];
    conversations = all.filter(function (item) { return item.channel === channel; });
  } catch (error) {
    conversationsError = error.message;
  }
  state.conversations = conversations;
  populateReplySelect(conversations, conversations.length ? "Select a conversation" : "No conversations for this channel");
  if (conversationsError) {
    setNote(elements.replyStatus, "Conversations could not be loaded. Cause: " + conversationsError + " Next action: check the server URL and token in Settings, then select Refresh messages for this channel.", true);
  } else if (conversations.length) {
    setNote(elements.replyStatus, conversations.length + " conversations for " + channel + " loaded. Select one, paste the reply you received, then select Post reply to conversation.", false);
  } else {
    setNote(elements.replyStatus, "No open conversations for " + channel + " yet. Create one in Agent Bridge with channel " + channel + ", then select Refresh messages for this channel.", false);
  }

  const results = await Promise.allSettled([
    api("/api/messages/poll", { method: "POST", body: { agent: "browser-companion", since_id: 0, limit: 100 } }),
    api("/api/messages/poll", { method: "POST", body: { agent: channel, since_id: 0, limit: 100 } })
  ]);

  const byId = new Map();
  const failures = [];
  for (const result of results) {
    if (result.status === "rejected") {
      failures.push(result.reason && result.reason.message ? result.reason.message : "Unknown error.");
      continue;
    }
    const messages = Array.isArray(result.value.messages) ? result.value.messages : [];
    for (const message of messages) {
      const key = message.id !== undefined && message.id !== null
        ? "id-" + message.id
        : "composite-" + message.conversation_id + "-" + message.sender + "-" + message.created_at + "-" + message.body;
      if (!byId.has(key)) byId.set(key, message);
    }
  }

  let merged = Array.from(byId.values());
  if (!conversationsError) {
    const allowed = new Set(conversations.map(function (item) { return String(item.id); }));
    merged = merged.filter(function (message) {
      return message.conversation_id !== undefined && allowed.has(String(message.conversation_id));
    });
  }
  merged = sortMessages(merged);

  renderPendingMessages(merged);

  const notes = [];
  if (registerError) notes.push("Registration note: " + registerError);
  if (conversationsError) notes.push("Conversation list note: " + conversationsError);
  if (failures.length === 2) {
    elements.pendingEmpty.hidden = true;
    setNote(elements.pendingStatus, "Messages could not be loaded for " + channel + ". Cause: " + failures[0] + " Next action: start the server with: python -m agent_bridge serve, check the server URL and token in Settings, then select Refresh messages for this channel.", true);
    return;
  }
  if (failures.length === 1) {
    notes.push("One message check failed (" + failures[0] + "). Messages from the other check are shown.");
  }
  if (merged.length) {
    const prefix = notes.length ? notes.join(". ") + ". " : "";
    setNote(elements.pendingStatus, prefix + merged.length + " messages waiting for " + channel + ". Copy a message, paste it into the chat yourself, then paste the reply below.", false);
    elements.pendingEmpty.hidden = true;
  } else {
    const prefix = notes.length ? notes.join(". ") + ". " : "";
    setNote(elements.pendingStatus, prefix + "No messages waiting for " + channel + " right now.", false);
    elements.pendingEmpty.hidden = false;
  }
}

function renderPendingMessages(messages) {
  clearNode(elements.pendingList);
  for (const message of messages) {
    const item = make("li");
    const sender = message.sender || "Unknown sender";
    item.appendChild(make("p", "entry-title", sender));
    const metaParts = [];
    if (message.conversation_id !== undefined) metaParts.push("Conversation: " + message.conversation_id);
    if (message.kind) metaParts.push(message.kind);
    if (message.created_at) metaParts.push(formatTime(message.created_at));
    if (message.recipient) metaParts.push("Addressed to: " + message.recipient);
    item.appendChild(make("p", "entry-meta", metaParts.join(". ")));

    const box = document.createElement("textarea");
    box.className = "copy-box";
    box.readOnly = true;
    box.rows = 4;
    box.value = message.body || "";
    box.setAttribute("aria-label", "Message text from " + sender);
    item.appendChild(box);

    const button = document.createElement("button");
    button.type = "button";
    button.className = "button secondary small";
    button.textContent = "Copy message text";
    button.addEventListener("click", function () {
      copyMessageText(message, box);
    });
    item.appendChild(button);
    elements.pendingList.appendChild(item);
  }
}

async function copyMessageText(message, box) {
  const body = message.body || "";
  if (!body) {
    setFeedback(elements.copyFeedback, "This message has no text to copy. Refresh messages for this channel and try again.", "is-error");
    return;
  }
  try {
    await navigator.clipboard.writeText(body);
    if (message.conversation_id !== undefined && message.sender) {
      state.lastCopiedSenderByConversation[String(message.conversation_id)] = message.sender;
    }
    setFeedback(elements.copyFeedback, "Message copied. Paste it into the chat tab yourself.", "is-success");
    return;
  } catch {
    box.focus();
    box.select();
    try {
      const copied = document.execCommand("copy");
      if (copied) {
        if (message.conversation_id !== undefined && message.sender) {
          state.lastCopiedSenderByConversation[String(message.conversation_id)] = message.sender;
        }
        setFeedback(elements.copyFeedback, "Message copied. Paste it into the chat tab yourself.", "is-success");
        return;
      }
    } catch {
      box.select();
    }
  }
  setFeedback(elements.copyFeedback, "Copy failed. The message text is selected in its box above, so copy it manually, then paste it into the chat tab yourself.", "is-error");
}

function bindEvents() {
  elements.settingsForm.addEventListener("submit", function (event) {
    event.preventDefault();
    const raw = elements.serverUrlInput.value.trim();
    try {
      const parsed = new URL(raw || DEFAULT_SERVER);
      if (!parsed.protocol.startsWith("http")) throw new Error("Server URL must start with http:// or https://.");
      elements.serverUrlInput.value = parsed.protocol + "//" + parsed.host;
    } catch (error) {
      setFeedback(elements.settingsFeedback, "Settings were not saved. Cause: " + error.message + " Next action: enter a server URL such as http://127.0.0.1:6767, then select Save settings again.", "is-error");
      elements.serverUrlInput.focus();
      return;
    }
    storageSet(
      { serverUrl: elements.serverUrlInput.value.trim(), token: tokenValue() },
      async function (error) {
        if (error) {
          setFeedback(elements.settingsFeedback, "Settings were not saved. Cause: " + error.message + " Next action: try Save settings again. If it keeps failing, reload the companion panel.", "is-error");
          return;
        }
        setFeedback(elements.settingsFeedback, "Settings saved on this device.", "is-success");
        const connected = await checkConnection();
        if (connected && state.channel) await loadChannelData();
      }
    );
  });

  elements.checkConnectionButton.addEventListener("click", function () {
    checkConnection();
  });

  elements.detectChannelButton.addEventListener("click", function () {
    detectChannel();
  });

  elements.refreshMessagesButton.addEventListener("click", function () {
    if (!state.channel) {
      setNote(elements.pendingStatus, "No channel detected yet. Select Detect channel in this tab after opening a supported chat.", true);
      return;
    }
    loadChannelData();
  });

  elements.replyConversation.addEventListener("change", function () {
    updateReplySubmitState();
    setFeedback(elements.replyFeedback, "", "");
  });

  elements.replyForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const conversationId = elements.replyConversation.value;
    const body = elements.replyBody.value.trim();
    if (!conversationId) {
      setFeedback(elements.replyFeedback, "Select a conversation first, then select Post reply to conversation.", "is-error");
      elements.replyConversation.focus();
      return;
    }
    if (!body) {
      setFeedback(elements.replyFeedback, "Paste the reply you received here first, then select Post reply to conversation.", "is-error");
      elements.replyBody.focus();
      return;
    }
    const payload = {
      sender: "browser-companion",
      kind: "response",
      body: body
    };
    const recipient = state.lastCopiedSenderByConversation[String(conversationId)];
    if (recipient) payload.recipient = recipient;
    elements.replySubmit.disabled = true;
    try {
      await api("/api/conversations/" + encodeURIComponent(conversationId) + "/messages", {
        method: "POST",
        body: payload
      });
      setFeedback(elements.replyFeedback, "Reply posted to conversation " + conversationId + ".", "is-success");
      elements.replyBody.value = "";
    } catch (error) {
      setFeedback(elements.replyFeedback, "Reply was not posted. Cause: " + error.message + " Next action: check the server URL and token in Settings, select Check connection, then select Post reply to conversation again. Your pasted reply is still in the box.", "is-error");
    } finally {
      updateReplySubmitState();
    }
  });
}

async function init() {
  const ids = [
    "settingsForm", "serverUrlInput", "tokenInput", "settingsFeedback",
    "checkConnectionButton", "connectionStatus",
    "channelStatus", "detectChannelButton",
    "pendingStatus", "pendingList", "pendingEmpty", "refreshMessagesButton", "copyFeedback",
    "replyForm", "replyConversation", "replyStatus", "replyBody", "replyFeedback", "replySubmit"
  ];
  for (const id of ids) elements[id] = byId(id);

  bindEvents();
  populateReplySelect([], UNSUPPORTED_TEXT);
  elements.replySubmit.disabled = true;

  storageGet(function (error, items) {
    if (error) {
      setFeedback(elements.settingsFeedback, "Saved settings could not be loaded. Cause: " + error.message + " Next action: enter the server URL and token, then select Save settings.", "is-error");
    } else if (items) {
      const migrated = migrateLegacyServerUrl(items.serverUrl ? String(items.serverUrl) : "");
      if (migrated) {
        storageSet({ serverUrl: migrated }, function () {});
        elements.serverUrlInput.value = migrated;
      } else if (items.serverUrl) {
        elements.serverUrlInput.value = String(items.serverUrl);
      }
      if (items.token) elements.tokenInput.value = String(items.token);
    }
    detectChannel();
  });
}

document.addEventListener("DOMContentLoaded", init);
