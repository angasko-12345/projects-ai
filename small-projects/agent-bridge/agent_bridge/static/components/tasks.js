// Agent Bridge tasks component.
// Owns: tasks list and status changes, projects, context entries, poll.
// ES module. Talks only to the locked lib contract plus window registries.
import { api } from "../lib/api.mjs";
import { nextLoaderSeq, loaderIsCurrent, captureFocusKey, restoreFocusKey } from "../lib/state.mjs";
import {
  make, clearNode, setNote, setFeedback, rebuildSelect, formatTime, idValue
} from "../lib/dom.mjs";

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

// ---------- Tasks ----------
async function loadTasks(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("tasks");
  const status = el("tasksStatus");
  if (!quiet && status) setNote(status, "Loading tasks.", false);
  const container = el("taskList");
  const focusKey = container ? captureFocusKey(container) : "";
  try {
    const state = resolveState();
    const query = state.taskFilter ? "?status=" + encodeURIComponent(state.taskFilter) : "";
    const data = await api("/api/tasks" + query);
    if (!loaderIsCurrent("tasks", seq)) return;
    const tasks = Array.isArray(data.tasks) ? data.tasks : [];
    renderTasks(tasks);
    if (container) restoreFocusKey(container, focusKey);
    if (status && (!quiet || status.classList.contains("is-error"))) {
      setNote(status, tasks.length + " tasks loaded.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("tasks", seq)) return;
    if (status) {
      setNote(status, "Tasks could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
    }
  }
}
function renderTasks(tasks) {
  const container = el("taskList");
  if (!container) return;
  const state = resolveState();
  const list = Array.isArray(tasks) ? tasks : [];
  clearNode(container);
  const empty = el("tasksEmpty");
  if (empty) empty.hidden = list.length !== 0;
  const groups = new Map();
  for (const task of list) {
    const key = task.status || "open";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(task);
    patchState({ tasks: list });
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
      container.appendChild(heading);
    }
    const groupList = make("ul", "simple-list");
    for (const task of groups.get(key)) {
      groupList.appendChild(renderTask(task));
    }
    container.appendChild(groupList);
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
async function setTaskStatus(taskId, statusValue, button) {
  if (!button) return;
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
      body: { status: statusValue, actor: identity() }
    });
    const statusNode = el("tasksStatus");
    if (statusNode) setNote(statusNode, "Task " + taskId + " set to " + statusValue + ".", false);
    await loadTasks({ quiet: true });
  } catch (error) {
    for (const item of buttons) item.disabled = false;
    button.textContent = original;
    const statusNode = el("tasksStatus");
    if (statusNode) {
      setNote(statusNode, "Status change failed. Cause: " + error.message + " Next action: check the server connection, then try the status button again.", true);
    }
  }
}
async function submitCreateTask(event) {
  const state = resolveState();
  if (state.createTaskBusy) return;
  const titleEl = el("taskTitle");
  const bodyEl = el("taskBody");
  const title = titleEl ? titleEl.value.trim() : "";
  const body = bodyEl ? bodyEl.value.trim() : "";
  if (!title || !body) {
    setFeedback(el("createTaskFeedback"), "Give the task a title and a body first, then select Create task.", "is-error");
    if (!title && titleEl) titleEl.focus();
    else if (bodyEl) bodyEl.focus();
    return;
  }
  const payload = {
    title: title,
    body: body,
    created_by: identity()
  };
  const assigneeEl = el("taskAssignee");
  if (assigneeEl && assigneeEl.value.trim()) payload.assigned_to = assigneeEl.value.trim();
  const capabilityEl = el("taskCapability");
  if (capabilityEl && capabilityEl.value.trim()) payload.required_capability = capabilityEl.value.trim();
  const priorityEl = el("taskPriority");
  const priorityRaw = priorityEl ? priorityEl.value.trim() : "";
  if (priorityRaw) {
    const priorityValue = Number(priorityRaw);
    if (!Number.isInteger(priorityValue) || priorityValue < 0) {
      setFeedback(el("createTaskFeedback"), "Priority must be a whole number of 0 or more. Fix the priority field, then select Create task again.", "is-error");
      if (priorityEl) priorityEl.focus();
      return;
    }
    payload.priority = priorityValue;
  }
  const projectEl = el("taskProject");
  if (projectEl && projectEl.value) payload.project_id = idValue(projectEl.value);
  const convEl = el("taskConversation");
  if (convEl && convEl.value) payload.conversation_id = idValue(convEl.value);
  patchState({ createTaskBusy: true });
  const submitBtn = event && event.currentTarget ? event.currentTarget.querySelector('button[type="submit"]') : null;
  if (submitBtn) submitBtn.disabled = true;
  try {
    await api("/api/tasks", { method: "POST", body: payload });
    setFeedback(el("createTaskFeedback"), "Task created.", "is-success");
    if (titleEl) titleEl.value = "";
    if (bodyEl) bodyEl.value = "";
    if (assigneeEl) assigneeEl.value = "";
    if (capabilityEl) capabilityEl.value = "";
    if (priorityEl) priorityEl.value = "";
    await loadTasks({ quiet: true });
  } catch (error) {
    setFeedback(el("createTaskFeedback"), "Task was not created. Cause: " + error.message + " Next action: check the server connection and the form fields, then select Create task again.", "is-error");
  } finally {
    patchState({ createTaskBusy: false });
    if (submitBtn) submitBtn.disabled = false;
  }
}

// ---------- Projects and context ----------
function populateProjectSelects() {
  const state = resolveState();
  const projects = Array.isArray(state.projects) ? state.projects : [];
  const projectOptions = [
    { value: "", label: "No project" }
  ].concat(projects.map(function (project) {
    return { value: project.id, label: project.name || ("Project " + project.id) };
  }));
  rebuildSelect(el("newConvProject"), projectOptions, true);
  rebuildSelect(el("taskProject"), projectOptions, true);
  const contextOptions = projects.length
    ? [{ value: "", label: "Select a project" }].concat(projects.map(function (project) {
        return { value: project.id, label: project.name || ("Project " + project.id) };
      }))
    : [{ value: "", label: "No projects yet" }];
  const fresh = resolveState();
  if (fresh.selectedProjectId !== null && fresh.selectedProjectId !== undefined && fresh.selectedProjectId !== "") {
    const found = projects.some(function (project) { return String(project.id) === String(fresh.selectedProjectId); });
    if (!found) patchState({ selectedProjectId: null });
  }
  rebuildSelect(el("contextProject"), contextOptions, false);
  const after = resolveState();
  const contextSelect = el("contextProject");
  if (contextSelect && after.selectedProjectId !== null && after.selectedProjectId !== undefined && after.selectedProjectId !== "") {
    contextSelect.value = String(after.selectedProjectId);
  }
  const populateRecent = ab("populateRecentFolders");
  if (populateRecent) populateRecent();
}
async function loadProjects(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("projects");
  const status = el("projectsStatus");
  if (!quiet && status) setNote(status, "Loading projects.", false);
  try {
    const data = await api("/api/projects");
    if (!loaderIsCurrent("projects", seq)) return;
    const projects = Array.isArray(data.projects) ? data.projects : [];
    const patch = { projects: projects };
    const state = resolveState();
    if (!state.selectedProjectId && projects.length && !quiet) patch.selectedProjectId = projects[0].id;
    patchState(patch);
    populateProjectSelects();
    if (status && (!quiet || status.classList.contains("is-error"))) {
      setNote(status, projects.length ? projects.length + " projects loaded." : "No projects yet. Create one below, then select it for context entries.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("projects", seq)) return;
    if (status) {
      setNote(status, "Projects could not be loaded. Cause: " + error.message + " Next action: check the server connection in the header, then wait for the next automatic refresh or reload the page.", true);
    }
  }
}
async function loadContext(options) {
  const quiet = Boolean(options && options.quiet);
  const seq = nextLoaderSeq("context");
  const state = resolveState();
  const projectSelect = el("contextProject");
  const projectId = (projectSelect && projectSelect.value) || state.selectedProjectId || "";
  const list = el("contextList");
  const empty = el("contextEmpty");
  const status = el("contextStatus");
  const submitBtn = el("addContextSubmit");
  if (!projectId) {
    if (list) clearNode(list);
    if (empty) empty.hidden = true;
    if (status) setNote(status, "No project selected. Create a project above or select one, then context entries for it will load here.", false);
    if (submitBtn) submitBtn.disabled = true;
    return;
  }
  if (submitBtn) submitBtn.disabled = false;
  if (!quiet && status) setNote(status, "Loading context entries.", false);
  try {
    const data = await api("/api/context?project_id=" + encodeURIComponent(projectId));
    if (!loaderIsCurrent("context", seq)) return;
    const entries = Array.isArray(data.entries) ? data.entries : [];
    if (list) {
      clearNode(list);
      for (const entry of entries) {
        const item = make("li");
        item.appendChild(make("p", "entry-title", entry.key || ("Entry " + entry.id)));
        const metaParts = [];
        if (entry.author) metaParts.push("Author: " + entry.author);
        if (entry.created_at) metaParts.push(formatTime(entry.created_at));
        item.appendChild(make("p", "entry-meta", metaParts.join(". ")));
        item.appendChild(make("p", "entry-body", entry.body || ""));
        list.appendChild(item);
      }
    }
    if (empty) empty.hidden = entries.length !== 0;
    if (status && (!quiet || status.classList.contains("is-error"))) {
      setNote(status, entries.length + " context entries loaded for the selected project.", false);
    }
  } catch (error) {
    if (!loaderIsCurrent("context", seq)) return;
    if (status) {
      setNote(status, "Context entries could not be loaded. Cause: " + error.message + " Next action: check the project selection and server connection, then select the project again.", true);
    }
  }
}
async function submitCreateProject(event) {
  const nameEl = el("projectName");
  const rootEl = el("projectRootPath");
  const name = nameEl ? nameEl.value.trim() : "";
  const rootPath = rootEl ? rootEl.value.trim() : "";
  if (!name || !rootPath) {
    setFeedback(el("createProjectFeedback"), "Give the project a name and a root path first, then select Create project.", "is-error");
    if (!name && nameEl) nameEl.focus();
    else if (rootEl) rootEl.focus();
    return;
  }
  void event;
  try {
    const data = await api("/api/projects", {
      method: "POST",
      body: { name: name, root_path: rootPath }
    });
    setFeedback(el("createProjectFeedback"), "Project created.", "is-success");
    if (nameEl) nameEl.value = "";
    if (rootEl) rootEl.value = "";
    const created = data.project || data;
    if (created && created.id !== undefined) patchState({ selectedProjectId: created.id });
    await loadProjects({ quiet: true });
    const state = resolveState();
    const select = el("contextProject");
    if (select && state.selectedProjectId) select.value = String(state.selectedProjectId);
    await loadContext({ quiet: false });
  } catch (error) {
    setFeedback(el("createProjectFeedback"), "Project was not created. Cause: " + error.message + " Next action: check the server connection and the root path, then select Create project again.", "is-error");
  }
}
async function submitAddContext(event) {
  const state = resolveState();
  if (state.addContextBusy) return;
  const projectSelect = el("contextProject");
  const projectId = (projectSelect && projectSelect.value) || state.selectedProjectId || "";
  if (!projectId) {
    setFeedback(el("addContextFeedback"), "Select or create a project first, then add a context entry.", "is-error");
    if (projectSelect) projectSelect.focus();
    return;
  }
  const keyEl = el("contextKey");
  const bodyEl = el("contextBody");
  const key = keyEl ? keyEl.value.trim() : "";
  const body = bodyEl ? bodyEl.value.trim() : "";
  if (!key || !body) {
    setFeedback(el("addContextFeedback"), "Give the entry a key and a body first, then select Add context entry.", "is-error");
    if (!key && keyEl) keyEl.focus();
    else if (bodyEl) bodyEl.focus();
    return;
  }
  const authorEl = el("contextAuthor");
  const author = (authorEl && authorEl.value.trim()) || identity();
  patchState({ addContextBusy: true });
  const submitBtn = el("addContextSubmit");
  if (submitBtn) submitBtn.disabled = true;
  void event;
  try {
    await api("/api/context", {
      method: "POST",
      body: { project_id: idValue(projectId), author: author, key: key, body: body }
    });
    setFeedback(el("addContextFeedback"), "Context entry added.", "is-success");
    if (keyEl) keyEl.value = "";
    if (bodyEl) bodyEl.value = "";
    await loadContext({ quiet: true });
  } catch (error) {
    setFeedback(el("addContextFeedback"), "Context entry was not added. Cause: " + error.message + " Next action: check the selected project and server connection, then select Add context entry again.", "is-error");
  } finally {
    patchState({ addContextBusy: false });
    const btn = el("addContextSubmit");
    const select = el("contextProject");
    const fresh = resolveState();
    if (btn) btn.disabled = !((select && select.value) || fresh.selectedProjectId);
  }
}

// ---------- Poll ----------
function renderPollResults(messages, agent) {
  const container = el("pollResults");
  if (!container) return;
  clearNode(container);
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
        const selectConv = ab("selectConversation");
        if (selectConv) selectConv(conversationId, true);
        setFeedback(el("pollFeedback"), "Opened conversation " + conversationId + " from the check results for " + agent + ".", "is-success");
      });
      item.appendChild(button);
    }
    container.appendChild(item);
  }
}
async function submitPoll(event) {
  void event;
  const state = resolveState();
  const agentEl = el("pollAgent");
  const agent = agentEl ? agentEl.value : "";
  if (!agent) {
    setFeedback(el("pollFeedback"), "No agent is selected. Register an agent first, then check for messages addressed to it.", "is-error");
    setNote(el("pollStatus"), "No check run yet. Register an agent above, then select Check for messages.", true);
    return;
  }
  setFeedback(el("pollFeedback"), "", "");
  setNote(el("pollStatus"), "Checking for messages addressed to " + agent + ".", false);
  const container = el("pollResults");
  if (container) clearNode(container);
  const cursors = state.pollCursors && typeof state.pollCursors === "object" ? state.pollCursors : {};
  const sinceId = cursors[agent] || 0;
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
    const fresh = resolveState();
    const nextCursors = Object.assign({}, fresh.pollCursors || {}, { [agent]: maxId });
    patchState({ pollCursors: nextCursors });
    renderPollResults(messages, agent);
    if (messages.length) {
      setNote(el("pollStatus"), messages.length + " messages found for " + agent + ". Select Open conversation on a result to read it in the thread above.", false);
    } else {
      setNote(el("pollStatus"), "No new messages for " + agent + " since the last check. Send a message addressed to " + agent + ", then select Check for messages again.", false);
    }
  } catch (error) {
    if (container) clearNode(container);
    setNote(el("pollStatus"), "Check failed. Cause: " + error.message + " Next action: check the server connection and that " + agent + " is registered, then select Check for messages again.", true);
    setFeedback(el("pollFeedback"), "Check for messages failed. Your cursor was not advanced.", "is-error");
  }
}
function resetPoll() {
  const agentEl = el("pollAgent");
  const agent = agentEl ? agentEl.value : "";
  if (!agent) {
    setFeedback(el("pollFeedback"), "Choose an agent first, then reset its check cursor.", "is-error");
    return;
  }
  const state = resolveState();
  const nextCursors = Object.assign({}, state.pollCursors || {});
  delete nextCursors[agent];
  patchState({ pollCursors: nextCursors });
  const fresh = resolveState();
  if (fresh.pollCursors) delete fresh.pollCursors[agent];
  const container = el("pollResults");
  if (container) clearNode(container);
  setFeedback(el("pollFeedback"), "Check cursor reset for " + agent + ". The next check will ask for messages from the start.", "is-success");
  setNote(el("pollStatus"), "No check run since the reset. Select Check for messages to load messages addressed to " + agent + ".", false);
}
export function initTasks(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const filter = el("taskStatusFilter");
  if (filter) {
    filter.addEventListener("change", function () {
      patchState({ taskFilter: filter.value });
      loadTasks({ quiet: false });
    });
  }
  const contextProject = el("contextProject");
  if (contextProject) {
    contextProject.addEventListener("change", function () {
      patchState({ selectedProjectId: contextProject.value || null });
      loadContext({ quiet: false });
    });
  }
  const createTaskForm = el("createTaskForm");
  if (createTaskForm) createTaskForm.addEventListener("submit", function (event) { event.preventDefault(); submitCreateTask(event); });
  const createProjectForm = el("createProjectForm");
  if (createProjectForm) createProjectForm.addEventListener("submit", function (event) { event.preventDefault(); submitCreateProject(event); });
  const addContextForm = el("addContextForm");
  if (addContextForm) addContextForm.addEventListener("submit", function (event) { event.preventDefault(); submitAddContext(event); });
  const pollForm = el("pollForm");
  if (pollForm) pollForm.addEventListener("submit", function (event) { event.preventDefault(); submitPoll(event); });
  const resetBtn = el("resetPollButton");
  if (resetBtn) resetBtn.addEventListener("click", function () { resetPoll(); });
  const apiObj = {
    loadTasks: loadTasks,
    renderTasks: renderTasks,
    renderTask: renderTask,
    setTaskStatus: setTaskStatus,
    loadProjects: loadProjects,
    populateProjectSelects: populateProjectSelects,
    loadContext: loadContext,
    renderPollResults: renderPollResults,
    submitCreateTask: submitCreateTask,
    submitCreateProject: submitCreateProject,
    submitAddContext: submitAddContext,
    submitPoll: submitPoll,
    resetPoll: resetPoll
  };
  register(apiObj);
  return apiObj;
}

export {
  loadTasks, renderTasks, renderTask, setTaskStatus,
  loadProjects, populateProjectSelects, loadContext, renderPollResults,
  submitCreateTask, submitCreateProject, submitAddContext, submitPoll, resetPoll
};
