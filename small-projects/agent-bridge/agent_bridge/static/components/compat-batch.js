// Agent Bridge compat batch component.
// Owns: compat agent list, scope toggle, batch connect submit and decision.
// Split out of connections.js with no behavior change; connections.js calls
// initCompatBatch from initConnections and re-exports these names.
// ES module. Talks only to the locked lib contract plus window registries.
import { api } from "../lib/api.mjs";
import {
  make, clearNode, setFeedback, showFeedback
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

export function initCompatBatch(els, deps) {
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
  renderCompatAgents();
  updateCompatScope();
  const apiObj = {
    compatAgentLabel: compatAgentLabel,
    renderCompatAgents: renderCompatAgents,
    updateCompatScope: updateCompatScope,
    submitCompatBatch: submitCompatBatch,
    decideCompatBatch: decideCompatBatch,
    renderCompatResults: renderCompatResults,
    setCompatDecisionVisible: setCompatDecisionVisible,
    checkedCompatAgents: checkedCompatAgents
  };
  register(apiObj);
  return apiObj;
}

export {
  compatAgentLabel, renderCompatAgents, updateCompatScope, submitCompatBatch,
  decideCompatBatch, renderCompatResults, setCompatDecisionVisible, checkedCompatAgents
};
