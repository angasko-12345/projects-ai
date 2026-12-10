// HTTP client, live-events client, and clipboard copy helper.
// No application state is imported here. The live-events client forwards
// parsed payloads to a caller supplied onEvent handler and reports
// connection status strings ("connecting", "error") to onStatus.

import { setFeedback } from "./dom.mjs";

export async function parseJson(response) {
  const text = await response.text();
  if (!text) return {};
  try {
    return JSON.parse(text);
  } catch {
    return { error: "Server returned a response that was not valid JSON." };
  }
}

function defaultTimeoutMs(path, settings) {
  if (settings.timeoutMs !== undefined) return settings.timeoutMs;
  const target = String(path || "");
  if (target.includes("/api/remote/tunnel/start") || target.includes("/api/remote/tunnel/stop")) {
    return 90000;
  }
  return 20000;
}

export async function api(path, options) {
  const settings = options || {};
  const timeoutMs = defaultTimeoutMs(path, settings);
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

export async function copyText(text, feedbackNode, successText, fallbackField) {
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

let liveEventSource = null;
let liveReconnectTimer = null;
let liveRetryDelayMs = 1000;
let liveHandlers = null;

function scheduleLiveReconnect() {
  if (liveReconnectTimer) return;
  const delay = liveRetryDelayMs;
  liveRetryDelayMs = Math.min(30000, Math.max(1000, liveRetryDelayMs * 2));
  liveReconnectTimer = setTimeout(function () {
    liveReconnectTimer = null;
    connectLiveEvents(liveHandlers || undefined);
  }, delay);
}

export function connectLiveEvents(options) {
  if (options && (typeof options === "object")) {
    liveHandlers = options;
  }
  const onEvent = liveHandlers && typeof liveHandlers.onEvent === "function" ? liveHandlers.onEvent : null;
  const onStatus = liveHandlers && typeof liveHandlers.onStatus === "function" ? liveHandlers.onStatus : null;
  if (typeof EventSource === "undefined") return null;
  if (liveEventSource) return liveEventSource;
  if (onStatus) onStatus("connecting");
  let source;
  try {
    source = new EventSource("/api/events");
  } catch {
    if (onStatus) onStatus("error");
    scheduleLiveReconnect();
    return null;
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
    if (onEvent) onEvent(payload);
  });
  source.addEventListener("error", function () {
    try { source.close(); } catch { /* already closed */ }
    if (liveEventSource === source) liveEventSource = null;
    if (onStatus) onStatus("error");
    scheduleLiveReconnect();
  });
  return source;
}

export function disconnectLiveEvents() {
  if (liveReconnectTimer) {
    clearTimeout(liveReconnectTimer);
    liveReconnectTimer = null;
  }
  if (liveEventSource) {
    try { liveEventSource.close(); } catch { /* already closed */ }
    liveEventSource = null;
  }
  liveRetryDelayMs = 1000;
}

export function createLiveEventsClient(options) {
  return {
    connect: function () { return connectLiveEvents(options); },
    disconnect: disconnectLiveEvents,
    close: disconnectLiveEvents
  };
}

// Alias matching the createEventSource client naming in the task brief.
export const createEventSourceClient = createLiveEventsClient;
