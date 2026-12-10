"use strict";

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
