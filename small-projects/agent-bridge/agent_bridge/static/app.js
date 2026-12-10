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

function showFeedback(node, text, kind) {
  if (node) node.hidden = false;
  setFeedback(node, text, kind);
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

function requiredValue(input, label) {
  return input.value.trim();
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
