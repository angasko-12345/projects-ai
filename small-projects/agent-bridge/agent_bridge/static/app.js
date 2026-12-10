"use strict";

const CHANNELS = [
  "shared",
  "consumer:chatgpt",
  "consumer:claude",
  "consumer:gemini",
  "consumer:aistudio",
  "api:openai",
  "api:anthropic",
  "api:gemini"
];

const TASK_ORDER = ["open", "in_progress", "blocked", "done", "cancelled"];
const TASK_TRANSITIONS = {
  open: ["in_progress", "blocked", "cancelled"],
  in_progress: ["blocked", "done", "cancelled"],
  blocked: ["in_progress", "cancelled"],
  done: [],
  cancelled: []
};
const TASK_BUTTON_LABELS = {
  in_progress: "Set to in progress",
  blocked: "Set to blocked",
  done: "Set to done",
  cancelled: "Set to cancelled"
};

const state = {
  conversations: [],
  agents: [],
  sites: [],
  projects: [],
  selectedConversationId: null,
  selectedProjectId: null,
  pollCursors: {},
  taskFilter: "",
  activeTab: "chats",
  rotateTimerId: null,
  rotateArmed: false,
  deleteTimerId: null,
  deleteArmed: false,
  deleteConversationId: null,
  deleteBusy: false,
  pendingApprovalsCount: 0,
  pendingRelayCount: 0,
  approvalsCountKnown: false,
  relayCountKnown: false,
  relayMessages: [],
  relayMode: "pending_approval",
  remoteSettings: { enabled: false, tunnel_host: null, auto_approve: false },
  tunnel: { state: "off", url: "", tunnel_host: null, error: null, verified: false },
  tunnelBusy: false,
  conversationSearchQuery: "",
  threadMessages: [],
  hubAutoTitle: "",
  hubBusy: false,
  compatApprovalId: null,
  compatBusy: false,
  launchApprovalId: null,
  launchSessionId: null,
  launchBusy: false,
  loaderSeq: {},
  tabLoadInFlight: false,
  tabLoadDirty: false,
  composerDrafts: {},
  identitySaveFailed: false,
  pairingCodeTimerId: null,
  tokenRemaskTimerId: null,
  newConversationBusy: false,
  registerAgentBusy: false,
  createTaskBusy: false,
  addContextBusy: false,
  apiSendBusy: false
};

const ROUTING_OPTIONS = [
  { value: "round_robin", label: "Take turns (round-robin)" },
  { value: "mention", label: "Hub: replies go to the first chat" },
  { value: "judge", label: "Everyone replies, judge combines" }
];

const ROLE_OPTIONS = [
  { value: "", label: "None" },
  { value: "architect", label: "Architect" },
  { value: "critic", label: "Critic" },
  { value: "coder", label: "Coder" },
  { value: "fact_checker", label: "Fact-Checker" },
  { value: "judge", label: "Judge" }
];

const COMPAT_AGENTS = [
  { value: "opencode", label: "OpenCode" },
  { value: "codex", label: "Codex" },
  { value: "agy", label: "Antigravity CLI" },
  { value: "claude", label: "Claude Code" },
  { value: "gemini", label: "Gemini CLI" },
  { value: "cursor", label: "Cursor" },
  { value: "windsurf", label: "Windsurf" },
  { value: "cline", label: "Cline" },
  { value: "roo", label: "Roo Code" },
  { value: "kilo", label: "Kilo Code" },
  { value: "goose", label: "Goose", note: "Manual setup only" },
  { value: "copilot-cli", label: "Copilot CLI", note: "Manual setup only" },
  { value: "copilot-vscode", label: "Copilot (VS Code)" },
  { value: "antigravity-ide", label: "Antigravity IDE" }
];

const LAUNCH_AGENT_LABELS = {
  codex: "Codex",
  opencode: "OpenCode"
};

function compatAgentLabel(value) {
  const key = String(value || "");
  for (const agent of COMPAT_AGENTS) {
    if (agent.value === key) return agent.label;
  }
  return LAUNCH_AGENT_LABELS[key] || key;
}

function shortId(value) {
  const text = String(value === undefined || value === null ? "" : value);
  return text.length > 8 ? text.slice(0, 8) : text;
}

const CHANNEL_LABELS = {
  "shared": "Shared",
  "consumer:chatgpt": "ChatGPT page",
  "consumer:claude": "Claude page",
  "consumer:gemini": "Gemini page",
  "consumer:aistudio": "AI Studio page",
  "consumer:grok": "Grok page",
  "consumer:perplexity": "Perplexity page",
  "consumer:deepseek": "DeepSeek page",
  "consumer:mistral": "Mistral page",
  "consumer:copilot": "Copilot page",
  "consumer:qwen": "Qwen page",
  "consumer:huggingchat": "HuggingChat page",
  "api:openai": "OpenAI",
  "api:anthropic": "Anthropic",
  "api:gemini": "Gemini"
};

function friendlyChannel(channel) {
  const key = String(channel || "");
  return CHANNEL_LABELS[key] || key;
}

function buildAgentLabelMap() {
  const labels = new Map();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  for (const agent of agents) {
    const label = agent.display_label ? String(agent.display_label) : (agent.name ? String(agent.name) : "");
    const tabId = agent.participant_id ? String(agent.participant_id) : "";
    if (tabId && label && !labels.has(tabId)) labels.set(tabId, label);
    if (agent.name && label && !labels.has(String(agent.name))) labels.set(String(agent.name), label);
  }
  return labels;
}

function friendlySender(name, labelMap) {
  const raw = String(name || "").trim();
  if (!raw) return "Unknown sender";
  if (raw === "user" || raw === identity()) return "You";
  const labelsByTab = labelMap instanceof Map ? labelMap : buildAgentLabelMap();
  if (labelsByTab.has(raw)) return labelsByTab.get(raw);
  const labeled = {
    "consumer:chatgpt": "ChatGPT",
    "consumer:claude": "Claude",
    "consumer:gemini": "Gemini",
    "consumer:aistudio": "AI Studio",
    "api:openai": "OpenAI",
    "api:anthropic": "Anthropic",
    "api:gemini": "Gemini"
  };
  return labeled[raw] || raw;
}

function participantLabel(participant, labelMap) {
  if (!participant) return "";
  if (typeof participant === "string") {
    const fromMap = labelMap instanceof Map && labelMap.has(participant) ? labelMap.get(participant) : "";
    return fromMap || participant;
  }
  if (participant.display_label) return String(participant.display_label);
  const tabId = participant.participant_id ? String(participant.participant_id) : "";
  if (tabId && labelMap instanceof Map && labelMap.has(tabId)) return labelMap.get(tabId);
  if (participant.name) return String(participant.name);
  if (participant.kind === "coding" || participant.kind === "api") return "Helper";
  if (participant.kind === "browser") return "Chat tab";
  return "";
}

function conversationPairText(conversation, labelMap) {
  if (!conversation || !Array.isArray(conversation.participants) || conversation.participants.length !== 2) return "";
  const first = participantLabel(conversation.participants[0], labelMap);
  const second = participantLabel(conversation.participants[1], labelMap);
  if (!first || !second) return "";
  return first + " <-> " + second;
}

function renderParticipantPills(conversation, fallbackLabels, labelMap) {
  if (!elements.participantList) return;
  const labelsByTab = labelMap instanceof Map ? labelMap : buildAgentLabelMap();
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
  clearNode(elements.participantList);
  for (const text of unique) {
    elements.participantList.appendChild(make("span", "participant", text));
  }
  elements.participantList.hidden = unique.length === 0;
}

function setDot(node, kind) {
  if (!node) return;
  node.className = "dot dot-" + kind;
}

function updateTunnelPill() {
  const tunnelState = state.tunnel.state || "off";
  const host = state.tunnel.tunnel_host || state.remoteSettings.tunnel_host || "";
  const url = tunnelMcpUrl({ url: state.tunnel.url, tunnel_host: host });
  let text = "Tunnel not set";
  let dot = "amber";
  if (tunnelState === "running" && url) {
    text = "Gemini URL ready";
    dot = "green";
  } else if (tunnelState === "running") {
    text = "Tunnel starting";
    dot = "amber";
  } else if (tunnelState === "starting") {
    text = "Tunnel starting";
    dot = "amber";
  } else if (tunnelState === "failed") {
    text = "Tunnel failed";
    dot = "red";
  } else if (host) {
    text = "Gemini URL saved";
    dot = "amber";
  }
  if (elements.tunnelPillText) elements.tunnelPillText.textContent = text;
  setDot(elements.tunnelPillDot, dot);
  if (elements.copyGeminiHeaderButton) {
    elements.copyGeminiHeaderButton.hidden = !url;
  }
}

const TAB_IDS = ["chats", "waiting", "connections", "tasks"];
const TAB_STORAGE_KEY = "agentBridgeActiveTab";

const elements = {};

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

function identity() {
  const value = elements.identityInput.value.trim();
  return value || "user";
}

function idValue(value) {
  if (value === "") return value;
  if (/^\d+$/.test(String(value))) return Number(value);
  return value;
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString();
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
  node.classList.remove("is-approval");
  if (kind) node.classList.add(kind);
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
  const timeoutMs = settings.timeoutMs !== undefined ? settings.timeoutMs : 20000;
  let controller = null;
  let timer = null;
  if (typeof AbortController !== "undefined" && timeoutMs > 0) {
    controller = new AbortController();
    timer = setTimeout(function () {
      try { controller.abort(); } catch { /* already settled */ }
    }, timeoutMs);
  }
  let response;
  try {
    response = await fetch(path, {
      method: settings.method || "GET",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      signal: controller ? controller.signal : undefined,
      body: settings.body === undefined ? undefined : JSON.stringify(settings.body)
    });
  } finally {
    if (timer) clearTimeout(timer);
  }
  const data = await parseJson(response);
  if (!response.ok) {
    throw new Error(data.error || "Request failed with status " + response.status + ".");
  }
  return data;
}

function captureFocusKey(container) {
  const active = document.activeElement;
  if (active && container.contains(active) && active.dataset && active.dataset.focusKey) {
    return active.dataset.focusKey;
  }
  return "";
}

function restoreFocusKey(container, key) {
  if (!key) return;
  const target = container.querySelector("[data-focus-key]");
  const nodes = container.querySelectorAll("[data-focus-key]");
  for (const node of nodes) {
    if (node.dataset.focusKey === key) {
      node.focus();
      return;
    }
  }
  void target;
}

function nextLoaderSeq(name) {
  if (!state.loaderSeq) state.loaderSeq = {};
  state.loaderSeq[name] = (state.loaderSeq[name] || 0) + 1;
  return state.loaderSeq[name];
}

function loaderIsCurrent(name, seq) {
  return Boolean(state.loaderSeq) && state.loaderSeq[name] === seq;
}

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

function rebuildSelect(select, options, keepValue) {
  if (!select) return;
  if (typeof document !== "undefined" && document.activeElement === select) return;
  const previous = keepValue ? select.value : "";
  clearNode(select);
  for (const option of options) {
    const node = make("option", "", option.label);
    node.value = String(option.value);
    select.appendChild(node);
  }
  if (previous && Array.from(select.options).some(function (item) { return item.value === previous; })) {
    select.value = previous;
  }
}

async function copyText(text, feedbackNode, successText, fallbackField) {
  if (!text) {
    setFeedback(feedbackNode, "Nothing to copy yet. Load the value first, then try again.", "is-error");
    return false;
  }
  try {
    await navigator.clipboard.writeText(text);
    setFeedback(feedbackNode, successText, "is-success");
    return true;
  } catch {
    if (fallbackField) {
      fallbackField.select();
      try {
        const copied = document.execCommand("copy");
        if (copied) {
          setFeedback(feedbackNode, successText, "is-success");
          return true;
        }
      } catch {
        fallbackField.select();
      }
    }
    setFeedback(feedbackNode, "Copy failed. The value is selected in its field, so copy it manually and paste it where it is needed.", "is-error");
    return false;
  }
}

function updateWaitingBadge() {
  if (!elements.approvalsBadge) return;
  const waitingTab = byId("tab-waiting");
  if (!state.approvalsCountKnown || !state.relayCountKnown) {
    elements.approvalsBadge.textContent = "0";
    elements.approvalsBadge.hidden = true;
    if (waitingTab) waitingTab.setAttribute("aria-label", "Waiting on You, pending count unavailable");
    return;
  }
  const total = state.pendingApprovalsCount + state.pendingRelayCount;
  elements.approvalsBadge.textContent = String(total);
  elements.approvalsBadge.hidden = total === 0;
  if (waitingTab) {
    waitingTab.setAttribute("aria-label", total === 1 ? "Waiting on You, 1 item waiting" : "Waiting on You, " + total + " items waiting");
  }
}

function updateApprovalsBadge(count) {
  state.pendingApprovalsCount = Number(count) || 0;
  state.approvalsCountKnown = true;
  updateWaitingBadge();
}

function updateRelayBadge(count) {
  state.pendingRelayCount = Number(count) || 0;
  state.relayCountKnown = true;
  updateWaitingBadge();
}

function setApprovalBadgeUnavailable() {
  state.approvalsCountKnown = false;
  updateWaitingBadge();
}

function setRelayBadgeUnavailable() {
  state.relayCountKnown = false;
  updateWaitingBadge();
}

async function loadApprovalBadge() {
  const seq = nextLoaderSeq("approvalBadge");
  const results = await Promise.allSettled([
    api("/api/approvals?status=pending"),
    api("/api/relay/pending")
  ]);
  if (!loaderIsCurrent("approvalBadge", seq)) return;
  if (results[0].status === "fulfilled") {
    const approvals = Array.isArray(results[0].value.approvals) ? results[0].value.approvals : [];
    state.pendingApprovalsCount = approvals.length;
    state.approvalsCountKnown = true;
  } else {
    state.approvalsCountKnown = false;
  }
  if (results[1].status === "fulfilled") {
    const messages = Array.isArray(results[1].value.messages) ? results[1].value.messages : [];
    state.pendingRelayCount = messages.length;
    state.relayCountKnown = true;
  } else {
    state.relayCountKnown = false;
  }
  updateWaitingBadge();
}

async function loadTabData(tab, quiet) {
  if (state.tabLoadInFlight) {
    state.tabLoadDirty = true;
    return;
  }
  state.tabLoadInFlight = true;
  try {
    let nextTab = tab;
    do {
      state.tabLoadDirty = false;
      await loadTabDataOnce(nextTab, quiet);
      nextTab = state.activeTab || nextTab;
    } while (state.tabLoadDirty);
  } finally {
    state.tabLoadInFlight = false;
  }
}

async function loadTabDataOnce(tab, quiet) {
  if (tab === "waiting") {
    await Promise.allSettled([
      loadApprovals({ quiet: quiet }),
      loadRelayPending({ quiet: quiet }),
      loadRelaySettings()
    ]);
    return;
  }
  if (tab === "connections") {
    await loadAgents({ quiet: quiet });
    await loadSites({ quiet: quiet });
    return;
  }
  if (tab === "tasks") {
    await Promise.allSettled([
      loadTasks({ quiet: quiet }),
      loadProjects({ quiet: quiet })
    ]);
    if (elements.contextProject && (elements.contextProject.value || state.selectedProjectId)) {
      await loadContext({ quiet: quiet });
    }
    return;
  }
  await loadConversations({ quiet: quiet });
  if (selectedConversation()) await loadThread({ quiet: quiet });
}

function activateTab(tab, options) {
  const settings = options || {};
  const nextTab = TAB_IDS.includes(tab) ? tab : "chats";
  state.activeTab = nextTab;
  try {
    localStorage.setItem(TAB_STORAGE_KEY, nextTab);
  } catch {
    void 0;
  }
  for (const id of TAB_IDS) {
    const button = byId("tab-" + id);
    const panel = byId("panel-" + id);
    const selected = id === nextTab;
    if (button) {
      button.setAttribute("aria-selected", selected ? "true" : "false");
      button.tabIndex = selected ? 0 : -1;
    }
    if (panel) panel.hidden = !selected;
  }
  if (elements.skipLink) elements.skipLink.setAttribute("href", "#panel-" + nextTab);
  if (settings.focusTab) {
    const button = byId("tab-" + nextTab);
    if (button) button.focus();
  }
  if (settings.load !== false) {
    loadTabData(nextTab, true);
    if (nextTab === "connections") {
      loadRemoteSettings();
      loadTunnelStatus();
    }
  }
}

function handleTabKeydown(event) {
  const keys = ["ArrowRight", "ArrowLeft", "Home", "End"];
  if (!keys.includes(event.key)) return;
  const target = event.target && event.target.closest ? event.target.closest('[role="tab"]') : null;
  const focusedId = target && target.id ? target.id.replace("tab-", "") : state.activeTab;
  let index = TAB_IDS.indexOf(focusedId);
  if (index < 0) index = TAB_IDS.indexOf(state.activeTab);
  let nextIndex = index;
  if (event.key === "ArrowRight") nextIndex = (index + 1) % TAB_IDS.length;
  if (event.key === "ArrowLeft") nextIndex = (index - 1 + TAB_IDS.length) % TAB_IDS.length;
  if (event.key === "Home") nextIndex = 0;
  if (event.key === "End") nextIndex = TAB_IDS.length - 1;
  event.preventDefault();
  activateTab(TAB_IDS[nextIndex], { focusTab: true, load: true });
}

async function checkHealth() {
  elements.connectionState.textContent = "Checking";
  elements.connectionState.className = "pill-value";
  setDot(elements.serverPillDot, "gray");
  elements.connectionService.textContent = "";
  try {
    const data = await api("/api/health");
    elements.connectionState.textContent = "Running";
    setDot(elements.serverPillDot, "green");
    elements.connectionService.textContent = data.service ? "Service: " + data.service : "";
    if (state.identitySaveFailed) {
      elements.connectionService.textContent += " Identity could not be saved in this browser. Messages will still use the value shown.";
    }
    return true;
  } catch (error) {
    elements.connectionState.textContent = "Offline";
    setDot(elements.serverPillDot, "red");
    elements.connectionService.textContent = "Cause: " + error.message + " Next action: start the server with python -m agent_bridge serve, then select Retry.";
    if (state.identitySaveFailed) {
      elements.connectionService.textContent += " Identity could not be saved in this browser. Messages will still use the value shown.";
    }
    return false;
  }
}

function renderConnectionServiceNote() {
  return elements.connectionService.textContent;
}

async function loadAgents(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("agents");
  if (!quiet) setNote(elements.agentsStatus, "Loading agents.", false);
  try {
    const data = await api("/api/agents");
    if (!loaderIsCurrent("agents", seq)) return;
    state.agents = Array.isArray(data.agents) ? data.agents : [];
    renderAgents();
    populateAgentSelects();
    if (!quiet || elements.agentsStatus.classList.contains("is-error")) {
      setNote(elements.agentsStatus, state.agents.length + " agents loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("agents", seq)) return;
    setNote(elements.agentsStatus, "Agents could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
  }
}

function renderSites() {
  if (!elements.siteList) return;
  clearNode(elements.siteList);
  if (elements.sitesEmpty) elements.sitesEmpty.hidden = state.sites.length !== 0;
  for (const site of state.sites) {
    const item = make("li");
    const top = make("div", "site-row-top");
    const title = make("p", "entry-title", site.display_name || site.host || "Web chat");
    const pill = make("span", site.verified ? "pill site-pill-ok" : "pill", site.verified ? "Checked" : "Try Click-to-Teach");
    top.appendChild(title);
    top.appendChild(pill);
    item.appendChild(top);
    const metaParts = [];
    if (site.host) metaParts.push(String(site.host));
    if (site.channel) metaParts.push(friendlyChannel(site.channel));
    if (metaParts.length) item.appendChild(make("p", "entry-meta", metaParts.join(". ")));
    elements.siteList.appendChild(item);
  }
}

async function loadSites(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("sites");
  if (!quiet && elements.sitesStatus) setNote(elements.sitesStatus, "Loading web chats.", false);
  try {
    const data = await api("/api/sites");
    if (!loaderIsCurrent("sites", seq)) return;
    state.sites = Array.isArray(data.sites) ? data.sites : [];
    renderSites();
    if (elements.sitesStatus && (!quiet || elements.sitesStatus.classList.contains("is-error"))) {
      setNote(elements.sitesStatus, state.sites.length + " web chats loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("sites", seq)) return;
    if (elements.sitesStatus) {
      setNote(elements.sitesStatus, "Web chats could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Connections tab or reload the page.", true);
    }
  }
}

function renderAgents() {
  clearNode(elements.agentList);
  elements.agentsEmpty.hidden = state.agents.length !== 0;
  const reported = state.agents.filter(function (agent) { return typeof agent.online === "boolean"; });
  const onlineCount = reported.length
    ? reported.filter(function (agent) { return agent.online; }).length
    : state.agents.length;
  if (elements.agentsCount) elements.agentsCount.textContent = String(onlineCount);
  setDot(elements.agentsPillDot, onlineCount > 0 ? "green" : "gray");
  const agentsPill = elements.agentsPill || byId("agentsPill");
  if (agentsPill) {
    const names = [];
    for (const agent of state.agents) {
      const label = participantLabel(agent, buildAgentLabelMap());
      if (label && !names.includes(label)) names.push(label);
    }
    if (names.length) agentsPill.title = "Connected tabs and agents: " + names.join(", ");
    else agentsPill.removeAttribute("title");
  }
  for (const agent of state.agents) {
    const item = make("li");
    const title = make("p", "entry-title", agent.display_label || agent.name || "Unnamed agent");
    const metaParts = [];
    if (agent.kind) metaParts.push("Kind: " + agent.kind);
    if (Array.isArray(agent.capabilities) && agent.capabilities.length) {
      metaParts.push("Capabilities: " + agent.capabilities.join(", "));
    }
    if (agent.last_seen_at) metaParts.push("Last seen: " + formatTime(agent.last_seen_at));
    const meta = make("p", "entry-meta", metaParts.join(". "));
    item.appendChild(title);
    if (typeof agent.online === "boolean") {
      const stateLine = make("p", "entry-meta");
      const dot = make("span", "status-dot" + (agent.online ? " is-online" : ""));
      dot.setAttribute("aria-hidden", "true");
      stateLine.appendChild(dot);
      stateLine.appendChild(document.createTextNode(agent.online ? "Online" : "Offline"));
      item.appendChild(stateLine);
    } else if (agent.last_seen_at) {
      item.appendChild(make("p", "entry-meta", "Online state was not reported by the server. Last seen is shown above."));
    }
    if (meta.textContent) item.appendChild(meta);
    elements.agentList.appendChild(item);
  }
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

function populateAgentSelects() {
  const recipientSelect = elements.composeRecipient;
  const previousRecipient = recipientSelect.value;
  clearNode(recipientSelect);
  const noRecipient = make("option", "", "No recipient");
  noRecipient.value = "";
  recipientSelect.appendChild(noRecipient);
  if (state.agents.length) {
    const group = document.createElement("optgroup");
    group.label = "Agents";
    for (const agent of state.agents) {
      const option = make("option", "", agent.display_label || agent.name || String(agent.id || ""));
      option.value = String(agent.name || "");
      group.appendChild(option);
    }
    recipientSelect.appendChild(group);
  }
  const channelGroup = document.createElement("optgroup");
  channelGroup.label = "Channels";
  for (const channel of CHANNELS) {
    const option = make("option", "", channel);
    option.value = channel;
    channelGroup.appendChild(option);
  }
  recipientSelect.appendChild(channelGroup);
  if (previousRecipient && Array.from(recipientSelect.options).some(function (item) { return item.value === previousRecipient; })) {
    recipientSelect.value = previousRecipient;
  }

  rebuildSelect(elements.pollAgent, state.agents.map(function (agent) {
    return { value: agent.name || "", label: agent.name || "Unnamed agent" };
  }), true);
  if (!state.agents.length) {
    rebuildSelect(elements.pollAgent, [{ value: "", label: "No agents registered" }], false);
  }

  populatePairSelects();
  renderHubParticipants();
  if (selectedConversation()) renderRoutingControls(selectedConversation());

  clearNode(elements.agentNameList);
  for (const agent of state.agents) {
    if (!agent.name) continue;
    const option = document.createElement("option");
    option.value = agent.name;
    elements.agentNameList.appendChild(option);
  }
}

function populateProjectSelects() {
  rebuildSelect(elements.newConvProject, [
    { value: "", label: "No project" }
  ].concat(state.projects.map(function (project) {
    return { value: project.id, label: project.name || ("Project " + project.id) };
  })), true);

  rebuildSelect(elements.taskProject, [
    { value: "", label: "No project" }
  ].concat(state.projects.map(function (project) {
    return { value: project.id, label: project.name || ("Project " + project.id) };
  })), true);

  const contextOptions = state.projects.length
    ? [{ value: "", label: "Select a project" }].concat(state.projects.map(function (project) {
        return { value: project.id, label: project.name || ("Project " + project.id) };
      }))
    : [{ value: "", label: "No projects yet" }];
  if (state.selectedProjectId !== null && state.selectedProjectId !== undefined && state.selectedProjectId !== "") {
    const found = state.projects.some(function (project) { return String(project.id) === String(state.selectedProjectId); });
    if (!found) state.selectedProjectId = null;
  }
  rebuildSelect(elements.contextProject, contextOptions, false);
  if (state.selectedProjectId !== null && state.selectedProjectId !== "") {
    elements.contextProject.value = String(state.selectedProjectId);
  }
}

async function loadProjects(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("projects");
  if (!quiet) setNote(elements.projectsStatus, "Loading projects.", false);
  try {
    const data = await api("/api/projects");
    if (!loaderIsCurrent("projects", seq)) return;
    state.projects = Array.isArray(data.projects) ? data.projects : [];
    if (!state.selectedProjectId && state.projects.length && !quiet) {
      state.selectedProjectId = state.projects[0].id;
    }
    populateProjectSelects();
    if (!quiet || elements.projectsStatus.classList.contains("is-error")) {
      setNote(elements.projectsStatus, state.projects.length ? state.projects.length + " projects loaded." : "No projects yet. Create one below, then select it for context entries.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("projects", seq)) return;
    setNote(elements.projectsStatus, "Projects could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
  }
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

function showFeedback(node, text, kind) {
  if (node) node.hidden = false;
  setFeedback(node, text, kind);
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

async function loadTasks(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("tasks");
  if (!quiet) setNote(elements.tasksStatus, "Loading tasks.", false);
  const focusKey = captureFocusKey(elements.taskList);
  try {
    const query = state.taskFilter ? "?status=" + encodeURIComponent(state.taskFilter) : "";
    const data = await api("/api/tasks" + query);
    if (!loaderIsCurrent("tasks", seq)) return;
    const tasks = Array.isArray(data.tasks) ? data.tasks : [];
    renderTasks(tasks);
    restoreFocusKey(elements.taskList, focusKey);
    if (!quiet || elements.tasksStatus.classList.contains("is-error")) {
      setNote(elements.tasksStatus, tasks.length + " tasks loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("tasks", seq)) return;
    setNote(elements.tasksStatus, "Tasks could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
  }
}

function renderTasks(tasks) {
  clearNode(elements.taskList);
  elements.tasksEmpty.hidden = tasks.length !== 0;
  const groups = new Map();
  for (const task of tasks) {
    const key = task.status || "open";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(task);
  }
  const groupKeys = [];
  for (const key of TASK_ORDER) {
    if (groups.has(key)) groupKeys.push(key);
  }
  for (const key of groups.keys()) {
    if (!groupKeys.includes(key)) groupKeys.push(key);
  }
  for (const key of groupKeys) {
    if (!state.taskFilter) {
      const heading = make("h3", "task-group-heading", key);
      elements.taskList.appendChild(heading);
    }
    const list = make("ul", "simple-list");
    for (const task of groups.get(key)) {
      list.appendChild(renderTask(task));
    }
    elements.taskList.appendChild(list);
  }
}

function renderTask(task) {
  const item = make("li");
  item.appendChild(make("p", "entry-title", task.title || ("Task " + task.id)));
  const metaParts = [];
  metaParts.push("Status: " + (task.status || "open"));
  metaParts.push(task.assigned_to ? "Assignee: " + task.assigned_to : "Assignee: unassigned");
  if (task.priority !== undefined && task.priority !== null && task.priority !== "") metaParts.push("Priority: " + task.priority);
  if (task.required_capability) metaParts.push("Required capability: " + task.required_capability);
  if (task.created_at) metaParts.push("Created: " + formatTime(task.created_at));
  if (task.updated_at) metaParts.push("Updated: " + formatTime(task.updated_at));
  item.appendChild(make("p", "entry-meta", metaParts.join(". ")));
  if (task.body) item.appendChild(make("p", "entry-body", task.body));
  const nextStates = TASK_TRANSITIONS[task.status] || [];
  if (nextStates.length) {
    const row = make("div", "button-row");
    for (const next of nextStates) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button secondary small";
      button.dataset.focusKey = "task-" + task.id + "-" + next;
      button.textContent = TASK_BUTTON_LABELS[next] || ("Set to " + next);
      button.addEventListener("click", function () {
        setTaskStatus(task.id, next, button);
      });
      row.appendChild(button);
    }
    item.appendChild(row);
  }
  return item;
}

async function setTaskStatus(taskId, status, button) {
  const original = button.textContent;
  const rowButtons = button.parentElement && button.parentElement.querySelectorAll
    ? Array.from(button.parentElement.querySelectorAll("button"))
    : [button];
  const buttons = rowButtons.length ? rowButtons : [button];
  for (const item of buttons) item.disabled = true;
  button.textContent = "Updating status";
  try {
    await api("/api/tasks/" + encodeURIComponent(taskId) + "/status", {
      method: "POST",
      body: { status: status, actor: identity() }
    });
    setNote(elements.tasksStatus, "Task " + taskId + " set to " + status + ".", false);
    await loadTasks({ quiet: true });
  } catch (error) {
    for (const item of buttons) item.disabled = false;
    button.textContent = original;
    setNote(elements.tasksStatus, "Status change failed. Cause: " + error.message + " Next action: check the server connection, then try the status button again.", true);
  }
}

function renderCompatAgents() {
  if (!elements.compatAgentList) return;
  const previouslyChecked = new Set();
  const existing = elements.compatAgentList.querySelectorAll("input.compat-agent-check");
  for (const input of existing) {
    if (input.checked) previouslyChecked.add(String(input.value || ""));
  }
  clearNode(elements.compatAgentList);
  for (const agent of COMPAT_AGENTS) {
    const row = make("label", "compat-row");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.className = "compat-agent-check";
    input.value = agent.value;
    input.checked = previouslyChecked.has(agent.value);
    input.setAttribute("aria-label", agent.label);
    row.appendChild(input);
    row.appendChild(make("span", "", agent.label));
    if (agent.note) row.appendChild(make("span", "compat-note", agent.note));
    elements.compatAgentList.appendChild(row);
  }
}

function updateCompatScope() {
  const isProject = elements.compatScope && elements.compatScope.value === "project";
  if (elements.compatProjectField) elements.compatProjectField.hidden = !isProject;
  if (elements.compatProject) elements.compatProject.hidden = !isProject;
}

function checkedCompatAgents() {
  if (!elements.compatAgentList) return [];
  const inputs = elements.compatAgentList.querySelectorAll("input.compat-agent-check");
  const picked = [];
  for (const input of inputs) {
    if (input.checked && input.value) picked.push(String(input.value));
  }
  return picked;
}

function setCompatDecisionVisible(visible) {
  if (elements.compatApproveButton) elements.compatApproveButton.hidden = !visible;
  if (elements.compatRejectButton) elements.compatRejectButton.hidden = !visible;
}

function renderCompatResults(results) {
  if (!elements.compatResults) return;
  clearNode(elements.compatResults);
  const list = Array.isArray(results) ? results : [];
  elements.compatResults.hidden = list.length === 0;
  for (const result of list) {
    const label = compatAgentLabel(result && result.agent ? result.agent : "");
    let text;
    if (!result || !result.ok) {
      const detail = result && result.error ? String(result.error) : "there was a problem on this machine";
      text = label + " - failed: " + detail;
    } else if (result.already_current) {
      text = label + " - already up to date";
    } else if (result.backup_path) {
      text = label + " - connected (backup saved)";
    } else {
      text = label + " - connected";
    }
    const item = make("li");
    item.appendChild(make("p", "entry-body", text));
    elements.compatResults.appendChild(item);
  }
}

async function submitCompatBatch() {
  if (state.compatBusy) return;
  if (!elements.compatFeedback) return;
  const agents = checkedCompatAgents();
  if (!agents.length) {
    showFeedback(elements.compatFeedback, "Pick at least one agent first, then select Connect selected agents again.", "is-error");
    return;
  }
  const scope = elements.compatScope && elements.compatScope.value === "project" ? "project" : "user";
  const project = elements.compatProject ? elements.compatProject.value.trim() : "";
  if (scope === "project" && !project) {
    showFeedback(elements.compatFeedback, "Type the project folder on this machine first, then select Connect selected agents again.", "is-error");
    if (elements.compatProject) elements.compatProject.focus();
    return;
  }
  const body = { agents: agents, scope: scope };
  if (scope === "project") body.project = project;
  state.compatBusy = true;
  if (elements.compatBatchButton) elements.compatBatchButton.disabled = true;
  setCompatDecisionVisible(false);
  state.compatApprovalId = null;
  if (elements.compatResults) {
    clearNode(elements.compatResults);
    elements.compatResults.hidden = true;
  }
  setFeedback(elements.compatFeedback, "", "");
  try {
    const data = await api("/api/compat/batch", { method: "POST", body: body });
    const approval = data && data.approval ? data.approval : data;
    const approvalId = approval && approval.id !== undefined ? approval.id : null;
    if (approvalId === null || approvalId === "") throw new Error("The reply did not include an approval number.");
    state.compatApprovalId = approvalId;
    setCompatDecisionVisible(true);
    showFeedback(elements.compatFeedback, "Approval created (#" + approvalId + "). Approve it in Waiting on You, then it connects automatically.", "is-approval");
    await loadApprovalBadge();
  } catch (error) {
    showFeedback(elements.compatFeedback, "Agents were not connected. Cause: " + error.message + " Next action: check the server connection in the header, then select Connect selected agents again.", "is-error");
  } finally {
    state.compatBusy = false;
    if (elements.compatBatchButton) elements.compatBatchButton.disabled = false;
  }
}

async function decideCompatBatch(decision) {
  if (state.compatBusy) return;
  if (!elements.compatFeedback) return;
  const approvalId = state.compatApprovalId;
  if (approvalId === null || approvalId === undefined || approvalId === "") {
    showFeedback(elements.compatFeedback, "No connection request is waiting here. Select Connect selected agents first, then approve or reject it.", "is-error");
    return;
  }
  state.compatBusy = true;
  if (elements.compatBatchButton) elements.compatBatchButton.disabled = true;
  if (elements.compatApproveButton) elements.compatApproveButton.disabled = true;
  if (elements.compatRejectButton) elements.compatRejectButton.disabled = true;
  try {
    const data = await api("/api/compat/batch/decide", {
      method: "POST",
      body: { approval_id: approvalId, decision: decision }
    });
    state.compatApprovalId = null;
    setCompatDecisionVisible(false);
    if (decision === "reject") {
      if (elements.compatResults) {
        clearNode(elements.compatResults);
        elements.compatResults.hidden = true;
      }
      showFeedback(elements.compatFeedback, "Connection request rejected. Nothing was connected. Pick agents again, then select Connect selected agents if you want to try again.", "is-approval");
    } else {
      const results = data && Array.isArray(data.results) ? data.results : [];
      renderCompatResults(results);
      if (results.length) {
        showFeedback(elements.compatFeedback, "Connecting finished. See the result for each agent below.", "is-success");
      } else {
        showFeedback(elements.compatFeedback, "Approval recorded, but no agent results came back. Next action: open Waiting on You to check, or select Connect selected agents to try again.", "is-approval");
      }
    }
    await loadApprovalBadge();
  } catch (error) {
    showFeedback(elements.compatFeedback, "The connection decision was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then select Approve or Reject again, or decide in Waiting on You.", "is-error");
  } finally {
    state.compatBusy = false;
    if (elements.compatBatchButton) elements.compatBatchButton.disabled = false;
    if (elements.compatApproveButton) elements.compatApproveButton.disabled = false;
    if (elements.compatRejectButton) elements.compatRejectButton.disabled = false;
  }
}

function updateLaunchControls() {
  if (!elements.launchAgentButton) return;
  const hasConversation = Boolean(selectedConversation());
  elements.launchAgentButton.disabled = !hasConversation || Boolean(state.launchBusy);
}

function setLaunchDecisionVisible(visible) {
  if (elements.launchApproveButton) elements.launchApproveButton.hidden = !visible;
  if (elements.launchRejectButton) elements.launchRejectButton.hidden = !visible;
}

function showLaunchSession(session) {
  const sessionId = session && session.session_id !== undefined ? session.session_id : null;
  if (sessionId === null || sessionId === "") return false;
  state.launchSessionId = sessionId;
  state.launchApprovalId = null;
  setLaunchDecisionVisible(false);
  if (elements.launchStopButton) {
    elements.launchStopButton.hidden = false;
    elements.launchStopButton.disabled = false;
  }
  if (elements.launchFeedback) {
    showFeedback(elements.launchFeedback, "Agent session running (id " + shortId(sessionId) + ")", "is-success");
  }
  return true;
}

async function proposeLaunch() {
  if (state.launchBusy) return;
  if (!elements.launchFeedback) return;
  const conversation = selectedConversation();
  if (!conversation) {
    showFeedback(elements.launchFeedback, "Select a conversation first, then select Launch agent session again.", "is-error");
    updateLaunchControls();
    return;
  }
  const agent = elements.launchAgentSelect ? String(elements.launchAgentSelect.value || "codex") : "codex";
  const projectDir = elements.launchProjectInput ? elements.launchProjectInput.value.trim() : "";
  state.launchBusy = true;
  updateLaunchControls();
  setLaunchDecisionVisible(false);
  if (elements.launchStopButton) elements.launchStopButton.hidden = true;
  state.launchApprovalId = null;
  setFeedback(elements.launchFeedback, "", "");
  try {
    const data = await api("/api/launch", {
      method: "POST",
      body: { agent: agent, project_dir: projectDir, conversation_id: conversation.id }
    });
    const approval = data && data.approval ? data.approval : data;
    const approvalId = approval && approval.id !== undefined ? approval.id : null;
    if (approvalId === null || approvalId === "") throw new Error("The reply did not include an approval number.");
    state.launchApprovalId = approvalId;
    setLaunchDecisionVisible(true);
    showFeedback(elements.launchFeedback, "Approval created (#" + approvalId + "). Approve it here, or in Waiting on You, to start the agent session.", "is-approval");
    await loadApprovalBadge();
  } catch (error) {
    showFeedback(elements.launchFeedback, "Agent session was not started. Cause: " + error.message + " Next action: check the server connection in the header and that the project folder is on this machine, then select Launch agent session again.", "is-error");
  } finally {
    state.launchBusy = false;
    updateLaunchControls();
  }
}

async function decideLaunch(decision) {
  if (state.launchBusy) return;
  if (!elements.launchFeedback) return;
  const approvalId = state.launchApprovalId;
  if (approvalId === null || approvalId === undefined || approvalId === "") {
    showFeedback(elements.launchFeedback, "No launch request is waiting here. Select a conversation, then select Launch agent session first.", "is-error");
    return;
  }
  state.launchBusy = true;
  updateLaunchControls();
  if (elements.launchApproveButton) elements.launchApproveButton.disabled = true;
  if (elements.launchRejectButton) elements.launchRejectButton.disabled = true;
  try {
    const data = await api("/api/launch/decide", {
      method: "POST",
      body: { approval_id: approvalId, decision: decision }
    });
    state.launchApprovalId = null;
    setLaunchDecisionVisible(false);
    if (decision === "reject") {
      showFeedback(elements.launchFeedback, "Launch request rejected. Nothing was started. Select Launch agent session again if you want to try again.", "is-approval");
    } else {
      const session = data && data.session ? data.session : null;
      if (!showLaunchSession(session)) {
        showFeedback(elements.launchFeedback, "Approval recorded, but no agent session came back. Next action: open Waiting on You to check, or select Launch agent session again to ask again.", "is-approval");
      }
    }
    await loadApprovalBadge();
  } catch (error) {
    showFeedback(elements.launchFeedback, "The launch decision was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then select Approve or Reject again, or decide in Waiting on You.", "is-error");
  } finally {
    state.launchBusy = false;
    updateLaunchControls();
    if (elements.launchApproveButton) elements.launchApproveButton.disabled = false;
    if (elements.launchRejectButton) elements.launchRejectButton.disabled = false;
  }
}

async function stopLaunchSession() {
  if (state.launchBusy) return;
  if (!elements.launchFeedback) return;
  const sessionId = state.launchSessionId;
  if (sessionId === null || sessionId === undefined || sessionId === "") {
    showFeedback(elements.launchFeedback, "No agent session is running here to stop. Launch a session first, then select Stop agent session.", "is-error");
    return;
  }
  state.launchBusy = true;
  updateLaunchControls();
  if (elements.launchStopButton) elements.launchStopButton.disabled = true;
  try {
    const data = await api("/api/launch/stop", {
      method: "POST",
      body: { session_id: sessionId }
    });
    const stoppedId = data && data.session_id !== undefined ? data.session_id : sessionId;
    state.launchSessionId = null;
    if (elements.launchStopButton) elements.launchStopButton.hidden = true;
    showFeedback(elements.launchFeedback, "Agent session stopped (id " + shortId(stoppedId) + ").", "is-success");
  } catch (error) {
    showFeedback(elements.launchFeedback, "Agent session did not stop. Cause: " + error.message + " Next action: check the server connection in the header, then select Stop agent session again.", "is-error");
  } finally {
    state.launchBusy = false;
    updateLaunchControls();
    if (elements.launchStopButton) elements.launchStopButton.disabled = false;
  }
}

async function loadApprovals(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("approvals");
  if (!quiet) setNote(elements.approvalsStatus, "Loading pending approvals.", false);
  const focusKey = captureFocusKey(elements.approvalList);
  try {
    const data = await api("/api/approvals?status=pending");
    if (!loaderIsCurrent("approvals", seq)) return;
    const approvals = Array.isArray(data.approvals) ? data.approvals : [];
    renderApprovals(approvals);
    restoreFocusKey(elements.approvalList, focusKey);
    if (!quiet || elements.approvalsStatus.classList.contains("is-error")) {
      setNote(elements.approvalsStatus, approvals.length ? approvals.length + " pending approvals loaded." : "No pending approvals right now.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("approvals", seq)) return;
    setApprovalBadgeUnavailable();
    setNote(elements.approvalsStatus, "Approvals could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
  }
}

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
  if (payload.agent) {
    parts.push("Agent: " + compatAgentLabel(payload.agent));
  }
  if (payload.scope === "project") {
    parts.push("Where: This project");
  } else if (payload.scope === "user") {
    parts.push("Where: This computer");
  }
  const folder = payload.project || payload.project_dir || "";
  if (folder) parts.push("Project folder: " + String(folder));
  return parts;
}

function renderApprovals(approvals) {
  updateApprovalsBadge(approvals.length);
  clearNode(elements.approvalList);
  elements.approvalsEmpty.hidden = approvals.length !== 0;
  for (const approval of approvals) {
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
    if (approval.requested_by) metaParts.push("Requested by: " + friendlySender(approval.requested_by, buildAgentLabelMap()));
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
    elements.approvalList.appendChild(item);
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
      if (results.length) renderCompatResults(results);
      if (elements.compatFeedback) {
        if (results.length) {
          showFeedback(elements.compatFeedback, "Connecting finished. See the result for each agent below.", "is-success");
        } else if (decision === "rejected") {
          showFeedback(elements.compatFeedback, "Connection request rejected. Nothing was connected.", "is-approval");
        }
      }
      if (String(state.compatApprovalId) === String(approvalId)) {
        state.compatApprovalId = null;
        setCompatDecisionVisible(false);
      }
    } else if (action === "launch_agent") {
      data = await api("/api/launch/decide", {
        method: "POST",
        body: { approval_id: approvalId, decision: shortDecision }
      });
      const session = data && data.session ? data.session : null;
      if (session && decision === "approved") showLaunchSession(session);
      if (String(state.launchApprovalId) === String(approvalId)) {
        state.launchApprovalId = null;
        if (decision !== "approved" || !session) setLaunchDecisionVisible(false);
      }
    } else {
      data = await api("/api/approvals/" + encodeURIComponent(approvalId) + "/decide", {
        method: "POST",
        body: { decision: decision, decided_by: identity() }
      });
    }
    setNote(elements.approvalsStatus, "Approval " + approvalId + " " + (decision === "approved" ? "approved" : "rejected") + " by " + identity() + ".", false);
    await loadApprovals({ quiet: true });
  } catch (error) {
    for (const item of buttons) item.disabled = false;
    setNote(elements.approvalsStatus, "Decision failed. Cause: " + error.message + " Next action: check the server connection, then try Approve request or Reject request again.", true);
  }
}

async function loadRelaySettings() {
  const seq = nextLoaderSeq("relaySettings");
  try {
    const data = await api("/api/relay/settings");
    if (!loaderIsCurrent("relaySettings", seq)) return;
    const mode = data.mode === "direct" ? "direct" : "pending_approval";
    state.relayMode = mode;
    if (elements.relayMode && document.activeElement !== elements.relayMode) {
      elements.relayMode.value = mode;
    }
  } catch (error) {
    if (!loaderIsCurrent("relaySettings", seq)) return;
    setFeedback(elements.relaySettingsFeedback, "Relay mode could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Waiting on You tab or reload the page.", "is-error");
  }
}

function renderRemoteSettings(settings) {
  nextLoaderSeq("remoteSettings");
  state.remoteSettings = {
    enabled: Boolean(settings && settings.enabled),
    tunnel_host: settings && settings.tunnel_host ? String(settings.tunnel_host) : null,
    auto_approve: Boolean(settings && settings.auto_approve)
  };
  if (elements.remoteEnabled) elements.remoteEnabled.checked = state.remoteSettings.enabled;
  if (elements.remoteAutoApprove) elements.remoteAutoApprove.checked = state.remoteSettings.auto_approve;
  if (elements.remoteTunnelHost && document.activeElement !== elements.remoteTunnelHost) {
    elements.remoteTunnelHost.value = state.remoteSettings.tunnel_host || "";
  }
  let statusText;
  if (!state.remoteSettings.enabled) {
    statusText = "Gemini connection is off.";
  } else if (state.remoteSettings.tunnel_host) {
    statusText = "Gemini connection is on. Tunnel host: " + state.remoteSettings.tunnel_host + ".";
  } else {
    statusText = "Gemini connection is on, tunnel host not set yet.";
  }
  if (elements.remoteStatus) setNote(elements.remoteStatus, statusText, false);
  updateTunnelPill();
}

async function loadRemoteSettings() {
  const seq = nextLoaderSeq("remoteSettings");
  try {
    const data = await api("/api/remote/settings");
    if (!loaderIsCurrent("remoteSettings", seq)) return null;
    renderRemoteSettings(data);
    return data;
  } catch (error) {
    if (!loaderIsCurrent("remoteSettings", seq)) return null;
    if (elements.remoteStatus) {
      setNote(elements.remoteStatus, "Gemini connection status is unavailable until settings load. Check the server connection, then reopen this tab.", true);
    }
    setFeedback(elements.remoteFeedback, "Gemini connection settings could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Connections tab or reload the page.", "is-error");
    return null;
  }
}

async function saveRemoteSettings(patch, successText) {
  const controls = [elements.remoteEnabled, elements.remoteTunnelHost, elements.remoteAutoApprove, elements.saveTunnelHostButton];
  for (const control of controls) {
    if (control) control.disabled = true;
  }
  setFeedback(elements.remoteFeedback, "", "");
  try {
    const data = await api("/api/remote/settings", { method: "POST", body: patch });
    renderRemoteSettings(data);
    setFeedback(elements.remoteFeedback, successText, "is-success");
    return true;
  } catch (error) {
    setFeedback(elements.remoteFeedback, "Gemini connection setting was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then try again. The previous setting is still in effect.", "is-error");
    return false;
  } finally {
    for (const control of controls) {
      if (control) control.disabled = false;
    }
  }
}

const TUNNEL_STATES = ["off", "starting", "running", "failed"];

function isValidTunnelHost(value) {
  const text = String(value || "").trim();
  if (
    !text
    || text.indexOf("://") !== -1
    || text.indexOf("/") !== -1
    || text.indexOf("\\") !== -1
    || text.indexOf("@") !== -1
    || /\s/.test(text)
  ) {
    return false;
  }
  let host = text;
  const colon = text.lastIndexOf(":");
  if (colon !== -1) {
    const portText = text.slice(colon + 1);
    if (!/^\d+$/.test(portText)) return false;
    const port = Number(portText);
    if (port < 1 || port > 65535) return false;
    host = text.slice(0, colon);
  }
  if (!host || host.startsWith(".") || host.endsWith(".")) return false;
  return host.split(".").every(function (label) {
    return Boolean(label)
      && !label.startsWith("-")
      && !label.endsWith("-")
      && /^[A-Za-z0-9-]+$/.test(label);
  });
}

function tunnelMcpUrl(data) {
  const rawUrl = data && typeof data.url === "string" ? data.url.trim() : "";
  if (rawUrl) {
    try {
      const parsed = new URL(rawUrl);
      if (
        parsed.protocol === "https:"
        && !parsed.username
        && !parsed.password
        && !parsed.search
        && !parsed.hash
        && parsed.pathname === "/mcp"
      ) {
        return parsed.href;
      }
    } catch {
      // Fall through to the validated host form below.
    }
  }
  const host = data && data.tunnel_host ? String(data.tunnel_host).trim() : "";
  return isValidTunnelHost(host) ? "https://" + host + "/mcp" : "";
}

function renderTunnelStatus(data) {
  nextLoaderSeq("tunnelStatus");
  const rawState = data && typeof data.state === "string" ? data.state : "off";
  const tunnelState = TUNNEL_STATES.includes(rawState) ? rawState : "off";
  const host = data && data.tunnel_host ? String(data.tunnel_host) : "";
  const error = data && data.error ? String(data.error) : "";
  const verified = Boolean(data && data.verified);
  const url = tunnelMcpUrl(data);
  const previousUrl = state.tunnel.url;
  state.tunnel = {
    state: tunnelState,
    url: url,
    tunnel_host: host || null,
    error: error || null,
    verified: verified
  };

  if (elements.tunnelStatus) {
    let text;
    let isError = false;
    if (tunnelState === "starting") {
      text = "Starting tunnel. Waiting for cloudflared to publish a hostname.";
    } else if (tunnelState === "running" && url) {
      text = verified
        ? "Tunnel running. Gemini URL: " + url
        : "Tunnel running, checking still pending. Gemini URL: " + url + " Open the URL in a browser to check it responds.";
    } else if (tunnelState === "running") {
      text = "The tunnel is running but no hostname was reported yet. Next action: select Start tunnel automatically again, or type the host cloudflared printed into the tunnel host field below.";
    } else if (tunnelState === "failed") {
      text = "Tunnel failed: " + (error || "the server reported no cause") + " Next action: select Start tunnel automatically again; if it fails the same way, check that cloudflared is installed and can reach the network.";
      isError = true;
    } else {
      text = "Tunnel stopped.";
    }
    setNote(elements.tunnelStatus, text, isError);
  }

  const busy = Boolean(state.tunnelBusy);
  const active = tunnelState === "running" || tunnelState === "starting";

  if (elements.startTunnelButton) {
    elements.startTunnelButton.disabled = busy || tunnelState === "starting";
    elements.startTunnelButton.textContent = state.tunnelBusy === "start" ? "Starting tunnel..." : "Start tunnel automatically";
  }
  if (elements.stopTunnelButton) {
    elements.stopTunnelButton.hidden = !active;
    elements.stopTunnelButton.disabled = busy;
  }
  if (elements.mcpUrlBlock) {
    elements.mcpUrlBlock.hidden = !(tunnelState === "running" && Boolean(url));
  }
  if (elements.mcpUrlField && document.activeElement !== elements.mcpUrlField) {
    elements.mcpUrlField.value = url;
  }
  if (elements.copyMcpFeedback && previousUrl !== url) {
    setFeedback(elements.copyMcpFeedback, "", "");
  }
  updateTunnelPill();
}

async function loadTunnelStatus() {
  const seq = nextLoaderSeq("tunnelStatus");
  try {
    const data = await api("/api/remote/tunnel/status");
    if (!loaderIsCurrent("tunnelStatus", seq)) return;
    renderTunnelStatus(data);
  } catch (error) {
    if (!loaderIsCurrent("tunnelStatus", seq)) return;
    if (elements.tunnelStatus) {
      setNote(elements.tunnelStatus, "Tunnel status is unavailable. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Connections tab or reload the page.", true);
    }
  }
}

async function startTunnel() {
  if (state.tunnelBusy) return;
  const previous = state.tunnel;
  state.tunnelBusy = "start";
  renderTunnelStatus({ state: "starting", url: null, tunnel_host: previous.tunnel_host, error: null, verified: false });
  setFeedback(elements.remoteFeedback, "", "");
  try {
    // The server can spend up to 60 seconds publishing and verifying, so this call gets a 90 second timeout.
    const data = await api("/api/remote/tunnel/start", { method: "POST", body: {}, timeoutMs: 90000 });
    state.tunnelBusy = false;
    renderTunnelStatus(data);
    if (state.tunnel.state !== "running" && state.tunnel.state !== "failed") {
      setFeedback(elements.remoteFeedback, "The tunnel did not reach a running state. Next action: read the tunnel status line above, then select Start tunnel automatically again.", "is-error");
    }
    await loadRemoteSettings();
  } catch (error) {
    state.tunnelBusy = false;
    renderTunnelStatus(previous);
    setFeedback(elements.remoteFeedback, "The tunnel did not start. Cause: " + error.message + " Next action: check the server connection in the header, then select Start tunnel automatically again.", "is-error");
  } finally {
    state.tunnelBusy = false;
    renderTunnelStatus(state.tunnel);
  }
}

async function stopTunnel() {
  if (state.tunnelBusy) return;
  state.tunnelBusy = "stop";
  renderTunnelStatus(state.tunnel);
  setFeedback(elements.remoteFeedback, "", "");
  try {
    const data = await api("/api/remote/tunnel/stop", { method: "POST", body: {} });
    renderTunnelStatus(data);
  } catch (error) {
    setFeedback(elements.remoteFeedback, "The tunnel did not stop. Cause: " + error.message + " Next action: check the server connection in the header, then select Stop tunnel again.", "is-error");
  } finally {
    state.tunnelBusy = false;
    renderTunnelStatus(state.tunnel);
  }
}

function harvestRelayDrafts() {
  const drafts = {};
  if (!elements.relayList) return drafts;
  for (const item of elements.relayList.children) {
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
  if (!elements.relayList) return [];
  return Array.from(elements.relayList.children).map(function (item) {
    return item.dataset && item.dataset.relayId ? item.dataset.relayId : "";
  });
}

async function loadRelayPending(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("relayPending");
  if (!quiet) setNote(elements.relayStatus, "Loading relay messages.", false);
  const focusKey = captureFocusKey(elements.relayList);
  try {
    const data = await api("/api/relay/pending");
    if (!loaderIsCurrent("relayPending", seq)) return;
    const messages = Array.isArray(data.messages) ? data.messages : [];
    state.relayMessages = messages;
    updateRelayBadge(messages.length);
    const incomingIds = messages.map(function (message) { return String(message.id); });
    if (incomingIds.join("|") !== currentRelayIds().join("|")) {
      renderRelayMessages(messages);
      restoreFocusKey(elements.relayList, focusKey);
    }
    if (!quiet || elements.relayStatus.classList.contains("is-error")) {
      setNote(elements.relayStatus, messages.length ? messages.length + " relay messages waiting for a decision." : "No relay messages are waiting for a decision right now.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("relayPending", seq)) return;
    setRelayBadgeUnavailable();
    setNote(elements.relayStatus, "Relay messages could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
  }
}

function renderRelayMessages(messages) {
  updateRelayBadge(messages.length);
  const drafts = harvestRelayDrafts();
  clearNode(elements.relayList);
  elements.relayEmpty.hidden = messages.length !== 0;
  const agentLabels = buildAgentLabelMap();
  messages.forEach(function (message, index) {
    const item = make("li");
    item.dataset.relayId = String(message.id);
    item.appendChild(make("p", "entry-title", friendlySender(message.sender, agentLabels)));
    const metaParts = [];
    if (message.sender) metaParts.push("from " + friendlySender(message.sender, agentLabels));
    const relayConversation = state.conversations.find(function (entry) {
      return String(entry.id) === String(message.conversation_id);
    });
    if (relayConversation) {
      metaParts.push("Conversation: " + (relayConversation.title || ("Conversation " + relayConversation.id)));
    } else if (message.conversation_id !== undefined && message.conversation_id !== null) {
      metaParts.push("Conversation: " + message.conversation_id);
    }
    if (message.recipient) metaParts.push("To: " + friendlySender(message.recipient, agentLabels));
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
        const ok = await postAutoForConversation(relayConversation.id, { auto_relay: true, reset_turns: true }, feedback, "Auto-Talk continued. The turn counter restarted from zero.");
        continueButton.disabled = false;
        if (ok) await loadRelayPending({ quiet: true });
      });
      const stopButton = document.createElement("button");
      stopButton.type = "button";
      stopButton.className = "button danger small";
      stopButton.textContent = "Stop";
      stopButton.addEventListener("click", async function () {
        stopButton.disabled = true;
        const ok = await stopAutoForConversation(relayConversation.id, feedback);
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
    approveButton.addEventListener("click", function () {
      decideRelay(message, "approve", controls);
    });
    rejectButton.addEventListener("click", function () {
      decideRelay(message, "reject", controls);
    });
    editButton.addEventListener("click", function () {
      decideRelay(message, "edit", controls);
    });
    elements.relayList.appendChild(item);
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
    setNote(elements.relayStatus, text, false);
    await loadRelayPending({ quiet: true });
    const remaining = elements.relayList.querySelectorAll("[data-relay-approve]");
    if (remaining.length) {
      const target = remaining[Math.min(controls.itemIndex, remaining.length - 1)];
      if (target && target.focus) target.focus();
    } else if (elements.relayHeading) {
      elements.relayHeading.focus();
    }
  } catch (error) {
    setFeedback(feedback, "Relay decision was not sent. Cause: " + error.message + " Next action: check the server connection, then try again. Your edits are still in the boxes above.", "is-error");
    setNote(elements.relayStatus, "Relay decision for message " + message.id + " was not sent. Cause: " + error.message + " Next action: check the server connection in the header, then select Approve, Reject, or Approve with edits again.", true);
  } finally {
    if (!succeeded) {
      for (const button of controls.buttons) button.disabled = false;
      controls.editButton.disabled = !editBox.value.trim();
    }
  }
}

async function loadContext(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("context");
  const projectId = elements.contextProject.value || state.selectedProjectId || "";
  if (!projectId) {
    clearNode(elements.contextList);
    elements.contextEmpty.hidden = true;
    setNote(elements.contextStatus, "No project selected. Create a project above or select one, then context entries for it will load here.", false);
    elements.addContextSubmit.disabled = true;
    return;
  }
  elements.addContextSubmit.disabled = false;
  if (!quiet) setNote(elements.contextStatus, "Loading context entries.", false);
  try {
    const data = await api("/api/context?project_id=" + encodeURIComponent(projectId));
    if (!loaderIsCurrent("context", seq)) return;
    const entries = Array.isArray(data.entries) ? data.entries : [];
    clearNode(elements.contextList);
    for (const entry of entries) {
      const item = make("li");
      item.appendChild(make("p", "entry-title", entry.key || ("Entry " + entry.id)));
      const metaParts = [];
      if (entry.author) metaParts.push("Author: " + entry.author);
      if (entry.created_at) metaParts.push(formatTime(entry.created_at));
      item.appendChild(make("p", "entry-meta", metaParts.join(". ")));
      item.appendChild(make("p", "entry-body", entry.body || ""));
      elements.contextList.appendChild(item);
    }
    elements.contextEmpty.hidden = entries.length !== 0;
    if (!quiet || elements.contextStatus.classList.contains("is-error")) {
      setNote(elements.contextStatus, entries.length + " context entries loaded for the selected project.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("context", seq)) return;
    setNote(elements.contextStatus, "Context entries could not be loaded. Cause: " + error.message + " Next action: check the project selection and server connection, then select the project again.", true);
  }
}

function clearTokenRemaskTimer() {
  if (state.tokenRemaskTimerId) {
    clearTimeout(state.tokenRemaskTimerId);
    state.tokenRemaskTimerId = null;
  }
}

function armTokenRemask() {
  clearTokenRemaskTimer();
  if (!elements.showTokenCheckbox || !elements.showTokenCheckbox.checked) return;
  state.tokenRemaskTimerId = setTimeout(function () {
    state.tokenRemaskTimerId = null;
    if (elements.showTokenCheckbox) elements.showTokenCheckbox.checked = false;
    if (elements.tokenField) elements.tokenField.type = "password";
  }, 30000);
}

function clearPairingCodeTimer() {
  if (state.pairingCodeTimerId) {
    clearTimeout(state.pairingCodeTimerId);
    state.pairingCodeTimerId = null;
  }
}

function armPairingCodeClear(code) {
  clearPairingCodeTimer();
  state.pairingCodeTimerId = setTimeout(function () {
    state.pairingCodeTimerId = null;
    if (elements.pairingCodeField && elements.pairingCodeField.value === code) {
      elements.pairingCodeField.value = "";
    }
  }, 120000);
}

async function loadToken() {
  const seq = nextLoaderSeq("token");
  setNote(elements.tokenStatus, "Loading token.", false);
  try {
    const data = await api("/api/token");
    if (!loaderIsCurrent("token", seq)) return;
    if (!data.token) {
      setNote(elements.tokenStatus, "The server response did not include a token. Next action: reload this page or select Load token again. If it keeps failing, restart the server.", true);
      return;
    }
    elements.tokenField.value = String(data.token);
    armTokenRemask();
    setNote(elements.tokenStatus, "Token loaded. Copy it, then paste it into the companion Settings.", false);
  } catch (error) {
    if (!loaderIsCurrent("token", seq)) return;
    setNote(elements.tokenStatus, "Token could not be loaded. Cause: " + error.message + " Next action: start the server, then select Load token again.", true);
  }
}

async function armPairing() {
  if (!elements.allowExtensionButton || elements.allowExtensionButton.disabled) return;
  elements.allowExtensionButton.disabled = true;
  setFeedback(elements.tokenFeedback, "", "");
  try {
    const data = await api("/api/pairing/arm", { method: "POST", body: {} });
    const code = data && data.code ? String(data.code) : "";
    if (!code) throw new Error("The server reply did not include a code.");
    if (elements.pairingCodeField) {
      elements.pairingCodeField.value = code;
      armPairingCodeClear(code);
      const block = elements.pairingCodeField.closest ? elements.pairingCodeField.closest(".field") : null;
      if (block) block.hidden = false;
      elements.pairingCodeField.select();
    }
    setFeedback(elements.tokenFeedback, "Paste this code into the extension panel within 2 minutes. It expires in 2 minutes.", "is-success");
  } catch (error) {
    setFeedback(elements.tokenFeedback, "A pairing code was not created. Cause: " + error.message + " Next action: check the server connection in the header, then select Allow Extension again.", "is-error");
  } finally {
    if (elements.allowExtensionButton) elements.allowExtensionButton.disabled = false;
  }
}

function requiredValue(input, label) {
  return input.value.trim();
}

function resetRotateButton() {
  if (state.rotateTimerId) {
    clearTimeout(state.rotateTimerId);
    state.rotateTimerId = null;
  }
  state.rotateArmed = false;
  const button = elements.rotateTokenButton;
  if (!button) return;
  button.disabled = false;
  button.textContent = "Rotate token";
  button.classList.remove("is-armed");
}

async function rotateToken() {
  const button = elements.rotateTokenButton;
  if (!button || button.disabled) return;
  if (!state.rotateArmed) {
    state.rotateArmed = true;
    button.textContent = "Click again to rotate";
    button.classList.add("is-armed");
    state.rotateTimerId = setTimeout(function () {
      resetRotateButton();
    }, 5000);
    return;
  }
  if (state.rotateTimerId) {
    clearTimeout(state.rotateTimerId);
    state.rotateTimerId = null;
  }
  state.rotateArmed = false;
  button.disabled = true;
  button.textContent = "Rotating token";
  button.classList.remove("is-armed");
  setFeedback(elements.tokenFeedback, "", "");
  try {
    const data = await api("/api/token/rotate", { method: "POST" });
    if (!data.token) throw new Error("The server response did not include a token.");
    nextLoaderSeq("token");
    elements.tokenField.value = String(data.token);
    armTokenRemask();
    await bootstrapSession();
    setNote(elements.tokenStatus, "Token rotated. Copy the new token, then paste it into the companion Settings.", false);
    setFeedback(elements.tokenFeedback, "Token rotated. Paste the new token into the extension Settings.", "is-success");
  } catch (error) {
    setFeedback(elements.tokenFeedback, "Token rotation failed. Cause: " + error.message + " Next action: check the server connection in the header, then try Rotate token again and confirm, or reload the page to start a fresh session.", "is-error");
  } finally {
    resetRotateButton();
  }
}

function bindEvents() {
  if (elements.quickPairPanel) {
    try {
      if (window.matchMedia && window.matchMedia("(max-width: 900px)").matches) {
        elements.quickPairPanel.removeAttribute("open");
      }
    } catch {
      void 0;
    }
  }
  elements.viewTabs.addEventListener("keydown", handleTabKeydown);
  for (const tab of TAB_IDS) {
    const button = byId("tab-" + tab);
    if (button) {
      button.addEventListener("click", function () {
        activateTab(tab, { focusTab: false, load: true });
      });
    }
  }
  elements.identityInput.addEventListener("change", function () {
    let value = elements.identityInput.value.trim();
    if (!value) value = "user";
    elements.identityInput.value = value;
    try {
      localStorage.setItem("agentBridgeIdentity", value);
      state.identitySaveFailed = false;
    } catch {
      state.identitySaveFailed = true;
      setNote(elements.connectionService, "Identity could not be saved in this browser. Messages will still use the value shown.", true);
    }
    elements.contextAuthor.value = value;
    const conversation = selectedConversation();
    if (conversation) updateThreadChrome(conversation);
  });

  elements.retryHealthButton.addEventListener("click", function () {
    checkHealth();
  });

  if (elements.conversationRetryButton) {
    elements.conversationRetryButton.addEventListener("click", function () {
      loadConversations({ quiet: false });
    });
  }
  if (elements.conversationSearch) {
    elements.conversationSearch.addEventListener("input", function () {
      state.conversationSearchQuery = elements.conversationSearch.value;
      renderConversations();
    });
  }
  if (elements.copyGeminiHeaderButton) {
    elements.copyGeminiHeaderButton.addEventListener("click", function () {
      const url = tunnelMcpUrl({
        url: state.tunnel.url,
        tunnel_host: state.tunnel.tunnel_host || state.remoteSettings.tunnel_host
      });
      copyText(url, elements.headerCopyFeedback, "Gemini URL copied.", elements.mcpUrlField);
    });
  }
  if (elements.autoToggle) {
    elements.autoToggle.addEventListener("change", async function () {
      const conversation = selectedConversation();
      if (!conversation) return;
      const next = elements.autoToggle.checked;
      const patch = { auto_relay: next };
      if (next && String(conversation.auto_state || "").toLowerCase() === "paused") patch.reset_turns = true;
      elements.autoToggle.disabled = true;
      const ok = await postConversationAuto(patch, next ? "Auto-Talk is on. Messages go straight through until the turn limit." : "Auto-Talk is off. Messages wait for your OK again.");
      elements.autoToggle.disabled = false;
      if (!ok) elements.autoToggle.checked = Boolean(conversation.auto_relay);
    });
  }
  if (elements.kickoffFirstToggle) {
    elements.kickoffFirstToggle.addEventListener("change", async function () {
      const conversation = selectedConversation();
      if (!conversation) return;
      const next = elements.kickoffFirstToggle.checked;
      elements.kickoffFirstToggle.disabled = true;
      const ok = await postConversationAuto(
        { kickoff_first: next },
        next ? "Your messages now go to the first chat only, then the chats take turns." : "Your messages go to every chat in this conversation again."
      );
      elements.kickoffFirstToggle.disabled = false;
      if (!ok) elements.kickoffFirstToggle.checked = Boolean(conversation.kickoff_first);
    });
  }
  if (elements.maxTurnsInput) {
    elements.maxTurnsInput.addEventListener("change", async function () {
      const conversation = selectedConversation();
      if (!conversation) return;
      const value = Number.parseInt(elements.maxTurnsInput.value, 10);
      if (!Number.isInteger(value) || value < 1 || value > 50) {
        showFeedback(elements.autoFeedback, "Max turns must be a whole number from 1 to 50. Cause: the value above is not in that range. Next action: change it, then it saves on its own.", "is-error");
        elements.maxTurnsInput.value = String(conversation.max_turns || 5);
        return;
      }
      if (value === Number(conversation.max_turns || 5)) return;
      elements.maxTurnsInput.disabled = true;
      await postConversationAuto({ max_turns: value }, "Max turns saved: " + value + ".");
      elements.maxTurnsInput.disabled = false;
    });
  }
  if (elements.stopAutoButton) {
    elements.stopAutoButton.addEventListener("click", function () {
      stopConversationAuto();
    });
  }
  if (elements.deleteChatButton) {
    elements.deleteChatButton.addEventListener("click", function () {
      deleteSelectedChat();
    });
  }
  if (elements.stopAutoBannerButton) {
    elements.stopAutoBannerButton.addEventListener("click", function () {
      stopConversationAuto();
    });
  }
  if (elements.continueAutoButton) {
    elements.continueAutoButton.addEventListener("click", async function () {
      elements.continueAutoButton.disabled = true;
      await postConversationAuto({ auto_relay: true, reset_turns: true }, "Auto-Talk continued. The turn counter restarted from zero.");
      elements.continueAutoButton.disabled = false;
    });
  }
  if (elements.kickoffButton) {
    elements.kickoffButton.addEventListener("click", function () {
      copyKickoffPrompt();
    });
  }
  if (elements.hubParticipantList) {
    elements.hubParticipantList.addEventListener("change", function () {
      updateHubPickCount();
    });
  }
  if (elements.hubRoutingMode) {
    elements.hubRoutingMode.addEventListener("change", function () {
      rebuildHubJudgeOptions();
    });
  }
  if (elements.hubAttachDiff) {
    elements.hubAttachDiff.addEventListener("change", function () {
      if (elements.hubDiffField) elements.hubDiffField.hidden = !elements.hubAttachDiff.checked;
    });
  }
  if (elements.hubStartButton) {
    elements.hubStartButton.addEventListener("click", function () {
      startHubChat();
    });
  }
  if (elements.routingModeSelect) {
    elements.routingModeSelect.addEventListener("change", function () {
      const conversation = selectedConversation();
      if (elements.chatJudgeField) {
        elements.chatJudgeField.hidden = !(conversation && elements.routingModeSelect.value === "judge");
      }
      postRoutingMode();
    });
  }
  if (elements.chatJudgeSelect) {
    elements.chatJudgeSelect.addEventListener("change", function () {
      if (elements.routingModeSelect && elements.routingModeSelect.value === "judge") {
        postRoutingMode();
      }
    });
  }
  if (elements.copySummaryButton) {
    elements.copySummaryButton.addEventListener("click", function () {
      copyMarkdownSummary();
    });
  }
  if (elements.compatScope) {
    elements.compatScope.addEventListener("change", function () {
      updateCompatScope();
    });
  }
  if (elements.compatBatchButton) {
    elements.compatBatchButton.addEventListener("click", function () {
      submitCompatBatch();
    });
  }
  if (elements.compatApproveButton) {
    elements.compatApproveButton.addEventListener("click", function () {
      decideCompatBatch("approve");
    });
  }
  if (elements.compatRejectButton) {
    elements.compatRejectButton.addEventListener("click", function () {
      decideCompatBatch("reject");
    });
  }
  if (elements.launchAgentButton) {
    elements.launchAgentButton.addEventListener("click", function () {
      proposeLaunch();
    });
  }
  if (elements.launchApproveButton) {
    elements.launchApproveButton.addEventListener("click", function () {
      decideLaunch("approve");
    });
  }
  if (elements.launchRejectButton) {
    elements.launchRejectButton.addEventListener("click", function () {
      decideLaunch("reject");
    });
  }
  if (elements.launchStopButton) {
    elements.launchStopButton.addEventListener("click", function () {
      stopLaunchSession();
    });
  }

  for (const pairSelect of [elements.pairLeft, elements.pairRight]) {
    if (!pairSelect) continue;
    pairSelect.addEventListener("change", function () {
      const valid = validatePairSelection();
      if (!valid) return;
      const selection = pairSelectionValues();
      if (selection.left && selection.right && elements.newConvTitle && !elements.newConvTitle.value.trim()) {
        elements.newConvTitle.value = pairDefaultTitle(selection.left, selection.right);
      }
    });
  }

  const pairPresets = [
    ["pairPresetChatGptClaude", "ChatGPT <-> Claude"],
    ["pairPresetGeminiClaude", "Gemini <-> Claude"],
    ["pairPresetChatGptGemini", "ChatGPT <-> Gemini"]
  ];
  for (const preset of pairPresets) {
    const button = elements[preset[0]];
    if (!button) continue;
    button.addEventListener("click", function () {
      if (elements.newConvTitle) elements.newConvTitle.value = preset[1];
      if (elements.newConvChannel) elements.newConvChannel.value = "shared";
    });
  }

  elements.remoteEnabled.addEventListener("change", async function () {
    const previous = state.remoteSettings.enabled;
    const next = elements.remoteEnabled.checked;
    const saved = await saveRemoteSettings({ enabled: next }, next ? "Gemini connection enabled on port 6768." : "Gemini connection disabled.");
    if (!saved) {
      elements.remoteEnabled.checked = previous;
    } else {
      elements.remoteEnabled.checked = state.remoteSettings.enabled;
    }
  });

  elements.remoteAutoApprove.addEventListener("change", async function () {
    const previous = state.remoteSettings.auto_approve;
    const next = elements.remoteAutoApprove.checked;
    const saved = await saveRemoteSettings({ auto_approve: next }, next ? "Gemini drafts are sent immediately. They skip Waiting on You." : "Gemini drafts are off. Drafts will wait in Waiting on You for your OK.");
    if (!saved) {
      elements.remoteAutoApprove.checked = previous;
    } else {
      elements.remoteAutoApprove.checked = state.remoteSettings.auto_approve;
    }
  });

  elements.remoteSettingsForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const previous = state.remoteSettings.tunnel_host;
    const value = elements.remoteTunnelHost.value.trim();
    if (value && !isValidTunnelHost(value)) {
      setFeedback(elements.remoteFeedback, "Tunnel host was not saved. Use a bare hostname with an optional port, with no scheme, path, or username. Example: abc.trycloudflare.com.", "is-error");
      elements.remoteTunnelHost.focus();
      return;
    }
    const saved = await saveRemoteSettings({ tunnel_host: value }, value ? "Tunnel host saved: " + value + "." : "Tunnel host cleared.");
    if (!saved) {
      elements.remoteTunnelHost.value = previous || "";
    } else {
      elements.remoteTunnelHost.value = state.remoteSettings.tunnel_host || "";
    }
  });

  elements.startTunnelButton.addEventListener("click", function () {
    startTunnel();
  });

  elements.stopTunnelButton.addEventListener("click", function () {
    stopTunnel();
  });

  elements.copyMcpButton.addEventListener("click", function () {
    copyText(elements.mcpUrlField.value, elements.copyMcpFeedback, "Copied.", elements.mcpUrlField);
  });

  elements.relayMode.addEventListener("change", async function () {
    const previousMode = state.relayMode;
    const nextMode = elements.relayMode.value === "direct" ? "direct" : "pending_approval";
    elements.relayMode.disabled = true;
    setFeedback(elements.relaySettingsFeedback, "", "");
    try {
      const data = await api("/api/relay/settings", {
        method: "POST",
        body: { mode: nextMode }
      });
      const savedMode = data.mode === "direct" ? "direct" : nextMode;
      state.relayMode = savedMode;
      elements.relayMode.value = savedMode;
      setFeedback(elements.relaySettingsFeedback, savedMode === "direct" ? "Targeted session messages will be sent directly." : "Targeted session messages will wait for your approval.", "is-success");
      await loadRelayPending({ quiet: true });
    } catch (error) {
      elements.relayMode.value = previousMode;
      setFeedback(elements.relaySettingsFeedback, "Relay mode was not changed. Cause: " + error.message + " Next action: check the server connection in the header, then select the mode again.", "is-error");
    } finally {
      elements.relayMode.disabled = false;
    }
  });

  elements.taskStatusFilter.addEventListener("change", function () {
    state.taskFilter = elements.taskStatusFilter.value;
    loadTasks({ quiet: false });
  });

  elements.contextProject.addEventListener("change", function () {
    state.selectedProjectId = elements.contextProject.value || null;
    loadContext({ quiet: false });
  });

  elements.showTokenCheckbox.addEventListener("change", function () {
    elements.tokenField.type = elements.showTokenCheckbox.checked ? "text" : "password";
    if (elements.showTokenCheckbox.checked) {
      armTokenRemask();
    } else {
      clearTokenRemaskTimer();
    }
  });

  elements.copyTokenButton.addEventListener("click", function () {
    copyText(elements.tokenField.value, elements.tokenFeedback, "Token copied. Paste it into the companion Settings, then select Save settings there.", elements.tokenField);
  });

  if (elements.allowExtensionButton) {
    elements.allowExtensionButton.addEventListener("click", function () {
      armPairing();
    });
  }

  if (elements.copyPairingButton) {
    elements.copyPairingButton.addEventListener("click", function () {
      copyText(elements.pairingCodeField ? elements.pairingCodeField.value : "", elements.tokenFeedback, "Code copied. Paste it into the extension panel.", elements.pairingCodeField);
    });
  }

  elements.loadTokenButton.addEventListener("click", function () {
    setFeedback(elements.tokenFeedback, "", "");
    loadToken();
  });

  elements.rotateTokenButton.addEventListener("click", function () {
    rotateToken();
  });

  elements.resetPollButton.addEventListener("click", function () {
    const agent = elements.pollAgent.value;
    if (!agent) {
      setFeedback(elements.pollFeedback, "Choose an agent first, then reset its check cursor.", "is-error");
      return;
    }
    delete state.pollCursors[agent];
    clearNode(elements.pollResults);
    setFeedback(elements.pollFeedback, "Check cursor reset for " + agent + ". The next check will ask for messages from the start.", "is-success");
    setNote(elements.pollStatus, "No check run since the reset. Select Check for messages to load messages addressed to " + agent + ".", false);
  });

  elements.composeForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const conversation = selectedConversation();
    if (!conversation) {
      setFeedback(elements.composeFeedback, "Select a conversation before sending a message.", "is-error");
      return;
    }
    const body = requiredValue(elements.composeBody, "Message body");
    if (!body) {
      setFeedback(elements.composeFeedback, "Write a message body first, then select Send message.", "is-error");
      elements.composeBody.focus();
      return;
    }
    const payload = {
      sender: identity(),
      kind: elements.composeKind.value || "message",
      body: body
    };
    if (elements.composeRecipient.value) payload.recipient = elements.composeRecipient.value;
    elements.composeSubmit.disabled = true;
    try {
      await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/messages", {
        method: "POST",
        body: payload
      });
      setFeedback(elements.composeFeedback, "Message sent to this conversation.", "is-success");
      elements.composeBody.value = "";
      saveComposerDraft();
      await loadThread({ quiet: true });
      await loadConversations({ quiet: true });
    } catch (error) {
      setFeedback(elements.composeFeedback, "Message was not sent. Cause: " + error.message + " Next action: check the server connection, then select Send message again. Your text is still in the box.", "is-error");
    } finally {
      elements.composeSubmit.disabled = !selectedConversation();
    }
  });

  elements.newConversationForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (state.newConversationBusy) return;
    if (!validatePairSelection()) {
      setFeedback(elements.newConversationFeedback, "Pick two different tabs. You picked the same tab twice. Next action: choose a different second tab, or clear one tab, then select Create conversation again.", "is-error");
      if (elements.pairRight) elements.pairRight.focus();
      return;
    }
    const pair = pairSelectionValues();
    let title = elements.newConvTitle.value.trim();
    let pairParticipants = null;
    if (pair.left && pair.right) {
      pairParticipants = [pair.left, pair.right];
      if (!title) {
        title = pairDefaultTitle(pair.left, pair.right);
        elements.newConvTitle.value = title;
      }
    }
    if (!title) {
      setFeedback(elements.newConversationFeedback, "Give the conversation a title first, then select Create conversation.", "is-error");
      elements.newConvTitle.focus();
      return;
    }
    const payload = {
      title: title,
      channel: elements.newConvChannel.value,
      created_by: identity()
    };
    if (pairParticipants) payload.pair_participants = pairParticipants;
    if (elements.newConvProject.value) payload.project_id = idValue(elements.newConvProject.value);
    state.newConversationBusy = true;
    const newConversationSubmit = event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
    if (newConversationSubmit) newConversationSubmit.disabled = true;
    try {
      const data = await api("/api/conversations", { method: "POST", body: payload });
      const created = data.conversation || data;
      setFeedback(elements.newConversationFeedback, "Conversation created. It is now selected below.", "is-success");
      elements.newConvTitle.value = "";
      if (elements.pairLeft) elements.pairLeft.value = "";
      if (elements.pairRight) elements.pairRight.value = "";
      clearPairFeedback();
      await loadConversations({ quiet: true });
      const newId = created && created.id !== undefined ? created.id : (state.conversations.length ? state.conversations[0].id : null);
      if (newId !== null && newId !== undefined) {
        state.selectedConversationId = newId;
        renderConversations();
        await loadThread({ quiet: false });
      }
    } catch (error) {
      setFeedback(elements.newConversationFeedback, "Conversation was not created. Cause: " + error.message + " Next action: check the server connection and the form fields, then select Create conversation again.", "is-error");
    } finally {
      state.newConversationBusy = false;
      if (newConversationSubmit) newConversationSubmit.disabled = false;
    }
  });

  elements.registerAgentForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (state.registerAgentBusy) return;
    const name = elements.agentName.value.trim();
    if (!name) {
      setFeedback(elements.registerAgentFeedback, "Give the agent a name first, then select Register agent.", "is-error");
      elements.agentName.focus();
      return;
    }
    const capabilities = elements.agentCapabilities.value.split(",").map(function (item) { return item.trim(); }).filter(Boolean);
    state.registerAgentBusy = true;
    const registerAgentSubmit = event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
    if (registerAgentSubmit) registerAgentSubmit.disabled = true;
    try {
      await api("/api/agents", {
        method: "POST",
        body: { name: name, kind: elements.agentKind.value, capabilities: capabilities }
      });
      setFeedback(elements.registerAgentFeedback, "Agent " + name + " registered.", "is-success");
      elements.agentName.value = "";
      elements.agentCapabilities.value = "";
      await loadAgents({ quiet: true });
    } catch (error) {
      setFeedback(elements.registerAgentFeedback, "Agent was not registered. Cause: " + error.message + " Next action: check the server connection and the agent name, then select Register agent again.", "is-error");
    } finally {
      state.registerAgentBusy = false;
      if (registerAgentSubmit) registerAgentSubmit.disabled = false;
    }
  });

  elements.pollForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const agent = elements.pollAgent.value;
    if (!agent) {
      setFeedback(elements.pollFeedback, "No agent is selected. Register an agent first, then check for messages addressed to it.", "is-error");
      setNote(elements.pollStatus, "No check run yet. Register an agent above, then select Check for messages.", true);
      return;
    }
    setFeedback(elements.pollFeedback, "", "");
    setNote(elements.pollStatus, "Checking for messages addressed to " + agent + ".", false);
    clearNode(elements.pollResults);
    const sinceId = state.pollCursors[agent] || 0;
    try {
      const data = await api("/api/messages/poll", {
        method: "POST",
        body: { agent: agent, since_id: sinceId, limit: 50 }
      });
      const messages = Array.isArray(data.messages) ? data.messages : [];
      let maxId = sinceId;
      for (const message of messages) {
        const numeric = Number(message.id);
        if (!Number.isNaN(numeric) && numeric > Number(maxId || 0)) maxId = numeric;
        if (Number.isNaN(numeric) && message.id !== undefined) maxId = message.id;
      }
      state.pollCursors[agent] = maxId;
      renderPollResults(messages, agent);
      if (messages.length) {
        setNote(elements.pollStatus, messages.length + " messages found for " + agent + ". Select Open conversation on a result to read it in the thread above.", false);
      } else {
        setNote(elements.pollStatus, "No new messages for " + agent + " since the last check. Send a message addressed to " + agent + ", then select Check for messages again.", false);
      }
    } catch (error) {
      clearNode(elements.pollResults);
      setNote(elements.pollStatus, "Check failed. Cause: " + error.message + " Next action: check the server connection and that " + agent + " is registered, then select Check for messages again.", true);
      setFeedback(elements.pollFeedback, "Check for messages failed. Your cursor was not advanced.", "is-error");
    }
  });

  elements.createTaskForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (state.createTaskBusy) return;
    const title = elements.taskTitle.value.trim();
    const body = elements.taskBody.value.trim();
    if (!title || !body) {
      setFeedback(elements.createTaskFeedback, "Give the task a title and a body first, then select Create task.", "is-error");
      if (!title) elements.taskTitle.focus(); else elements.taskBody.focus();
      return;
    }
    const payload = {
      title: title,
      body: body,
      created_by: identity()
    };
    if (elements.taskAssignee.value.trim()) payload.assigned_to = elements.taskAssignee.value.trim();
    if (elements.taskCapability.value.trim()) payload.required_capability = elements.taskCapability.value.trim();
    const priorityRaw = elements.taskPriority.value.trim();
    if (priorityRaw) {
      const priorityValue = Number(priorityRaw);
      if (!Number.isInteger(priorityValue) || priorityValue < 0) {
        setFeedback(elements.createTaskFeedback, "Priority must be a whole number of 0 or more. Fix the priority field, then select Create task again.", "is-error");
        elements.taskPriority.focus();
        return;
      }
      payload.priority = priorityValue;
    }
    if (elements.taskProject.value) payload.project_id = idValue(elements.taskProject.value);
    if (elements.taskConversation.value) payload.conversation_id = idValue(elements.taskConversation.value);
    state.createTaskBusy = true;
    const createTaskSubmit = event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
    if (createTaskSubmit) createTaskSubmit.disabled = true;
    try {
      await api("/api/tasks", { method: "POST", body: payload });
      setFeedback(elements.createTaskFeedback, "Task created.", "is-success");
      elements.taskTitle.value = "";
      elements.taskBody.value = "";
      elements.taskAssignee.value = "";
      elements.taskCapability.value = "";
      elements.taskPriority.value = "";
      await loadTasks({ quiet: true });
    } catch (error) {
      setFeedback(elements.createTaskFeedback, "Task was not created. Cause: " + error.message + " Next action: check the server connection and the form fields, then select Create task again.", "is-error");
    } finally {
      state.createTaskBusy = false;
      if (createTaskSubmit) createTaskSubmit.disabled = false;
    }
  });

  elements.createProjectForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const name = elements.projectName.value.trim();
    const rootPath = elements.projectRootPath.value.trim();
    if (!name || !rootPath) {
      setFeedback(elements.createProjectFeedback, "Give the project a name and a root path first, then select Create project.", "is-error");
      if (!name) elements.projectName.focus(); else elements.projectRootPath.focus();
      return;
    }
    try {
      const data = await api("/api/projects", {
        method: "POST",
        body: { name: name, root_path: rootPath }
      });
      setFeedback(elements.createProjectFeedback, "Project created.", "is-success");
      elements.projectName.value = "";
      elements.projectRootPath.value = "";
      const created = data.project || data;
      if (created && created.id !== undefined) state.selectedProjectId = created.id;
      await loadProjects({ quiet: true });
      if (state.selectedProjectId) elements.contextProject.value = String(state.selectedProjectId);
      await loadContext({ quiet: false });
    } catch (error) {
      setFeedback(elements.createProjectFeedback, "Project was not created. Cause: " + error.message + " Next action: check the server connection and the root path, then select Create project again.", "is-error");
    }
  });

  elements.addContextForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (state.addContextBusy) return;
    const projectId = elements.contextProject.value || state.selectedProjectId || "";
    if (!projectId) {
      setFeedback(elements.addContextFeedback, "Select or create a project first, then add a context entry.", "is-error");
      elements.contextProject.focus();
      return;
    }
    const key = elements.contextKey.value.trim();
    const body = elements.contextBody.value.trim();
    if (!key || !body) {
      setFeedback(elements.addContextFeedback, "Give the entry a key and a body first, then select Add context entry.", "is-error");
      if (!key) elements.contextKey.focus(); else elements.contextBody.focus();
      return;
    }
    const author = elements.contextAuthor.value.trim() || identity();
    state.addContextBusy = true;
    if (elements.addContextSubmit) elements.addContextSubmit.disabled = true;
    try {
      await api("/api/context", {
        method: "POST",
        body: { project_id: idValue(projectId), author: author, key: key, body: body }
      });
      setFeedback(elements.addContextFeedback, "Context entry added.", "is-success");
      elements.contextKey.value = "";
      elements.contextBody.value = "";
      await loadContext({ quiet: true });
    } catch (error) {
      setFeedback(elements.addContextFeedback, "Context entry was not added. Cause: " + error.message + " Next action: check the selected project and server connection, then select Add context entry again.", "is-error");
    } finally {
      state.addContextBusy = false;
      if (elements.addContextSubmit) {
        elements.addContextSubmit.disabled = !(elements.contextProject.value || state.selectedProjectId);
      }
    }
  });

  elements.apiSendForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (state.apiSendBusy) return;
    const prompt = elements.apiPrompt.value.trim();
    if (!prompt) {
      setFeedback(elements.apiFeedback, "Write a prompt first, then select Send via official API.", "is-error");
      elements.apiPrompt.focus();
      return;
    }
    const provider = elements.apiProvider.value;
    const payload = {
      sender: identity(),
      prompt: prompt
    };
    const model = elements.apiModel.value.trim();
    if (model) payload.model = model;
    const approvalIdRaw = elements.apiApprovalId.value.trim();
    if (approvalIdRaw) {
      const approvalIdValue = Number(approvalIdRaw);
      if (!Number.isInteger(approvalIdValue) || approvalIdValue < 1) {
        setFeedback(elements.apiFeedback, "Approved approval id must be a whole number of 1 or more. Fix that field, or leave it blank to create a new pending approval.", "is-error");
        elements.apiApprovalId.focus();
        return;
      }
      payload.approval_id = approvalIdValue;
    }
    const conversation = selectedConversation();
    if (conversation) payload.conversation_id = conversation.id;
    setFeedback(elements.apiFeedback, "", "");
    state.apiSendBusy = true;
    const apiSendSubmit = event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
    if (apiSendSubmit) apiSendSubmit.disabled = true;
    try {
      const response = await fetch("/api/channels/" + encodeURIComponent(provider) + "/send", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await parseJson(response);
      if (response.status === 202) {
        const approval = data.approval || {};
        const approvalId = approval && approval.id !== undefined ? approval.id : "unknown";
        const summary = approval && approval.summary ? " Summary: " + approval.summary : "";
        setFeedback(elements.apiFeedback, "Approval required. Nothing was sent yet. A pending approval (" + approvalId + ") was created." + summary + " Next action: open the Approvals panel and choose Approve request or Reject request.", "is-approval");
        await loadApprovals({ quiet: true });
        return;
      }
      if (!response.ok) {
        throw new Error(data.error || ("API send failed with status " + response.status + "."));
      }
      const sentModel = data.model || model || "the server default model";
      const sentMessage = data.message || {};
      setFeedback(elements.apiFeedback, "Sent via " + (data.provider || provider) + " with " + sentModel + "." + (sentMessage && sentMessage.id !== undefined ? " Message id: " + sentMessage.id + "." : ""), "is-success");
      elements.apiPrompt.value = "";
      elements.apiApprovalId.value = "";
      await loadApprovals({ quiet: true });
      if (conversation && sentMessage && String(sentMessage.conversation_id) === String(conversation.id)) {
        await loadThread({ quiet: true });
      }
      await loadConversations({ quiet: true });
    } catch (error) {
      setFeedback(elements.apiFeedback, "API send failed. Cause: " + error.message + " Next action: check the server connection and the server-side API key setup, then select Send via official API again. Your prompt is still in the box.", "is-error");
    } finally {
      state.apiSendBusy = false;
      if (apiSendSubmit) apiSendSubmit.disabled = false;
    }
  });
}

function renderPollResults(messages, agent) {
  clearNode(elements.pollResults);
  for (const message of messages) {
    const item = make("li");
    item.appendChild(make("p", "entry-title", message.sender || "Unknown sender"));
    const metaParts = [];
    if (message.conversation_id !== undefined) metaParts.push("Conversation: " + message.conversation_id);
    if (message.kind) metaParts.push(message.kind);
    if (message.created_at) metaParts.push(formatTime(message.created_at));
    if (message.recipient) metaParts.push("Addressed to: " + message.recipient);
    item.appendChild(make("p", "entry-meta", metaParts.join(". ")));
    item.appendChild(make("p", "entry-body", message.body || ""));
    if (message.conversation_id !== undefined && message.conversation_id !== null) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button secondary small";
      button.textContent = "Open conversation " + message.conversation_id;
      const conversationId = message.conversation_id;
      button.addEventListener("click", function () {
        selectConversation(conversationId, true);
        setFeedback(elements.pollFeedback, "Opened conversation " + conversationId + " from the check results for " + agent + ".", "is-success");
      });
      item.appendChild(button);
    }
    elements.pollResults.appendChild(item);
  }
}

async function refreshQuiet() {
  if (document.hidden) return;
  await checkHealth();
  await loadTabData(state.activeTab, true);
  if (state.activeTab !== "waiting") await loadApprovalBadge();
}

let liveEventSource = null;
let liveReconnectTimer = null;
let liveRetryDelayMs = 1000;

function scheduleLiveReconnect() {
  if (liveReconnectTimer) return;
  const delay = liveRetryDelayMs;
  liveRetryDelayMs = Math.min(30000, Math.max(1000, liveRetryDelayMs * 2));
  liveReconnectTimer = setTimeout(function () {
    liveReconnectTimer = null;
    connectLiveEvents();
  }, delay);
}

function connectLiveEvents() {
  if (typeof EventSource === "undefined") return;
  if (liveEventSource) return;
  let source;
  try {
    source = new EventSource("/api/events");
  } catch {
    scheduleLiveReconnect();
    return;
  }
  liveEventSource = source;
  source.addEventListener("message", function (event) {
    liveRetryDelayMs = 1000;
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!payload || typeof payload.type !== "string") return;
    const kind = payload.type;
    if (kind === "hello" || kind === "health") {
      checkHealth();
    } else if (kind === "message" || kind === "conversation" || kind === "relay" || kind === "approval") {
      loadTabData(state.activeTab, true);
    } else if (kind === "remote" || kind === "tunnel") {
      loadRemoteSettings();
      loadTunnelStatus();
    } else if (kind === "agent") {
      loadAgents({ quiet: true });
    } else if (kind === "task") {
      loadTasks({ quiet: true });
    }
  });
  source.addEventListener("error", function () {
    try { source.close(); } catch { /* already closed */ }
    if (liveEventSource === source) liveEventSource = null;
    scheduleLiveReconnect();
  });
}

async function bootstrapSession() {
  try {
    await fetch("/api/session-bootstrap", { credentials: "same-origin" });
  } catch {
    elements.connectionService.textContent = "Session bootstrap did not reach the server. The health check below shows the current connection state.";
  }
}

async function init() {
  const ids = [
    "identityInput", "connectionState", "connectionService", "retryHealthButton",
    "conversationListStatus", "conversationList", "conversationListEmpty",
    "threadTitle", "threadMeta", "threadStatus", "threadMessages",
    "composeForm", "composeBody", "composeRecipient", "composeKind", "composeNote", "composeFeedback", "composeSubmit",
    "apiSendForm", "apiProvider", "apiModel", "apiPrompt", "apiApprovalId", "apiFeedback", "apiSendContext",
    "newConversationForm", "newConvTitle", "newConvProject", "newConvChannel", "newConversationFeedback",
    "pairLeft", "pairRight", "pairFeedback", "pairPresetChatGptClaude", "pairPresetGeminiClaude", "pairPresetChatGptGemini", "agentsPill",
    "agentsStatus", "agentList", "agentsEmpty", "registerAgentForm", "agentName", "agentKind", "agentCapabilities", "registerAgentFeedback",
    "sites-block", "sitesHeading", "sitesStatus", "siteList", "sitesEmpty",
    "pollForm", "pollAgent", "pollFeedback", "pollStatus", "pollResults", "resetPollButton",
    "taskStatusFilter", "tasksStatus", "taskList", "tasksEmpty", "createTaskForm", "taskTitle", "taskBody", "taskAssignee", "agentNameList",
    "taskCapability", "taskPriority", "taskProject", "taskConversation", "createTaskFeedback",
    "approvalsStatus", "approvalList", "approvalsEmpty",
    "relayHeading", "relayMode", "relaySettingsFeedback", "relayStatus", "relayList", "relayEmpty",
    "remoteSettingsForm", "remoteEnabled", "remoteTunnelHost", "remoteAutoApprove", "remoteStatus", "remoteFeedback", "saveTunnelHostButton",
    "startTunnelButton", "stopTunnelButton", "tunnelStatus", "mcpUrlBlock", "mcpUrlField", "copyMcpButton", "copyMcpFeedback",
    "createProjectForm", "projectName", "projectRootPath", "createProjectFeedback",
    "contextProject", "projectsStatus", "contextStatus", "contextList", "contextEmpty",
    "addContextForm", "contextAuthor", "contextKey", "contextBody", "addContextFeedback", "addContextSubmit",
    "tokenStatus", "tokenField", "showTokenCheckbox", "tokenFeedback", "copyTokenButton", "loadTokenButton", "rotateTokenButton", "rotateTokenStatus",
    "allowExtensionButton", "pairingCodeField", "copyPairingButton",
    "serverPillDot", "tunnelPillDot", "tunnelPillText", "copyGeminiHeaderButton", "headerCopyFeedback", "agentsPillDot", "agentsCount",
    "conversationSearch", "conversationsErrorBanner", "conversationsErrorText", "conversationRetryButton",
    "participantList", "autoToggle", "kickoffFirstToggle", "maxTurnsInput", "turnCounter", "stopAutoButton", "deleteChatButton", "kickoffButton", "kickoffFeedback",
    "quickPairPanel", "hubParticipantList", "hubPickCount", "hubEmpty", "hubTitle", "hubMaxTurns", "hubRoutingMode", "hubJudgeField", "hubJudgeSelect",
    "hubContextFile", "hubAttachDiff", "hubDiffField", "hubDiffText", "hubFeedback", "hubStartButton",
    "routingModeSelect", "chatJudgeField", "chatJudgeSelect", "routingFeedback", "copySummaryButton", "copySummaryFeedback",
    "rolesPanel", "rolesList", "rolesFeedback", "composeHint",
    "autoFeedback", "pauseBanner", "pauseBannerText", "continueAutoButton", "stopAutoBannerButton",
    "skipLink", "viewTabs", "approvalsBadge", "tab-chats", "tab-waiting", "tab-connections", "tab-tasks",
    "panel-chats", "panel-waiting", "panel-connections", "panel-tasks",
    "conversationsHeading",
    "compat-batch", "compatAgentList", "compatScope", "compatProject", "compatProjectField",
    "compatBatchButton", "compatApproveButton", "compatRejectButton", "compatFeedback", "compatResults",
    "launchAgentSelect", "launchProjectInput", "launchAgentButton", "launchApproveButton",
    "launchRejectButton", "launchStopButton", "launchFeedback"
  ];
  for (const id of ids) elements[id] = byId(id);

  let savedIdentity = "user";
  try {
    savedIdentity = localStorage.getItem("agentBridgeIdentity") || "user";
  } catch {
    savedIdentity = "user";
  }
  elements.identityInput.value = savedIdentity;
  elements.contextAuthor.value = savedIdentity;

  let savedTab = "chats";
  try {
    savedTab = localStorage.getItem(TAB_STORAGE_KEY) || "chats";
  } catch {
    savedTab = "chats";
  }
  if (!TAB_IDS.includes(savedTab)) savedTab = "chats";

  bindEvents();
  renderCompatAgents();
  updateCompatScope();
  updateLaunchControls();
  activateTab(savedTab, { focusTab: false, load: false });
  renderThreadEmpty();
  await bootstrapSession();
  await checkHealth();

  await Promise.allSettled([
    loadAgents({ quiet: false }),
    loadSites({ quiet: false }),
    loadProjects({ quiet: false }),
    loadConversations({ quiet: false }),
    loadTasks({ quiet: false }),
    loadApprovals({ quiet: false }),
    loadRelayPending({ quiet: false }),
    loadRelaySettings(),
    loadRemoteSettings(),
    loadTunnelStatus(),
    loadToken()
  ]);
  if (!state.selectedProjectId && state.projects.length) {
    state.selectedProjectId = state.projects[0].id;
    elements.contextProject.value = String(state.selectedProjectId);
  }
  await loadContext({ quiet: false });
  if (state.conversations.length && !state.selectedConversationId) {
    state.selectedConversationId = state.conversations[0].id;
    renderConversations();
    await loadThread({ quiet: false });
  }

  connectLiveEvents();

  setInterval(function () {
    refreshQuiet();
  }, 5000);
}

document.addEventListener("DOMContentLoaded", init);
