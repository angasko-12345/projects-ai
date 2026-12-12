# Automatic relay inside chat tabs

This page explains how the content script works in ChatGPT, Claude, AI Studio, and Gemini tabs. It is the only part of the extension that reads or clicks inside a chat page. It runs only where you turn on auto-relay in the side panel.

## What the content script may touch

- It reads the assistant reply text only.
- It sets the text of the chat message box and presses the site's own Send button.
- It never reads passwords, sign-in forms, cookies, tokens, or any other page input.
- It never hides, clicks, solves, or works around a sign-in prompt or a CAPTCHA check.

## State machine

1. `idle`: auto-relay is off for this tab. Nothing is read, polled, sent, or reported.
2. `arming`: auto-relay was just switched on. The script checks for a sign-in prompt and a CAPTCHA check, checks that the message box, the Send button, and the reply area exist, records the current reply text hash, and sets the message cursor to the newest existing bridge message. Older messages are ignored.
3. `running`: the script watches the page for reply changes and polls the bridge every 5 seconds for messages for this chat site.
4. `stopped`: the script found a safety condition, or the bridge said auto-relay is off or paused. It turns auto off for the tab, clears its timers, posts one stop message to the background, and touches nothing else until you turn auto-relay on again.

The background logs the reason, shows a notification, and sets a red `!` badge on the tab. Turning auto-relay on again clears the badge.

## Reporting a finished reply

- A page change starts a 1200 ms debounce timer. More changes restart the timer, so typing and streaming do not cause a report.
- After the timer, the script takes the last assistant reply and hashes its text.
- A reply counts as finished only when the text is not empty, the hash differs from the last reported hash, and no stop button (streaming indicator) is visible on two checks 1500 ms apart.
- The reply is posted once to the selected conversation with the chat site name as the sender, for example `ChatGPT`.
- If the report fails, the hash is not advanced, so the next page change retries it.

## Sending a bridge message

1. Poll `POST /api/messages/poll` every 5000 ms while auto-relay is on.
2. Skip messages sent by this chat site or by `user`, messages in another conversation, messages older than the moment auto-relay was switched on, and messages already handled.
3. Enforce a hard minimum of 5000 ms between two sends. A message held back by the cooldown is retried on the next poll instead of being dropped.
4. Before filling the box, fetch `GET /api/conversations/{id}`. Stop without sending unless `auto_relay` and `auto_send` are both true and `auto_state` is not `paused`; `auto_send` is true only when `AGENT_BRIDGE_BROWSER_AUTO_SEND=1` in the server environment. The content script also refuses any inject message without `autoSend: true`. A paused loop is notified and turned off locally.
5. Fill the message box: for a text area, set the value and fire an input event; for an editable box, focus it and insert the text, with a plain text fallback. Then click the first enabled Send button candidate.

## Turn limit and pause

The turn limit is owned by the bridge. Before every send the script reads the conversation and stops at once when the bridge reports `auto_state` equal to `paused`. That covers the maximum turn limit and any manual pause. To resume, clear the pause in Agent Bridge, then turn auto-relay on again in the side panel.

## Stopping conditions

Auto-relay stops immediately, with no retry, when any of these is true:

- A visible sign-in prompt matches `loginMarker`.
- A visible CAPTCHA check matches `captchaMarker`.
- The message box or the Send button cannot be found.
- No reply area is found for 45 seconds after auto-relay is switched on.
- The bridge reports auto-relay off, a paused loop, or a missing conversation.

## Editing selectors.json

All page selectors live in `selectors.json` next to this file. None are hardcoded in the scripts.

1. Open `extension/selectors.json` in a text editor.
2. Find the site by hostname, for example `chatgpt.com`.
3. Each field holds a list of CSS candidates. The extension tries them in order and uses the first one that matches: `assistantMessage`, `composer`, `sendButton`, `streamingIndicator`, `loginMarker`, `captchaMarker`.
4. Put the candidate you trust most at the top. Keep two or three fallbacks.
5. Save the file, then open `chrome://extensions` and press Reload for this extension. Reload the chat tab too, so the content script starts with the new file.
6. If a list is empty or missing, auto-relay stops for that site instead of guessing.

The `_comment` key at the top of the file is documentation. It is not a selector.
