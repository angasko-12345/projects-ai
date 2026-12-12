// Agent Bridge app entry (ES module).
// Core owns: tab bar and panels, identity field, health check, tab loading
// orchestration, live events, and the boot sequence in init().
// The six components under static/components/ own their panels and form
// handlers. Each component registers its public functions into
// window.ABComponents when its init function runs, and reads shared state
// from the deps object passed here (store/state) or from window.AB.
// UI constants that used to live in this file (TASK_*, ROUTING_OPTIONS,
// ROLE_OPTIONS, COMPAT_AGENTS, LAUNCH_AGENT_LABELS) now live only in the
// owning component (tasks, chat-stage, connections). They are not
// re-declared here; nothing in core needs them any more.

import { api, parseJson, connectLiveEvents, copyText } from "./lib/api.mjs";
import { appStore, state, nextLoaderSeq, loaderIsCurrent } from "./lib/state.mjs";
import {
  elements, CHANNELS, CHANNEL_LABELS, make, clearNode, identity, idValue, formatTime,
  setNote, setFeedback, showFeedback, rebuildSelect, friendlyChannel, friendlySender,
  buildAgentLabelMap, participantLabel, conversationPairText, renderParticipantPills, setDot
} from "./lib/dom.mjs";
import { renderMarkdown } from "./lib/markdown.mjs";

import {
  initSidebar, loadConversations, renderConversations, populateConversationSelects,
  populatePairSelects, selectedConversation, selectConversation, renderHubParticipants
} from "./components/sidebar.js";
import {
  initChatStage, loadThread, renderThreadEmpty, updateThreadChrome, renderAutoControls,
  renderRoutingControls, postConversationAuto, postAutoForConversation,
  stopConversationAuto, stopAutoForConversation, parsePatchBody, routePatch
} from "./components/chat-stage.js";
import {
  initComposer, saveComposerDraft, restoreComposerDraft, updateLaunchControls,
  setLaunchDecisionVisible, showLaunchSession, resetDeleteChatButton,
  recentFolderPaths, populateRecentFolders, summarizeGitStatus,
  requestGitStatus, requestGitDiff, stopLaunchSession
} from "./components/composer.js";
import {
  initWaiting, loadApprovals, loadRelayPending, loadRelaySettings, loadApprovalBadge,
  updateWaitingBadge, renderApprovals, renderRelayMessages
} from "./components/waiting.js";
import {
  initConnections, loadAgents, loadSites, loadRemoteSettings, loadTunnelStatus,
  loadToken, armPairing, rotateToken, updateTunnelPill, tunnelMcpUrl, isValidTunnelHost,
  compatAgentLabel, renderCompatAgents, updateCompatScope, renderCompatResults,
  setCompatDecisionVisible, handleRadarLiveEvent
} from "./components/connections.js";
import {
  initPalette, openPalette, closePalette, togglePalette, isPaletteOpen,
  buildPaletteCommands, filterCommands, mergePaletteResults, moveSelection
} from "./components/palette.js";
import {
  initInspector, openInspector, closeInspector, toggleInspector, isInspectorOpen, renderInspector,
  updateInspectorLaunchOutput, fetchInspectorLaunchOutput, stopInspectorLaunchOutputPolling,
  handleInspectorLaunchStop, formatPackForComposer, refreshMemoryPacks
} from "./components/inspector.js";
import {
  initTasks, loadTasks, loadProjects, loadContext, setTaskStatus, populateProjectSelects
} from "./components/tasks.js";

const TAB_IDS = ["chats", "waiting", "connections", "tasks"];
const TAB_STORAGE_KEY = "agentBridgeActiveTab";

function byId(id) {
  return document.getElementById(id);
}

// Identity reader passed to components. Same rule as the dom helper
// (trimmed identity field, "user" when blank) but tolerant of a missing
// field while the page or a test harness is still wiring elements up.
function currentIdentity() {
  const input = elements.identityInput;
  const value = input ? String(input.value || "").trim() : "";
  return value || "user";
}

const bridgeTarget = typeof window !== "undefined" ? window : globalThis;

// Publish the core surface before any component init runs so components can
// resolve state/store and core callbacks via window.AB from the first call.
function publishAB() {
  bridgeTarget.AB = {
    state: state,
    store: appStore,
    elements: elements,
    identity: currentIdentity,
    loadTabData: loadTabData,
    loadTabDataOnce: loadTabDataOnce,
    checkHealth: checkHealth,
    bootstrapSession: bootstrapSession,
    activateTab: activateTab,
    handleLiveEvent: handleLiveEvent,
    loadConversations: loadConversations,
    loadThread: loadThread,
    renderConversations: renderConversations,
    renderThreadEmpty: renderThreadEmpty,
    updateThreadChrome: updateThreadChrome,
    selectedConversation: selectedConversation,
    selectConversation: selectConversation,
    populateConversationSelects: populateConversationSelects,
    populatePairSelects: populatePairSelects,
    renderHubParticipants: renderHubParticipants,
    renderAutoControls: renderAutoControls,
    renderRoutingControls: renderRoutingControls,
    postConversationAuto: postConversationAuto,
    postAutoForConversation: postAutoForConversation,
    stopConversationAuto: stopConversationAuto,
    stopAutoForConversation: stopAutoForConversation,
    saveComposerDraft: saveComposerDraft,
    restoreComposerDraft: restoreComposerDraft,
    updateLaunchControls: updateLaunchControls,
    resetDeleteChatButton: resetDeleteChatButton,
    setLaunchDecisionVisible: setLaunchDecisionVisible,
    showLaunchSession: showLaunchSession,
    stopLaunchSession: stopLaunchSession,
    recentFolderPaths: recentFolderPaths,
    populateRecentFolders: populateRecentFolders,
    summarizeGitStatus: summarizeGitStatus,
    requestGitStatus: requestGitStatus,
    requestGitDiff: requestGitDiff,
    parsePatchBody: parsePatchBody,
    routePatch: routePatch,
    updateInspectorLaunchOutput: updateInspectorLaunchOutput,
    fetchInspectorLaunchOutput: fetchInspectorLaunchOutput,
    stopInspectorLaunchOutputPolling: stopInspectorLaunchOutputPolling,
    handleInspectorLaunchStop: handleInspectorLaunchStop,
    loadApprovalBadge: loadApprovalBadge,
    loadApprovals: loadApprovals,
    loadRelayPending: loadRelayPending,
    loadRelaySettings: loadRelaySettings,
    updateWaitingBadge: updateWaitingBadge,
    renderApprovals: renderApprovals,
    renderRelayMessages: renderRelayMessages,
    loadAgents: loadAgents,
    loadSites: loadSites,
    loadRemoteSettings: loadRemoteSettings,
    loadTunnelStatus: loadTunnelStatus,
    loadToken: loadToken,
    armPairing: armPairing,
    rotateToken: rotateToken,
    updateTunnelPill: updateTunnelPill,
    tunnelMcpUrl: tunnelMcpUrl,
    isValidTunnelHost: isValidTunnelHost,
    compatAgentLabel: compatAgentLabel,
    renderCompatAgents: renderCompatAgents,
    updateCompatScope: updateCompatScope,
    renderCompatResults: renderCompatResults,
    setCompatDecisionVisible: setCompatDecisionVisible,
    handleRadarLiveEvent: handleRadarLiveEvent,
    openPalette: openPalette,
    closePalette: closePalette,
    togglePalette: togglePalette,
    isPaletteOpen: isPaletteOpen,
    buildPaletteCommands: buildPaletteCommands,
    filterCommands: filterCommands,
    mergePaletteResults: mergePaletteResults,
    moveSelection: moveSelection,
    formatPackForComposer: formatPackForComposer,
    refreshMemoryPacks: refreshMemoryPacks,
    openInspector: openInspector,
    closeInspector: closeInspector,
    toggleInspector: toggleInspector,
    isInspectorOpen: isInspectorOpen,
    renderInspector: renderInspector,
    loadTasks: loadTasks,
    loadProjects: loadProjects,
    loadContext: loadContext,
    setTaskStatus: setTaskStatus,
    populateProjectSelects: populateProjectSelects,
    init: init,
    wireComponents: wireComponents
  };
  return bridgeTarget.AB;
}

// Deps handed to every component init(els, deps). Components read
// deps.store / deps.state for shared state, deps.identity for the sender
// name, and fall back to ctx.deps[name] (then window.AB[name]) for the
// cross-component callbacks listed here. All of these are the single
// module-scope functions imported above, so there is exactly one
// implementation behind every name.
function componentDeps() {
  return {
    store: appStore,
    state: state,
    identity: currentIdentity,
    activateTab: activateTab,
    loadTabData: loadTabData,
    checkHealth: checkHealth,
    bootstrapSession: bootstrapSession,
    loadConversations: loadConversations,
    loadThread: loadThread,
    renderConversations: renderConversations,
    renderThreadEmpty: renderThreadEmpty,
    updateThreadChrome: updateThreadChrome,
    selectedConversation: selectedConversation,
    selectConversation: selectConversation,
    populateConversationSelects: populateConversationSelects,
    populatePairSelects: populatePairSelects,
    renderHubParticipants: renderHubParticipants,
    renderAutoControls: renderAutoControls,
    renderRoutingControls: renderRoutingControls,
    postConversationAuto: postConversationAuto,
    postAutoForConversation: postAutoForConversation,
    stopConversationAuto: stopConversationAuto,
    stopAutoForConversation: stopAutoForConversation,
    saveComposerDraft: saveComposerDraft,
    restoreComposerDraft: restoreComposerDraft,
    updateLaunchControls: updateLaunchControls,
    resetDeleteChatButton: resetDeleteChatButton,
    setLaunchDecisionVisible: setLaunchDecisionVisible,
    showLaunchSession: showLaunchSession,
    stopLaunchSession: stopLaunchSession,
    recentFolderPaths: recentFolderPaths,
    populateRecentFolders: populateRecentFolders,
    summarizeGitStatus: summarizeGitStatus,
    requestGitStatus: requestGitStatus,
    requestGitDiff: requestGitDiff,
    parsePatchBody: parsePatchBody,
    routePatch: routePatch,
    updateInspectorLaunchOutput: updateInspectorLaunchOutput,
    fetchInspectorLaunchOutput: fetchInspectorLaunchOutput,
    stopInspectorLaunchOutputPolling: stopInspectorLaunchOutputPolling,
    handleInspectorLaunchStop: handleInspectorLaunchStop,
    loadApprovalBadge: loadApprovalBadge,
    loadApprovals: loadApprovals,
    loadRelayPending: loadRelayPending,
    loadRelaySettings: loadRelaySettings,
    loadAgents: loadAgents,
    loadSites: loadSites,
    loadRemoteSettings: loadRemoteSettings,
    loadTunnelStatus: loadTunnelStatus,
    loadToken: loadToken,
    loadTasks: loadTasks,
    loadProjects: loadProjects,
    loadContext: loadContext,
    compatAgentLabel: compatAgentLabel,
    renderCompatResults: renderCompatResults,
    setCompatDecisionVisible: setCompatDecisionVisible,
    handleRadarLiveEvent: handleRadarLiveEvent,
    openPalette: openPalette,
    closePalette: closePalette,
    togglePalette: togglePalette,
    mergePaletteResults: mergePaletteResults,
    formatPackForComposer: formatPackForComposer,
    refreshMemoryPacks: refreshMemoryPacks,
    openInspector: openInspector,
    closeInspector: closeInspector,
    toggleInspector: toggleInspector,
    renderInspector: renderInspector
  };
}

let componentsWired = false;
let wiredComponents = null;

// Call each component init exactly once, after the elements map has been
// populated. Order matters only for what each init registers first:
// sidebar (conversations) and chat-stage (thread) register the functions
// the later inits and event handlers look up through the registries.
function wireComponents() {
  if (componentsWired) return wiredComponents;
  publishAB();
  const deps = componentDeps();
  wiredComponents = {
    sidebar: initSidebar(elements, deps),
    chatStage: initChatStage(elements, deps),
    composer: initComposer(elements, deps),
    waiting: initWaiting(elements, deps),
    connections: initConnections(elements, deps),
    tasks: initTasks(elements, deps),
    inspector: initInspector(elements, deps),
    palette: initPalette(elements, deps)
  };
  componentsWired = true;
  publishAB();
  return wiredComponents;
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

// Tab loaders are the component-owned functions imported above. Core keeps
// only the routing table (which tab loads what), so each fetch path has a
// single owner.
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

// Core keeps only the handlers no component owns: tab keyboard/click,
// the identity field, and the health retry button. Everything else
// (sidebar search/pair/hub, chat-stage auto/routing/roles, composer
// submit/kickoff/delete/launch, waiting relay mode, connections
// remote/tunnel/token/compat/register/api-send, tasks filters/forms/
// poll) is bound by the owning component init, so binding it here too
// would double-fire.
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
  if (elements.viewTabs) {
    elements.viewTabs.addEventListener("keydown", handleTabKeydown);
  }
  for (const tab of TAB_IDS) {
    const button = byId("tab-" + tab);
    if (button) {
      button.addEventListener("click", function () {
        activateTab(tab, { focusTab: false, load: true });
      });
    }
  }
  if (elements.identityInput) {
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
      if (elements.contextAuthor) elements.contextAuthor.value = value;
      const conversation = selectedConversation();
      if (conversation) updateThreadChrome(conversation);
    });
  }
  if (elements.retryHealthButton) {
    elements.retryHealthButton.addEventListener("click", function () {
      checkHealth();
    });
  }
}

async function refreshQuiet() {
  if (document.hidden) return;
  await checkHealth();
  await loadTabData(state.activeTab, true);
  if (state.activeTab !== "waiting") await loadApprovalBadge();
}

function handleLiveEvent(payload) {
  if (!payload || typeof payload.type !== "string") return;
  try {
    const radarFn = (bridgeTarget.ABComponents && bridgeTarget.ABComponents.handleRadarLiveEvent) || handleRadarLiveEvent;
    if (radarFn) radarFn(payload);
  } catch { void 0; }
  try {
    const inspectorFn = bridgeTarget.ABComponents && bridgeTarget.ABComponents.handleInspectorLiveEvent;
    if (inspectorFn) inspectorFn(payload);
  } catch { void 0; }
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
}

async function bootstrapSession() {
  try {
    const params = new URLSearchParams(
      (typeof window !== "undefined" && window.location && window.location.search) || ""
    );
    const code = params.get("bootstrap");
    if (code) {
      const response = await fetch("/api/session-bootstrap", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: code })
      });
      params.delete("bootstrap");
      const query = params.toString();
      if (typeof window !== "undefined" && window.location && window.history && window.history.replaceState) {
        window.history.replaceState(
          null,
          "",
          window.location.pathname + (query ? "?" + query : "")
        );
      }
      if (!response.ok) throw new Error("bootstrap rejected");
      return;
    }
    await fetch("/api/session-bootstrap", { credentials: "same-origin" });
  } catch {
    if (elements.connectionService) {
      elements.connectionService.textContent = "Session bootstrap did not reach the server. The health check below shows the current connection state.";
    }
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
    "playbookAdversarialDebate", "playbookParallelCodeReview", "playbookSpecToBuild",
    "routingModeSelect", "chatJudgeField", "chatJudgeSelect", "routingFeedback", "copySummaryButton", "copySummaryFeedback", "execSummaryButton",
    "rolesPanel", "rolesList", "rolesFeedback", "composeHint",
    "autoFeedback", "pauseBanner", "pauseBannerText", "continueAutoButton", "stopAutoBannerButton",
    "skipLink", "viewTabs", "approvalsBadge", "tab-chats", "tab-waiting", "tab-connections", "tab-tasks",
    "panel-chats", "panel-waiting", "panel-connections", "panel-tasks",
    "conversationsHeading",
    "compat-batch", "compatAgentList", "compatScope", "compatProject", "compatProjectField",
    "compatBatchButton", "compatApproveButton", "compatRejectButton", "compatFeedback", "compatResults",
    "launchAgentSelect", "launchProjectInput", "launchAgentButton", "launchApproveButton",
    "launchRejectButton", "launchStopButton", "launchFeedback",
    "launchRecentFolders", "gitStatusButton", "gitDiffButton",
    "inspectorLaunchOutput", "inspectorLaunchOutputText", "inspectorLaunchStatus", "inspectorLaunchStopButton",
    "sidebarToggle", "themeToggleButton", "presetNewWebDebate", "presetWebCodingAgent", "presetNWayGroup",
    "extendTurnsButton", "pauseAutoButton", "routingBadge", "turnProgress", "turnProgressFill", "codeCopyFeedback",
    "paletteOverlay", "paletteInput", "paletteList",
    "mentionList", "attachmentChips",
    "inspectorToggle", "inspectorDrawer", "inspectorClose", "inspectorForkButton", "inspectorParticipants", "inspectorContext", "inspectorRouting", "inspectorFeedback", "inspectorMemoryPacks",
    "radar", "radarStatus", "radarFeedback", "radarTabList", "radarTabsEmpty", "radarCodingList", "radarCodingEmpty",
    "radarTunnelText", "radarCopyGeminiButton", "enableAlertsButton", "testAlertButton", "alertChimeToggle", "alertsFeedback"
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

  publishAB();
  bindEvents();
  wireComponents();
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

  connectLiveEvents({ onEvent: handleLiveEvent });

  setInterval(function () {
    refreshQuiet();
  }, 5000);
}

// Publish window.AB early (before any component init) and keep the legacy
// flat globals working for anything that still calls bare names.
publishAB();
Object.assign(bridgeTarget, {
  AB: bridgeTarget.AB,
  state: state,
  store: appStore,
  elements: elements,
  api: api,
  parseJson: parseJson,
  copyText: copyText,
  connectLiveEvents: connectLiveEvents,
  renderMarkdown: renderMarkdown,
  CHANNELS: CHANNELS,
  CHANNEL_LABELS: CHANNEL_LABELS,
  TAB_IDS: TAB_IDS,
  TAB_STORAGE_KEY: TAB_STORAGE_KEY,
  byId: byId,
  make: make,
  clearNode: clearNode,
  identity: identity,
  idValue: idValue,
  formatTime: formatTime,
  setNote: setNote,
  setFeedback: setFeedback,
  showFeedback: showFeedback,
  rebuildSelect: rebuildSelect,
  friendlyChannel: friendlyChannel,
  friendlySender: friendlySender,
  buildAgentLabelMap: buildAgentLabelMap,
  participantLabel: participantLabel,
  conversationPairText: conversationPairText,
  renderParticipantPills: renderParticipantPills,
  setDot: setDot,
  nextLoaderSeq: nextLoaderSeq,
  loaderIsCurrent: loaderIsCurrent,
  loadTabData: loadTabData,
  loadTabDataOnce: loadTabDataOnce,
  activateTab: activateTab,
  checkHealth: checkHealth,
  bootstrapSession: bootstrapSession,
  handleLiveEvent: handleLiveEvent,
  wireComponents: wireComponents,
  loadConversations: loadConversations,
  renderConversations: renderConversations,
  selectedConversation: selectedConversation,
  selectConversation: selectConversation,
  loadThread: loadThread,
  renderThreadEmpty: renderThreadEmpty,
  updateThreadChrome: updateThreadChrome,
  saveComposerDraft: saveComposerDraft,
  restoreComposerDraft: restoreComposerDraft,
  loadApprovals: loadApprovals,
  loadRelayPending: loadRelayPending,
  loadRelaySettings: loadRelaySettings,
  loadApprovalBadge: loadApprovalBadge,
  loadAgents: loadAgents,
  loadSites: loadSites,
  loadRemoteSettings: loadRemoteSettings,
  loadTunnelStatus: loadTunnelStatus,
  loadToken: loadToken,
  armPairing: armPairing,
  rotateToken: rotateToken,
  updateTunnelPill: updateTunnelPill,
  tunnelMcpUrl: tunnelMcpUrl,
  isValidTunnelHost: isValidTunnelHost,
  loadTasks: loadTasks,
  loadProjects: loadProjects,
  loadContext: loadContext,
  setTaskStatus: setTaskStatus,
  init: init
});

export {
  state, appStore, elements, api, parseJson, copyText, connectLiveEvents, renderMarkdown,
  CHANNELS, CHANNEL_LABELS, TAB_IDS, TAB_STORAGE_KEY, byId, currentIdentity,
  make, clearNode, identity, idValue, formatTime, setNote, setFeedback, showFeedback,
  rebuildSelect, friendlyChannel, friendlySender, buildAgentLabelMap,
  participantLabel, conversationPairText, renderParticipantPills, setDot,
  nextLoaderSeq, loaderIsCurrent,
  loadTabData, loadTabDataOnce, activateTab, handleTabKeydown, checkHealth,
  bindEvents, refreshQuiet, handleLiveEvent, bootstrapSession, wireComponents, init,
  loadConversations, renderConversations, populateConversationSelects, populatePairSelects,
  selectedConversation, selectConversation, renderHubParticipants,
  loadThread, renderThreadEmpty, updateThreadChrome, renderAutoControls, renderRoutingControls,
  postConversationAuto, postAutoForConversation, stopConversationAuto, stopAutoForConversation,
  saveComposerDraft, restoreComposerDraft, updateLaunchControls, resetDeleteChatButton,
  setLaunchDecisionVisible, showLaunchSession, stopLaunchSession,
  recentFolderPaths, populateRecentFolders, summarizeGitStatus, requestGitStatus, requestGitDiff,
  parsePatchBody, routePatch,
  loadApprovals, loadRelayPending, loadRelaySettings, loadApprovalBadge, updateWaitingBadge,
  renderApprovals, renderRelayMessages,
  loadAgents, loadSites, loadRemoteSettings, loadTunnelStatus, loadToken, armPairing, rotateToken,
  updateTunnelPill, tunnelMcpUrl, isValidTunnelHost, compatAgentLabel,
  loadTasks, loadProjects, loadContext, setTaskStatus, populateProjectSelects,
  handleRadarLiveEvent,
  initPalette, openPalette, closePalette, togglePalette, isPaletteOpen,
  buildPaletteCommands, filterCommands, mergePaletteResults, moveSelection,
  initInspector, openInspector, closeInspector, toggleInspector, isInspectorOpen, renderInspector,
  updateInspectorLaunchOutput, fetchInspectorLaunchOutput, stopInspectorLaunchOutputPolling,
  handleInspectorLaunchStop, formatPackForComposer, refreshMemoryPacks
};

if (typeof document !== "undefined" && document && typeof document.addEventListener === "function") {
  document.addEventListener("DOMContentLoaded", function () {
    try {
      bridgeTarget.dispatchEvent(new Event("ab-core-ready"));
    } catch {
      void 0;
    }
    init();
  });
}
