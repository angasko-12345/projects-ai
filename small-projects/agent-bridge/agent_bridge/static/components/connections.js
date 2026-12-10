// Agent Bridge connections component.
// Owns: agents list, sites list, remote settings, tunnel controls,
// token and pairing, compat batch, register agent, API send form.
// Launch block lives in composer.js; this file keeps compat only.
// ES module. Talks only to the locked lib contract plus window registries.
import { api, parseJson, copyText } from "../lib/api.mjs";
import { nextLoaderSeq, loaderIsCurrent } from "../lib/state.mjs";
import {
  make, clearNode, setNote, setFeedback, showFeedback, rebuildSelect,
  formatTime, friendlyChannel, participantLabel, buildAgentLabelMap, setDot, CHANNELS
} from "../lib/dom.mjs";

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
  { value: "antigravity-ide", label: "Antigravity IDE" },
  { value: "aider", label: "Aider", note: "Manual setup only" }
];
const LAUNCH_AGENT_LABELS = { codex: "Codex", opencode: "OpenCode" };
const TUNNEL_STATES = ["off", "starting", "running", "failed"];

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
  const state = resolveState();
  const list = Array.isArray(state.conversations) ? state.conversations : [];
  return list.find(function (item) { return String(item.id) === String(state.selectedConversationId); }) || null;
}
function compatAgentLabel(value) {
  const key = String(value || "");
  for (const agent of COMPAT_AGENTS) {
    if (agent.value === key) return agent.label;
  }
  return LAUNCH_AGENT_LABELS[key] || key;
}
async function loadApprovalBadgeQuiet() {
  const fn = ab("loadApprovalBadge");
  if (fn) {
    try { await fn(); } catch { void 0; }
  }
}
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
function updateTunnelPill() {
  const pillState = resolveState();
  const tunnelState = (pillState.tunnel && pillState.tunnel.state) || "off";
  const host = (pillState.tunnel && pillState.tunnel.tunnel_host) || (pillState.remoteSettings && pillState.remoteSettings.tunnel_host) || "";
  const url = tunnelMcpUrl({ url: pillState.tunnel ? pillState.tunnel.url : "", tunnel_host: host });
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
  const pillText = el("tunnelPillText");
  if (pillText) pillText.textContent = text;
  setDot(el("tunnelPillDot"), dot);
  const copyBtn = el("copyGeminiHeaderButton");
  if (copyBtn) copyBtn.hidden = !url;
}

// ---------- Agents and sites ----------
function renderSites() {
  const container = el("siteList");
  if (!container) return;
  const state = resolveState();
  const sites = Array.isArray(state.sites) ? state.sites : [];
  clearNode(container);
  const empty = el("sitesEmpty");
  if (empty) empty.hidden = sites.length !== 0;
  for (const site of sites) {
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
    container.appendChild(item);
  }
}
async function loadSites(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("sites");
  const status = el("sitesStatus");
  if (!quiet && status) setNote(status, "Loading web chats.", false);
  try {
    const data = await api("/api/sites");
    if (!loaderIsCurrent("sites", seq)) return;
    patchState({ sites: Array.isArray(data.sites) ? data.sites : [] });
    renderSites();
    if (status && (!quiet || status.classList.contains("is-error"))) {
      const fresh = resolveState();
      setNote(status, (Array.isArray(fresh.sites) ? fresh.sites.length : 0) + " web chats loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("sites", seq)) return;
    if (status) {
      setNote(status, "Web chats could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Connections tab or reload the page.", true);
    }
  }
}
function renderAgents() {
  const container = el("agentList");
  if (!container) return;
  const state = resolveState();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  clearNode(container);
  const empty = el("agentsEmpty");
  if (empty) empty.hidden = agents.length !== 0;
  const reported = agents.filter(function (agent) { return typeof agent.online === "boolean"; });
  const onlineCount = reported.length
    ? reported.filter(function (agent) { return agent.online; }).length
    : agents.length;
  const countNode = el("agentsCount");
  if (countNode) countNode.textContent = String(onlineCount);
  setDot(el("agentsPillDot"), onlineCount > 0 ? "green" : "gray");
  const agentsPill = el("agentsPill") || byId("agentsPill");
  if (agentsPill) {
    const names = [];
    const labels = agentLabels();
    for (const agent of agents) {
      const label = participantLabel(agent, labels);
      if (label && !names.includes(label)) names.push(label);
    }
    if (names.length) agentsPill.title = "Connected tabs and agents: " + names.join(", ");
    else agentsPill.removeAttribute("title");
  }
  for (const agent of agents) {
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
    container.appendChild(item);
  }
  renderRadar();
}
function populateAgentSelects() {
  const state = resolveState();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  const recipientSelect = el("composeRecipient");
  if (recipientSelect) {
    const previousRecipient = recipientSelect.value;
    clearNode(recipientSelect);
    const noRecipient = make("option", "", "No recipient");
    noRecipient.value = "";
    recipientSelect.appendChild(noRecipient);
    if (agents.length) {
      const group = document.createElement("optgroup");
      group.label = "Agents";
      for (const agent of agents) {
        const option = make("option", "", agent.display_label || agent.name || String(agent.id || ""));
        option.value = String(agent.name || "");
        group.appendChild(option);
      }
      recipientSelect.appendChild(group);
    }
    const channelGroup = document.createElement("optgroup");
    channelGroup.label = "Channels";
    const channels = Array.isArray(CHANNELS) ? CHANNELS : [];
    for (const channel of channels) {
      const option = make("option", "", channel);
      option.value = channel;
      channelGroup.appendChild(option);
    }
    recipientSelect.appendChild(channelGroup);
    if (previousRecipient && Array.from(recipientSelect.options).some(function (item) { return item.value === previousRecipient; })) {
      recipientSelect.value = previousRecipient;
    }
  }
  const pollSelect = el("pollAgent");
  if (pollSelect) {
    rebuildSelect(pollSelect, agents.map(function (agent) {
      return { value: agent.name || "", label: agent.name || "Unnamed agent" };
    }), true);
    if (!agents.length) {
      rebuildSelect(pollSelect, [{ value: "", label: "No agents registered" }], false);
    }
  }
  const populatePairs = ab("populatePairSelects");
  if (populatePairs) populatePairs();
  const renderHub = ab("renderHubParticipants");
  if (renderHub) renderHub();
  const current = selectedConversation();
  if (current) {
    const renderRouting = ab("renderRoutingControls");
    if (renderRouting) renderRouting(current);
  }
  const nameList = el("agentNameList");
  if (nameList) {
    clearNode(nameList);
    for (const agent of agents) {
      if (!agent.name) continue;
      const option = document.createElement("option");
      option.value = agent.name;
      nameList.appendChild(option);
    }
  }
}
async function loadAgents(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("agents");
  const status = el("agentsStatus");
  if (!quiet && status) setNote(status, "Loading agents.", false);
  try {
    const data = await api("/api/agents");
    if (!loaderIsCurrent("agents", seq)) return;
    patchState({ agents: Array.isArray(data.agents) ? data.agents : [] });
    renderAgents();
    populateAgentSelects();
    const fresh = resolveState();
    if (status && (!quiet || status.classList.contains("is-error"))) {
      setNote(status, (Array.isArray(fresh.agents) ? fresh.agents.length : 0) + " agents loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("agents", seq)) return;
    if (status) {
      setNote(status, "Agents could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
    }
  }
}

// ---------- System Radar (PR2) ----------
let radarAlertsEnabled = false;
let radarAudioContext = null;
const radarLastSeenAuto = {};
const radarChecking = new Set();

function setRadarFeedback(text, kind) {
  const node = el("radarFeedback");
  if (node) setFeedback(node, text, kind);
}

function radarAgentLabel(agent) {
  return agent.display_label || agent.name || String(agent.participant_id || "Unnamed agent");
}

function radarConversationsFor(agent) {
  const state = resolveState();
  const keys = [agent.participant_id, agent.name].filter(Boolean).map(String);
  const titles = [];
  for (const conversation of Array.isArray(state.conversations) ? state.conversations : []) {
    const entries = Array.isArray(conversation.participants) ? conversation.participants : [];
    const hit = entries.some(function (entry) {
      const id = typeof entry === "string" ? entry : entry && (entry.participant_id || entry.id || entry.name || "");
      return keys.includes(String(id));
    });
    if (hit) titles.push(conversation.title || ("Conversation " + conversation.id));
  }
  return titles;
}

function radarAgentMeta(agent) {
  const parts = [];
  if (agent.kind) parts.push("Kind: " + agent.kind);
  if (agent.channel) parts.push(friendlyChannel(agent.channel));
  if (agent.participant_id) parts.push(String(agent.participant_id));
  if (Array.isArray(agent.capabilities) && agent.capabilities.length) parts.push("Capabilities: " + agent.capabilities.join(", "));
  if (agent.last_seen_at) parts.push("Last seen: " + formatTime(agent.last_seen_at));
  return parts.join(". ");
}

function prepareLaunchForAgent(agent) {
  const label = radarAgentLabel(agent);
  const select = el("launchAgentSelect");
  const haystack = [agent.name, agent.participant_id, agent.display_label, agent.kind].filter(Boolean).join(" ").toLowerCase();
  let wanted = "";
  if (haystack.includes("opencode")) wanted = "opencode";
  else if (haystack.includes("codex")) wanted = "codex";
  else if (select && agent.name && Array.from(select.options || []).some(function (option) { return option.value === String(agent.name); })) {
    wanted = String(agent.name);
  }
  if (!select || !wanted) {
    setRadarFeedback(label + " is registered, but the launch block only offers Codex and OpenCode right now. Nothing was filled in.", "is-error");
    return false;
  }
  select.value = wanted;
  const activate = ab("activateTab");
  if (activate) activate("chats", { focusTab: false, load: false });
  if (typeof select.focus === "function") select.focus();
  const conversation = selectedConversation();
  setRadarFeedback(
    "Launch block filled with " + label + ". " + (conversation ? "Pick the project folder, then select Launch agent session." : "Select a conversation first, then pick the project folder and select Launch agent session."),
    "is-success"
  );
  return true;
}

function renderRadarList(container, emptyNode, agents, kindLabel, withLaunch) {
  if (!container) return;
  clearNode(container);
  if (emptyNode) emptyNode.hidden = agents.length !== 0;
  for (const agent of agents) {
    const item = make("li");
    item.appendChild(make("p", "entry-title", radarAgentLabel(agent)));
    const meta = radarAgentMeta(agent);
    if (meta) item.appendChild(make("p", "entry-meta", meta));
    if (typeof agent.online === "boolean") {
      const stateLine = make("p", "entry-meta");
      const dot = make("span", "status-dot" + (agent.online ? " is-online" : ""));
      dot.setAttribute("aria-hidden", "true");
      stateLine.appendChild(dot);
      stateLine.appendChild(document.createTextNode(agent.online ? "Online" : "Offline"));
      item.appendChild(stateLine);
    }
    const conversations = radarConversationsFor(agent);
    if (conversations.length) {
      item.appendChild(make("p", "entry-meta", "In conversation: " + conversations.join(", ")));
    }
    if (kindLabel === "tab") {
      item.appendChild(make("p", "entry-meta", "Live tab controls (Test and Teach) live in that tab panel in Brave."));
      const controlsBtn = make("button", "button secondary small", "Tab controls");
      controlsBtn.type = "button";
      controlsBtn.setAttribute("aria-label", "Where are the controls for " + radarAgentLabel(agent));
      controlsBtn.addEventListener("click", function () {
        setRadarFeedback("Open the " + radarAgentLabel(agent) + " tab, then use Test and Teach in its Agent Bridge panel. Only that panel can reach the page, so the live buttons stay there.", "is-approval");
      });
      item.appendChild(controlsBtn);
    }
    if (withLaunch) {
      const launchBtn = make("button", "button secondary small", "Launch");
      launchBtn.type = "button";
      launchBtn.dataset.radarLaunch = "1";
      launchBtn.setAttribute("aria-label", "Fill the launch block with " + radarAgentLabel(agent));
      launchBtn.addEventListener("click", function () { prepareLaunchForAgent(agent); });
      item.appendChild(launchBtn);
    }
    container.appendChild(item);
  }
}

function renderRadar() {
  const state = resolveState();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  const tabs = agents.filter(function (agent) { return agent.kind === "browser"; });
  const coding = agents.filter(function (agent) { return agent.kind === "coding" || agent.kind === "api"; });
  renderRadarList(el("radarTabList"), el("radarTabsEmpty"), tabs, "tab", false);
  renderRadarList(el("radarCodingList"), el("radarCodingEmpty"), coding, "coding", true);
  const status = el("radarStatus");
  if (status) {
    setNote(status, tabs.length + " chat tab(s) and " + coding.length + " coding helper(s) are known to this server right now.", false);
  }
  const url = tunnelMcpUrl({
    url: state.tunnel ? state.tunnel.url : "",
    tunnel_host: (state.tunnel && state.tunnel.tunnel_host) || (state.remoteSettings && state.remoteSettings.tunnel_host)
  });
  const tunnelText = el("radarTunnelText");
  if (tunnelText) tunnelText.textContent = url ? "Gemini tunnel URL is ready: " + url : "Gemini tunnel URL is not ready yet.";
  const copyBtn = el("radarCopyGeminiButton");
  if (copyBtn) copyBtn.disabled = !url;
}

function radarAutoSnapshot(conversation) {
  return {
    state: String((conversation && conversation.auto_state) || "off").toLowerCase(),
    used: Number((conversation && conversation.auto_turns_used) || 0),
    max: Number((conversation && conversation.max_turns) || 5)
  };
}

function radarChimeEnabled() {
  const toggle = el("alertChimeToggle");
  if (toggle && typeof toggle.checked === "boolean") return toggle.checked;
  try { return localStorage.getItem("agentBridgeAlertChime") !== "0"; } catch { return true; }
}

function playRadarChime() {
  if (!radarChimeEnabled()) return;
  try {
    const AudioCtor = typeof window !== "undefined" ? (window.AudioContext || window.webkitAudioContext) : null;
    if (!AudioCtor) return;
    if (!radarAudioContext) radarAudioContext = new AudioCtor();
    const now = radarAudioContext.currentTime || 0;
    const osc = radarAudioContext.createOscillator();
    const gain = radarAudioContext.createGain();
    osc.type = "sine";
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.12, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.18);
    osc.connect(gain);
    gain.connect(radarAudioContext.destination);
    osc.start(now);
    osc.stop(now + 0.2);
  } catch { void 0; }
}

function notifyRadar(title, body) {
  let sent = false;
  if (typeof Notification !== "undefined" && Notification.permission === "granted") {
    try {
      new Notification(title, { body: body });
      sent = true;
    } catch { sent = false; }
  }
  if (sent) playRadarChime();
  return sent;
}

async function enableDesktopAlerts() {
  const fb = el("alertsFeedback");
  const button = el("enableAlertsButton");
  if (typeof Notification === "undefined") {
    if (fb) setFeedback(fb, "Desktop alerts are not available in this browser.", "is-error");
    return false;
  }
  let permission = Notification.permission;
  if (permission !== "granted") {
    // This click handler is the only place permission is ever requested.
    try { permission = await Notification.requestPermission(); } catch { permission = "denied"; }
  }
  if (permission !== "granted") {
    if (fb) setFeedback(fb, "Desktop alerts were not turned on. Allow notifications for this site in the browser, then select Enable Desktop Alerts again.", "is-error");
    return false;
  }
  radarAlertsEnabled = true;
  const state = resolveState();
  for (const conversation of Array.isArray(state.conversations) ? state.conversations : []) {
    radarLastSeenAuto[String(conversation.id)] = radarAutoSnapshot(conversation);
  }
  if (button) {
    button.textContent = "Desktop Alerts On";
    button.disabled = true;
  }
  if (fb) setFeedback(fb, "Desktop alerts on. You will be notified here when Auto-Talk pauses at the turn limit.", "is-success");
  return true;
}

function sendTestAlert() {
  const fb = el("alertsFeedback");
  if (typeof Notification === "undefined") {
    if (fb) setFeedback(fb, "Desktop alerts are not available in this browser.", "is-error");
    return false;
  }
  if (Notification.permission !== "granted") {
    if (fb) setFeedback(fb, "Desktop alerts are not on yet. Use Enable Desktop Alerts above first, then send a test alert. This does not ask for permission again.", "is-error");
    return false;
  }
  const sent = notifyRadar("Agent Bridge test alert", "Test alert from System Radar. If you can read this, desktop alerts are working.");
  if (fb) setFeedback(fb, sent ? "Test alert sent." : "Test alert could not be shown. Check notification permission for this site, then try again.", sent ? "is-success" : "is-error");
  return sent;
}

async function checkRadarConversation(id) {
  const key = String(id);
  if (radarChecking.has(key)) return;
  radarChecking.add(key);
  try {
    const data = await api("/api/conversations/" + encodeURIComponent(id));
    const conversation = data && data.conversation ? data.conversation : data;
    if (!conversation || conversation.id === undefined) return;
    const next = radarAutoSnapshot(conversation);
    const previous = radarLastSeenAuto[key];
    radarLastSeenAuto[key] = next;
    if (!previous) return;
    const hitLimit = next.max > 0 && next.used >= next.max && previous.used < next.max;
    const becamePaused = next.state === "paused" && previous.state !== "paused";
    if (hitLimit || becamePaused) {
      const title = conversation.title || ("Conversation " + conversation.id);
      notifyRadar("Auto-Talk paused", title + " paused at the turn limit (" + next.used + "/" + next.max + "). Open Agent Bridge to continue or stop it.");
    }
  } catch { void 0; } finally {
    radarChecking.delete(key);
  }
}

async function handleRadarLiveEvent(payload) {
  if (!radarAlertsEnabled) return;
  if (!payload || (payload.type !== "message" && payload.type !== "conversation")) return;
  let directId = payload.conversation_id;
  if (directId === undefined || directId === null) directId = payload.conversationId;
  if ((directId === undefined || directId === null) && payload.data && typeof payload.data === "object") {
    directId = payload.data.conversation_id !== undefined ? payload.data.conversation_id : payload.data.conversationId;
  }
  if (directId !== undefined && directId !== null && directId !== "") {
    await checkRadarConversation(directId);
    return;
  }
  const state = resolveState();
  for (const conversation of Array.isArray(state.conversations) ? state.conversations : []) {
    if (radarLastSeenAuto[String(conversation.id)] || conversation.auto_relay || conversation.auto_state) {
      await checkRadarConversation(conversation.id);
    }
  }
}

// ---------- Compat batch ----------
function renderCompatAgents() {
  const container = el("compatAgentList");
  if (!container) return;
  const previouslyChecked = new Set();
  const existing = container.querySelectorAll("input.compat-agent-check");
  for (const input of existing) {
    if (input.checked) previouslyChecked.add(String(input.value || ""));
  }
  clearNode(container);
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
    container.appendChild(row);
  }
}
function updateCompatScope() {
  const scopeEl = el("compatScope");
  const isProject = scopeEl && scopeEl.value === "project";
  const field = el("compatProjectField");
  if (field) field.hidden = !isProject;
  const projectEl = el("compatProject");
  if (projectEl) projectEl.hidden = !isProject;
}
function checkedCompatAgents() {
  const container = el("compatAgentList");
  if (!container) return [];
  const inputs = container.querySelectorAll("input.compat-agent-check");
  const picked = [];
  for (const input of inputs) {
    if (input.checked && input.value) picked.push(String(input.value));
  }
  return picked;
}
function setCompatDecisionVisible(visible) {
  const approve = el("compatApproveButton");
  const reject = el("compatRejectButton");
  if (approve) approve.hidden = !visible;
  if (reject) reject.hidden = !visible;
}
function renderCompatResults(results) {
  const container = el("compatResults");
  if (!container) return;
  clearNode(container);
  const list = Array.isArray(results) ? results : [];
  container.hidden = list.length === 0;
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
    container.appendChild(item);
  }
}
async function submitCompatBatch() {
  const state = resolveState();
  if (state.compatBusy) return;
  const fb = el("compatFeedback");
  if (!fb) return;
  const agents = checkedCompatAgents();
  if (!agents.length) {
    showFeedback(fb, "Pick at least one agent first, then select Connect selected agents again.", "is-error");
    return;
  }
  const scopeEl = el("compatScope");
  const scope = scopeEl && scopeEl.value === "project" ? "project" : "user";
  const projectEl = el("compatProject");
  const project = projectEl ? projectEl.value.trim() : "";
  if (scope === "project" && !project) {
    showFeedback(fb, "Type the project folder on this machine first, then select Connect selected agents again.", "is-error");
    if (projectEl) projectEl.focus();
    return;
  }
  const body = { agents: agents, scope: scope };
  if (scope === "project") body.project = project;
  patchState({ compatBusy: true, compatApprovalId: null });
  const batchBtn = el("compatBatchButton");
  if (batchBtn) batchBtn.disabled = true;
  setCompatDecisionVisible(false);
  const resultsNode = el("compatResults");
  if (resultsNode) {
    clearNode(resultsNode);
    resultsNode.hidden = true;
  }
  setFeedback(fb, "", "");
  try {
    const data = await api("/api/compat/batch", { method: "POST", body: body });
    const approval = data && data.approval ? data.approval : data;
    const approvalId = approval && approval.id !== undefined ? approval.id : null;
    if (approvalId === null || approvalId === "") throw new Error("The reply did not include an approval number.");
    patchState({ compatApprovalId: approvalId });
    setCompatDecisionVisible(true);
    showFeedback(fb, "Approval created (#" + approvalId + "). Approve it in Waiting on You, then it connects automatically.", "is-approval");
    await loadApprovalBadgeQuiet();
  } catch (error) {
    showFeedback(fb, "Agents were not connected. Cause: " + error.message + " Next action: check the server connection in the header, then select Connect selected agents again.", "is-error");
  } finally {
    patchState({ compatBusy: false });
    if (batchBtn) batchBtn.disabled = false;
  }
}
async function decideCompatBatch(decision) {
  const state = resolveState();
  if (state.compatBusy) return;
  const fb = el("compatFeedback");
  if (!fb) return;
  const approvalId = state.compatApprovalId;
  if (approvalId === null || approvalId === undefined || approvalId === "") {
    showFeedback(fb, "No connection request is waiting here. Select Connect selected agents first, then approve or reject it.", "is-error");
    return;
  }
  patchState({ compatBusy: true });
  const batchBtn = el("compatBatchButton");
  const approveBtn = el("compatApproveButton");
  const rejectBtn = el("compatRejectButton");
  if (batchBtn) batchBtn.disabled = true;
  if (approveBtn) approveBtn.disabled = true;
  if (rejectBtn) rejectBtn.disabled = true;
  try {
    const data = await api("/api/compat/batch/decide", {
      method: "POST",
      body: { approval_id: approvalId, decision: decision }
    });
    patchState({ compatApprovalId: null });
    setCompatDecisionVisible(false);
    if (decision === "reject") {
      const resultsNode = el("compatResults");
      if (resultsNode) {
        clearNode(resultsNode);
        resultsNode.hidden = true;
      }
      showFeedback(fb, "Connection request rejected. Nothing was connected. Pick agents again, then select Connect selected agents if you want to try again.", "is-approval");
    } else {
      const results = data && Array.isArray(data.results) ? data.results : [];
      renderCompatResults(results);
      if (results.length) {
        showFeedback(fb, "Connecting finished. See the result for each agent below.", "is-success");
      } else {
        showFeedback(fb, "Approval recorded, but no agent results came back. Next action: open Waiting on You to check, or select Connect selected agents to try again.", "is-approval");
      }
    }
    await loadApprovalBadgeQuiet();
  } catch (error) {
    showFeedback(fb, "The connection decision was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then select Approve or Reject again, or decide in Waiting on You.", "is-error");
  } finally {
    patchState({ compatBusy: false });
    if (batchBtn) batchBtn.disabled = false;
    if (approveBtn) approveBtn.disabled = false;
    if (rejectBtn) rejectBtn.disabled = false;
  }
}

// ---------- Remote settings and tunnel ----------
function renderRemoteSettings(settings) {
  nextLoaderSeq("remoteSettings");
  const next = {
    enabled: Boolean(settings && settings.enabled),
    tunnel_host: settings && settings.tunnel_host ? String(settings.tunnel_host) : null,
    auto_approve: Boolean(settings && settings.auto_approve)
  };
  patchState({ remoteSettings: next });
  const enabledEl = el("remoteEnabled");
  if (enabledEl) enabledEl.checked = next.enabled;
  const autoEl = el("remoteAutoApprove");
  if (autoEl) autoEl.checked = next.auto_approve;
  const hostEl = el("remoteTunnelHost");
  if (hostEl && document.activeElement !== hostEl) hostEl.value = next.tunnel_host || "";
  let statusText;
  if (!next.enabled) {
    statusText = "Gemini connection is off.";
  } else if (next.tunnel_host) {
    statusText = "Gemini connection is on. Tunnel host: " + next.tunnel_host + ".";
  } else {
    statusText = "Gemini connection is on, tunnel host not set yet.";
  }
  const status = el("remoteStatus");
  if (status) setNote(status, statusText, false);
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
    const status = el("remoteStatus");
    if (status) {
      setNote(status, "Gemini connection status is unavailable until settings load. Check the server connection, then reopen this tab.", true);
    }
    setFeedback(el("remoteFeedback"), "Gemini connection settings could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Connections tab or reload the page.", "is-error");
    return null;
  }
}
async function saveRemoteSettings(patch, successText) {
  const controls = [el("remoteEnabled"), el("remoteTunnelHost"), el("remoteAutoApprove"), el("saveTunnelHostButton")];
  for (const control of controls) {
    if (control) control.disabled = true;
  }
  setFeedback(el("remoteFeedback"), "", "");
  try {
    const data = await api("/api/remote/settings", { method: "POST", body: patch });
    renderRemoteSettings(data);
    setFeedback(el("remoteFeedback"), successText, "is-success");
    return true;
  } catch (error) {
    setFeedback(el("remoteFeedback"), "Gemini connection setting was not saved. Cause: " + error.message + " Next action: check the server connection in the header, then try again. The previous setting is still in effect.", "is-error");
    return false;
  } finally {
    for (const control of controls) {
      if (control) control.disabled = false;
    }
  }
}
function renderTunnelStatus(data) {
  nextLoaderSeq("tunnelStatus");
  const state = resolveState();
  const rawState = data && typeof data.state === "string" ? data.state : "off";
  const tunnelState = TUNNEL_STATES.includes(rawState) ? rawState : "off";
  const host = data && data.tunnel_host ? String(data.tunnel_host) : "";
  const error = data && data.error ? String(data.error) : "";
  const verified = Boolean(data && data.verified);
  const url = tunnelMcpUrl(data);
  const previousUrl = state.tunnel ? state.tunnel.url : "";
  const busyFlag = state.tunnelBusy;
  patchState({
    tunnel: {
      state: tunnelState,
      url: url,
      tunnel_host: host || null,
      error: error || null,
      verified: verified
    }
  });
  const status = el("tunnelStatus");
  if (status) {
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
    setNote(status, text, isError);
  }
  const busy = Boolean(busyFlag);
  const active = tunnelState === "running" || tunnelState === "starting";
  const startBtn = el("startTunnelButton");
  if (startBtn) {
    startBtn.disabled = busy || tunnelState === "starting";
    startBtn.textContent = busyFlag === "start" ? "Starting tunnel..." : "Start tunnel automatically";
  }
  const stopBtn = el("stopTunnelButton");
  if (stopBtn) {
    stopBtn.hidden = !active;
    stopBtn.disabled = busy;
  }
  const urlBlock = el("mcpUrlBlock");
  if (urlBlock) urlBlock.hidden = !(tunnelState === "running" && Boolean(url));
  const urlField = el("mcpUrlField");
  if (urlField && document.activeElement !== urlField) urlField.value = url;
  if (previousUrl !== url) setFeedback(el("copyMcpFeedback"), "", "");
  updateTunnelPill();
  renderRadar();
}
async function loadTunnelStatus() {
  const seq = nextLoaderSeq("tunnelStatus");
  try {
    const data = await api("/api/remote/tunnel/status");
    if (!loaderIsCurrent("tunnelStatus", seq)) return;
    renderTunnelStatus(data);
  } catch (error) {
    if (!loaderIsCurrent("tunnelStatus", seq)) return;
    const status = el("tunnelStatus");
    if (status) {
      setNote(status, "Tunnel status is unavailable. Cause: " + error.message + " Next action: check the server connection in the header, then reopen the Connections tab or reload the page.", true);
    }
  }
}
async function startTunnel() {
  const state = resolveState();
  if (state.tunnelBusy) return;
  const previous = state.tunnel;
  patchState({ tunnelBusy: "start" });
  renderTunnelStatus({ state: "starting", url: null, tunnel_host: previous ? previous.tunnel_host : null, error: null, verified: false });
  setFeedback(el("remoteFeedback"), "", "");
  try {
    // The server can spend up to 60 seconds publishing and verifying, so this call gets a 90 second timeout.
    const data = await api("/api/remote/tunnel/start", { method: "POST", body: {}, timeoutMs: 90000 });
    patchState({ tunnelBusy: false });
    renderTunnelStatus(data);
    const fresh = resolveState();
    if (fresh.tunnel && fresh.tunnel.state !== "running" && fresh.tunnel.state !== "failed") {
      setFeedback(el("remoteFeedback"), "The tunnel did not reach a running state. Next action: read the tunnel status line above, then select Start tunnel automatically again.", "is-error");
    }
    await loadRemoteSettings();
  } catch (error) {
    patchState({ tunnelBusy: false });
    renderTunnelStatus(previous);
    setFeedback(el("remoteFeedback"), "The tunnel did not start. Cause: " + error.message + " Next action: check the server connection in the header, then select Start tunnel automatically again.", "is-error");
  } finally {
    patchState({ tunnelBusy: false });
    renderTunnelStatus(resolveState().tunnel || previous);
  }
}
async function stopTunnel() {
  const state = resolveState();
  if (state.tunnelBusy) return;
  patchState({ tunnelBusy: "stop" });
  renderTunnelStatus(state.tunnel);
  setFeedback(el("remoteFeedback"), "", "");
  try {
    const data = await api("/api/remote/tunnel/stop", { method: "POST", body: {} });
    patchState({ tunnelBusy: false });
    renderTunnelStatus(data);
  } catch (error) {
    patchState({ tunnelBusy: false });
    setFeedback(el("remoteFeedback"), "The tunnel did not stop. Cause: " + error.message + " Next action: check the server connection in the header, then select Stop tunnel again.", "is-error");
  } finally {
    patchState({ tunnelBusy: false });
    renderTunnelStatus(resolveState().tunnel);
  }
}

// ---------- Token and pairing ----------
function clearTokenRemaskTimer() {
  const state = resolveState();
  if (state.tokenRemaskTimerId) {
    clearTimeout(state.tokenRemaskTimerId);
    patchState({ tokenRemaskTimerId: null });
  }
}
function armTokenRemask() {
  clearTokenRemaskTimer();
  const showEl = el("showTokenCheckbox");
  if (!showEl || !showEl.checked) return;
  const timerId = setTimeout(function () {
    patchState({ tokenRemaskTimerId: null });
    const checkbox = el("showTokenCheckbox");
    if (checkbox) checkbox.checked = false;
    const field = el("tokenField");
    if (field) field.type = "password";
  }, 30000);
  patchState({ tokenRemaskTimerId: timerId });
}
function clearPairingCodeTimer() {
  const state = resolveState();
  if (state.pairingCodeTimerId) {
    clearTimeout(state.pairingCodeTimerId);
    patchState({ pairingCodeTimerId: null });
  }
}
function armPairingCodeClear(code) {
  clearPairingCodeTimer();
  const timerId = setTimeout(function () {
    patchState({ pairingCodeTimerId: null });
    const field = el("pairingCodeField");
    if (field && field.value === code) field.value = "";
  }, 120000);
  patchState({ pairingCodeTimerId: timerId });
}
async function loadToken() {
  const seq = nextLoaderSeq("token");
  const status = el("tokenStatus");
  if (status) setNote(status, "Loading token.", false);
  try {
    const data = await api("/api/token");
    if (!loaderIsCurrent("token", seq)) return;
    if (!data.token) {
      if (status) setNote(status, "The server response did not include a token. Next action: reload this page or select Load token again. If it keeps failing, restart the server.", true);
      return;
    }
    const field = el("tokenField");
    if (field) field.value = String(data.token);
    armTokenRemask();
    if (status) setNote(status, "Token loaded. Copy it, then paste it into the companion Settings.", false);
  } catch (error) {
    if (!loaderIsCurrent("token", seq)) return;
    if (status) setNote(status, "Token could not be loaded. Cause: " + error.message + " Next action: start the server, then select Load token again.", true);
  }
}
async function armPairing() {
  const button = el("allowExtensionButton");
  if (!button || button.disabled) return;
  button.disabled = true;
  setFeedback(el("tokenFeedback"), "", "");
  try {
    const data = await api("/api/pairing/arm", { method: "POST", body: {} });
    const code = data && data.code ? String(data.code) : "";
    if (!code) throw new Error("The server reply did not include a code.");
    const field = el("pairingCodeField");
    if (field) {
      field.value = code;
      armPairingCodeClear(code);
      const block = field.closest ? field.closest(".field") : null;
      if (block) block.hidden = false;
      field.select();
    }
    setFeedback(el("tokenFeedback"), "Paste this code into the extension panel within 2 minutes. It expires in 2 minutes.", "is-success");
  } catch (error) {
    setFeedback(el("tokenFeedback"), "A pairing code was not created. Cause: " + error.message + " Next action: check the server connection in the header, then select Allow Extension again.", "is-error");
  } finally {
    const btn = el("allowExtensionButton");
    if (btn) btn.disabled = false;
  }
}
function resetRotateButton() {
  const state = resolveState();
  if (state.rotateTimerId) {
    clearTimeout(state.rotateTimerId);
    patchState({ rotateTimerId: null });
  }
  patchState({ rotateArmed: false });
  const button = el("rotateTokenButton");
  if (!button) return;
  button.disabled = false;
  button.textContent = "Rotate token";
  button.classList.remove("is-armed");
}
async function bootstrapSessionFallback() {
  const fn = ab("bootstrapSession");
  if (fn) {
    try { await fn(); return; } catch { void 0; }
  }
  try {
    await fetch("/api/session-bootstrap", { credentials: "same-origin" });
  } catch {
    const node = el("connectionService");
    if (node) node.textContent = "Session bootstrap did not reach the server. The health check below shows the current connection state.";
  }
}
async function rotateToken() {
  const button = el("rotateTokenButton");
  if (!button || button.disabled) return;
  const state = resolveState();
  if (!state.rotateArmed) {
    patchState({ rotateArmed: true });
    button.textContent = "Click again to rotate";
    button.classList.add("is-armed");
    const timerId = setTimeout(function () { resetRotateButton(); }, 5000);
    patchState({ rotateTimerId: timerId });
    return;
  }
  const fresh = resolveState();
  if (fresh.rotateTimerId) {
    clearTimeout(fresh.rotateTimerId);
    patchState({ rotateTimerId: null });
  }
  patchState({ rotateArmed: false });
  button.disabled = true;
  button.textContent = "Rotating token";
  button.classList.remove("is-armed");
  setFeedback(el("tokenFeedback"), "", "");
  try {
    const data = await api("/api/token/rotate", { method: "POST" });
    if (!data.token) throw new Error("The server response did not include a token.");
    nextLoaderSeq("token");
    const field = el("tokenField");
    if (field) field.value = String(data.token);
    armTokenRemask();
    await bootstrapSessionFallback();
    const status = el("tokenStatus");
    if (status) setNote(status, "Token rotated. Copy the new token, then paste it into the companion Settings.", false);
    setFeedback(el("tokenFeedback"), "Token rotated. Paste the new token into the extension Settings.", "is-success");
  } catch (error) {
    setFeedback(el("tokenFeedback"), "Token rotation failed. Cause: " + error.message + " Next action: check the server connection in the header, then try Rotate token again and confirm, or reload the page to start a fresh session.", "is-error");
  } finally {
    resetRotateButton();
  }
}
async function submitRegisterAgent(event) {
  const state = resolveState();
  if (state.registerAgentBusy) return;
  const nameEl = el("agentName");
  const name = nameEl ? nameEl.value.trim() : "";
  if (!name) {
    setFeedback(el("registerAgentFeedback"), "Give the agent a name first, then select Register agent.", "is-error");
    if (nameEl) nameEl.focus();
    return;
  }
  const capsEl = el("agentCapabilities");
  const capabilities = capsEl ? capsEl.value.split(",").map(function (item) { return item.trim(); }).filter(Boolean) : [];
  const kindEl = el("agentKind");
  patchState({ registerAgentBusy: true });
  const submitBtn = event && event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
  if (submitBtn) submitBtn.disabled = true;
  try {
    await api("/api/agents", {
      method: "POST",
      body: { name: name, kind: kindEl ? kindEl.value : "coding", capabilities: capabilities }
    });
    setFeedback(el("registerAgentFeedback"), "Agent " + name + " registered.", "is-success");
    if (nameEl) nameEl.value = "";
    if (capsEl) capsEl.value = "";
    await loadAgents({ quiet: true });
  } catch (error) {
    setFeedback(el("registerAgentFeedback"), "Agent was not registered. Cause: " + error.message + " Next action: check the server connection and the agent name, then select Register agent again.", "is-error");
  } finally {
    patchState({ registerAgentBusy: false });
    if (submitBtn) submitBtn.disabled = false;
  }
}
async function submitApiSend(event) {
  const state = resolveState();
  if (state.apiSendBusy) return;
  const promptEl = el("apiPrompt");
  const prompt = promptEl ? promptEl.value.trim() : "";
  if (!prompt) {
    setFeedback(el("apiFeedback"), "Write a prompt first, then select Send via official API.", "is-error");
    if (promptEl) promptEl.focus();
    return;
  }
  const providerEl = el("apiProvider");
  const provider = providerEl ? providerEl.value : "openai";
  const payload = {
    sender: identity(),
    prompt: prompt
  };
  const modelEl = el("apiModel");
  const model = modelEl ? modelEl.value.trim() : "";
  if (model) payload.model = model;
  const approvalEl = el("apiApprovalId");
  const approvalIdRaw = approvalEl ? approvalEl.value.trim() : "";
  if (approvalIdRaw) {
    const approvalIdValue = Number(approvalIdRaw);
    if (!Number.isInteger(approvalIdValue) || approvalIdValue < 1) {
      setFeedback(el("apiFeedback"), "Approved approval id must be a whole number of 1 or more. Fix that field, or leave it blank to create a new pending approval.", "is-error");
      if (approvalEl) approvalEl.focus();
      return;
    }
    payload.approval_id = approvalIdValue;
  }
  const conversation = selectedConversation();
  if (conversation) payload.conversation_id = conversation.id;
  setFeedback(el("apiFeedback"), "", "");
  patchState({ apiSendBusy: true });
  const submitBtn = event && event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
  if (submitBtn) submitBtn.disabled = true;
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
      setFeedback(el("apiFeedback"), "Approval required. Nothing was sent yet. A pending approval (" + approvalId + ") was created." + summary + " Next action: open the Approvals panel and choose Approve request or Reject request.", "is-approval");
      const loadApprovals = ab("loadApprovals");
      if (loadApprovals) await loadApprovals({ quiet: true });
      return;
    }
    if (!response.ok) {
      throw new Error(data.error || ("API send failed with status " + response.status + "."));
    }
    const sentModel = data.model || model || "the server default model";
    const sentMessage = data.message || {};
    setFeedback(el("apiFeedback"), "Sent via " + (data.provider || provider) + " with " + sentModel + "." + (sentMessage && sentMessage.id !== undefined ? " Message id: " + sentMessage.id + "." : ""), "is-success");
    if (promptEl) promptEl.value = "";
    if (approvalEl) approvalEl.value = "";
    const loadApprovals = ab("loadApprovals");
    if (loadApprovals) await loadApprovals({ quiet: true });
    if (conversation && sentMessage && String(sentMessage.conversation_id) === String(conversation.id)) {
      const loadThread = ab("loadThread");
      if (loadThread) await loadThread({ quiet: true });
    }
    const loadConvs = ab("loadConversations");
    if (loadConvs) await loadConvs({ quiet: true });
  } catch (error) {
    setFeedback(el("apiFeedback"), "API send failed. Cause: " + error.message + " Next action: check the server connection and the server-side API key setup, then select Send via official API again. Your prompt is still in the box.", "is-error");
  } finally {
    patchState({ apiSendBusy: false });
    if (submitBtn) submitBtn.disabled = false;
  }
}
export function initConnections(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const compatScope = el("compatScope");
  if (compatScope) compatScope.addEventListener("change", function () { updateCompatScope(); });
  const compatBatch = el("compatBatchButton");
  if (compatBatch) compatBatch.addEventListener("click", function () { submitCompatBatch(); });
  const compatApprove = el("compatApproveButton");
  if (compatApprove) compatApprove.addEventListener("click", function () { decideCompatBatch("approve"); });
  const compatReject = el("compatRejectButton");
  if (compatReject) compatReject.addEventListener("click", function () { decideCompatBatch("reject"); });
  const registerForm = el("registerAgentForm");
  if (registerForm) registerForm.addEventListener("submit", function (event) { event.preventDefault(); submitRegisterAgent(event); });
  const remoteEnabled = el("remoteEnabled");
  if (remoteEnabled) {
    remoteEnabled.addEventListener("change", async function () {
      const state = resolveState();
      const previous = state.remoteSettings ? state.remoteSettings.enabled : false;
      const next = remoteEnabled.checked;
      const saved = await saveRemoteSettings({ enabled: next }, next ? "Gemini connection enabled on port 6768." : "Gemini connection disabled.");
      if (!saved) remoteEnabled.checked = previous;
      else {
        const fresh = resolveState();
        remoteEnabled.checked = Boolean(fresh.remoteSettings && fresh.remoteSettings.enabled);
      }
    });
  }
  const remoteAuto = el("remoteAutoApprove");
  if (remoteAuto) {
    remoteAuto.addEventListener("change", async function () {
      const state = resolveState();
      const previous = state.remoteSettings ? state.remoteSettings.auto_approve : false;
      const next = remoteAuto.checked;
      const saved = await saveRemoteSettings({ auto_approve: next }, next ? "Gemini drafts are sent immediately. They skip Waiting on You." : "Gemini drafts are off. Drafts will wait in Waiting on You for your OK.");
      if (!saved) remoteAuto.checked = previous;
      else {
        const fresh = resolveState();
        remoteAuto.checked = Boolean(fresh.remoteSettings && fresh.remoteSettings.auto_approve);
      }
    });
  }
  const remoteForm = el("remoteSettingsForm");
  if (remoteForm) {
    remoteForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const state = resolveState();
      const previous = state.remoteSettings ? state.remoteSettings.tunnel_host : null;
      const hostEl = el("remoteTunnelHost");
      const value = hostEl ? hostEl.value.trim() : "";
      if (value && !isValidTunnelHost(value)) {
        setFeedback(el("remoteFeedback"), "Tunnel host was not saved. Use a bare hostname with an optional port, with no scheme, path, or username. Example: abc.trycloudflare.com.", "is-error");
        if (hostEl) hostEl.focus();
        return;
      }
      const saved = await saveRemoteSettings({ tunnel_host: value }, value ? "Tunnel host saved: " + value + "." : "Tunnel host cleared.");
      if (!saved) {
        if (hostEl) hostEl.value = previous || "";
      } else {
        const fresh = resolveState();
        if (hostEl) hostEl.value = (fresh.remoteSettings && fresh.remoteSettings.tunnel_host) || "";
      }
    });
  }
  const startBtn = el("startTunnelButton");
  if (startBtn) startBtn.addEventListener("click", function () { startTunnel(); });
  const stopBtn = el("stopTunnelButton");
  if (stopBtn) stopBtn.addEventListener("click", function () { stopTunnel(); });
  const copyMcp = el("copyMcpButton");
  if (copyMcp) {
    copyMcp.addEventListener("click", function () {
      const field = el("mcpUrlField");
      copyText(field ? field.value : "", el("copyMcpFeedback"), "Copied.", field);
    });
  }
  const copyHeader = el("copyGeminiHeaderButton");
  if (copyHeader) {
    copyHeader.addEventListener("click", function () {
      const state = resolveState();
      const url = tunnelMcpUrl({
        url: state.tunnel ? state.tunnel.url : "",
        tunnel_host: (state.tunnel && state.tunnel.tunnel_host) || (state.remoteSettings && state.remoteSettings.tunnel_host)
      });
      copyText(url, el("headerCopyFeedback"), "Gemini URL copied.", el("mcpUrlField"));
    });
  }
  const showToken = el("showTokenCheckbox");
  if (showToken) {
    showToken.addEventListener("change", function () {
      const field = el("tokenField");
      if (field) field.type = showToken.checked ? "text" : "password";
      if (showToken.checked) armTokenRemask();
      else clearTokenRemaskTimer();
    });
  }
  const copyTokenBtn = el("copyTokenButton");
  if (copyTokenBtn) {
    copyTokenBtn.addEventListener("click", function () {
      const field = el("tokenField");
      copyText(field ? field.value : "", el("tokenFeedback"), "Token copied. Paste it into the companion Settings, then select Save settings there.", field);
    });
  }
  const allowBtn = el("allowExtensionButton");
  if (allowBtn) allowBtn.addEventListener("click", function () { armPairing(); });
  const copyPairingBtn = el("copyPairingButton");
  if (copyPairingBtn) {
    copyPairingBtn.addEventListener("click", function () {
      const field = el("pairingCodeField");
      copyText(field ? field.value : "", el("tokenFeedback"), "Code copied. Paste it into the extension panel.", field);
    });
  }
  const loadTokenBtn = el("loadTokenButton");
  if (loadTokenBtn) {
    loadTokenBtn.addEventListener("click", function () {
      setFeedback(el("tokenFeedback"), "", "");
      loadToken();
    });
  }
  const rotateBtn = el("rotateTokenButton");
  if (rotateBtn) rotateBtn.addEventListener("click", function () { rotateToken(); });
  const apiForm = el("apiSendForm");
  if (apiForm) apiForm.addEventListener("submit", function (event) { event.preventDefault(); submitApiSend(event); });
  const enableAlertsBtn = el("enableAlertsButton");
  if (enableAlertsBtn) enableAlertsBtn.addEventListener("click", function () { enableDesktopAlerts(); });
  const testAlertBtn = el("testAlertButton");
  if (testAlertBtn) testAlertBtn.addEventListener("click", function () { sendTestAlert(); });
  const chimeToggle = el("alertChimeToggle");
  if (chimeToggle) {
    try { chimeToggle.checked = localStorage.getItem("agentBridgeAlertChime") !== "0"; } catch { chimeToggle.checked = true; }
    chimeToggle.addEventListener("change", function () {
      try { localStorage.setItem("agentBridgeAlertChime", chimeToggle.checked ? "1" : "0"); } catch { void 0; }
    });
  }
  const radarCopyBtn = el("radarCopyGeminiButton");
  if (radarCopyBtn) {
    radarCopyBtn.addEventListener("click", function () {
      const state = resolveState();
      const url = tunnelMcpUrl({
        url: state.tunnel ? state.tunnel.url : "",
        tunnel_host: (state.tunnel && state.tunnel.tunnel_host) || (state.remoteSettings && state.remoteSettings.tunnel_host)
      });
      copyText(url, el("radarFeedback"), "Gemini URL copied.", el("mcpUrlField"));
    });
  }
  renderCompatAgents();
  updateCompatScope();
  renderRadar();
  const apiObj = {
    loadAgents: loadAgents,
    renderAgents: renderAgents,
    loadSites: loadSites,
    renderSites: renderSites,
    populateAgentSelects: populateAgentSelects,
    renderCompatAgents: renderCompatAgents,
    updateCompatScope: updateCompatScope,
    submitCompatBatch: submitCompatBatch,
    decideCompatBatch: decideCompatBatch,
    renderCompatResults: renderCompatResults,
    setCompatDecisionVisible: setCompatDecisionVisible,
    checkedCompatAgents: checkedCompatAgents,
    compatAgentLabel: compatAgentLabel,
    renderRemoteSettings: renderRemoteSettings,
    loadRemoteSettings: loadRemoteSettings,
    saveRemoteSettings: saveRemoteSettings,
    renderTunnelStatus: renderTunnelStatus,
    loadTunnelStatus: loadTunnelStatus,
    startTunnel: startTunnel,
    stopTunnel: stopTunnel,
    updateTunnelPill: updateTunnelPill,
    tunnelMcpUrl: tunnelMcpUrl,
    isValidTunnelHost: isValidTunnelHost,
    loadToken: loadToken,
    armPairing: armPairing,
    rotateToken: rotateToken,
    resetRotateButton: resetRotateButton,
    submitRegisterAgent: submitRegisterAgent,
    submitApiSend: submitApiSend,
    renderRadar: renderRadar,
    handleRadarLiveEvent: handleRadarLiveEvent,
    enableDesktopAlerts: enableDesktopAlerts,
    sendTestAlert: sendTestAlert,
    notifyRadar: notifyRadar,
    prepareLaunchForAgent: prepareLaunchForAgent
  };
  register(apiObj);
  return apiObj;
}

export {
  loadAgents, renderAgents, loadSites, renderSites, populateAgentSelects,
  renderCompatAgents, updateCompatScope, submitCompatBatch, decideCompatBatch,
  renderCompatResults, setCompatDecisionVisible, checkedCompatAgents, compatAgentLabel,
  renderRemoteSettings, loadRemoteSettings, saveRemoteSettings,
  renderTunnelStatus, loadTunnelStatus, startTunnel, stopTunnel,
  updateTunnelPill, tunnelMcpUrl, isValidTunnelHost,
  loadToken, armPairing, rotateToken, resetRotateButton,
  submitRegisterAgent, submitApiSend,
  renderRadar, handleRadarLiveEvent, enableDesktopAlerts, sendTestAlert,
  notifyRadar, prepareLaunchForAgent
};
