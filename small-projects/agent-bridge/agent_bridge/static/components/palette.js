// Agent Bridge command palette component (PR2).
// Owns: Ctrl/Cmd+K overlay, live command list, fuzzy filter, keyboard and
// mouse selection. Sends nothing directly except through the same callbacks
// the buttons already use (selectConversation, postConversationAuto, ...).
// ES module. Talks only to the locked lib contract plus window registries.
import { api, copyText } from "../lib/api.mjs";
import { make, clearNode, setFeedback } from "../lib/dom.mjs";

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
function el(id) {
  if (ctx.els && ctx.els[id]) return ctx.els[id];
  return byId(id);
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
function selectedConversation() {
  const state = resolveState();
  const list = Array.isArray(state.conversations) ? state.conversations : [];
  return list.find(function (item) { return String(item.id) === String(state.selectedConversationId); }) || null;
}

// ---------- Pure helpers (exported for node tests) ----------
export function filterCommands(cmds, query) {
  const list = Array.isArray(cmds) ? cmds : [];
  const needle = String(query || "").trim().toLowerCase();
  if (!needle) return list.slice();
  return list.filter(function (cmd) {
    if (!cmd) return false;
    const haystack = String(cmd.label || cmd.title || "") + " " + String(cmd.hint || cmd.subtitle || "");
    return haystack.toLowerCase().includes(needle);
  });
}

// Merge command results with full-text message results. Commands are
// filtered by the query here (filtering an already filtered list is a
// no-op, so callers may pass either form) and always come first. Message
// results are only included once the trimmed query is at least 3
// characters long, which is the same gate the debounced search fetch
// uses. Message entries keep their server fields (message_id,
// conversation_id, title, sender, snippet, created_at) and gain kind
// "message" plus label/hint aliases for rendering.
export function mergePaletteResults(commands, searchResults, query) {
  const commandList = filterCommands(Array.isArray(commands) ? commands : [], query);
  const trimmed = String(query || "").trim();
  if (trimmed.length < 3) return commandList.slice();
  const messageList = Array.isArray(searchResults) ? searchResults : [];
  const merged = commandList.slice();
  for (const result of messageList) {
    if (!result) continue;
    merged.push(Object.assign({}, result, {
      kind: "message",
      label: result.title || result.label || "Message",
      hint: result.sender || result.hint || ""
    }));
  }
  return merged;
}

export function moveSelection(sel, delta, count) {
  const total = Number(count);
  if (!Number.isFinite(total) || total < 1) return -1;
  const step = Number(delta) || 0;
  let current;
  if (Number.isInteger(sel) && sel >= 0 && sel < total) {
    current = sel;
  } else {
    current = step < 0 ? 0 : -1;
  }
  return ((current + step) % total + total) % total;
}

// ---------- Palette state ----------
const paletteState = {
  open: false,
  commands: [],
  items: [],
  selected: 0,
  previousFocus: null,
  searchResults: [],
  searchQuery: "",
  searchTimer: null,
  searchSeq: 0
};

function activateChatsTab() {
  const activate = ab("activateTab");
  const state = resolveState();
  if (activate && state.activeTab !== "chats") activate("chats", { focusTab: false, load: false });
}

function focusNode(node) {
  if (node && typeof node.focus === "function") {
    try { node.focus(); } catch { void 0; }
  }
}

function commandFeedback(text, kind) {
  const node = el("autoFeedback");
  if (node) setFeedback(node, text, kind);
}

export function buildPaletteCommands() {
  const state = resolveState();
  const commands = [];
  const conversations = Array.isArray(state.conversations) ? state.conversations : [];
  for (const conversation of conversations) {
    const title = conversation.title || ("Conversation " + conversation.id);
    commands.push({
      id: "conversation-" + conversation.id,
      label: title,
      hint: "Go to conversation",
      run: async function () {
        const jump = ab("selectConversation");
        if (jump) await jump(conversation.id, false);
      }
    });
  }
  commands.push({
    id: "quick-pair",
    label: "Quick pair...",
    hint: "Pick chats and helpers to pair",
    run: function () {
      activateChatsTab();
      const panel = el("quickPairPanel");
      if (panel) panel.open = true;
      focusNode(el("hubTitle"));
    }
  });
  commands.push({
    id: "toggle-auto",
    label: "Toggle Auto-Talk",
    hint: selectedConversation() ? "Current conversation" : "No conversation selected",
    run: async function () {
      const conversation = selectedConversation();
      if (!conversation) {
        commandFeedback("Select a conversation first, then toggle Auto-Talk.", "is-error");
        return;
      }
      const next = !conversation.auto_relay;
      const patch = { auto_relay: next };
      if (next && String(conversation.auto_state || "").toLowerCase() === "paused") patch.reset_turns = true;
      const post = ab("postConversationAuto");
      if (post) {
        await post(patch, next ? "Auto-Talk is on. Messages go straight through until the turn limit." : "Auto-Talk is off. Messages wait for your OK again.");
      } else {
        await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/auto", { method: "POST", body: patch });
        const loadConvs = ab("loadConversations");
        if (loadConvs) await loadConvs({ quiet: true });
      }
    }
  });
  commands.push({
    id: "copy-gemini",
    label: "Copy Gemini URL",
    hint: "Tunnel connection address",
    run: async function () {
      const fresh = resolveState();
      const urlFn = ab("tunnelMcpUrl");
      const url = urlFn ? urlFn({
        url: fresh.tunnel ? fresh.tunnel.url : "",
        tunnel_host: (fresh.tunnel && fresh.tunnel.tunnel_host) || (fresh.remoteSettings && fresh.remoteSettings.tunnel_host)
      }) : "";
      await copyText(url, el("headerCopyFeedback"), "Gemini URL copied.", el("mcpUrlField"));
    }
  });
  commands.push({
    id: "pause-all-auto",
    label: "Pause all Auto-Talk",
    hint: "Pause every running chat",
    run: async function () {
      const fresh = resolveState();
      const open = (Array.isArray(fresh.conversations) ? fresh.conversations : []).filter(function (item) {
        return item.auto_relay || String(item.auto_state || "").toLowerCase() === "on";
      });
      if (!open.length) {
        commandFeedback("No Auto-Talk chats are running right now.", "is-approval");
        return;
      }
      let paused = 0;
      for (const conversation of open) {
        const post = ab("postAutoForConversation");
        if (post) {
          const ok = await post(conversation.id, { auto_relay: false }, el("autoFeedback"), "Auto-Talk paused.");
          if (ok) paused += 1;
        } else {
          await api("/api/conversations/" + encodeURIComponent(conversation.id) + "/auto", { method: "POST", body: { auto_relay: false } });
          paused += 1;
        }
      }
      const loadConvs = ab("loadConversations");
      if (loadConvs) await loadConvs({ quiet: true });
      commandFeedback("Paused Auto-Talk in " + paused + " chat(s).", paused ? "is-success" : "is-error");
    }
  });
  commands.push({
    id: "new-chat",
    label: "New chat",
    hint: "Create a conversation",
    run: function () {
      activateChatsTab();
      const titleEl = el("newConvTitle");
      if (titleEl) {
        const details = titleEl.closest ? titleEl.closest("details") : null;
        if (details) details.open = true;
      }
      focusNode(titleEl);
    }
  });
  commands.push({
    id: "toggle-theme",
    label: "Toggle theme",
    hint: "Switch light and dark",
    run: function () {
      const toggle = ab("toggleTheme");
      if (toggle) {
        toggle();
      } else {
        const button = el("themeToggleButton");
        if (button) button.click();
      }
    }
  });
  commands.push({
    id: "open-inspector",
    label: "Open Inspector",
    hint: "Conversation details drawer",
    run: function () {
      const open = ab("openInspector");
      if (open) {
        open();
      } else {
        const button = el("inspectorToggle");
        if (button) button.click();
      }
    }
  });
  return commands;
}

function paletteInputEl() { return el("paletteInput"); }
function paletteOverlayEl() { return el("paletteOverlay"); }

function searchSenderLabel(sender) {
  const raw = String(sender || "").trim();
  if (!raw) return "Unknown sender";
  if (raw === "user") return "You";
  return raw;
}

function findMessageElement(messageId) {
  if (typeof document === "undefined" || !document) return null;
  if (messageId === undefined || messageId === null || String(messageId) === "") return null;
  const wanted = String(messageId);
  try {
    if (typeof document.getElementById === "function") {
      const byIdNode = document.getElementById("message-" + wanted);
      if (byIdNode) return byIdNode;
    }
  } catch { void 0; }
  try {
    if (typeof document.querySelectorAll === "function") {
      const nodes = document.querySelectorAll("[data-message-id]");
      for (const node of Array.from(nodes || [])) {
        if (node && node.dataset && String(node.dataset.messageId) === wanted) return node;
      }
    }
  } catch { void 0; }
  try {
    if (typeof document.querySelector === "function") {
      return document.querySelector('[data-message-id="' + wanted.replace(/"/g, "") + '"]');
    }
  } catch { void 0; }
  return null;
}

export function flashMessageById(messageId) {
  const target = findMessageElement(messageId);
  if (!target) return false;
  try {
    if (typeof target.scrollIntoView === "function") target.scrollIntoView({ block: "center" });
  } catch { void 0; }
  try {
    if (target.classList && typeof target.classList.add === "function") target.classList.add("msg-flash");
  } catch { void 0; }
  setTimeout(function () {
    try {
      if (target.classList && typeof target.classList.remove === "function") target.classList.remove("msg-flash");
    } catch { void 0; }
  }, 2000);
  return true;
}

async function jumpToSearchResult(result) {
  if (!result || result.conversation_id === undefined || result.conversation_id === null) return false;
  const jump = ab("selectConversation");
  if (jump) await jump(result.conversation_id, false);
  flashMessageById(result.message_id);
  return true;
}

function cancelScheduledSearch() {
  if (paletteState.searchTimer) {
    clearTimeout(paletteState.searchTimer);
    paletteState.searchTimer = null;
  }
}

function schedulePaletteSearch(query) {
  cancelScheduledSearch();
  const trimmed = String(query || "").trim();
  if (trimmed.length < 3) {
    paletteState.searchResults = [];
    paletteState.searchQuery = "";
    return;
  }
  const seq = paletteState.searchSeq + 1;
  paletteState.searchSeq = seq;
  paletteState.searchTimer = setTimeout(async function () {
    paletteState.searchTimer = null;
    const input = paletteInputEl();
    const current = input ? String(input.value || "").trim() : "";
    if (current !== trimmed) return;
    try {
      const data = await api("/api/search?q=" + encodeURIComponent(trimmed) + "&limit=20");
      if (seq !== paletteState.searchSeq) return;
      const latestInput = paletteInputEl();
      if (latestInput && String(latestInput.value || "").trim() !== trimmed) return;
      if (!paletteState.open) return;
      paletteState.searchResults = data && Array.isArray(data.results) ? data.results : [];
      paletteState.searchQuery = trimmed;
      refreshPaletteItems();
    } catch (error) {
      void error;
      if (seq !== paletteState.searchSeq) return;
      paletteState.searchResults = [];
      paletteState.searchQuery = trimmed;
      if (paletteState.open) refreshPaletteItems();
    }
  }, 250);
}

function renderPaletteList() {
  const list = el("paletteList");
  if (!list) return;
  clearNode(list);
  const input = paletteInputEl();
  const query = input ? String(input.value || "").trim() : "";
  if (!paletteState.items.length) {
    const emptyText = query.length >= 3 ? "No matching commands or messages." : "No matching commands.";
    list.appendChild(make("li", "palette-empty", emptyText));
    return;
  }
  const hasMessages = paletteState.items.some(function (entry) { return entry && entry.kind === "message"; });
  let lastKind = null;
  paletteState.items.forEach(function (command, index) {
    const kind = command && command.kind === "message" ? "message" : "command";
    if (hasMessages && kind !== lastKind) {
      const header = make("li", "palette-section-label", kind === "message" ? "Messages" : "Commands");
      header.setAttribute("role", "presentation");
      list.appendChild(header);
      lastKind = kind;
    }
    const item = make("li", "", "");
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", index === paletteState.selected ? "true" : "false");
    const button = make("button", "palette-command" + (kind === "message" ? " palette-message" : "") + (index === paletteState.selected ? " is-selected" : ""), "");
    button.type = "button";
    button.dataset.index = String(index);
    if (kind === "message") {
      button.appendChild(make("span", "palette-label", command.title || command.label || "Message"));
      button.appendChild(make("span", "palette-hint palette-sender", searchSenderLabel(command.sender)));
      const snippet = command.snippet || command.body || "";
      if (snippet) button.appendChild(make("span", "palette-snippet", String(snippet)));
    } else {
      button.appendChild(make("span", "palette-label", command.label || ""));
      if (command.hint) button.appendChild(document.createTextNode(" "));
      if (command.hint) button.appendChild(make("span", "palette-hint", command.hint));
    }
    item.appendChild(button);
    list.appendChild(item);
  });
}

function refreshPaletteItems() {
  const input = paletteInputEl();
  const query = input ? input.value : "";
  const trimmed = String(query || "").trim();
  const filtered = filterCommands(paletteState.commands, query);
  const searchResults = trimmed.length >= 3 && paletteState.searchQuery === trimmed ? paletteState.searchResults : [];
  const merged = mergePaletteResults(filtered, searchResults, query);
  paletteState.items = merged.map(function (entry) {
    if (entry && entry.kind === "message" && typeof entry.run !== "function") {
      const result = entry;
      return Object.assign({}, entry, {
        run: async function () { await jumpToSearchResult(result); }
      });
    }
    return entry;
  });
  if (paletteState.selected >= paletteState.items.length) paletteState.selected = 0;
  if (paletteState.selected < 0) paletteState.selected = 0;
  renderPaletteList();
}

export function openPalette() {
  const overlay = paletteOverlayEl();
  const input = paletteInputEl();
  if (!overlay || !input) return false;
  if (typeof document !== "undefined" && document.activeElement && document.activeElement !== input) {
    paletteState.previousFocus = document.activeElement;
  }
  cancelScheduledSearch();
  paletteState.searchSeq += 1;
  paletteState.searchResults = [];
  paletteState.searchQuery = "";
  paletteState.commands = buildPaletteCommands();
  paletteState.selected = 0;
  overlay.hidden = false;
  paletteState.open = true;
  input.value = "";
  refreshPaletteItems();
  focusNode(input);
  if (typeof input.select === "function") {
    try { input.select(); } catch { void 0; }
  }
  return true;
}

export function closePalette() {
  cancelScheduledSearch();
  paletteState.searchSeq += 1;
  const overlay = paletteOverlayEl();
  if (!overlay) return false;
  overlay.hidden = true;
  paletteState.open = false;
  const previous = paletteState.previousFocus;
  paletteState.previousFocus = null;
  if (previous && typeof previous.focus === "function") {
    try { previous.focus(); } catch { void 0; }
  }
  return true;
}

export function togglePalette() {
  return paletteState.open ? closePalette() : openPalette();
}

export function isPaletteOpen() {
  return paletteState.open;
}

async function runPaletteCommand(command) {
  closePalette();
  if (!command || typeof command.run !== "function") return;
  try {
    await command.run();
  } catch (error) {
    commandFeedback("That command did not finish. Cause: " + error.message + " Next action: check the server connection in the header, then try again.", "is-error");
  }
}

function isTypingTarget(target) {
  if (!target) return false;
  const tag = String(target.tagName || "").toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  return Boolean(target.isContentEditable);
}

function handleDocumentKeydown(event) {
  const key = String(event.key || "");
  const wantsPalette = (event.ctrlKey || event.metaKey) && key.toLowerCase() === "k";
  if (wantsPalette) {
    const input = paletteInputEl();
    const inPalette = Boolean(input && (event.target === input || (paletteOverlayEl() && paletteOverlayEl().contains(event.target))));
    if (!paletteState.open && isTypingTarget(event.target) && !inPalette) return;
    event.preventDefault();
    togglePalette();
    return;
  }
  if (key === "Escape" && paletteState.open) {
    event.preventDefault();
    closePalette();
  }
}

function handlePaletteInputKeydown(event) {
  if (!paletteState.open) return;
  const key = String(event.key || "");
  if (key === "ArrowDown") {
    event.preventDefault();
    paletteState.selected = moveSelection(paletteState.selected, 1, paletteState.items.length);
    renderPaletteList();
  } else if (key === "ArrowUp") {
    event.preventDefault();
    paletteState.selected = moveSelection(paletteState.selected, -1, paletteState.items.length);
    renderPaletteList();
  } else if (key === "Enter") {
    event.preventDefault();
    const command = paletteState.items[paletteState.selected];
    if (command) runPaletteCommand(command);
  } else if (key === "Escape") {
    event.preventDefault();
    closePalette();
  }
}

export function initPalette(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
  const input = paletteInputEl();
  if (input) {
    input.addEventListener("input", function () {
      paletteState.selected = 0;
      const query = String(input.value || "");
      if (query.trim() !== paletteState.searchQuery) paletteState.searchResults = [];
      refreshPaletteItems();
      schedulePaletteSearch(query);
    });
    input.addEventListener("keydown", handlePaletteInputKeydown);
  }
  const list = el("paletteList");
  if (list) {
    list.addEventListener("click", function (event) {
      const target = event.target && event.target.closest ? event.target.closest("button[data-index]") : null;
      if (!target) return;
      const command = paletteState.items[Number(target.dataset.index)];
      if (command) runPaletteCommand(command);
    });
    list.addEventListener("mouseover", function (event) {
      const target = event.target && event.target.closest ? event.target.closest("button[data-index]") : null;
      if (!target) return;
      const index = Number(target.dataset.index);
      if (index !== paletteState.selected) {
        paletteState.selected = index;
        renderPaletteList();
      }
    });
  }
  const overlay = paletteOverlayEl();
  if (overlay) {
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) closePalette();
    });
  }
  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("keydown", handleDocumentKeydown);
  }
  const apiObj = {
    initPalette: initPalette,
    openPalette: openPalette,
    closePalette: closePalette,
    togglePalette: togglePalette,
    isPaletteOpen: isPaletteOpen,
    buildPaletteCommands: buildPaletteCommands,
    filterCommands: filterCommands,
    mergePaletteResults: mergePaletteResults,
    flashMessageById: flashMessageById,
    moveSelection: moveSelection
  };
  register(apiObj);
  return apiObj;
}

export default initPalette;
