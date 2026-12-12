import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync, mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath, pathToFileURL } from "node:url";
import { renderMarkdown } from "../../agent_bridge/static/lib/markdown.mjs";
import { buildPlaybookDraft, PLAYBOOKS } from "../../agent_bridge/static/lib/playbooks.mjs";
import {
  createStore,
  createAppState,
  nextLoaderSeq as directNextLoaderSeq,
  loaderIsCurrent as directLoaderIsCurrent
} from "../../agent_bridge/static/lib/state.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const extensionDir = path.resolve(here, "..");
const appJsPath = path.resolve(here, "..", "..", "agent_bridge", "static", "app.js");

function fakeTimers() {
  let nextId = 1;
  const scheduled = [];
  return {
    scheduled: scheduled,
    setTimeout: function (fn, ms) {
      const entry = { id: nextId++, fn: fn, ms: ms, cleared: false, fired: false };
      scheduled.push(entry);
      return entry.id;
    },
    clearTimeout: function (id) {
      const entry = scheduled.find(function (item) { return item.id === id; });
      if (entry) entry.cleared = true;
    },
    setInterval: function () { return nextId++; },
    clearInterval: function () {},
    fire: function (entry) {
      if (!entry || entry.cleared || entry.fired) return false;
      entry.fired = true;
      entry.fn();
      return true;
    },
    findScheduled: function (ms) {
      return scheduled.find(function (item) { return item.ms === ms && !item.fired; });
    }
  };
}

function stubClassList() {
  return {
    toggle: function () {},
    add: function () {},
    remove: function () {},
    contains: function () { return false; }
  };
}

function stubElement(tag) {
  const element = {
    tagName: String(tag || "div").toUpperCase(),
    textContent: "",
    value: "",
    disabled: false,
    hidden: false,
    checked: false,
    isConnected: true,
    parentNode: null,
    parentElement: null,
    className: "",
    dataset: {},
    style: {},
    children: [],
    options: [],
    classList: stubClassList(),
    appendChild: function (child) {
      this.children.push(child);
      if (child && child.tagName === "OPTION") this.options.push(child);
      if (child) child.parentNode = this;
      return child;
    },
    removeChild: function (child) {
      const index = this.children.indexOf(child);
      if (index !== -1) this.children.splice(index, 1);
      const optionIndex = this.options.indexOf(child);
      if (optionIndex !== -1) this.options.splice(optionIndex, 1);
      return child;
    },
    setAttribute: function () {},
    removeAttribute: function () {},
    getAttribute: function () { return null; },
    addEventListener: function () {},
    removeEventListener: function () {},
    focus: function () {},
    select: function () {},
    click: function () {},
    contains: function () { return false; },
    closest: function () { return null; },
    querySelector: function () { return null; },
    querySelectorAll: function () { return []; }
  };
  Object.defineProperty(element, "firstChild", {
    get: function () { return this.children[0] || null; }
  });
  return element;
}

function jsonResponse(value, ok, status) {
  return {
    ok: ok === undefined ? true : ok,
    status: status === undefined ? 200 : status,
    text: async function () { return typeof value === "string" ? value : JSON.stringify(value); },
    json: async function () { return value; }
  };
}

async function flushMicrotasks(times) {
  const count = times || 20;
  for (let i = 0; i < count; i += 1) {
    await new Promise(function (resolve) { setImmediate(resolve); });
  }
}

function loadScript(source, sandbox, exportNames, filename) {
  const suffix = "\n;globalThis.__audit = { " + exportNames.join(", ") + " };\n";
  vm.createContext(sandbox);
  vm.runInContext(source + suffix, sandbox, { filename: filename });
  return sandbox.__audit;
}

function loadSidepanel(optionsOrFetch) {
  const opts = typeof optionsOrFetch === "function"
    ? { fetchImpl: optionsOrFetch }
    : (optionsOrFetch || {});
  const timers = fakeTimers();
  const storageData = {};
  const windowListeners = {};
  const runtimeListeners = [];
  const sentMessages = [];
  const source = readFileSync(path.join(extensionDir, "channels.js"), "utf8")
    + "\n" + readFileSync(path.join(extensionDir, "sidepanel.js"), "utf8");
  const chromeStub = opts.chrome || {
    storage: {
      local: {
        get: function (_keys, cb) { cb(Object.assign({}, storageData)); },
        set: function (values, cb) {
          Object.assign(storageData, values);
          if (cb) cb();
        }
      }
    },
    runtime: {
      lastError: null,
      sendMessage: function (message, cb) {
        sentMessages.push(message);
        if (opts.onSendMessage) return opts.onSendMessage(message, cb);
        if (cb) cb(null);
        return undefined;
      },
      onMessage: { addListener: function (fn) { runtimeListeners.push(fn); } }
    },
    tabs: {
      query: opts.tabsQueryImpl || (async function () { return []; }),
      onActivated: { addListener: function () {} },
      onUpdated: { addListener: function () {} }
    }
  };
  const sandbox = Object.assign(timers, {
    console: console,
    URL: URL,
    AbortController: AbortController,
    chrome: chromeStub,
    window: {
      addEventListener: function (type, fn) {
        if (!windowListeners[type]) windowListeners[type] = [];
        windowListeners[type].push(fn);
      }
    },
    document: {
      addEventListener: function () {},
      activeElement: null,
      getElementById: function () { return stubElement("div"); },
      createElement: function (tag) { return stubElement(tag); }
    },
    fetch: opts.fetchImpl || (async function () { throw new Error("fetch not stubbed"); })
  });
  const api = loadScript(
    source,
    sandbox,
    [
      "normalizeServerUrl", "serverBase", "api", "fetchWithTimeout", "clampCooldown",
      "siteForHostname", "migrateLegacyServerUrl", "elements", "state",
      "redeemPairingCode", "refresh", "pairWithOpenTab", "bindEvents",
      "loadRadarTabs", "testRadarTab", "teachRadarTab", "removeRadarTabRow",
      "checkResumePrompt", "resumeAutoRelay", "dismissResumePrompt", "hideResumeBanner"
    ],
    "sidepanel.js"
  );
  api.__timers = timers;
  api.__windowListeners = windowListeners;
  api.__runtimeListeners = runtimeListeners;
  api.__sentMessages = sentMessages;
  api.__document = sandbox.document;
  return api;
}

function loadBackground(options) {
  const opts = options || {};
  const storageData = opts.storageData || { serverUrl: "http://127.0.0.1:6767", token: "secret-token" };
  const sessionData = opts.sessionData || {};
  const fetchCalls = [];
  const listeners = {};
  const timers = fakeTimers();
  const sessionSets = [];
  const localSets = [];
  const localRemoves = [];
  const tabSentMessages = [];
  const runtimeSentMessages = [];
  const injections = [];
  let heldRelayGetCb = null;
  const fetchImpl = opts.fetchImpl || (async function () {
    return { ok: true, status: 200, text: async function () { return "{}"; } };
  });
  const chrome = {
    runtime: {
      id: "test-extension-id",
      lastError: null,
      getURL: function (p) { return "chrome-extension://test-extension-id/" + p; },
      sendMessage: function (message) { runtimeSentMessages.push(message); },
      onMessage: { addListener: function (fn) { listeners.message = fn; } },
      onInstalled: { addListener: function () {} }
    },
    storage: {
      local: {
        get: function (_keys, cb) { cb(Object.assign({}, storageData)); },
        set: function (values, cb) {
          localSets.push(Object.assign({}, values));
          Object.assign(storageData, values);
          if (cb) cb();
        },
        remove: function (keys, cb) {
          const list = Array.isArray(keys) ? keys : [keys];
          localRemoves.push(list.slice());
          for (const key of list) delete storageData[key];
          if (cb) cb();
        }
      },
      session: {
        get: function (keys, cb) {
          const wanted = Array.isArray(keys) ? keys : [];
          if (opts.holdRelayGet && wanted.indexOf("relayStates") !== -1) {
            heldRelayGetCb = cb;
            return;
          }
          const items = {};
          for (const key of wanted) {
            if (key in sessionData) items[key] = sessionData[key];
          }
          cb(items);
        },
        set: function (values, cb) {
          sessionSets.push(Object.assign({}, values));
          Object.assign(sessionData, values);
          if (cb) cb();
        }
      }
    },
    tabs: {
      query: opts.tabsQueryImpl || (async function () { return []; }),
      get: opts.tabsGetImpl || (async function (tabId) { return { id: tabId, url: "https://chatgpt.com/" }; }),
      sendMessage: function (tabId, message, cb) {
        tabSentMessages.push({ tabId: tabId, message: message });
        if (opts.onTabMessage) opts.onTabMessage(tabId, message);
        const outcome = opts.tabMessageImpl ? opts.tabMessageImpl(tabId, message) : null;
        if (outcome && outcome.noCallback) return;
        chrome.runtime.lastError = outcome && outcome.lastError ? outcome.lastError : null;
        try {
          if (cb) cb(outcome && "response" in outcome ? outcome.response : { ok: true });
        } finally {
          chrome.runtime.lastError = null;
        }
      },
      update: function () {},
      onRemoved: { addListener: function (fn) { listeners.tabRemoved = fn; } },
      onUpdated: { addListener: function (fn) { listeners.tabUpdated = fn; } }
    },
    notifications: { create: function () {} },
    action: {
      setBadgeText: function (_opts, cb) { if (cb) cb(); },
      setBadgeBackgroundColor: function (_opts, cb) { if (cb) cb(); }
    },
    scripting: {
      executeScript: async function (details) {
        injections.push(details);
        if (opts.injectImpl) return opts.injectImpl(details);
        return undefined;
      }
    }
  };
  const source = readFileSync(path.join(extensionDir, "channels.js"), "utf8")
    + "\n" + readFileSync(path.join(extensionDir, "background-relay.js"), "utf8")
    + "\n" + readFileSync(path.join(extensionDir, "background-teach.js"), "utf8")
    + "\n" + readFileSync(path.join(extensionDir, "background.js"), "utf8");
  const sandbox = Object.assign(timers, {
    console: console,
    URL: URL,
    AbortController: AbortController,
    importScripts: function () {},
    chrome: chrome,
    document: { addEventListener: function () {} },
    fetch: async function (url, fetchOptions) {
      fetchCalls.push({ url: String(url), options: fetchOptions });
      return fetchImpl(url, fetchOptions);
    }
  });
  const api = loadScript(
    source,
    sandbox,
    [
      "normalizeServerUrl",
      "readSettings",
      "apiRequest",
      "loadSelectors",
      "handleGetConfig",
      "handleRelayApi",
      "handleTeachDone",
      "isOwnExtensionPage",
      "siteForSenderTab",
      "siteForHostname",
      "persistRelayStates",
      "restoreRelayStates",
      "loadPersistedIdentity",
      "ensureTabIdentity",
      "registerTab",
      "stateFor",
      "tabStates",
      "deletePersistedRelayState",
      "isRelayPersistQueued",
      "ensureContentScript",
      "pollTab",
      "handlePanelTestTab",
      "handlePanelTeachStart",
      "handlePanelRadarTabs",
      "setAuto",
      "handlePanelResumeCheck",
      "handlePanelResumeDismiss",
      "loadResumeMarker",
      "saveResumeEntry",
      "removeResumeEntry",
      "checkResumeMarkerOnStartup",
      "findResumeEntry"
    ],
    "background.js"
  );
  return {
    api: api,
    fetchCalls: fetchCalls,
    listeners: listeners,
    storageData: storageData,
    sessionData: sessionData,
    sessionSets: sessionSets,
    localSets: localSets,
    localRemoves: localRemoves,
    tabSentMessages: tabSentMessages,
    runtimeSentMessages: runtimeSentMessages,
    injections: injections,
    timers: timers,
    releaseRelayGet: function (items) {
      const cb = heldRelayGetCb;
      heldRelayGetCb = null;
      if (cb) cb(items || {});
    }
  };
}

class FakeEventSource {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.listeners = {};
    this.closeCalls = 0;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }

  close() {
    this.closeCalls += 1;
  }

  emit(type, event) {
    for (const fn of this.listeners[type] || []) fn(event);
  }
}

// The app entry, lib files, and components are native ES modules. The
// browser loads them as type="module" scripts, where a .js file may
// contain ESM syntax. Node treats .js as CommonJS unless the nearest
// package says otherwise, so this harness copies the static tree into a
// fresh temp directory with .mjs extensions (rewriting only the app
// copy's component import specifiers) and dynamically imports that copy.
// A fresh directory per loadApp call gives every test a fresh module
// graph (fresh state, loader sequences, and live-events client), exactly
// like the old vm sandbox. Fake globals are installed before import so
// top-level component and app code sees the same document, timers,
// storage, EventSource, and fetch the vm sandbox used to provide.
// Assertions below are unchanged; only the load path moved.
function copyStaticTree(workDir) {
  const staticDir = path.dirname(appJsPath);
  mkdirSync(path.join(workDir, "lib"), { recursive: true });
  mkdirSync(path.join(workDir, "components"), { recursive: true });
  for (const name of ["state.mjs", "dom.mjs", "api.mjs", "markdown.mjs", "playbooks.mjs"]) {
    writeFileSync(
      path.join(workDir, "lib", name),
      readFileSync(path.join(staticDir, "lib", name), "utf8")
    );
  }
  for (const name of ["sidebar.js", "chat-stage.js", "composer.js", "waiting.js", "connections.js", "tasks.js", "palette.js", "inspector.js", "messages.js", "compat-batch.js", "remote-settings.js"]) {
    const target = name.replace(/\.js$/, ".mjs");
    const componentSource = readFileSync(path.join(staticDir, "components", name), "utf8").replace(
      /from(\s+)(["'])\.\/([^"']+)\.js\2/g,
      "from$1$2./$3.mjs$2"
    );
    writeFileSync(
      path.join(workDir, "components", target),
      componentSource
    );
  }
  const appSource = readFileSync(appJsPath, "utf8").replace(
    /from(\s+)(["'])\.\/(components\/[^"']+)\.js\2/g,
    "from$1$2./$3.mjs$2"
  );
  writeFileSync(path.join(workDir, "app.mjs"), appSource);
}

async function loadApp(options) {
  const opts = options || {};
  FakeEventSource.instances = [];
  const timers = fakeTimers();
  const fetchCalls = [];
  const storageData = {};
  const documentStub = {
    addEventListener: function () {},
    activeElement: null,
    hidden: false,
    createElement: function (tag) { return stubElement(tag); },
    createTextNode: function (text) { return { textContent: String(text) }; },
    createDocumentFragment: function () { return stubElement("#document-fragment"); },
    getElementById: function () { return null; },
    execCommand: function () { return false; }
  };
  globalThis.document = documentStub;
  globalThis.window = globalThis;
  delete globalThis.AB;
  delete globalThis.ABComponents;
  globalThis.localStorage = {
    getItem: function (key) { return key in storageData ? storageData[key] : null; },
    setItem: function (key, value) { storageData[key] = String(value); },
    removeItem: function (key) { delete storageData[key]; }
  };
  globalThis.EventSource = FakeEventSource;
  globalThis.fetch = async function (url, fetchOptions) {
    fetchCalls.push({ url: String(url), options: fetchOptions });
    if (opts.fetchImpl) return opts.fetchImpl(url, fetchOptions);
    return jsonResponse({});
  };
  globalThis.setTimeout = timers.setTimeout;
  globalThis.clearTimeout = timers.clearTimeout;
  globalThis.setInterval = timers.setInterval;
  globalThis.clearInterval = timers.clearInterval;
  const tmpBase = existsSync("D:\\tmp") ? "D:\\tmp" : os.tmpdir();
  const workDir = mkdtempSync(path.join(tmpBase, "ab-esm-"));
  try {
    copyStaticTree(workDir);
    const ns = await import(pathToFileURL(path.join(workDir, "app.mjs")).href);
    if (typeof ns.wireComponents === "function") ns.wireComponents();
    const api = Object.assign({}, globalThis.ABComponents || {}, globalThis.AB || {}, ns);
    api.__timers = timers;
    api.__fetchCalls = fetchCalls;
    api.__document = documentStub;
    return api;
  } finally {
    try { rmSync(workDir, { recursive: true, force: true }); } catch { void 0; }
  }
}

function loadContent(options) {
  const opts = options || {};
  const timers = fakeTimers();
  const runtimeMessages = [];
  const messageListeners = [];
  const windowListeners = {};
  const documentListeners = {};
  const observers = [];
  const createdElements = [];
  function makeElement(tag) {
    const element = stubElement(tag);
    createdElements.push(element);
    return element;
  }
  const body = makeElement("body");
  const documentStub = {
    body: body,
    documentElement: makeElement("html"),
    activeElement: null,
    addEventListener: function (type, fn) {
      if (!documentListeners[type]) documentListeners[type] = [];
      documentListeners[type].push(fn);
    },
    removeEventListener: function () {},
    createElement: function (tag) { return makeElement(tag); },
    createRange: function () { return { selectNodeContents: function () {} }; },
    querySelector: function () { return null; },
    querySelectorAll: opts.querySelectorAllImpl || function () { return []; },
    execCommand: function () { return false; }
  };
  const sandbox = Object.assign(timers, {
    console: console,
    URL: URL,
    document: documentStub,
    window: {
      addEventListener: function (type, fn) {
        if (!windowListeners[type]) windowListeners[type] = [];
        windowListeners[type].push(fn);
      },
      removeEventListener: function () {},
      location: { hostname: "chatgpt.com" },
      scrollX: opts.scrollX || 0,
      scrollY: opts.scrollY || 0,
      getComputedStyle: opts.getComputedStyleImpl || function () { return { visibility: "visible", display: "block", opacity: "1" }; },
      getSelection: function () { return { removeAllRanges: function () {}, addRange: function () {} }; },
      HTMLTextAreaElement: function () {},
      HTMLInputElement: function () {}
    },
    chrome: {
      runtime: {
        lastError: null,
        sendMessage: function (message, cb) {
          runtimeMessages.push(message);
          if (opts.runtimeMessageImpl) return opts.runtimeMessageImpl(message, cb);
          if (cb) cb(null);
          return undefined;
        },
        onMessage: { addListener: function (fn) { messageListeners.push(fn); } }
      },
      storage: { onChanged: { addListener: function () {} } }
    },
    MutationObserver: class {
      constructor(cb) {
        this.cb = cb;
        this.disconnected = false;
        observers.push(this);
      }

      observe() {}

      disconnect() { this.disconnected = true; }
    },
    Event: class {
      constructor(type) { this.type = type; }
    },
    InputEvent: class {
      constructor(type) { this.type = type; }
    }
  });
  sandbox.globalThis = sandbox;
  const source = readFileSync(path.join(extensionDir, "content.js"), "utf8");
  vm.createContext(sandbox);
  return {
    sandbox: sandbox,
    timers: timers,
    runtimeMessages: runtimeMessages,
    messageListeners: messageListeners,
    windowListeners: windowListeners,
    documentListeners: documentListeners,
    observers: observers,
    createdElements: createdElements,
    document: documentStub,
    body: body,
    run: function () { vm.runInContext(source, sandbox, { filename: "content.js" }); }
  };
}

const VALID_SERVER_URLS = [
  ["http://127.0.0.1:6767", "http://127.0.0.1:6767"],
  ["http://127.0.0.1:6767/", "http://127.0.0.1:6767"],
  ["http://localhost:6767", "http://localhost:6767"],
  ["http://[::1]:6767", "http://[::1]:6767"],
  ["https://tunnel.example.com", "https://tunnel.example.com"],
  ["https://tunnel.example.com/base/path?q=1#frag", "https://tunnel.example.com"]
];

const INVALID_SERVER_URLS = [
  "httpfoo://127.0.0.1:6767",
  "httpx://evil.example",
  "javascript:alert(1)",
  "ftp://127.0.0.1:6767",
  "http://evil.example",
  "http://192.168.1.20:6767",
  "http://user:pass@127.0.0.1:6767",
  "https://user:pass@tunnel.example.com",
  "http://127.0.0.1@evil.example:6767",
  "not a url"
];

test("sidepanel normalizeServerUrl accepts loopback http and any https", function () {
  const api = loadSidepanel();
  for (const [input, expected] of VALID_SERVER_URLS) {
    assert.equal(api.normalizeServerUrl(input), expected, input);
  }
  assert.equal(api.normalizeServerUrl(""), "");
  assert.equal(api.normalizeServerUrl("   "), "");
});

test("sidepanel normalizeServerUrl rejects lookalike schemes, credentials, and remote http", function () {
  const api = loadSidepanel();
  for (const input of INVALID_SERVER_URLS) {
    assert.equal(api.normalizeServerUrl(input), null, input);
  }
});

test("sidepanel serverBase falls back to the default for a rejected URL", function () {
  const api = loadSidepanel();
  api.elements.serverUrlInput = { value: "http://evil.example" };
  assert.equal(api.serverBase(), "http://127.0.0.1:6767");
  api.elements.serverUrlInput = { value: "https://tunnel.example.com/" };
  assert.equal(api.serverBase(), "https://tunnel.example.com");
  api.elements.serverUrlInput = { value: "" };
  assert.equal(api.serverBase(), "http://127.0.0.1:6767");
});

test("sidepanel api sends the token without following redirects", async function () {
  const calls = [];
  const api = loadSidepanel(async function (url, options) {
    calls.push({ url: String(url), options: options });
    return { ok: true, status: 200, text: async function () { return "{\"ok\":true}"; } };
  });
  api.elements.serverUrlInput = { value: "https://tunnel.example.com" };
  api.elements.tokenInput = { value: "secret-token" };
  const data = await api.api("/api/health");
  assert.equal(data.ok, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://tunnel.example.com/api/health");
  assert.equal(calls[0].options.redirect, "error");
  assert.equal(calls[0].options.headers["X-Agent-Bridge-Token"], "secret-token");
});

test("sidepanel helpers keep their existing behavior", function () {
  const api = loadSidepanel();
  assert.equal(api.clampCooldown("nope"), 8);
  assert.equal(api.clampCooldown(3), 5);
  assert.equal(api.clampCooldown(999), 60);
  assert.equal(api.clampCooldown(7.6), 8);
  assert.equal(api.siteForHostname("chatgpt.com").channel, "consumer:chatgpt");
  assert.equal(api.siteForHostname("x.chatgpt.com").channel, "consumer:chatgpt");
  assert.equal(api.siteForHostname("chatgpt.com.evil.example"), null);
  assert.equal(api.siteForHostname("fakechatgpt.com"), null);
  assert.equal(api.migrateLegacyServerUrl("http://127.0.0.1:8765"), "http://127.0.0.1:6767");
});

test("background normalizeServerUrl matches the panel rules", function () {
  const loaded = loadBackground();
  for (const [input, expected] of VALID_SERVER_URLS) {
    assert.equal(loaded.api.normalizeServerUrl(input), expected, input);
  }
  for (const input of INVALID_SERVER_URLS) {
    assert.equal(loaded.api.normalizeServerUrl(input), null, input);
  }
});

test("background readSettings revalidates the stored URL and keeps the legacy migration", async function () {
  const cases = [
    ["https://tunnel.example.com/base/", "https://tunnel.example.com"],
    ["http://evil.example", "http://127.0.0.1:6767"],
    ["httpfoo://127.0.0.1:6767", "http://127.0.0.1:6767"],
    ["http://127.0.0.1:8765", "http://127.0.0.1:6767"],
    ["https://user:pass@tunnel.example.com", "http://127.0.0.1:6767"],
    ["", "http://127.0.0.1:6767"]
  ];
  for (const [stored, expected] of cases) {
    const loaded = loadBackground({ storageData: { serverUrl: stored, token: "secret-token" } });
    const settings = await loaded.api.readSettings();
    assert.equal(settings.serverUrl, expected, stored);
    assert.equal(settings.token, "secret-token");
  }
});

test("background apiRequest sends the token without following redirects", async function () {
  const loaded = loadBackground({ storageData: { serverUrl: "https://tunnel.example.com", token: "secret-token" } });
  const result = await loaded.api.apiRequest("/api/health", "GET");
  assert.equal(result.ok, true);
  assert.equal(loaded.fetchCalls.length, 1);
  assert.equal(loaded.fetchCalls[0].url, "https://tunnel.example.com/api/health");
  assert.equal(loaded.fetchCalls[0].options.redirect, "error");
  assert.equal(loaded.fetchCalls[0].options.headers["X-Agent-Bridge-Token"], "secret-token");
});

test("background loadSelectors retries after a transient fetch failure", async function () {
  let attempts = 0;
  const loaded = loadBackground({
    fetchImpl: async function () {
      attempts += 1;
      if (attempts === 1) throw new Error("network down");
      return {
        ok: true,
        status: 200,
        json: async function () { return { "chatgpt.com": { composer: ["#c"] } }; }
      };
    }
  });
  const first = await loaded.api.loadSelectors();
  assert.equal(Object.keys(first).length, 0);
  const second = await loaded.api.loadSelectors();
  assert.equal(attempts, 2);
  assert.deepEqual(second, { "chatgpt.com": { composer: ["#c"] } });
});

test("background handleGetConfig trusts the tab URL and never returns the token", async function () {
  const loaded = loadBackground();
  const claudeSender = { tab: { id: 5, url: "https://claude.ai/chat" } };
  const result = await loaded.api.handleGetConfig({ hostname: "chatgpt.com" }, claudeSender);
  assert.equal(result.ok, true);
  assert.equal(result.channel, "consumer:claude");
  assert.equal("token" in result, false);
  assert.equal(result.serverUrl, "http://127.0.0.1:6767");

  const noTab = await loaded.api.handleGetConfig({ hostname: "chatgpt.com" }, { id: "test-extension-id" });
  assert.equal(noTab.ok, false);
  assert.equal("token" in noTab, false);

  const evilSender = { tab: { id: 6, url: "https://evil.example/" } };
  const fetchBefore = loaded.fetchCalls.length;
  const unsupported = await loaded.api.handleGetConfig({ hostname: "chatgpt.com" }, evilSender);
  assert.equal(unsupported.ok, false);
  assert.equal("token" in unsupported, false);
  assert.equal(loaded.fetchCalls.length, fetchBefore);
});

test("background handleTeachDone saves only for the site the tab is actually on", async function () {
  const selectors = { composer: ["#c"], sendButton: ["#s"], assistantMessage: ["#a"] };
  const loaded = loadBackground();
  const result = await loaded.api.handleTeachDone(
    { hostname: "chatgpt.com", selectors: selectors },
    { tab: { id: 7, url: "https://claude.ai/chat" } }
  );
  assert.equal(result.ok, true);
  assert.equal(result.host, "claude.ai");
  assert.equal(loaded.fetchCalls.length, 1);
  assert.ok(loaded.fetchCalls[0].url.endsWith("/api/sites/claude.ai/profile"), loaded.fetchCalls[0].url);

  const fresh = loadBackground();
  const rejected = await fresh.api.handleTeachDone(
    { hostname: "chatgpt.com", selectors: selectors },
    { tab: { id: 8, url: "https://evil.example/" } }
  );
  assert.equal(rejected.ok, false);
  assert.equal(fresh.fetchCalls.length, 0);
});

test("background panel messages must come from the extension panel page", async function () {
  const loaded = loadBackground();
  const responses = [];
  const sendResponse = function (value) { responses.push(value); };

  const contentSender = { id: "test-extension-id", tab: { id: 3, url: "https://chatgpt.com/" } };
  const contentReturn = loaded.listeners.message({ type: "panel-kill-all" }, contentSender, sendResponse);
  assert.equal(contentReturn, false);
  assert.equal(responses.length, 1);
  assert.equal(responses[0].ok, false);
  assert.equal(responses[0].error, "This request must come from the extension panel.");

  responses.length = 0;
  const otherSender = { id: "some-other-extension" };
  loaded.listeners.message({ type: "panel-set-auto", tabId: 3, autoOn: true }, otherSender, sendResponse);
  assert.equal(responses[0].ok, false);
  assert.equal(loaded.fetchCalls.length, 0);

  responses.length = 0;
  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  const panelReturn = loaded.listeners.message({ type: "panel-kill-all" }, panelSender, sendResponse);
  assert.equal(panelReturn, true);
  await new Promise(function (resolve) { setImmediate(resolve); });
  assert.equal(responses.length, 1);
  assert.equal(responses[0].ok, true);
  assert.equal(responses[0].stoppedTabs, 0);
});

test("background handleRelayApi allows only the reply report call", async function () {
  const loaded = loadBackground();
  const sender = { tab: { id: 4, url: "https://claude.ai/chat" } };
  const ok = await loaded.api.handleRelayApi(
    { method: "POST", path: "/api/conversations/42/messages", body: { sender: "tab", body: "hi" } },
    sender
  );
  assert.equal(ok.ok, true);
  assert.equal(loaded.fetchCalls.length, 1);
  assert.ok(loaded.fetchCalls[0].url.endsWith("/api/conversations/42/messages"), loaded.fetchCalls[0].url);
  assert.equal(loaded.fetchCalls[0].options.redirect, "error");

  const rejected = [
    [{ method: "GET", path: "/api/conversations/42/messages" }, sender],
    [{ method: "POST", path: "/api/token/rotate" }, sender],
    [{ method: "POST", path: "/api/pairing/redeem" }, sender],
    [{ method: "POST", path: "/api/conversations/%2e%2e/messages" }, sender],
    [{ method: "POST", path: "/api/conversations/../messages" }, sender],
    [{ method: "POST", path: "/api/conversations/%2fetc/messages" }, sender],
    [{ method: "POST", path: "/api/conversations/42/messages?since_id=0" }, sender],
    [{ method: "POST", path: "/api/conversations/42/messages" }, { id: "test-extension-id" }],
    [{ method: "POST", path: "/api/conversations/42/messages" }, { tab: { id: 9, url: "https://evil.example/" } }]
  ];
  for (const [message, caseSender] of rejected) {
    const before = loaded.fetchCalls.length;
    const result = await loaded.api.handleRelayApi(message, caseSender);
    assert.equal(result.ok, false, JSON.stringify(message));
    assert.equal(result.status, 0);
    assert.equal(loaded.fetchCalls.length, before, JSON.stringify(message));
  }
});

test("app isValidTunnelHost mirrors the server bare hostname rule", async function () {
  const api = await loadApp();
  const valid = ["abc.trycloudflare.com", "abc.trycloudflare.com:443", "tunnel.example.co.uk", "localhost"];
  const invalid = [
    "",
    "https://abc.example.com",
    "abc.example.com/path",
    "user@abc.example.com",
    "abc..example.com",
    ".abc.example.com",
    "abc.example.com.",
    "-abc.example.com",
    "abc-.example.com",
    "abc.example.com:0",
    "abc.example.com:65536",
    "abc.example.com:abc",
    "exa mple.com",
    "abc_example.com"
  ];
  for (const value of valid) assert.equal(api.isValidTunnelHost(value), true, value);
  for (const value of invalid) assert.equal(api.isValidTunnelHost(value), false, value);
});

test("app tunnelMcpUrl accepts only plain https /mcp URLs or a validated host", async function () {
  const api = await loadApp();
  assert.equal(
    api.tunnelMcpUrl({ url: "https://abc.trycloudflare.com/mcp", tunnel_host: null }),
    "https://abc.trycloudflare.com/mcp"
  );
  assert.equal(
    api.tunnelMcpUrl({ url: null, tunnel_host: "abc.trycloudflare.com" }),
    "https://abc.trycloudflare.com/mcp"
  );
  assert.equal(
    api.tunnelMcpUrl({ url: "javascript:alert(1)", tunnel_host: "abc.trycloudflare.com" }),
    "https://abc.trycloudflare.com/mcp"
  );
  assert.equal(
    api.tunnelMcpUrl({ url: "https://user:pass@abc.trycloudflare.com/mcp", tunnel_host: "abc.trycloudflare.com" }),
    "https://abc.trycloudflare.com/mcp"
  );
  assert.equal(api.tunnelMcpUrl({ url: "http://abc.trycloudflare.com/mcp", tunnel_host: null }), "");
  assert.equal(api.tunnelMcpUrl({ url: "https://abc.trycloudflare.com/evil", tunnel_host: null }), "");
  assert.equal(api.tunnelMcpUrl({ url: null, tunnel_host: "example.com@attacker.example" }), "");
  assert.equal(api.tunnelMcpUrl({ url: null, tunnel_host: "https://example.com" }), "");
});

test("app updateTunnelPill hides the copy button for an invalid tunnel URL", async function () {
  const api = await loadApp();
  api.elements.tunnelPillText = { textContent: "" };
  api.elements.tunnelPillDot = { className: "" };
  api.elements.copyGeminiHeaderButton = { hidden: false };
  api.state.remoteSettings.tunnel_host = null;
  api.state.tunnel = {
    state: "running",
    url: "javascript:alert(1)",
    tunnel_host: "evil.example@attacker.example",
    error: null,
    verified: false
  };
  api.updateTunnelPill();
  assert.equal(api.elements.copyGeminiHeaderButton.hidden, true);

  api.state.tunnel = {
    state: "running",
    url: "",
    tunnel_host: "abc.trycloudflare.com",
    error: null,
    verified: false
  };
  api.updateTunnelPill();
  assert.equal(api.elements.copyGeminiHeaderButton.hidden, false);
});

test("app live events reconnects with backoff after an error and resets on message", async function () {
  const api = await loadApp();
  api.connectLiveEvents();
  api.connectLiveEvents();
  assert.equal(FakeEventSource.instances.length, 1);
  const first = FakeEventSource.instances[0];
  first.emit("error", { type: "error" });
  assert.equal(first.closeCalls, 1);
  const firstRetry = api.__timers.findScheduled(1000);
  assert.ok(firstRetry, "a 1000ms reconnect should be scheduled");
  first.emit("error", { type: "error" });
  assert.equal(api.__timers.scheduled.filter(function (entry) { return entry.ms === 1000 && !entry.fired; }).length, 1);
  api.__timers.fire(firstRetry);
  assert.equal(FakeEventSource.instances.length, 2);
  const second = FakeEventSource.instances[1];
  second.emit("message", { data: JSON.stringify({ type: "unknown" }) });
  second.emit("error", { type: "error" });
  assert.equal(second.closeCalls, 1);
  const pending = api.__timers.scheduled.filter(function (entry) { return !entry.cleared && !entry.fired; });
  assert.equal(pending[pending.length - 1].ms, 1000);
});

test("content.js parses and does not store the server token", function () {
  const source = readFileSync(path.join(extensionDir, "content.js"), "utf8");
  assert.doesNotThrow(function () {
    new vm.Script(source, { filename: "content.js" });
  });
  assert.equal(source.includes("state.token"), false);
  assert.equal(source.includes("response.token"), false);
});

// ---- Round 2 (audit E/G series) ----

test("E12 manifest includes perplexity and huggingface subdomain wildcards", function () {
  const manifest = JSON.parse(readFileSync(path.join(extensionDir, "manifest.json"), "utf8"));
  for (const pattern of ["https://*.perplexity.ai/*", "https://*.huggingface.co/*"]) {
    assert.ok(manifest.host_permissions.includes(pattern), "host_permissions " + pattern);
    assert.ok(manifest.content_scripts[0].matches.includes(pattern), "content_scripts " + pattern);
  }
});

test("E1 persistRelayStates queues before load and flushes after restore", async function () {
  const loaded = loadBackground({ holdRelayGet: true, sessionData: {} });
  loaded.api.persistRelayStates();
  assert.equal(loaded.api.isRelayPersistQueued(), true);
  assert.equal(loaded.sessionSets.some(function (values) { return "relayStates" in values; }), false);
  await flushMicrotasks(5);
  loaded.releaseRelayGet({
    relayStates: {
      "99": { autoOn: true, conversationId: "7", cursor: 0, autoStartedAt: 1, tabKey: "tab:chatgpt-1", label: "ChatGPT" }
    }
  });
  await loaded.api.restoreRelayStates();
  assert.equal(loaded.api.isRelayPersistQueued(), false);
  const relaySets = loaded.sessionSets.filter(function (values) { return "relayStates" in values; });
  assert.ok(relaySets.length >= 1);
  assert.ok("99" in relaySets[relaySets.length - 1].relayStates);
});

test("E2 restore aborts when the entry is tombstoned during ping", async function () {
  let loaded;
  loaded = loadBackground({
    sessionData: {
      relayStates: {
        "5": { autoOn: true, conversationId: "9", cursor: 0, autoStartedAt: 1, tabKey: "tab:chatgpt-1", label: "ChatGPT" }
      }
    },
    onTabMessage: function (tabId, message) {
      if (message && message.type === "relay-ping") loaded.api.deletePersistedRelayState(5);
    }
  });
  await loaded.api.restoreRelayStates();
  assert.equal(loaded.fetchCalls.filter(function (call) { return call.url.includes("/api/tabs/register"); }).length, 0);
  assert.equal(loaded.injections.length, 0);
  assert.equal(loaded.api.stateFor(5).autoOn, false);
});

test("E9 restore injects once on noReceiver and re-pings", async function () {
  let pings = 0;
  const loaded = loadBackground({
    sessionData: {
      relayStates: {
        "7": { autoOn: true, conversationId: "9", cursor: 0, autoStartedAt: 1, tabKey: "tab:chatgpt-1", label: "ChatGPT" }
      }
    },
    tabMessageImpl: function (tabId, message) {
      if (message && message.type === "relay-ping") {
        pings += 1;
        if (pings === 1) return { lastError: { message: "Receiving end does not exist" } };
      }
      return { response: { ok: true } };
    }
  });
  await loaded.api.restoreRelayStates();
  assert.equal(loaded.injections.length, 1);
  assert.equal(pings, 2);
  assert.equal(loaded.api.stateFor(7).autoOn, true);
  assert.equal(loaded.fetchCalls.filter(function (call) { return call.url.includes("/api/tabs/register"); }).length, 1);
});

test("E9 restore marks stopped when re-ping still has no receiver", async function () {
  const loaded = loadBackground({
    sessionData: {
      relayStates: {
        "7": { autoOn: true, conversationId: "9", cursor: 0, autoStartedAt: 1, tabKey: "tab:chatgpt-1", label: "ChatGPT" }
      }
    },
    tabMessageImpl: function (tabId, message) {
      if (message && message.type === "relay-ping") {
        return { lastError: { message: "Receiving end does not exist" } };
      }
      return { response: { ok: true } };
    }
  });
  await loaded.api.restoreRelayStates();
  assert.equal(loaded.injections.length, 1);
  assert.equal(loaded.api.stateFor(7).autoOn, false);
  assert.equal(loaded.fetchCalls.filter(function (call) { return call.url.includes("/api/tabs/register"); }).length, 0);
});

test("E3 identity loads from local mirror when session is empty", async function () {
  const loaded = loadBackground({
    storageData: {
      serverUrl: "http://127.0.0.1:6767",
      token: "t",
      tabKeysLocal: { "5": "tab:claude-2" },
      tabLabelsLocal: { "5": "My Claude" },
      tabLabelSourcesLocal: { "5": "user" }
    },
    sessionData: {}
  });
  await loaded.api.loadPersistedIdentity();
  const site = loaded.api.siteForHostname("claude.ai");
  const state = await loaded.api.ensureTabIdentity(5, site);
  assert.equal(state.tabKey, "tab:claude-2");
  assert.equal(state.label, "My Claude");
  assert.equal(state.labelSource, "user");
  const lastLocal = loaded.localSets[loaded.localSets.length - 1];
  assert.equal(lastLocal.tabKeysLocal["5"], "tab:claude-2");
  assert.equal(lastLocal.tabLabelsLocal["5"], "My Claude");
});

test("E3 session identity wins over the local mirror", async function () {
  const loaded = loadBackground({
    storageData: {
      serverUrl: "http://127.0.0.1:6767",
      token: "t",
      tabKeysLocal: { "5": "tab:claude-2" },
      tabLabelsLocal: { "5": "Local Claude" },
      tabLabelSourcesLocal: { "5": "user" }
    },
    sessionData: {
      tabKeys: { "5": "tab:claude-1" },
      tabLabels: { "5": "Session Claude" },
      tabLabelSources: { "5": "user" }
    }
  });
  await loaded.api.loadPersistedIdentity();
  const site = loaded.api.siteForHostname("claude.ai");
  const state = await loaded.api.ensureTabIdentity(5, site);
  assert.equal(state.tabKey, "tab:claude-1");
  assert.equal(state.label, "Session Claude");
});

test("E3 registerTab adopts the server label only when ours is the default", async function () {
  const loaded = loadBackground({
    fetchImpl: async function (url) {
      if (String(url).includes("/api/tabs/register")) {
        return jsonResponse({ display_label: "Server Claude", name: "tab:claude-1" });
      }
      return jsonResponse({});
    }
  });
  const site = loaded.api.siteForHostname("claude.ai");
  const state = await loaded.api.ensureTabIdentity(6, site);
  assert.equal(state.tabKey, "tab:claude-1");
  assert.equal(state.label, "Claude");
  assert.equal(state.labelSource, "default");
  await loaded.api.registerTab(6, site);
  assert.equal(state.label, "Server Claude");
  assert.equal(state.labelSource, "default");
  state.label = "Mine";
  state.labelSource = "user";
  await loaded.api.registerTab(6, site);
  assert.equal(state.label, "Mine");
});

test("E4 ensureContentScript injects only on explicit noReceiver", async function () {
  const healthy = loadBackground({
    tabMessageImpl: function () { return { response: { ok: true } }; }
  });
  const healthyResult = await healthy.api.ensureContentScript(3, 1000);
  assert.equal(healthyResult.ok, true);
  assert.equal(healthy.injections.length, 0);

  const portClosed = loadBackground({
    tabMessageImpl: function () { return { lastError: { message: "The message port closed before a response was received" } }; }
  });
  const closedResult = await portClosed.api.ensureContentScript(3, 1000);
  assert.equal(closedResult.ok, false);
  assert.equal(portClosed.injections.length, 0);

  let pings = 0;
  const absent = loadBackground({
    tabMessageImpl: function () {
      pings += 1;
      if (pings === 1) return { lastError: { message: "Receiving end does not exist" } };
      return { response: { ok: true } };
    }
  });
  const absentResult = await absent.api.ensureContentScript(3, 1000);
  assert.equal(absentResult.ok, true);
  assert.equal(absentResult.injected, true);
  assert.equal(absent.injections.length, 1);
  assert.equal(pings, 2);
});

test("E5 url change clears conversation, identity, relay state, and pushes autoOn false", async function () {
  const loaded = loadBackground();
  const site = loaded.api.siteForHostname("chatgpt.com");
  const state = await loaded.api.ensureTabIdentity(8, site);
  state.autoOn = true;
  state.conversationId = "42";
  await flushMicrotasks();
  loaded.listeners.tabUpdated(8, { url: "https://claude.ai/chat" });
  assert.equal(state.autoOn, false);
  assert.equal(state.conversationId, null);
  assert.equal(state.tabKey, "");
  const lastLocal = loaded.localSets[loaded.localSets.length - 1];
  assert.equal("8" in lastLocal.tabKeysLocal, false);
  const relaySets = loaded.sessionSets.filter(function (values) { return "relayStates" in values; });
  assert.equal("8" in relaySets[relaySets.length - 1].relayStates, false);
  const relayStateMessages = loaded.tabSentMessages.filter(function (entry) {
    return entry.message && entry.message.type === "relay-state";
  });
  assert.equal(relayStateMessages.length >= 1, true);
  assert.equal(relayStateMessages[relayStateMessages.length - 1].message.autoOn, false);
});

test("E8 apiRequest carries an abort signal", async function () {
  const loaded = loadBackground();
  const result = await loaded.api.apiRequest("/api/health", "GET");
  assert.equal(result.ok, true);
  assert.ok(loaded.fetchCalls[0].options.signal);
  assert.equal(loaded.fetchCalls[0].options.signal.aborted, false);
});

test("E8 pollTab stops after five consecutive poll failures", async function () {
  const loaded = loadBackground({
    fetchImpl: async function () { return jsonResponse({ error: "down" }, false, 500); }
  });
  const state = loaded.api.stateFor(11);
  state.autoOn = true;
  state.conversationId = "42";
  state.tabKey = "tab:chatgpt-1";
  state.pollFailures = 0;
  for (let i = 0; i < 4; i += 1) {
    await loaded.api.pollTab(11);
    assert.equal(state.autoOn, true, "still on after failure " + (i + 1));
  }
  assert.equal(state.pollFailures, 4);
  await loaded.api.pollTab(11);
  assert.equal(state.autoOn, false);
});

test("auto-send gate pollTab marks stopped and sends no inject when auto_send is false", async function () {
  const loaded = loadBackground({
    fetchImpl: async function (url) {
      const text = String(url);
      if (text.includes("/api/messages/poll")) {
        return jsonResponse({
          messages: [{
            id: 7, conversation_id: "42", sender: "agent-a", body: "hi tab",
            created_at: new Date().toISOString()
          }]
        });
      }
      if (text.includes("/api/conversations/42")) {
        return jsonResponse({ auto_relay: true, auto_send: false, auto_state: "on" });
      }
      return jsonResponse({});
    }
  });
  const state = loaded.api.stateFor(12);
  state.autoOn = true;
  state.conversationId = "42";
  state.tabKey = "tab:chatgpt-1";
  state.autoStartedAt = Date.now() - 1000;
  await loaded.api.pollTab(12);
  const injects = loaded.tabSentMessages.filter(function (entry) {
    return entry.message && entry.message.type === "inject-message";
  });
  assert.equal(injects.length, 0);
  assert.equal(state.autoOn, false);
});

test("auto-send gate pollTab injects once with autoSend when auto_send is true", async function () {
  const loaded = loadBackground({
    fetchImpl: async function (url) {
      const text = String(url);
      if (text.includes("/api/messages/poll")) {
        return jsonResponse({
          messages: [{
            id: 8, conversation_id: "42", sender: "agent-a", body: "hi tab",
            created_at: new Date().toISOString()
          }]
        });
      }
      if (text.includes("/api/conversations/42")) {
        return jsonResponse({ auto_relay: true, auto_send: true, auto_state: "on" });
      }
      return jsonResponse({});
    }
  });
  const state = loaded.api.stateFor(13);
  state.autoOn = true;
  state.conversationId = "42";
  state.tabKey = "tab:chatgpt-1";
  state.autoStartedAt = Date.now() - 1000;
  await loaded.api.pollTab(13);
  const injects = loaded.tabSentMessages.filter(function (entry) {
    return entry.message && entry.message.type === "inject-message";
  });
  assert.equal(injects.length, 1);
  assert.equal(injects[0].message.message.autoSend, true);
  assert.equal(state.autoOn, true);
  assert.equal(state.cursor, 8);
});

test("E8 panel-set-auto is blocked when registerTab fails", async function () {
  const loaded = loadBackground({
    fetchImpl: async function (url) {
      if (String(url).includes("/api/tabs/register")) return jsonResponse({ error: "nope" }, false, 500);
      return jsonResponse({});
    }
  });
  const responses = [];
  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  loaded.listeners.message(
    { type: "panel-set-auto", tabId: 4, autoOn: true, conversationId: "9" },
    panelSender,
    function (value) { responses.push(value); }
  );
  await flushMicrotasks();
  assert.equal(responses.length, 1);
  assert.equal(responses[0].ok, false);
  assert.equal(responses[0].autoOn, false);
  assert.equal(loaded.tabSentMessages.length, 0);

  const okLoaded = loadBackground();
  const okResponses = [];
  okLoaded.listeners.message(
    { type: "panel-set-auto", tabId: 4, autoOn: true, conversationId: "9" },
    panelSender,
    function (value) { okResponses.push(value); }
  );
  await flushMicrotasks();
  assert.equal(okResponses.length, 1);
  assert.equal(okResponses[0].autoOn, true);
  assert.equal(okLoaded.tabSentMessages[0].message.type, "relay-ping");
});

test("E10 panel-teach-cancel forwards teach-stop to the tab", async function () {
  const loaded = loadBackground();
  const responses = [];
  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  loaded.listeners.message({ type: "panel-teach-cancel", tabId: 6 }, panelSender, function (value) { responses.push(value); });
  assert.deepEqual(
    responses.map(function (value) { return Object.assign({}, value); }),
    [{ ok: true }]
  );
  assert.equal(loaded.tabSentMessages.length, 1);
  assert.equal(loaded.tabSentMessages[0].message.type, "teach-stop");
  assert.equal(loaded.tabSentMessages[0].tabId, 6);
});

test("E4/E11 content double-load registers one listener and no observer at load", function () {
  const loaded = loadContent();
  loaded.run();
  loaded.run();
  assert.equal(loaded.messageListeners.length, 1);
  assert.equal(loaded.observers.length, 0);
});

test("E10 content teach times out at 60s and cleans up", function () {
  const loaded = loadContent();
  loaded.run();
  const responses = [];
  loaded.messageListeners[0]({ type: "teach-start" }, {}, function (value) { responses.push(value); });
  assert.equal(responses[0].ok, true);
  const entry = loaded.timers.findScheduled(60000);
  assert.ok(entry, "teach timeout scheduled");
  assert.equal(loaded.observers.length, 1);
  loaded.timers.fire(entry);
  assert.equal(loaded.observers[0].disconnected, true);
  assert.equal(loaded.runtimeMessages.filter(function (m) { return m.type === "teach-cancelled"; }).length, 1);
});

test("E10 content banner disconnect cleans up teach", function () {
  const loaded = loadContent();
  loaded.run();
  loaded.messageListeners[0]({ type: "teach-start" }, {}, function () {});
  const banner = loaded.createdElements.find(function (element) { return element.id === "ab-teach-banner"; });
  assert.ok(banner);
  banner.isConnected = false;
  loaded.observers[0].cb();
  assert.equal(loaded.observers[0].disconnected, true);
  assert.equal(loaded.runtimeMessages.filter(function (m) { return m.type === "teach-cancelled"; }).length, 1);
});

test("E10 content teach-stop cleans up without echoing teach-cancelled", function () {
  const loaded = loadContent();
  loaded.run();
  loaded.messageListeners[0]({ type: "teach-start" }, {}, function () {});
  const before = loaded.runtimeMessages.filter(function (m) { return m.type === "teach-cancelled"; }).length;
  const responses = [];
  loaded.messageListeners[0]({ type: "teach-stop" }, {}, function (value) { responses.push(value); });
  assert.equal(responses[0].ok, true);
  assert.equal(loaded.observers[0].disconnected, true);
  assert.equal(loaded.runtimeMessages.filter(function (m) { return m.type === "teach-cancelled"; }).length, before);
});

test("E7 content sendRuntime timeout and selector cleaning are wired", function () {
  const source = readFileSync(path.join(extensionDir, "content.js"), "utf8");
  assert.ok(source.includes("RUNTIME_TIMEOUT_MS = 10000"));
  assert.ok(source.includes("TEACH_TIMEOUT_MS = 60000"));
  const cleanUses = source.split("cleanReplySlice(readText(element))").length - 1;
  assert.ok(cleanUses >= 2, "selector path and baseline both clean before hashing");
});

test("E13 sidepanel pairing redeem is single-flight and clears the code on success", async function () {
  let releaseRedeem = null;
  let fetchCount = 0;
  const api = loadSidepanel({
    fetchImpl: async function (url) {
      fetchCount += 1;
      if (String(url).includes("/api/pairing/redeem")) {
        return new Promise(function (resolve) {
          releaseRedeem = function () { resolve(jsonResponse({ token: "tok-1" })); };
        });
      }
      return jsonResponse({});
    }
  });
  api.elements.serverUrlInput = { value: "http://127.0.0.1:6767" };
  api.elements.tokenInput = { value: "" };
  api.elements.pairCodeInput = { value: "CODE1", focus: function () {} };
  api.elements.pairFeedback = stubElement("p");
  api.elements.pairSubmitButton = { disabled: false };
  api.elements.connectionStatus = stubElement("p");
  api.elements.statusLine = stubElement("p");
  api.elements.tabChip = stubElement("p");
  const first = api.redeemPairingCode();
  await api.redeemPairingCode();
  assert.equal(fetchCount, 1);
  releaseRedeem();
  await first;
  assert.equal(api.state.pairingInFlight, false);
  assert.equal(api.elements.pairCodeInput.value, "");
  assert.equal(api.elements.tokenInput.value, "tok-1");
});

test("E14 sidepanel refresh for a stale tab does not overwrite the new tab", async function () {
  let activeTab = { id: 1, url: "https://chatgpt.com/" };
  let healthCalls = 0;
  let releaseFirstHealth = null;
  let conversationCalls = 0;
  const api = loadSidepanel({
    tabsQueryImpl: async function () { return [activeTab]; },
    fetchImpl: async function (url) {
      const text = String(url);
      if (text.includes("/api/health")) {
        healthCalls += 1;
        if (healthCalls === 1) {
          return new Promise(function (resolve) {
            releaseFirstHealth = function () { resolve(jsonResponse({})); };
          });
        }
        return jsonResponse({});
      }
      if (text.includes("/api/conversations")) {
        conversationCalls += 1;
        return jsonResponse({ conversations: [] });
      }
      return jsonResponse({});
    }
  });
  api.elements.serverUrlInput = { value: "http://127.0.0.1:6767" };
  api.elements.tokenInput = { value: "" };
  api.elements.statusLine = stubElement("p");
  api.elements.tabChip = stubElement("p");
  api.elements.connectionStatus = stubElement("p");
  api.elements.conversationSelect = stubElement("select");
  api.elements.relayMessage = stubElement("p");
  api.elements.turnCounter = stubElement("p");
  api.elements.autoToggle = stubElement("input");
  api.elements.stopButton = stubElement("button");
  api.elements.testTabButton = stubElement("button");
  api.elements.teachButton = stubElement("button");
  const first = api.refresh();
  for (let i = 0; i < 30 && healthCalls === 0; i += 1) await flushMicrotasks(1);
  assert.equal(healthCalls, 1);
  activeTab = { id: 2, url: "https://claude.ai/" };
  await api.refresh();
  assert.equal(conversationCalls, 1);
  releaseFirstHealth();
  await first;
  assert.equal(conversationCalls, 1);
  assert.equal(api.state.tabId, 2);
});

test("E14 sidepanel pairWithOpenTab is single-flight", async function () {
  let releaseFirstSend = null;
  let sendCount = 0;
  const api = loadSidepanel({
    onSendMessage: function (message, cb) {
      sendCount += 1;
      if (sendCount === 1) {
        releaseFirstSend = function () { if (cb) cb({ tabKey: "tab:chatgpt-1", label: "ChatGPT" }); };
        return undefined;
      }
      if (cb) cb({});
      return undefined;
    }
  });
  api.state.site = { key: "chatgpt.com", channel: "consumer:chatgpt", label: "ChatGPT" };
  api.state.tabId = 1;
  api.elements.pairTabsFeedback = stubElement("p");
  const button = stubElement("button");
  const first = api.pairWithOpenTab(2, "Claude", button);
  await api.pairWithOpenTab(2, "Claude", button);
  assert.equal(sendCount, 1);
  releaseFirstSend();
  await first;
  assert.equal(api.state.pairBusy, false);
});

test("E10 sidepanel pagehide cancels an active teach session", function () {
  const api = loadSidepanel();
  const ids = [
    "settingsForm", "serverUrlInput", "tokenInput", "settingsFeedback", "checkConnectionButton",
    "connectionStatus", "conversationSelect", "autoToggle", "turnCounter", "relayMessage",
    "stopButton", "statusLine", "tabChip", "tabLabelInput", "saveLabelButton", "cooldownInput",
    "killAllButton", "pairButton", "pairSection", "pairCodeInput", "pairSubmitButton", "pairFeedback",
    "pairTabsPanel", "refreshTabsButton", "openTabsList", "openTabsEmpty", "pairTabsFeedback",
    "testTabButton", "testTabResult", "teachButton", "teachResult"
  ];
  for (const id of ids) api.elements[id] = stubElement("div");
  api.bindEvents();
  api.state.teachActive = true;
  api.state.tabId = 4;
  const handlers = api.__windowListeners.pagehide || [];
  assert.equal(handlers.length, 1);
  handlers[0]();
  assert.equal(api.__sentMessages.length, 1);
  assert.equal(api.__sentMessages[0].type, "panel-teach-cancel");
  assert.equal(api.__sentMessages[0].tabId, 4);
});

test("G3 sidepanel api uses a 20s abort-signal timeout", async function () {
  const calls = [];
  const api = loadSidepanel({
    fetchImpl: async function (url, options) {
      calls.push({ url: String(url), options: options });
      return jsonResponse({ ok: true });
    }
  });
  api.elements.serverUrlInput = { value: "http://127.0.0.1:6767" };
  api.elements.tokenInput = { value: "t" };
  await api.api("/api/health");
  assert.ok(calls[0].options.signal);
  assert.equal(calls[0].options.signal.aborted, false);
  const entry = api.__timers.scheduled.find(function (item) { return item.ms === 20000; });
  assert.ok(entry);
});

test("G1 app loadTabData is single-flight and reruns when dirtied", async function () {
  let conversationCalls = 0;
  let releaseFirst = null;
  const api = await loadApp({
    fetchImpl: async function (url) {
      if (String(url).includes("/api/conversations")) {
        conversationCalls += 1;
        if (conversationCalls === 1) {
          return new Promise(function (resolve) {
            releaseFirst = function () { resolve(jsonResponse({ conversations: [] })); };
          });
        }
        return jsonResponse({ conversations: [] });
      }
      return jsonResponse({});
    }
  });
  api.elements.conversationListStatus = stubElement("p");
  api.elements.conversationList = stubElement("ul");
  api.elements.conversationListEmpty = stubElement("p");
  api.elements.conversationsErrorBanner = stubElement("div");
  api.elements.taskConversation = stubElement("select");
  api.state.activeTab = "chats";
  api.state.selectedConversationId = null;
  const first = api.loadTabData("chats", true);
  await api.loadTabData("chats", true);
  assert.equal(conversationCalls, 1);
  assert.equal(api.state.tabLoadDirty, true);
  releaseFirst();
  await first;
  assert.equal(conversationCalls, 2);
  assert.equal(api.state.tabLoadInFlight, false);
});

test("G1 app loader seq counters reject stale results", async function () {
  const api = await loadApp();
  const first = api.nextLoaderSeq("conversations");
  const second = api.nextLoaderSeq("conversations");
  assert.equal(api.loaderIsCurrent("conversations", first), false);
  assert.equal(api.loaderIsCurrent("conversations", second), true);
});

test("G4 app relay loader keeps existing DOM on error", async function () {
  const api = await loadApp({
    fetchImpl: async function () { return jsonResponse({ error: "down" }, false, 500); }
  });
  api.elements.relayStatus = stubElement("p");
  api.elements.relayList = stubElement("ul");
  api.elements.relayList.appendChild(stubElement("li"));
  api.elements.relayEmpty = stubElement("p");
  api.elements.relayEmpty.hidden = false;
  await api.loadRelayPending({ quiet: false });
  assert.equal(api.elements.relayList.children.length, 1);
  assert.equal(api.elements.relayEmpty.hidden, false);
});

test("G5 app rebuildSelect skips a focused select", async function () {
  const api = await loadApp();
  const select = stubElement("select");
  const initial = stubElement("option");
  initial.value = "a";
  select.appendChild(initial);
  select.value = "a";
  api.__document.activeElement = select;
  api.rebuildSelect(select, [{ value: "x", label: "X" }], true);
  assert.equal(select.options.length, 1);
  assert.equal(select.options[0].value, "a");
  api.__document.activeElement = null;
  api.rebuildSelect(select, [{ value: "x", label: "X" }], false);
  assert.equal(select.options.length, 1);
  assert.equal(select.options[0].value, "x");
  assert.equal(select.options[0].textContent, "X");
});

test("G5 app composer drafts are kept per conversation", async function () {
  const api = await loadApp();
  api.elements.composeBody = { value: "draft one" };
  api.state.selectedConversationId = "1";
  api.saveComposerDraft();
  api.state.selectedConversationId = "2";
  api.elements.composeBody.value = "";
  api.restoreComposerDraft();
  assert.equal(api.elements.composeBody.value, "");
  api.state.selectedConversationId = "1";
  api.restoreComposerDraft();
  assert.equal(api.elements.composeBody.value, "draft one");
});

test("G3 app api defaults to a 20s timeout and tunnel start uses 90s", async function () {
  const api = await loadApp();
  await api.api("/api/health");
  assert.ok(api.__fetchCalls[0].options.signal);
  assert.equal(api.__fetchCalls[0].options.signal.aborted, false);
  assert.ok(api.__timers.scheduled.some(function (entry) { return entry.ms === 20000; }));
  await api.api("/api/remote/tunnel/start", { method: "POST", body: {}, timeoutMs: 90000 });
  assert.ok(api.__timers.scheduled.some(function (entry) { return entry.ms === 90000; }));
});

test("G6 app loadToken keeps the old value on error", async function () {
  const api = await loadApp({
    fetchImpl: async function () { return jsonResponse({ error: "down" }, false, 500); }
  });
  api.elements.tokenField = { value: "old-token", type: "password" };
  api.elements.tokenStatus = stubElement("p");
  api.elements.showTokenCheckbox = { checked: false };
  await api.loadToken();
  assert.equal(api.elements.tokenField.value, "old-token");
});

test("G6 app token remasks after 30s when shown", async function () {
  const api = await loadApp({
    fetchImpl: async function () { return jsonResponse({ token: "new-token" }); }
  });
  api.elements.tokenField = { value: "", type: "text" };
  api.elements.tokenStatus = stubElement("p");
  api.elements.showTokenCheckbox = { checked: true };
  await api.loadToken();
  assert.equal(api.elements.tokenField.value, "new-token");
  const entry = api.__timers.findScheduled(30000);
  assert.ok(entry);
  api.__timers.fire(entry);
  assert.equal(api.elements.tokenField.type, "password");
  assert.equal(api.elements.showTokenCheckbox.checked, false);
});

test("G6 app pairing code clears after 120s", async function () {
  const api = await loadApp({
    fetchImpl: async function () { return jsonResponse({ code: "123456" }); }
  });
  api.elements.allowExtensionButton = { disabled: false };
  api.elements.tokenFeedback = stubElement("p");
  api.elements.pairingCodeField = stubElement("input");
  await api.armPairing();
  assert.equal(api.elements.pairingCodeField.value, "123456");
  const entry = api.__timers.findScheduled(120000);
  assert.ok(entry);
  api.__timers.fire(entry);
  assert.equal(api.elements.pairingCodeField.value, "");
});

test("G7 app task status disables the whole row while saving", async function () {
  let releaseStatus = null;
  const api = await loadApp({
    fetchImpl: async function (url) {
      if (String(url).includes("/status")) {
        return new Promise(function (resolve) {
          releaseStatus = function () { resolve(jsonResponse({})); };
        });
      }
      return jsonResponse({ tasks: [] });
    }
  });
  api.elements.tasksStatus = stubElement("p");
  api.elements.taskList = stubElement("ul");
  api.elements.tasksEmpty = stubElement("p");
  api.elements.identityInput = { value: "user" };
  const first = stubElement("button");
  const second = stubElement("button");
  first.textContent = "Set to done";
  first.parentElement = { querySelectorAll: function () { return [first, second]; } };
  const pending = api.setTaskStatus(3, "done", first);
  assert.equal(first.disabled, true);
  assert.equal(second.disabled, true);
  releaseStatus();
  await pending;
});

test("G7 app submit busy guards are wired in the form handlers", function () {
  const staticDir = path.dirname(appJsPath);
  const componentNames = ["sidebar.js", "chat-stage.js", "composer.js", "waiting.js", "connections.js", "tasks.js"];
  const source = readFileSync(appJsPath, "utf8")
    + "\n" + componentNames.map(function (name) {
      return readFileSync(path.join(staticDir, "components", name), "utf8");
    }).join("\n");
  for (const flag of ["newConversationBusy", "registerAgentBusy", "createTaskBusy", "addContextBusy", "apiSendBusy"]) {
    assert.ok(source.includes(flag), flag);
    assert.ok(
      source.includes("state." + flag + " = true") || source.includes(flag + ": true"),
      flag + " set"
    );
    assert.ok(
      source.includes("state." + flag + " = false") || source.includes(flag + ": false"),
      flag + " reset"
    );
  }
});

// ---- ES module lib series (markdown, state store, api paths) ----

class FakeTextNode {
  constructor(text) {
    this.nodeType = 3;
    this.textContent = String(text);
    this.children = [];
  }
}

class FakeElementNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.nodeType = 1;
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.className = "";
    this.listeners = {};
    this.parentNode = null;
    this.ownText = "";
  }

  get textContent() {
    if (this.children.length) {
      return this.children.map(function (child) { return child.textContent; }).join("");
    }
    return this.ownText;
  }

  set textContent(value) {
    this.ownText = String(value);
    this.children = [];
  }

  appendChild(child) {
    this.children.push(child);
    if (child) child.parentNode = this;
    return child;
  }

  setAttribute(name, value) {
    this.attributes[String(name)] = String(value);
  }

  getAttribute(name) {
    const key = String(name);
    return key in this.attributes ? this.attributes[key] : null;
  }

  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }

  click() {
    for (const fn of this.listeners.click || []) fn({ target: this });
  }
}

class FakeFragmentNode {
  constructor() {
    this.nodeType = 11;
    this.children = [];
  }

  appendChild(child) {
    this.children.push(child);
    return child;
  }

  get textContent() {
    return this.children.map(function (child) { return child.textContent; }).join("");
  }
}

function makeFakeDocument() {
  return {
    createElement: function (tag) { return new FakeElementNode(tag); },
    createTextNode: function (text) { return new FakeTextNode(text); },
    createDocumentFragment: function () { return new FakeFragmentNode(); }
  };
}

function withFakeDocument(fn) {
  const previous = globalThis.document;
  globalThis.document = makeFakeDocument();
  try {
    return fn();
  } finally {
    if (previous === undefined) delete globalThis.document;
    else globalThis.document = previous;
  }
}

function collectByTag(node, tagName, found) {
  const out = found || [];
  const children = node && node.children ? node.children : [];
  for (const child of children) {
    if (child.tagName === tagName) out.push(child);
    collectByTag(child, tagName, out);
  }
  return out;
}

function collectAllElements(node, found) {
  const out = found || [];
  const children = node && node.children ? node.children : [];
  for (const child of children) {
    out.push(child);
    collectAllElements(child, out);
  }
  return out;
}

test("markdown renders a script tag as plain text", function () {
  withFakeDocument(function () {
    const fragment = renderMarkdown("<script>alert(1)</script>");
    assert.equal(collectByTag(fragment, "SCRIPT").length, 0);
    assert.ok(fragment.textContent.includes("<script>alert(1)</script>"));
  });
});

test("markdown renders an img onerror payload as plain text with no handler attributes", function () {
  withFakeDocument(function () {
    const fragment = renderMarkdown('<img src="x" onerror="alert(1)">');
    assert.equal(collectByTag(fragment, "IMG").length, 0);
    for (const node of collectAllElements(fragment)) {
      if (node.attributes) assert.equal("onerror" in node.attributes, false);
    }
    assert.ok(fragment.textContent.includes('<img src="x" onerror="alert(1)">'));
  });
});

test("markdown links with unsafe schemes become plain text", function () {
  withFakeDocument(function () {
    const payloads = [
      "[click](javascript:alert(1))",
      "[click](JAVASCRIPT:alert(1))",
      "[click]( javascript:alert(1) )",
      "[click](data:text/html;base64,PHNjcmlwdD4=)",
      "[click](vbscript:msgbox)",
      "[click](ftp://example.com/file)",
      "[click](/local/path)"
    ];
    for (const payload of payloads) {
      const fragment = renderMarkdown(payload);
      assert.equal(collectByTag(fragment, "A").length, 0, payload);
      assert.ok(fragment.textContent.includes("click"), payload);
      assert.equal(fragment.textContent.includes("javascript:"), false, payload);
    }
  });
});

test("markdown allows http, https, and mailto links", function () {
  withFakeDocument(function () {
    const cases = [
      ["[site](https://example.com/page)", "https://example.com/page", "site"],
      ["[site](http://example.com/page)", "http://example.com/page", "site"],
      ["[mail](mailto:someone@example.com)", "mailto:someone@example.com", "mail"]
    ];
    for (const [input, expected, label] of cases) {
      const fragment = renderMarkdown(input);
      const anchors = collectByTag(fragment, "A");
      assert.equal(anchors.length, 1, input);
      assert.equal(anchors[0].href, expected, input);
      assert.equal(anchors[0].getAttribute("href"), expected, input);
      assert.equal(anchors[0].textContent, label, input);
    }
  });
});

test("markdown keeps html entities as literal text", function () {
  withFakeDocument(function () {
    const fragment = renderMarkdown("&lt;script&gt;alert(1)&lt;/script&gt; and &amp; more");
    assert.equal(collectByTag(fragment, "SCRIPT").length, 0);
    assert.ok(fragment.textContent.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
    assert.ok(fragment.textContent.includes("&amp; more"));
  });
});

test("markdown fenced code keeps markup as code text", function () {
  withFakeDocument(function () {
    const fragment = renderMarkdown(["```html", "<script>alert(1)</script>", "<b>bold</b>", "```"].join("\n"));
    assert.equal(collectByTag(fragment, "SCRIPT").length, 0);
    assert.equal(collectByTag(fragment, "B").length, 0);
    const codeNodes = collectByTag(fragment, "CODE");
    assert.equal(codeNodes.length, 1);
    assert.equal(codeNodes[0].textContent, "<script>alert(1)</script>\n<b>bold</b>");
    const labels = collectByTag(fragment, "SPAN");
    assert.ok(labels.some(function (node) { return node.textContent === "html"; }));
  });
});

test("markdown unclosed fence still renders the code block", function () {
  withFakeDocument(function () {
    const fragment = renderMarkdown("```js\nlet x = 1;\nlet y = 2;");
    const codeNodes = collectByTag(fragment, "CODE");
    assert.equal(codeNodes.length, 1);
    assert.equal(codeNodes[0].textContent, "let x = 1;\nlet y = 2;");
  });
});

test("markdown repeated fences render separate blocks and the following paragraph", function () {
  withFakeDocument(function () {
    const input = ["```txt", "first", "```", "", "between", "", "```py", "second", "```"].join("\n");
    const fragment = renderMarkdown(input);
    const codeNodes = collectByTag(fragment, "CODE");
    assert.equal(codeNodes.length, 2);
    assert.equal(codeNodes[0].textContent, "first");
    assert.equal(codeNodes[1].textContent, "second");
    assert.ok(fragment.textContent.includes("between"));
    assert.equal(collectByTag(fragment, "BUTTON").length, 2);
  });
});

test("markdown code copy button calls onCopy with the code text and the button", function () {
  withFakeDocument(function () {
    const calls = [];
    const fragment = renderMarkdown("```python\nprint('hi')\n```", {
      onCopy: function (codeText, button) { calls.push({ codeText: codeText, button: button }); }
    });
    const buttons = collectByTag(fragment, "BUTTON");
    assert.equal(buttons.length, 1);
    buttons[0].click();
    assert.equal(calls.length, 1);
    assert.equal(calls[0].codeText, "print('hi')");
    assert.equal(calls[0].button, buttons[0]);
  });
});

test("markdown source has no html injection sinks", function () {
  const source = readFileSync(
    path.resolve(here, "..", "..", "agent_bridge", "static", "lib", "markdown.mjs"),
    "utf8"
  );
  for (const sink of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("]) {
    assert.equal(source.includes(sink), false, sink);
  }
});

test("markdown renders headings lists quotes and inline marks", function () {
  withFakeDocument(function () {
    const input = [
      "# Title",
      "",
      "Some **bold** and *italic* and `code` text.",
      "",
      "- one",
      "- two",
      "",
      "1. first",
      "2. second",
      "",
      "> quoted line"
    ].join("\n");
    const fragment = renderMarkdown(input);
    assert.equal(collectByTag(fragment, "H1")[0].textContent, "Title");
    assert.equal(collectByTag(fragment, "STRONG")[0].textContent, "bold");
    assert.equal(collectByTag(fragment, "EM")[0].textContent, "italic");
    assert.equal(collectByTag(fragment, "CODE")[0].textContent, "code");
    assert.equal(collectByTag(fragment, "LI").length, 4);
    assert.equal(collectByTag(fragment, "BLOCKQUOTE").length, 1);
    assert.ok(collectByTag(fragment, "BLOCKQUOTE")[0].textContent.includes("quoted line"));
  });
});

test("markdown huge input renders quickly", function () {
  withFakeDocument(function () {
    const chunk = "Hello **world** this is `code` and a [link](https://example.com). ";
    const input = chunk.repeat(Math.ceil((110 * 1024) / chunk.length));
    assert.ok(input.length > 100 * 1024);
    const started = Date.now();
    const fragment = renderMarkdown(input);
    const elapsed = Date.now() - started;
    assert.ok(elapsed < 2000, "render took " + elapsed + "ms");
    assert.ok(fragment.textContent.includes("Hello"));
    assert.ok(collectByTag(fragment, "STRONG").length > 100);
  });
});

test("state createStore merges patches notifies and unsubscribes", function () {
  const store = createStore({ count: 1, label: "a" });
  const seen = [];
  const unsubscribe = store.subscribe(function (value) { seen.push(Object.assign({}, value)); });
  store.set({ count: 2 });
  assert.equal(store.get().count, 2);
  assert.equal(store.get().label, "a");
  assert.equal(store.select("count"), 2);
  assert.equal(seen.length, 1);
  assert.equal(seen[0].count, 2);
  unsubscribe();
  store.set({ count: 3 });
  assert.equal(seen.length, 1);
});

test("state createAppState keeps one live plain object reference", function () {
  const store = createAppState();
  const before = store.state;
  assert.equal(store.get(), before);
  before.selectedConversationId = "42";
  assert.equal(store.get().selectedConversationId, "42");
  store.set({ taskFilter: "open" });
  assert.equal(store.state, before);
  assert.equal(store.get(), before);
  assert.equal(store.select("taskFilter"), "open");
  assert.equal(store.state.activeTab, "chats");
});

test("state loader seq helpers count per name", function () {
  const first = directNextLoaderSeq("direct-harness-loader");
  const second = directNextLoaderSeq("direct-harness-loader");
  assert.equal(second, first + 1);
  assert.equal(directLoaderIsCurrent("direct-harness-loader", first), false);
  assert.equal(directLoaderIsCurrent("direct-harness-loader", second), true);
});

test("app tunnel start and stop paths use a 90s timeout by path rule", async function () {
  const api = await loadApp();
  await api.api("/api/remote/tunnel/start", { method: "POST", body: {} });
  assert.ok(api.__timers.scheduled.some(function (entry) { return entry.ms === 90000; }));
  await api.api("/api/remote/tunnel/stop", { method: "POST", body: {} });
  assert.ok(api.__timers.scheduled.some(function (entry) { return entry.ms === 90000; }));
  await api.api("/api/health");
  assert.ok(api.__timers.scheduled.some(function (entry) { return entry.ms === 20000; }));
});

// ---- PR2 power UX: palette, composer helpers, radar ----

test("PR2 palette filterCommands is a case-insensitive substring filter", async function () {
  const api = await loadApp();
  const cmds = [
    { label: "Quick pair...", hint: "Pick chats" },
    { label: "Copy Gemini URL", hint: "Tunnel address" },
    { label: "My Chat", hint: "Go to conversation" }
  ];
  assert.equal(api.filterCommands(cmds, "").length, 3);
  assert.equal(api.filterCommands(cmds, "gemini")[0].label, "Copy Gemini URL");
  assert.equal(api.filterCommands(cmds, "CHAT").length, 2);
  assert.equal(api.filterCommands(cmds, "missing").length, 0);
  assert.equal(api.filterCommands(null, "x").length, 0);
});

test("PR2 palette moveSelection wraps and handles empty lists", async function () {
  const api = await loadApp();
  assert.equal(api.moveSelection(0, 1, 3), 1);
  assert.equal(api.moveSelection(2, 1, 3), 0);
  assert.equal(api.moveSelection(0, -1, 3), 2);
  assert.equal(api.moveSelection(-1, 1, 3), 0);
  assert.equal(api.moveSelection(-1, -1, 3), 2);
  assert.equal(api.moveSelection(0, 1, 0), -1);
});

test("PR2 composer findMentionQuery finds only a leading @ token", async function () {
  const api = await loadApp();
  assert.deepEqual(api.findMentionQuery("@Cl", 3), { start: 0, query: "Cl", end: 3 });
  assert.deepEqual(api.findMentionQuery("hi @Claude please", 10), { start: 3, query: "Claude", end: 10 });
  assert.deepEqual(api.findMentionQuery("hi @", 4), { start: 3, query: "", end: 4 });
  assert.equal(api.findMentionQuery("plain text", 10), null);
  assert.equal(api.findMentionQuery("email a@b.com", 13), null);
  assert.equal(api.findMentionQuery("hi @Claude done", 15), null);
});

test("PR2 composer parseSlashCommand covers turns, pause, export, and errors", async function () {
  const api = await loadApp();
  assert.deepEqual(api.parseSlashCommand("hello"), null);
  assert.deepEqual(api.parseSlashCommand("/turns 10"), { name: "turns", turns: 10, error: null });
  assert.equal(api.parseSlashCommand("/turns 0").error.includes("1 to 50"), true);
  assert.equal(api.parseSlashCommand("/turns abc").error.includes("1 to 50"), true);
  assert.equal(api.parseSlashCommand("/turns").error.includes("/turns"), true);
  assert.deepEqual(api.parseSlashCommand("/pause"), { name: "pause", error: null });
  assert.deepEqual(api.parseSlashCommand("/export"), { name: "export", error: null });
  const unknown = api.parseSlashCommand("/nope now");
  assert.equal(unknown.name, "unknown");
  assert.equal(unknown.command, "nope");
  assert.ok(unknown.error.includes("Unknown command"));
});

test("PR2 composer validateAttachmentFile rejects binary and truncates long text", async function () {
  const api = await loadApp();
  assert.equal(api.validateAttachmentFile("notes.md", "text/markdown", "hello").ok, true);
  assert.equal(api.validateAttachmentFile("data.json", "application/json", "{}").ok, true);
  assert.equal(api.validateAttachmentFile("photo.png", "image/png", "hello").ok, false);
  assert.equal(api.validateAttachmentFile("notes.txt", "text/plain", "a\u0000b").ok, false);
  const long = api.validateAttachmentFile("big.txt", "text/plain", "x".repeat(25000));
  assert.equal(long.ok, true);
  assert.equal(long.truncated, true);
  assert.equal(long.text.length, 20000);
});

test("PR2 background radar lists only supported tabs with identity", async function () {
  let seenQuery = null;
  const loaded = loadBackground({
    tabsQueryImpl: async function (query) {
      seenQuery = query;
      return [
        { id: 5, url: "https://claude.ai/chat", title: "Claude chat with a fairly long title that should be kept short by the slice" },
        { id: 6, url: "https://evil.example/", title: "Nope" },
        { id: 7, url: "https://chatgpt.com/", title: "ChatGPT" }
      ];
    }
  });
  const result = await loaded.api.handlePanelRadarTabs();
  assert.equal(result.ok, true);
  assert.equal(result.tabs.length, 2);
  assert.equal(seenQuery.url.length, 22);
  assert.equal(result.tabs[0].tabId, 5);
  assert.equal(result.tabs[0].host, "claude.ai");
  assert.equal(result.tabs[0].label, "Claude");
  assert.equal(result.tabs[0].tabKey, "tab:claude-1");
  assert.equal(result.tabs[0].autoOn, false);
  assert.ok(result.tabs[0].title.length <= 80);
});

test("PR2 background radar message requires the panel page", async function () {
  const loaded = loadBackground({
    tabsQueryImpl: async function () { return [{ id: 5, url: "https://claude.ai/chat", title: "Claude" }]; }
  });
  const responses = [];
  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  const panelReturn = loaded.listeners.message({ type: "panel-radar-tabs" }, panelSender, function (value) { responses.push(value); });
  assert.equal(panelReturn, true);
  await flushMicrotasks();
  assert.equal(responses[0].ok, true);
  assert.equal(responses[0].tabs.length, 1);
  responses.length = 0;
  const contentSender = { id: "test-extension-id", tab: { id: 3, url: "https://claude.ai/" } };
  loaded.listeners.message({ type: "panel-radar-tabs" }, contentSender, function (value) { responses.push(value); });
  assert.equal(responses[0].ok, false);
});

test("PR2 sidepanel radar renders rows with Test and Teach buttons", async function () {
  const api = loadSidepanel({
    onSendMessage: function (message, cb) {
      if (message && message.type === "panel-radar-tabs") {
        cb({ ok: true, tabs: [{ tabId: 9, label: "Claude", host: "claude.ai", title: "Chat", autoOn: true, tabKey: "tab:claude-1" }] });
      } else if (cb) cb(null);
    }
  });
  api.elements.radarList = stubElement("ul");
  api.elements.radarEmpty = stubElement("p");
  api.elements.radarFeedback = stubElement("p");
  api.state.tabId = 9;
  await api.loadRadarTabs();
  assert.equal(api.elements.radarList.children.length, 1);
  const row = api.elements.radarList.children[0];
  assert.ok(row.children[0].textContent.includes("Claude"));
  assert.ok(row.children[0].textContent.includes("(this tab)"));
  const actions = row.children[1];
  assert.equal(actions.children.length, 2);
  assert.equal(actions.children[0].dataset.radarAction, "test");
  assert.equal(actions.children[0].dataset.tabId, "9");
  assert.equal(actions.children[1].dataset.radarAction, "teach");
});

test("PR2 new GUI files have ids wired and no html injection sinks", async function () {
  const staticDir = path.dirname(appJsPath);
  const appSource = readFileSync(appJsPath, "utf8");
  const html = readFileSync(path.join(staticDir, "index.html"), "utf8");
  for (const id of ["paletteOverlay", "paletteInput", "paletteList", "mentionList", "attachmentChips", "inspectorToggle", "inspectorDrawer", "inspectorClose", "inspectorParticipants", "inspectorContext", "inspectorRouting", "radar", "radarTabList", "radarCodingList", "radarCopyGeminiButton", "enableAlertsButton", "testAlertButton", "alertChimeToggle"]) {
    assert.ok(html.includes('id="' + id + '"'), "index.html has #" + id);
    assert.ok(appSource.includes('"' + id + '"') || id === "radar", "app.js lists #" + id);
  }
  assert.ok(appSource.includes("initPalette(elements, deps)"));
  assert.ok(appSource.includes("initInspector(elements, deps)"));
  const pr2Files = ["palette.js", "inspector.js", "composer.js", "connections.js"].map(function (name) {
    return readFileSync(path.join(staticDir, "components", name), "utf8");
  });
  const joined = pr2Files.join("\n");
  assert.equal(joined.includes("innerHTML"), false);
  assert.equal(joined.includes("\u2014"), false);
});

// ---- v3 PR1 auto-resume prompt after restart ----

test("v3 PR1 resume marker is written on enable", async function () {
  const loaded = loadBackground();
  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  const responses = [];
  loaded.listeners.message(
    { type: "panel-set-auto", tabId: 4, autoOn: true, conversationId: "9" },
    panelSender,
    function (value) { responses.push(value); }
  );
  await flushMicrotasks(50);
  assert.equal(responses.length, 1);
  assert.equal(responses[0].autoOn, true);
  const marker = loaded.storageData.resumeRelay;
  assert.ok(marker, "resumeRelay stored in local storage");
  assert.ok(Math.abs(marker.savedAt - Math.floor(Date.now() / 1000)) < 10, "savedAt is recent epoch seconds");
  assert.equal(marker.tabs.length, 1);
  assert.equal(marker.tabs[0].tabKey, "tab:chatgpt-1");
  assert.equal(marker.tabs[0].host, "chatgpt.com");
  assert.equal(marker.tabs[0].conversationId, "9");
});

test("v3 PR1 resume marker clears on disable, stop, and kill-all", async function () {
  const loaded = loadBackground();
  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  const call = async function (message) {
    const responses = [];
    loaded.listeners.message(message, panelSender, function (value) { responses.push(value); });
    await flushMicrotasks(50);
    return responses[0];
  };
  await call({ type: "panel-set-auto", tabId: 4, autoOn: true, conversationId: "9" });
  await call({ type: "panel-set-auto", tabId: 5, autoOn: true, conversationId: "10" });
  assert.equal(loaded.storageData.resumeRelay.tabs.length, 2);

  await call({ type: "panel-set-auto", tabId: 4, autoOn: false });
  assert.equal(loaded.storageData.resumeRelay.tabs.length, 1);
  assert.equal(loaded.storageData.resumeRelay.tabs[0].tabKey, "tab:chatgpt-2");

  await call({ type: "panel-stop", tabId: 5 });
  assert.equal("resumeRelay" in loaded.storageData, false);

  await call({ type: "panel-set-auto", tabId: 4, autoOn: true, conversationId: "9" });
  assert.equal(loaded.storageData.resumeRelay.tabs.length, 1);
  const killed = await call({ type: "panel-kill-all" });
  assert.equal(killed.ok, true);
  assert.equal(killed.stoppedTabs, 1);
  assert.equal("resumeRelay" in loaded.storageData, false);
});

test("v3 PR1 panel-resume-check returns the entry only for a matching tabKey", async function () {
  const nowSec = Math.floor(Date.now() / 1000);
  const loaded = loadBackground({
    storageData: {
      serverUrl: "http://127.0.0.1:6767",
      token: "t",
      resumeRelay: {
        savedAt: nowSec,
        tabs: [{ tabKey: "tab:chatgpt-1", host: "chatgpt.com", conversationId: "9" }]
      }
    }
  });
  await flushMicrotasks(20);
  const match = await loaded.api.handlePanelResumeCheck({ tabId: 4, tabKey: "tab:chatgpt-1", host: "chatgpt.com" });
  assert.equal(match.ok, true);
  assert.deepEqual(JSON.parse(JSON.stringify(match.marker)), { tabKey: "tab:chatgpt-1", host: "chatgpt.com", conversationId: "9" });
  assert.equal(loaded.api.stateFor(4).autoOn, false, "check must not auto-enable");

  const miss = await loaded.api.handlePanelResumeCheck({ tabId: 6, tabKey: "tab:chatgpt-2", host: "chatgpt.com" });
  assert.equal(miss.marker, null);

  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  const responses = [];
  const panelReturn = loaded.listeners.message(
    { type: "panel-resume-check", tabId: 4, tabKey: "tab:chatgpt-1", host: "chatgpt.com" },
    panelSender,
    function (value) { responses.push(value); }
  );
  assert.equal(panelReturn, true);
  await flushMicrotasks(20);
  assert.equal(responses[0].marker.conversationId, "9");

  responses.length = 0;
  const contentSender = { id: "test-extension-id", tab: { id: 4, url: "https://chatgpt.com/" } };
  const contentReturn = loaded.listeners.message(
    { type: "panel-resume-check", tabId: 4, tabKey: "tab:chatgpt-1" },
    contentSender,
    function (value) { responses.push(value); }
  );
  assert.equal(contentReturn, false);
  assert.equal(responses[0].ok, false);
});

test("v3 PR1 panel-resume-check drops a marker older than 24h", async function () {
  const oldSec = Math.floor(Date.now() / 1000) - 25 * 60 * 60;
  const loaded = loadBackground({
    storageData: {
      serverUrl: "http://127.0.0.1:6767",
      token: "t",
      resumeRelay: {
        savedAt: oldSec,
        tabs: [{ tabKey: "tab:chatgpt-1", host: "chatgpt.com", conversationId: "9" }]
      }
    }
  });
  await flushMicrotasks(30);
  const result = await loaded.api.handlePanelResumeCheck({ tabId: 4, tabKey: "tab:chatgpt-1", host: "chatgpt.com" });
  assert.equal(result.marker, null);
  await flushMicrotasks(20);
  assert.equal("resumeRelay" in loaded.storageData, false);
});

test("v3 PR1 dismiss removes only that tab entry", async function () {
  const nowSec = Math.floor(Date.now() / 1000);
  const loaded = loadBackground({
    storageData: {
      serverUrl: "http://127.0.0.1:6767",
      token: "t",
      resumeRelay: {
        savedAt: nowSec,
        tabs: [
          { tabKey: "tab:chatgpt-1", host: "chatgpt.com", conversationId: "9" },
          { tabKey: "tab:chatgpt-2", host: "chatgpt.com", conversationId: "10" }
        ]
      }
    }
  });
  await flushMicrotasks(20);
  const panelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  const responses = [];
  loaded.listeners.message(
    { type: "panel-resume-dismiss", tabId: 4, tabKey: "tab:chatgpt-1", host: "chatgpt.com" },
    panelSender,
    function (value) { responses.push(value); }
  );
  await flushMicrotasks(30);
  assert.equal(responses[0].ok, true);
  assert.equal(loaded.storageData.resumeRelay.tabs.length, 1);
  assert.equal(loaded.storageData.resumeRelay.tabs[0].tabKey, "tab:chatgpt-2");

  await loaded.api.handlePanelResumeDismiss({ tabId: 5, tabKey: "tab:chatgpt-2", host: "chatgpt.com" });
  await flushMicrotasks(20);
  assert.equal("resumeRelay" in loaded.storageData, false);
});

test("v3 PR1 resume marker list is capped at 20 tabs", async function () {
  const loaded = loadBackground();
  await flushMicrotasks(10);
  for (let i = 1; i <= 25; i += 1) {
    await loaded.api.saveResumeEntry({ tabKey: "tab:chatgpt-" + i, host: "chatgpt.com", conversationId: String(i) });
  }
  const marker = loaded.storageData.resumeRelay;
  assert.equal(marker.tabs.length, 20);
  assert.equal(marker.tabs[0].tabKey, "tab:chatgpt-25");
  assert.equal(marker.tabs[19].tabKey, "tab:chatgpt-6");
});

test("v3 PR1 sidepanel banner shows for a matching marker and resumes with the stored conversation", async function () {
  const sent = [];
  const api = loadSidepanel({
    fetchImpl: async function (url) {
      const text = String(url);
      if (text.includes("/auto")) return jsonResponse({});
      if (text.includes("/api/conversations/9")) return jsonResponse({ auto_turns_used: 1, max_turns: 5 });
      return jsonResponse({});
    },
    onSendMessage: function (message, cb) {
      sent.push(message);
      if (message && message.type === "panel-resume-check") {
        cb({ ok: true, marker: { tabKey: "tab:chatgpt-1", host: "chatgpt.com", conversationId: "9" } });
      } else if (message && message.type === "panel-set-auto") {
        cb({ ok: true, autoOn: true, tabKey: "tab:chatgpt-1", conversationId: "9" });
      } else if (cb) {
        cb(null);
      }
    }
  });
  api.elements.serverUrlInput = { value: "http://127.0.0.1:6767" };
  api.elements.tokenInput = { value: "" };
  api.elements.resumeBanner = stubElement("div");
  api.elements.resumeBanner.hidden = true;
  api.elements.resumeYesButton = stubElement("button");
  api.elements.resumeDismissButton = stubElement("button");
  api.elements.autoToggle = stubElement("input");
  api.elements.stopButton = stubElement("button");
  api.elements.testTabButton = stubElement("button");
  api.elements.teachButton = stubElement("button");
  api.elements.conversationSelect = stubElement("select");
  api.elements.relayMessage = stubElement("p");
  api.elements.turnCounter = stubElement("p");
  api.state.site = { key: "chatgpt.com", channel: "consumer:chatgpt", label: "ChatGPT" };
  api.state.tabId = 4;
  api.state.tabKey = "tab:chatgpt-1";
  api.state.autoOn = false;
  const marker = await api.checkResumePrompt();
  assert.equal(marker.conversationId, "9");
  assert.equal(api.elements.resumeBanner.hidden, false);

  await api.resumeAutoRelay();
  const setAuto = sent.find(function (message) { return message.type === "panel-set-auto"; });
  assert.ok(setAuto, "resume sends panel-set-auto");
  assert.equal(setAuto.autoOn, true);
  assert.equal(setAuto.conversationId, "9");
  assert.equal(api.state.autoOn, true);
  assert.equal(api.elements.resumeBanner.hidden, true);
});

test("v3 PR1 sidepanel dismiss hides the banner and tells the background", async function () {
  const sent = [];
  const api = loadSidepanel({
    onSendMessage: function (message, cb) {
      sent.push(message);
      if (message && message.type === "panel-resume-check") {
        cb({ ok: true, marker: { tabKey: "tab:chatgpt-1", host: "chatgpt.com", conversationId: "9" } });
      } else if (cb) {
        cb({ ok: true, marker: null });
      }
    }
  });
  api.elements.resumeBanner = stubElement("div");
  api.elements.resumeBanner.hidden = true;
  api.state.site = { key: "chatgpt.com", channel: "consumer:chatgpt", label: "ChatGPT" };
  api.state.tabId = 4;
  api.state.tabKey = "tab:chatgpt-1";
  api.state.autoOn = false;
  await api.checkResumePrompt();
  assert.equal(api.elements.resumeBanner.hidden, false);
  await api.dismissResumePrompt();
  const dismiss = sent.find(function (message) { return message.type === "panel-resume-dismiss"; });
  assert.ok(dismiss, "dismiss sends panel-resume-dismiss");
  assert.equal(dismiss.tabKey, "tab:chatgpt-1");
  assert.equal(api.elements.resumeBanner.hidden, true);
  assert.equal(api.state.resumeMarker, null);
});

test("v3 PR1 sidepanel html has the resume banner wired", function () {
  const html = readFileSync(path.join(extensionDir, "sidepanel.html"), "utf8");
  assert.ok(html.includes('id="resumeBanner"'));
  assert.ok(html.includes('id="resumeYesButton"'));
  assert.ok(html.includes('id="resumeDismissButton"'));
  assert.ok(html.includes("hidden"));
  assert.ok(html.includes("Auto-relay was on for this tab before the restart."));
  assert.ok(html.includes(">Resume Auto-relay<"));
  assert.ok(html.includes(">Not now<"));
});

// ---- v3 PR2 orchestration playbooks (pure draft logic) ----

const PLAYBOOK_AGENTS = [
  { participant_id: "tab:gemini-1", kind: "browser", display_label: "Gemini", name: "tab:gemini-1", channel: "consumer:gemini" },
  { participant_id: "tab:chatgpt-1", kind: "browser", display_label: "ChatGPT", name: "tab:chatgpt-1", channel: "consumer:chatgpt" },
  { participant_id: "tab:claude-1", kind: "browser", display_label: "Claude", name: "tab:claude-1", channel: "consumer:claude" },
  { participant_id: "agent:codex-1", kind: "coding", display_label: "Codex", name: "codex", channel: "coding" }
];

test("playbooks list has the three named playbooks", function () {
  assert.deepEqual(
    PLAYBOOKS.map(function (item) { return item.name; }),
    ["Adversarial Debate", "Parallel Code Review", "Spec-to-Build"]
  );
});

test("playbook debate draft prefers ChatGPT and Claude with critic and architect roles", function () {
  const draft = buildPlaybookDraft("debate", PLAYBOOK_AGENTS);
  assert.deepEqual(draft.selectedIds, ["tab:chatgpt-1", "tab:claude-1"]);
  assert.deepEqual(draft.memberRoles, { "tab:chatgpt-1": "critic", "tab:claude-1": "architect" });
  assert.equal(draft.routingMode, "round_robin");
  assert.equal(draft.judgeId, null);
  assert.equal(draft.title, "Debate: ChatGPT vs Claude");
  assert.equal(draft.kickoffFirst, true);
});

test("playbook code review draft puts the judge role on codex in judge mode", function () {
  const draft = buildPlaybookDraft("code-review", PLAYBOOK_AGENTS);
  assert.deepEqual(draft.selectedIds, ["tab:gemini-1", "agent:codex-1", "tab:chatgpt-1"]);
  assert.deepEqual(draft.memberRoles, { "agent:codex-1": "judge" });
  assert.equal(draft.routingMode, "judge");
  assert.equal(draft.judgeId, "agent:codex-1");
  assert.equal(draft.title, "Code review");
});

test("playbook spec-to-build draft puts the browser tab first as hub architect", function () {
  const draft = buildPlaybookDraft("spec-to-build", PLAYBOOK_AGENTS);
  assert.deepEqual(draft.selectedIds, ["tab:gemini-1", "agent:codex-1"]);
  assert.deepEqual(draft.memberRoles, { "tab:gemini-1": "architect", "agent:codex-1": "coder" });
  assert.equal(draft.routingMode, "mention");
  assert.equal(draft.judgeId, null);
  assert.equal(draft.title, "Spec to Build");
});

// ---- v3 PR3 fleet patchboard: patch parse, recent folders, git summary, compat ----

test("PR3 parsePatchBody returns title and diff for a valid patch body", async function () {
  const api = await loadApp();
  assert.equal(typeof api.parsePatchBody, "function");
  const parsed = api.parsePatchBody(JSON.stringify({ title: "Fix the thing", diff: "diff --git a/x b/x\n+hello" }));
  assert.deepEqual(parsed, { title: "Fix the thing", diff: "diff --git a/x b/x\n+hello" });
});

test("PR3 parsePatchBody returns null for malformed patch bodies", async function () {
  const api = await loadApp();
  const malformed = [
    "",
    "   ",
    "not json at all",
    "{broken",
    "[]",
    "{}",
    JSON.stringify({ title: "Only a title" }),
    JSON.stringify({ diff: "only a diff" }),
    JSON.stringify({ title: 42, diff: "diff text" }),
    JSON.stringify({ title: "T", diff: 42 }),
    JSON.stringify({ title: "T", diff: "" }),
    JSON.stringify(["title", "diff"]),
    "42",
    "\"a plain string\""
  ];
  for (const body of malformed) {
    assert.equal(api.parsePatchBody(body), null, body);
  }
  assert.equal(api.parsePatchBody(undefined), null);
  assert.equal(api.parsePatchBody(null), null);
  assert.equal(api.parsePatchBody(42), null);
  assert.equal(api.parsePatchBody({ title: "T", diff: "d" }), null);
});

test("PR3 recentFolderPaths dedupes trimmed non-empty root paths in order", async function () {
  const api = await loadApp();
  assert.deepEqual(
    api.recentFolderPaths([
      { root_path: "D:/one" },
      { root_path: "  D:/two  " },
      { root_path: "D:/one" },
      { root_path: "" },
      { root_path: "   " },
      { name: "no path" },
      { root_path: "D:/two" },
      null
    ]),
    ["D:/one", "D:/two"]
  );
  assert.deepEqual(api.recentFolderPaths([]), []);
  assert.deepEqual(api.recentFolderPaths(undefined), []);
});

test("PR3 summarizeGitStatus formats branch, changed, and staged counts", async function () {
  const api = await loadApp();
  assert.equal(
    api.summarizeGitStatus({ branch: "main", changed: [{ path: "a" }, { path: "b" }, { path: "c" }], staged: 1, untracked: 0, clean: false }),
    "Branch main \u00b7 3 changed \u00b7 1 staged"
  );
  assert.equal(
    api.summarizeGitStatus({ branch: "main", changed: [], staged: [], untracked: [], clean: true }),
    "Branch main \u00b7 clean"
  );
  assert.equal(
    api.summarizeGitStatus({ branch: "dev", changed: 2, staged: ["a.js"], untracked: 4 }),
    "Branch dev \u00b7 2 changed \u00b7 1 staged \u00b7 4 untracked"
  );
});

test("PR3 git status posts the launch folder and summarises into launch feedback", async function () {
  const calls = [];
  const api = await loadApp({
    fetchImpl: async function (url, options) {
      calls.push({ url: String(url), options: options });
      if (String(url).includes("/api/git/status")) {
        return jsonResponse({ branch: "main", changed: [{ path: "a" }, { path: "b" }], staged: 1, untracked: 0, clean: false });
      }
      return jsonResponse({});
    }
  });
  api.elements.launchFeedback = stubElement("p");
  api.elements.launchProjectInput = stubElement("input");
  api.elements.launchProjectInput.value = "D:/repo";
  api.state.conversations = [{ id: 7, title: "Chat", participants: [] }];
  api.state.selectedConversationId = 7;
  const ok = await api.requestGitStatus();
  assert.equal(ok, true);
  const statusCall = calls.find(function (call) { return call.url.includes("/api/git/status"); });
  assert.ok(statusCall, "git status endpoint was called");
  assert.equal(statusCall.options.method, "POST");
  assert.equal(JSON.parse(statusCall.options.body).project_dir, "D:/repo");
  assert.equal(api.elements.launchFeedback.textContent, "Branch main \u00b7 2 changed \u00b7 1 staged");
});

test("PR3 patch card renders title, diff text, copy and route controls", async function () {
  const api = await loadApp();
  api.elements.identityInput = { value: "user" };
  api.state.conversations = [{
    id: 7,
    title: "Chat",
    participants: [
      { participant_id: "agent:codex-1", name: "codex", display_label: "Codex" },
      { participant_id: "tab:claude-1", name: "tab:claude-1", display_label: "Claude" }
    ]
  }];
  api.state.selectedConversationId = 7;
  const card = api.renderPatchCard(
    { id: 99, kind: "patch", sender: "codex", body: "" },
    { title: "Fix the thing", diff: "diff --git a/x b/x\n+hello" }
  );
  assert.ok(card.className.includes("patch-card"));
  assert.equal(card.children[0].textContent, "Fix the thing");
  const pre = card.children[1];
  assert.equal(pre.tagName, "PRE");
  assert.ok(pre.className.includes("patch-diff"));
  assert.equal(pre.textContent, "diff --git a/x b/x\n+hello");
  const actions = card.children[2];
  const copyButton = actions.children[0];
  assert.equal(copyButton.textContent, "Copy Diff");
  assert.ok(copyButton.className.includes("patch-copy-button"));
  const routeLabel = actions.children[1];
  assert.equal(routeSelectOptions(routeLabel).length, 2);
  function routeSelectOptions(label) {
    const select = label.children.find(function (child) { return child.tagName === "SELECT"; });
    assert.ok(select, "route select exists");
    assert.ok(select.className.includes("patch-route-select"));
    return select.options && select.options.length ? select.options : select.children;
  }
  const routeButton = actions.children[2];
  assert.equal(routeButton.textContent, "Route");
  assert.ok(routeButton.className.includes("patch-route-button"));
  assert.equal(routeButton.id, undefined);
});

// ---- PR4 FTS palette, memory pins, test-tab highlighter, teach refresh ----

test("PR4 palette mergePaletteResults puts commands first and gates messages below 3 chars", async function () {
  const api = await loadApp();
  assert.equal(typeof api.mergePaletteResults, "function");
  const commands = [
    { label: "Quick pair...", hint: "Pick chats" },
    { label: "New chat", hint: "Create a conversation" }
  ];
  const results = [
    { message_id: 41, conversation_id: 9, title: "Planning chat", sender: "user", snippet: "hello <b>world</b>", created_at: "2026-01-01" },
    { message_id: 42, conversation_id: 10, title: "Code chat", sender: "tab:claude-1", snippet: "second hit", created_at: "2026-01-02" }
  ];
  const short = api.mergePaletteResults(commands, results, "ch");
  assert.equal(short.length, 2);
  assert.equal(short[0].label, "Quick pair...");
  const merged = api.mergePaletteResults(commands, results, "chat");
  assert.equal(merged.length, 4);
  assert.equal(merged[0].label, "Quick pair...");
  assert.equal(merged[1].label, "New chat");
  assert.equal(merged[2].kind, "message");
  assert.equal(merged[2].message_id, 41);
  assert.equal(merged[2].conversation_id, 9);
  assert.equal(merged[2].snippet, "hello <b>world</b>");
  assert.equal(merged[3].message_id, 42);
  assert.equal(api.mergePaletteResults(null, null, "chat").length, 0);
  assert.equal(api.mergePaletteResults(commands, null, "  ch ").length, 2);
  assert.equal(api.mergePaletteResults(commands, results, "").length, 2);
  const filteredOnly = api.mergePaletteResults(commands, results, "quick");
  assert.equal(filteredOnly.length, 3);
  assert.equal(filteredOnly[0].label, "Quick pair...");
  assert.equal(filteredOnly[1].kind, "message");
});

test("PR4 inspector formatPackForComposer formats lines and truncates at 20000 chars", async function () {
  const api = await loadApp();
  assert.equal(typeof api.formatPackForComposer, "function");
  const text = api.formatPackForComposer({
    pack_name: "Favorites",
    items: [
      { sender: "Alice", body: "first note" },
      { sender: "user", body: "second note" }
    ]
  });
  assert.equal(text, "Memory Pack (Favorites):\n[Alice]: first note\n[user]: second note");
  assert.equal(api.formatPackForComposer({ pack_name: "Empty", items: [] }), "Memory Pack (Empty):");
  const longBody = "x".repeat(25000);
  const truncated = api.formatPackForComposer({
    pack_name: "Big",
    items: [{ sender: "Alice", body: longBody }]
  });
  assert.ok(truncated.length <= 20000, "truncated pack stays within 20000 chars, got " + truncated.length);
  assert.ok(truncated.includes("Truncated"));
  assert.ok(truncated.startsWith("Memory Pack (Big):"));
});

test("PR4 sidepanel test result lines gain highlighted hints only when flashed", async function () {
  const api = loadSidepanel({
    onSendMessage: function (message, cb) {
      if (message && message.type === "panel-test-tab") {
        cb({
          ok: true,
          composerVisible: true,
          counts: { composer: 1, sendButton: 1, assistantMessage: 1, loginMarker: 0, captchaMarker: 0, streamingIndicator: 0 },
          highlighted: { composer: true, sendButton: true, assistantMessage: false }
        });
      } else if (cb) cb(null);
    }
  });
  api.elements.testTabResult = stubElement("div");
  api.elements.radarFeedback = stubElement("p");
  api.state.tabId = 9;
  await api.testRadarTab(9, "Claude", stubElement("button"));
  const lines = api.elements.testTabResult.children.map(function (child) { return child.textContent; });
  assert.ok(lines[0].includes("(highlighted)"), lines[0]);
  assert.ok(lines[1].includes("(highlighted)"), lines[1]);
  assert.equal(lines[2].includes("(highlighted)"), false, lines[2]);
});

test("PR4 background teach-done pushes relay-state with fromTeachRefresh", async function () {
  const loaded = loadBackground();
  const result = await loaded.api.handleTeachDone(
    { hostname: "claude.ai", selectors: { composer: ["#c"], sendButton: ["#s"], assistantMessage: ["#a"] } },
    { tab: { id: 7, url: "https://claude.ai/chat" } }
  );
  assert.equal(result.ok, true);
  const relayStates = loaded.tabSentMessages.filter(function (entry) { return entry.message && entry.message.type === "relay-state"; });
  assert.ok(relayStates.length >= 1, "teach-done sent a relay-state to the tab");
  assert.equal(relayStates[relayStates.length - 1].message.fromTeachRefresh, true);
});

test("PR4 content relay-state with fromTeachRefresh re-requests config", async function () {
  const loaded = loadContent();
  loaded.run();
  await flushMicrotasks();
  loaded.runtimeMessages.length = 0;
  loaded.messageListeners[0]({ type: "relay-state", autoOn: false, fromTeachRefresh: true }, {}, function () {});
  assert.ok(
    loaded.runtimeMessages.some(function (message) { return message.type === "relay-get-config"; }),
    "teach refresh asked the background for a fresh config"
  );
  loaded.runtimeMessages.length = 0;
  loaded.messageListeners[0]({ type: "relay-state", autoOn: false }, {}, function () {});
  assert.equal(
    loaded.runtimeMessages.some(function (message) { return message.type === "relay-get-config"; }),
    false,
    "a plain relay-state does not re-request config"
  );
});

test("PR4 content test-selectors flashes overlays and reports highlighted fields", async function () {
  const composerEl = stubElement("textarea");
  composerEl.getBoundingClientRect = function () { return { left: 10, top: 20, width: 100, height: 40 }; };
  const sendEl = stubElement("button");
  sendEl.getBoundingClientRect = function () { return { left: 120, top: 20, width: 30, height: 30 }; };
  const assistantEl = stubElement("div");
  assistantEl.getBoundingClientRect = function () { return { left: 0, top: 60, width: 200, height: 50 }; };
  const bySelector = {
    "#composer": [composerEl],
    "#send": [sendEl],
    ".reply": [assistantEl],
    "#streaming": [],
    "#login": [],
    "#captcha": []
  };
  const loaded = loadContent({
    querySelectorAllImpl: function (selector) { return (bySelector[selector] || []).slice(); },
    runtimeMessageImpl: function (message, cb) {
      if (message && message.type === "relay-get-config") {
        cb({
          ok: true,
          serverUrl: "http://127.0.0.1:6767",
          channel: "consumer:chatgpt",
          label: "ChatGPT",
          tabKey: "tab:chatgpt-1",
          selectors: {
            composer: ["#composer"],
            sendButton: ["#send"],
            assistantMessage: [".reply"],
            streamingIndicator: ["#streaming"],
            loginMarker: ["#login"],
            captchaMarker: ["#captcha"]
          },
          autoOn: false,
          conversationId: null
        });
        return;
      }
      if (cb) cb(null);
    }
  });
  loaded.run();
  await flushMicrotasks();
  const responses = [];
  loaded.messageListeners[0]({ type: "test-selectors" }, {}, function (value) { responses.push(value); });
  await flushMicrotasks();
  assert.equal(responses.length, 1);
  assert.equal(responses[0].composer, 1);
  assert.equal(responses[0].sendButton, 1);
  assert.equal(responses[0].assistantMessage, 1);
  assert.equal(responses[0].highlighted.composer, true);
  assert.equal(responses[0].highlighted.sendButton, true);
  assert.equal(responses[0].highlighted.assistantMessage, true);
  const overlays = loaded.createdElements.filter(function (element) { return element.className === "ab-test-flash"; });
  assert.equal(overlays.length, 3);
  for (const overlay of overlays) {
    assert.ok(overlay.style.border.includes("green"), "visible elements flash green: " + overlay.style.border);
    assert.equal(overlay.style.position, "absolute");
    assert.equal(overlay.style.pointerEvents, "none");
  }
  assert.equal(loaded.body.children.includes(overlays[0]), true);
  const flashTimers = loaded.timers.scheduled.filter(function (entry) { return entry.ms === 4000; });
  assert.equal(flashTimers.length, 3);
  loaded.timers.fire(flashTimers[0]);
  assert.equal(loaded.body.children.includes(overlays[0]), false);
});

test("PR4 content test-selectors flashes red for hidden send and reply elements", async function () {
  const composerEl = stubElement("textarea");
  composerEl.getBoundingClientRect = function () { return { left: 10, top: 20, width: 100, height: 40 }; };
  const sendEl = stubElement("button");
  sendEl.getBoundingClientRect = function () { return { left: 120, top: 20, width: 30, height: 30 }; };
  const assistantEl = stubElement("div");
  assistantEl.getBoundingClientRect = function () { return { left: 0, top: 60, width: 200, height: 50 }; };
  const bySelector = {
    "#composer": [composerEl],
    "#send": [sendEl],
    ".reply": [assistantEl],
    "#streaming": [],
    "#login": [],
    "#captcha": []
  };
  const loaded = loadContent({
    querySelectorAllImpl: function (selector) { return (bySelector[selector] || []).slice(); },
    getComputedStyleImpl: function (element) {
      if (element === sendEl || element === assistantEl) return { visibility: "hidden", display: "block", opacity: "1" };
      return { visibility: "visible", display: "block", opacity: "1" };
    },
    runtimeMessageImpl: function (message, cb) {
      if (message && message.type === "relay-get-config") {
        cb({
          ok: true,
          serverUrl: "http://127.0.0.1:6767",
          channel: "consumer:chatgpt",
          label: "ChatGPT",
          tabKey: "tab:chatgpt-1",
          selectors: {
            composer: ["#composer"],
            sendButton: ["#send"],
            assistantMessage: [".reply"],
            streamingIndicator: ["#streaming"],
            loginMarker: ["#login"],
            captchaMarker: ["#captcha"]
          },
          autoOn: false,
          conversationId: null
        });
        return;
      }
      if (cb) cb(null);
    }
  });
  loaded.run();
  await flushMicrotasks();
  const responses = [];
  loaded.messageListeners[0]({ type: "test-selectors" }, {}, function (value) { responses.push(value); });
  await flushMicrotasks();
  assert.equal(responses.length, 1);
  assert.equal(responses[0].highlighted.composer, true);
  assert.equal(responses[0].highlighted.sendButton, true);
  assert.equal(responses[0].highlighted.assistantMessage, true);
  const overlays = loaded.createdElements.filter(function (element) { return element.className === "ab-test-flash"; });
  assert.equal(overlays.length, 3);
  assert.ok(overlays[0].style.border.includes("green"), overlays[0].style.border);
  assert.ok(overlays[1].style.border.includes("red"), overlays[1].style.border);
  assert.ok(overlays[2].style.border.includes("red"), overlays[2].style.border);
});

test("PR4 content teach candidate generation dedupes and prefers unique selectors", function () {
  const source = readFileSync(path.join(extensionDir, "content.js"), "utf8");
  assert.ok(source.includes("broadCandidates"), "unique candidates are separated from broad ones");
  assert.ok(source.includes("isDuplicate"), "candidates are deduped before being kept");
  assert.ok(source.includes("nodes.length === 1"), "a candidate that matches only the clicked element counts as unique");
  assert.ok(source.includes("candidates.slice(0, 2)"), "at most two candidates are kept");
  const backgroundSource = readFileSync(path.join(extensionDir, "background-teach.js"), "utf8");
  assert.ok(backgroundSource.includes("seen.has(text)"), "background taught-selector cleaning dedupes too");
});

test("PR3 compat list includes an enabled aider row with a manual setup note", async function () {
  const api = await loadApp();
  api.elements.compatAgentList = stubElement("div");
  api.renderCompatAgents();
  const rows = api.elements.compatAgentList.children;
  let found = null;
  for (const row of rows) {
    for (const child of row.children) {
      if (child.tagName === "INPUT" && child.value === "aider") found = row;
    }
  }
  assert.ok(found, "aider compat row exists");
  const input = found.children.find(function (child) { return child.tagName === "INPUT"; });
  assert.equal(input.value, "aider");
  assert.notEqual(input.disabled, true);
  const texts = found.children.map(function (child) { return String(child.textContent || ""); });
  assert.ok(texts.some(function (text) { return text.includes("Aider"); }), texts.join(" "));
  assert.ok(texts.some(function (text) { return text.includes("Manual setup only"); }), texts.join(" "));
});

// ---- Audit v3 frontend fixes ----

function selectorTestElements() {
  const composerEl = stubElement("textarea");
  composerEl.getBoundingClientRect = function () { return { left: 10, top: 20, width: 100, height: 40 }; };
  const sendEl = stubElement("button");
  sendEl.getBoundingClientRect = function () { return { left: 120, top: 20, width: 30, height: 30 }; };
  const assistantEl = stubElement("div");
  assistantEl.getBoundingClientRect = function () { return { left: 0, top: 60, width: 200, height: 50 }; };
  return {
    composerEl: composerEl,
    sendEl: sendEl,
    assistantEl: assistantEl,
    bySelector: {
      "#composer": [composerEl],
      "#send": [sendEl],
      ".reply": [assistantEl],
      "#streaming": [],
      "#login": [],
      "#captcha": []
    }
  };
}

async function loadContentWithTestSelectors() {
  const fixture = selectorTestElements();
  let loaded = null;
  loaded = loadContent({
    querySelectorAllImpl: function (selector) {
      if (selector === ".ab-test-flash") {
        return loaded.body.children.filter(function (element) { return element.className === "ab-test-flash"; });
      }
      return (fixture.bySelector[selector] || []).slice();
    },
    runtimeMessageImpl: function (message, cb) {
      if (message && message.type === "relay-get-config") {
        cb({
          ok: true,
          serverUrl: "http://127.0.0.1:6767",
          channel: "consumer:chatgpt",
          label: "ChatGPT",
          tabKey: "tab:chatgpt-1",
          selectors: {
            composer: ["#composer"],
            sendButton: ["#send"],
            assistantMessage: [".reply"],
            streamingIndicator: ["#streaming"],
            loginMarker: ["#login"],
            captchaMarker: ["#captcha"]
          },
          autoOn: false,
          conversationId: null
        });
        return;
      }
      if (cb) cb(null);
    }
  });
  loaded.run();
  await flushMicrotasks();
  return loaded;
}

function flashesInBody(loaded) {
  return loaded.body.children.filter(function (element) { return element.className === "ab-test-flash"; });
}

test("v3 content test flashes are capped at three, oldest removed first", async function () {
  const loaded = await loadContentWithTestSelectors();
  const firstResponses = [];
  loaded.messageListeners[0]({ type: "test-selectors" }, {}, function (value) { firstResponses.push(value); });
  await flushMicrotasks();
  assert.equal(firstResponses.length, 1);
  assert.equal(flashesInBody(loaded).length, 3);
  const firstBatch = flashesInBody(loaded).slice();
  const secondResponses = [];
  loaded.messageListeners[0]({ type: "test-selectors" }, {}, function (value) { secondResponses.push(value); });
  await flushMicrotasks();
  assert.equal(secondResponses.length, 1);
  assert.equal(flashesInBody(loaded).length, 3, "a second test keeps at most three flashes in the document");
  for (const overlay of firstBatch) {
    assert.equal(flashesInBody(loaded).includes(overlay), false, "the oldest flashes are pruned first");
  }
  const source = readFileSync(path.join(extensionDir, "content.js"), "utf8");
  assert.ok(source.includes('querySelectorAll(".ab-test-flash")'), "cap counts flashes through the document query");
  assert.ok(source.includes("TEST_FLASH_MAX = 3"), "flash cap is three");
});

test("v3 content test flashes are removed on pagehide and beforeunload", async function () {
  const loaded = await loadContentWithTestSelectors();
  loaded.run();
  assert.equal((loaded.windowListeners.pagehide || []).length, 1, "double load does not double-register pagehide cleanup");
  const responses = [];
  loaded.messageListeners[0]({ type: "test-selectors" }, {}, function (value) { responses.push(value); });
  await flushMicrotasks();
  assert.equal(responses.length, 1);
  assert.equal(flashesInBody(loaded).length, 3);
  const pagehideHandlers = (loaded.windowListeners.pagehide || []).concat(loaded.documentListeners.pagehide || []);
  assert.ok(pagehideHandlers.length >= 1, "a pagehide handler is registered");
  for (const handler of pagehideHandlers) handler();
  assert.equal(flashesInBody(loaded).length, 0, "pagehide removes every test flash");
  const beforeunloadHandlers = (loaded.windowListeners.beforeunload || []).concat(loaded.documentListeners.beforeunload || []);
  assert.ok(beforeunloadHandlers.length >= 1, "a beforeunload handler is registered");
  const source = readFileSync(path.join(extensionDir, "content.js"), "utf8");
  assert.ok(source.includes('addTestFlashCleanupListener("pagehide")'), "content registers pagehide flash cleanup");
  assert.ok(source.includes('addTestFlashCleanupListener("beforeunload")'), "content registers beforeunload flash cleanup");
});

test("v3 background broadcasts radar-tab-closed when a tab is removed", async function () {
  const loaded = loadBackground();
  loaded.listeners.tabRemoved(42);
  assert.ok(
    loaded.runtimeSentMessages.some(function (message) { return message && message.type === "radar-tab-closed" && message.tabId === 42; }),
    "tab removal broadcasts radar-tab-closed with the tab id"
  );
  const backgroundSource = readFileSync(path.join(extensionDir, "background.js"), "utf8");
  assert.ok(backgroundSource.includes('type: "radar-tab-closed"'), "background names the radar close broadcast");
});

test("v3 sidepanel prunes the radar row for a closed tab", async function () {
  const api = loadSidepanel({
    onSendMessage: function (message, cb) {
      if (message && message.type === "panel-radar-tabs") {
        cb({
          ok: true,
          tabs: [
            { tabId: 5, label: "ChatGPT", host: "chatgpt.com", title: "Chat", autoOn: false, tabKey: "tab:chatgpt-1", conversationId: null },
            { tabId: 6, label: "Claude", host: "claude.ai", title: "Chat", autoOn: true, tabKey: "tab:claude-1", conversationId: "9" }
          ]
        });
        return;
      }
      if (cb) cb(null);
    }
  });
  api.elements.radarList = stubElement("ul");
  api.elements.radarEmpty = stubElement("p");
  api.elements.radarEmpty.hidden = true;
  api.elements.radarFeedback = stubElement("p");
  await api.loadRadarTabs();
  assert.equal(api.elements.radarList.children.length, 2);
  assert.equal(api.elements.radarList.children[0].dataset.tabId, "5", "radar rows carry their tab id");
  assert.equal(api.removeRadarTabRow(999), false, "an unknown closed tab prunes nothing");
  assert.equal(api.elements.radarList.children.length, 2);
  assert.equal(api.removeRadarTabRow(5), true, "the closed tab row is removed");
  assert.equal(api.elements.radarList.children.length, 1);
  assert.equal(api.elements.radarList.children[0].dataset.tabId, "6");
  const ids = [
    "settingsForm", "serverUrlInput", "tokenInput", "settingsFeedback", "checkConnectionButton",
    "connectionStatus", "conversationSelect", "autoToggle", "turnCounter", "relayMessage",
    "stopButton", "statusLine", "tabChip", "tabLabelInput", "saveLabelButton", "cooldownInput",
    "killAllButton", "pairButton", "pairSection", "pairCodeInput", "pairSubmitButton", "pairFeedback",
    "pairTabsPanel", "refreshTabsButton", "openTabsList", "openTabsEmpty", "pairTabsFeedback",
    "testTabButton", "testTabResult", "teachButton", "teachResult"
  ];
  for (const id of ids) api.elements[id] = stubElement("div");
  api.elements.conversationSelect = stubElement("select");
  api.elements.autoToggle = stubElement("input");
  api.bindEvents();
  assert.equal(api.__runtimeListeners.length, 1, "sidepanel registers one runtime listener");
  api.__runtimeListeners[0]({ type: "radar-tab-closed", tabId: 6 });
  assert.equal(api.elements.radarList.children.length, 0, "the broadcast removes the stale row even for another tab");
  assert.equal(api.elements.radarEmpty.hidden, false, "the empty note returns when the last row is pruned");
  const source = readFileSync(path.join(extensionDir, "sidepanel.js"), "utf8");
  assert.ok(source.indexOf('"radar-tab-closed"') < source.indexOf("message.tabId !== state.tabId"), "radar close handling runs before the own-tab guard");
});

test("v3 restore clears autoOn when aborted after inject", async function () {
  let loaded;
  loaded = loadBackground({
    sessionData: {
      relayStates: {
        "5": { autoOn: true, conversationId: "9", cursor: 0, autoStartedAt: 1, tabKey: "tab:chatgpt-1", label: "ChatGPT" }
      }
    },
    tabMessageImpl: function (tabId, message) {
      if (message && message.type === "relay-ping") {
        return { lastError: { message: "Receiving end does not exist" } };
      }
      return { response: { ok: true } };
    },
    injectImpl: async function () {
      loaded.api.deletePersistedRelayState(5);
    }
  });
  await loaded.api.restoreRelayStates();
  assert.equal(loaded.injections.length, 1);
  assert.equal(loaded.api.stateFor(5).autoOn, false, "an aborted post-inject restore does not leave relay on");
  assert.equal(loaded.fetchCalls.filter(function (call) { return call.url.includes("/api/tabs/register"); }).length, 0);
});

test("S9 panel sender must be the sidepanel page itself", async function () {
  const loaded = loadBackground();
  const sidepanelSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/sidepanel.html" };
  const popupSender = { id: "test-extension-id", url: "chrome-extension://test-extension-id/popup.html" };
  const urlLessSender = { id: "test-extension-id" };
  const otherExtensionSender = { id: "test-extension-id", url: "chrome-extension://some-other-extension/sidepanel.html" };
  assert.equal(loaded.api.isOwnExtensionPage(sidepanelSender), true);
  assert.equal(loaded.api.isOwnExtensionPage(popupSender), false, "another extension page is not the panel");
  assert.equal(loaded.api.isOwnExtensionPage(urlLessSender), false, "a sender with no page url is not the panel");
  assert.equal(loaded.api.isOwnExtensionPage(otherExtensionSender), false, "the sidepanel path on another extension is not the panel");
  const responses = [];
  loaded.listeners.message({ type: "panel-kill-all" }, popupSender, function (value) { responses.push(value); });
  assert.equal(responses.length, 1);
  assert.equal(responses[0].ok, false);
});
