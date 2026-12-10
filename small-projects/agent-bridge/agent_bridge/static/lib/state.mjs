// Shared state store, loader sequence helpers, and focus helpers.
// No DOM writes and no network calls live here. The plain state object is
// the compatibility surface: existing code reads and writes fields on it
// directly, so its reference must stay live for the life of the page.

export function createStore(initial) {
  let current = initial && typeof initial === "object" ? initial : {};
  const listeners = new Set();
  const store = {
    state: current,
    get: function () {
      return current;
    },
    set: function (patch) {
      if (patch && typeof patch === "object") {
        Object.assign(current, patch);
      }
      store.state = current;
      for (const listener of Array.from(listeners)) {
        listener(current);
      }
      return current;
    },
    subscribe: function (listener) {
      listeners.add(listener);
      return function unsubscribe() {
        listeners.delete(listener);
      };
    },
    select: function (key) {
      return current[key];
    }
  };
  return store;
}

export function createAppState() {
  return createStore({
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
    hubDraft: { routing_mode: null, judge_participant: null, member_roles: {}, kickoff_first: false },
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
  });
}

// Page-wide singleton used by the app entry and by the dom helpers that
// need the current agents list. The store and its plain object alias the
// same reference so direct mutation stays visible through both.
export const appStore = createAppState();
export const state = appStore.state;

const loaderSeqMap = Object.create(null);

export function nextLoaderSeq(name) {
  loaderSeqMap[name] = (loaderSeqMap[name] || 0) + 1;
  return loaderSeqMap[name];
}

export function loaderIsCurrent(name, seq) {
  return loaderSeqMap[name] === seq;
}

export function captureFocusKey(container) {
  const active = document.activeElement;
  if (active && container.contains(active) && active.dataset && active.dataset.focusKey) {
    return active.dataset.focusKey;
  }
  return "";
}

export function restoreFocusKey(container, key) {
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
