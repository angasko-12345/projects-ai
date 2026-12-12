// Agent Bridge remote settings component.
// Owns: remote settings, tunnel controls and status, bridge token and pairing.
// Split out of connections.js with no behavior change; connections.js calls
// initRemoteSettings from initConnections and re-exports these names.
// ES module. Talks only to the locked lib contract plus window registries.
import { api, copyText } from "../lib/api.mjs";
import { nextLoaderSeq, loaderIsCurrent } from "../lib/state.mjs";
import {
  setNote, setFeedback, setDot
} from "../lib/dom.mjs";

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
  const renderRadarFn = ab("renderRadar");
  if (renderRadarFn) renderRadarFn();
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
    const search = (typeof window !== "undefined" && window.location && window.location.search) || "";
    const code = new URLSearchParams(search).get("bootstrap");
    if (code) {
      await fetch("/api/session-bootstrap", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: code })
      });
      return;
    }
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

export function initRemoteSettings(els, deps) {
  const options = deps || {};
  ctx = {
    els: els || {},
    deps: options.deps || options,
    store: options.store || (options.deps && options.deps.store) || null,
    state: options.state || (options.deps && options.deps.state) || null
  };
  if (options.store && options.store.state && !ctx.state) ctx.state = options.store.state;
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
  const apiObj = {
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
    resetRotateButton: resetRotateButton
  };
  register(apiObj);
  return apiObj;
}

export {
  isValidTunnelHost, tunnelMcpUrl, updateTunnelPill,
  renderRemoteSettings, loadRemoteSettings, saveRemoteSettings,
  renderTunnelStatus, loadTunnelStatus, startTunnel, stopTunnel,
  loadToken, armPairing, rotateToken, resetRotateButton
};
