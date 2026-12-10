"use strict";

const SITE_CHANNELS = {
  "chatgpt.com": { channel: "consumer:chatgpt", label: "ChatGPT", sitekey: "chatgpt" },
  "claude.ai": { channel: "consumer:claude", label: "Claude", sitekey: "claude" },
  "aistudio.google.com": { channel: "consumer:aistudio", label: "AI Studio", sitekey: "aistudio" },
  "gemini.google.com": { channel: "consumer:gemini", label: "Gemini", sitekey: "gemini" },
  "grok.com": { channel: "consumer:grok", label: "Grok", sitekey: "grok" },
  "perplexity.ai": { channel: "consumer:perplexity", label: "Perplexity", sitekey: "perplexity" },
  "chat.deepseek.com": { channel: "consumer:deepseek", label: "DeepSeek", sitekey: "deepseek" },
  "chat.mistral.ai": { channel: "consumer:mistral", label: "Mistral", sitekey: "mistral" },
  "copilot.microsoft.com": { channel: "consumer:copilot", label: "Copilot", sitekey: "copilot" },
  "qwen.ai": { channel: "consumer:qwen", label: "Qwen", sitekey: "qwen" },
  "huggingface.co": { channel: "consumer:huggingchat", label: "HuggingChat", sitekey: "huggingchat" }
};

const HOST_CHANNELS = Object.keys(SITE_CHANNELS).map(function (domain) {
  const entry = SITE_CHANNELS[domain];
  return [domain, entry.channel, entry.label];
});
