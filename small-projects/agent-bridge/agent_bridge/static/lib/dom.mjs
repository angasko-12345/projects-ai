// Small DOM helpers plus the channel and participant labelling helpers.
// Everything here builds nodes with textContent or text nodes only.
// The elements registry and the identity reader live here so helpers that
// render into the page (participant pills, sender labels) can reach the
// current agents list and the identity field without a circular import
// back into the app entry. The app entry imports and populates elements.

import { state } from "./state.mjs";

export const elements = {};

export const CHANNELS = [
  "shared",
  "consumer:chatgpt",
  "consumer:claude",
  "consumer:gemini",
  "consumer:aistudio",
  "api:openai",
  "api:anthropic",
  "api:gemini"
];

export const CHANNEL_LABELS = {
  "shared": "Shared",
  "consumer:chatgpt": "ChatGPT page",
  "consumer:claude": "Claude page",
  "consumer:gemini": "Gemini page",
  "consumer:aistudio": "AI Studio page",
  "consumer:grok": "Grok page",
  "consumer:perplexity": "Perplexity page",
  "consumer:deepseek": "DeepSeek page",
  "consumer:mistral": "Mistral page",
  "consumer:copilot": "Copilot page",
  "consumer:qwen": "Qwen page",
  "consumer:huggingchat": "HuggingChat page",
  "api:openai": "OpenAI",
  "api:anthropic": "Anthropic",
  "api:gemini": "Gemini"
};

export function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

export function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

export function identity() {
  const value = elements.identityInput.value.trim();
  return value || "user";
}

export function idValue(value) {
  if (value === "") return value;
  if (/^\d+$/.test(String(value))) return Number(value);
  return value;
}

export function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString();
}

export function setNote(node, text, isError) {
  node.textContent = text;
  node.classList.toggle("is-error", Boolean(isError));
  node.hidden = !text;
}

export function setFeedback(node, text, kind) {
  node.textContent = text || "";
  node.classList.remove("is-success");
  node.classList.remove("is-error");
  node.classList.remove("is-approval");
  if (kind) node.classList.add(kind);
}

export function showFeedback(node, text, kind) {
  if (node) node.hidden = false;
  setFeedback(node, text, kind);
}

export function rebuildSelect(select, options, keepValue) {
  if (!select) return;
  if (typeof document !== "undefined" && document.activeElement === select) return;
  const previous = keepValue ? select.value : "";
  clearNode(select);
  for (const option of options) {
    const node = make("option", "", option.label);
    node.value = String(option.value);
    select.appendChild(node);
  }
  if (previous && Array.from(select.options).some(function (item) { return item.value === previous; })) {
    select.value = previous;
  }
}

export function friendlyChannel(channel) {
  const key = String(channel || "");
  return CHANNEL_LABELS[key] || key;
}

export function buildAgentLabelMap() {
  const labels = new Map();
  const agents = Array.isArray(state.agents) ? state.agents : [];
  for (const agent of agents) {
    const label = agent.display_label ? String(agent.display_label) : (agent.name ? String(agent.name) : "");
    const tabId = agent.participant_id ? String(agent.participant_id) : "";
    if (tabId && label && !labels.has(tabId)) labels.set(tabId, label);
    if (agent.name && label && !labels.has(String(agent.name))) labels.set(String(agent.name), label);
  }
  return labels;
}

export function friendlySender(name, labelMap) {
  const raw = String(name || "").trim();
  if (!raw) return "Unknown sender";
  if (raw === "user" || raw === identity()) return "You";
  const labelsByTab = labelMap instanceof Map ? labelMap : buildAgentLabelMap();
  if (labelsByTab.has(raw)) return labelsByTab.get(raw);
  const labeled = {
    "consumer:chatgpt": "ChatGPT",
    "consumer:claude": "Claude",
    "consumer:gemini": "Gemini",
    "consumer:aistudio": "AI Studio",
    "api:openai": "OpenAI",
    "api:anthropic": "Anthropic",
    "api:gemini": "Gemini"
  };
  return labeled[raw] || raw;
}

export function participantLabel(participant, labelMap) {
  if (!participant) return "";
  if (typeof participant === "string") {
    const fromMap = labelMap instanceof Map && labelMap.has(participant) ? labelMap.get(participant) : "";
    return fromMap || participant;
  }
  if (participant.display_label) return String(participant.display_label);
  const tabId = participant.participant_id ? String(participant.participant_id) : "";
  if (tabId && labelMap instanceof Map && labelMap.has(tabId)) return labelMap.get(tabId);
  if (participant.name) return String(participant.name);
  if (participant.kind === "coding" || participant.kind === "api") return "Helper";
  if (participant.kind === "browser") return "Chat tab";
  return "";
}

export function conversationPairText(conversation, labelMap) {
  if (!conversation || !Array.isArray(conversation.participants) || conversation.participants.length !== 2) return "";
  const first = participantLabel(conversation.participants[0], labelMap);
  const second = participantLabel(conversation.participants[1], labelMap);
  if (!first || !second) return "";
  return first + " <-> " + second;
}

export function renderParticipantPills(conversation, fallbackLabels, labelMap) {
  if (!elements.participantList) return;
  const labelsByTab = labelMap instanceof Map ? labelMap : buildAgentLabelMap();
  let labels = [];
  if (conversation && Array.isArray(conversation.participants) && conversation.participants.length) {
    labels = conversation.participants.map(function (entry) {
      return participantLabel(entry, labelsByTab);
    });
  } else if (Array.isArray(fallbackLabels) && fallbackLabels.length) {
    labels = fallbackLabels.slice();
  }
  const seen = new Set();
  const unique = [];
  for (const label of labels) {
    const text = String(label || "");
    if (!text || seen.has(text)) continue;
    seen.add(text);
    unique.push(text);
  }
  clearNode(elements.participantList);
  for (const text of unique) {
    elements.participantList.appendChild(make("span", "participant", text));
  }
  elements.participantList.hidden = unique.length === 0;
}

export function setDot(node, kind) {
  if (!node) return;
  node.className = "dot dot-" + kind;
}
