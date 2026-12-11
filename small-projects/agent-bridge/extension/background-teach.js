"use strict";

// Teach and test handlers split out of background-relay.js with no
// behavior change. Loaded by background.js via importScripts after
// background-relay.js (which defines apiRequest, broadcast, pushState,
// ensureContentScript, sendToTabWithAck and siteForSenderTab) and
// before background.js itself. Function declarations stay global.

async function handlePanelTestTab(tabId) {
  const key = Number(tabId);
  if (!Number.isFinite(key)) {
    return { ok: false, error: "Open a supported chat tab first, then select Test this tab again." };
  }
  const ensured = await ensureContentScript(key, 5000);
  if (!ensured.ok) {
    return { ok: false, error: "This tab did not answer. Reload this chat tab, then try Test this tab again. Nothing was sent." };
  }
  const result = await sendToTabWithAck(key, { type: "test-selectors" }, 5000);
  if (!result || result.noReceiver) {
    return { ok: false, error: "This tab did not answer. Reload this chat tab, then try Test this tab again. Nothing was sent." };
  }
  return result;
}

async function handlePanelTeachStart(tabId) {
  const key = Number(tabId);
  if (!Number.isFinite(key)) {
    return { ok: false, error: "Open a supported chat tab first, then select Click-to-Teach again." };
  }
  const ensured = await ensureContentScript(key, 5000);
  if (!ensured.ok) {
    return { ok: false, error: "Click-to-Teach could not start in this tab. Reload this chat tab, then try again." };
  }
  const result = await sendToTabWithAck(key, { type: "teach-start" }, 5000);
  if (!result || result.noReceiver) {
    return { ok: false, error: "Click-to-Teach could not start in this tab. Reload this chat tab, then try again." };
  }
  return result;
}

function cleanTaughtSelectors(raw) {
  const source = raw && typeof raw === "object" ? raw : {};
  const cleaned = {};
  for (const field of ["composer", "sendButton", "assistantMessage"]) {
    const list = Array.isArray(source[field]) ? source[field] : [];
    const seen = new Set();
    const values = [];
    for (const entry of list) {
      const text = String(entry || "").trim();
      if (!text || seen.has(text)) continue;
      seen.add(text);
      values.push(text);
      if (values.length >= 2) break;
    }
    cleaned[field] = values;
  }
  return cleaned;
}

async function handleTeachDone(message, sender) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  // Save selectors only for the site this tab is actually on.
  const site = siteForSenderTab(sender);
  const hostKey = site ? site.key : "";
  const selectors = cleanTaughtSelectors(message && message.selectors);
  if (!hostKey || !selectors.composer.length || !selectors.sendButton.length || !selectors.assistantMessage.length) {
    broadcast({ type: "teach-failed", tabId: tabId, host: hostKey });
    return { ok: false, error: "Those clicks could not be saved. Try Click-to-Teach again." };
  }
  const response = await apiRequest("/api/sites/" + encodeURIComponent(hostKey) + "/profile", "POST", { selectors: selectors });
  if (!response.ok) {
    broadcast({ type: "teach-failed", tabId: tabId, host: hostKey });
    const detail = response.error ? " " + response.error : "";
    return { ok: false, error: "Those clicks could not be saved. Check the server in Settings, then try Click-to-Teach again." + detail };
  }
  broadcast({ type: "teach-saved", tabId: tabId, host: hostKey });
  if (tabId !== null && tabId !== undefined) {
    pushState(tabId, site, { fromTeachRefresh: true });
  }
  return { ok: true, host: hostKey };
}

function handleTeachCancelled(message, sender) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  const site = siteForSenderTab(sender);
  const hostname = String((message && message.hostname) || senderTabHostname(sender)).toLowerCase();
  const hostKey = site ? site.key : hostname;
  broadcast({ type: "teach-cancelled", tabId: tabId, host: hostKey });
  return { ok: true };
}
