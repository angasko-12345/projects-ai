// Safe Markdown renderer built only from DOM nodes and text nodes.
// Input text is never parsed as markup: every character that is not part
// of a recognised Markdown marker becomes a plain text node. Links are
// limited to http, https, and mailto URLs. Code blocks get a header bar
// with the language label as text and a Copy button; the button calls
// the caller supplied onCopy callback with the code text and the button.

const SAFE_LINK_PROTOCOLS = ["http:", "https:", "mailto:"];

function textNode(text) {
  return document.createTextNode(String(text));
}

function element(tag, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  return node;
}

function appendText(parent, text) {
  if (text) parent.appendChild(textNode(text));
}

function safeLinkUrl(rawUrl) {
  const url = String(rawUrl || "").trim();
  if (!url) return null;
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (!SAFE_LINK_PROTOCOLS.includes(parsed.protocol)) return null;
  return parsed.href;
}

function parseInlineInto(parent, text, depth) {
  const flags = { boldDead: false, italicDead: false, codeDead: false };
  const limit = depth > 20 ? true : false;
  let index = 0;
  let plainStart = 0;
  function flushPlain(end) {
    if (end > plainStart) appendText(parent, text.slice(plainStart, end));
  }
  while (index < text.length) {
    if (limit) {
      index += 1;
      continue;
    }
    const ch = text[index];
    if (ch === "`") {
      if (flags.codeDead) {
        index += 1;
        continue;
      }
      const close = text.indexOf("`", index + 1);
      if (close === -1) {
        flags.codeDead = true;
        index += 1;
        continue;
      }
      flushPlain(index);
      const code = element("code", "md-inline-code");
      appendText(code, text.slice(index + 1, close));
      parent.appendChild(code);
      index = close + 1;
      plainStart = index;
      continue;
    }
    if (ch === "*" && text[index + 1] === "*") {
      if (flags.boldDead) {
        index += 2;
        continue;
      }
      const close = text.indexOf("**", index + 2);
      if (close === -1) {
        flags.boldDead = true;
        index += 2;
        continue;
      }
      flushPlain(index);
      const strong = element("strong", "md-bold");
      parseInlineInto(strong, text.slice(index + 2, close), depth + 1);
      parent.appendChild(strong);
      index = close + 2;
      plainStart = index;
      continue;
    }
    if (ch === "*") {
      if (flags.italicDead) {
        index += 1;
        continue;
      }
      const close = text.indexOf("*", index + 1);
      if (close === -1) {
        flags.italicDead = true;
        index += 1;
        continue;
      }
      flushPlain(index);
      const emphasis = element("em", "md-italic");
      parseInlineInto(emphasis, text.slice(index + 1, close), depth + 1);
      parent.appendChild(emphasis);
      index = close + 1;
      plainStart = index;
      continue;
    }
    if (ch === "[") {
      const labelEnd = text.indexOf("](", index + 1);
      if (labelEnd === -1) {
        index += 1;
        continue;
      }
      const urlEnd = text.indexOf(")", labelEnd + 2);
      if (urlEnd === -1) {
        index += 1;
        continue;
      }
      const rawUrl = text.slice(labelEnd + 2, urlEnd).trim();
      const safeUrl = safeLinkUrl(rawUrl);
      flushPlain(index);
      if (safeUrl) {
        const anchor = element("a", "md-link");
        anchor.href = safeUrl;
        if (typeof anchor.setAttribute === "function") {
          anchor.setAttribute("href", safeUrl);
          anchor.setAttribute("rel", "noopener noreferrer");
        }
        parseInlineInto(anchor, text.slice(index + 1, labelEnd), depth + 1);
        parent.appendChild(anchor);
      } else {
        parseInlineInto(parent, text.slice(index + 1, labelEnd), depth + 1);
      }
      index = urlEnd + 1;
      plainStart = index;
      continue;
    }
    index += 1;
  }
  flushPlain(text.length);
}

export function renderMarkdown(text, options) {
  const settings = options || {};
  const onCopy = typeof settings.onCopy === "function" ? settings.onCopy : null;
  const fragment = document.createDocumentFragment();
  const source = String(text === undefined || text === null ? "" : text).replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const lines = source.split("\n");
  let index = 0;

  function appendInline(parent, value) {
    parseInlineInto(parent, value, 0);
  }

  function isBlank(line) {
    return line.trim() === "";
  }

  function fenceLanguage(line) {
    const trimmed = line.trim();
    if (!trimmed.startsWith("```")) return null;
    const rest = trimmed.slice(3).trim();
    return rest ? rest.split(/\s+/)[0] : "";
  }

  function startsBlock(line) {
    if (fenceLanguage(line) !== null) return true;
    if (/^#{1,3}\s+/.test(line)) return true;
    if (/^\s*>\s?/.test(line)) return true;
    if (/^\s*[-*+]\s+/.test(line)) return true;
    if (/^\s*\d+[.)]\s+/.test(line)) return true;
    return false;
  }

  while (index < lines.length) {
    const line = lines[index];

    if (isBlank(line)) {
      index += 1;
      continue;
    }

    const language = fenceLanguage(line);
    if (language !== null) {
      index += 1;
      const codeLines = [];
      while (index < lines.length && fenceLanguage(lines[index]) === null) {
        codeLines.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      const codeText = codeLines.join("\n");
      const block = element("div", "md-codeblock");
      const header = element("div", "md-codeblock-header");
      const label = element("span", "md-codeblock-lang");
      appendText(label, language);
      header.appendChild(label);
      const button = element("button", "md-copy-button button secondary small");
      button.type = "button";
      appendText(button, "Copy");
      if (onCopy) {
        button.addEventListener("click", function () {
          onCopy(codeText, button);
        });
      }
      header.appendChild(button);
      block.appendChild(header);
      const pre = element("pre", "md-codeblock-pre");
      const code = element("code", "md-codeblock-code");
      appendText(code, codeText);
      pre.appendChild(code);
      block.appendChild(pre);
      fragment.appendChild(block);
      continue;
    }

    const heading = line.match(/^(#{1,3})\s+(.*)$/);
    if (heading) {
      const node = element("h" + heading[1].length, "md-heading");
      appendInline(node, heading[2]);
      fragment.appendChild(node);
      index += 1;
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      const quote = element("blockquote", "md-blockquote");
      let paragraphLines = [];
      function flushQuoteParagraph() {
        if (!paragraphLines.length) return;
        const para = element("p", "md-paragraph");
        appendInline(para, paragraphLines.join("\n"));
        quote.appendChild(para);
        paragraphLines = [];
      }
      while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
        const stripped = lines[index].replace(/^\s*>\s?/, "");
        if (isBlank(stripped)) {
          flushQuoteParagraph();
        } else {
          paragraphLines.push(stripped);
        }
        index += 1;
      }
      flushQuoteParagraph();
      fragment.appendChild(quote);
      continue;
    }

    const unordered = line.match(/^\s*[-*+]\s+(.*)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (unordered || ordered) {
      const isOrdered = Boolean(ordered && !unordered);
      const list = element(isOrdered ? "ol" : "ul", isOrdered ? "md-ordered-list" : "md-unordered-list");
      while (index < lines.length) {
        const current = lines[index];
        const itemMatch = isOrdered ? current.match(/^\s*\d+[.)]\s+(.*)$/) : current.match(/^\s*[-*+]\s+(.*)$/);
        if (!itemMatch) break;
        const item = element("li", "md-list-item");
        appendInline(item, itemMatch[1]);
        list.appendChild(item);
        index += 1;
      }
      fragment.appendChild(list);
      continue;
    }

    const paragraphLines = [line];
    index += 1;
    while (index < lines.length && !isBlank(lines[index]) && !startsBlock(lines[index])) {
      paragraphLines.push(lines[index]);
      index += 1;
    }
    const paragraph = element("p", "md-paragraph");
    appendInline(paragraph, paragraphLines.join("\n"));
    fragment.appendChild(paragraph);
  }

  return fragment;
}
