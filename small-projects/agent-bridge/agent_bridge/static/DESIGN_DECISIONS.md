# Agent Bridge GUI design decisions

Status: draft without direction supplied. Dials: ENERGY 1 / RHYTHM 1 / MOTION 1.
Footer line in the GUI: "Interface draft without direction supplied; production styling pending your direction."

## Decisions, one line each

- Reading: local operations page for people and coding agents sharing one machine, with the conversation thread as the single focal point, because reading and replying in a thread is the central job.
- Layout: conversation list beside the thread on wide screens, stacked on narrow screens, because the list is navigation for the thread and must not compete with it.
- Sections below the thread: agents, pending responses, tasks, approvals, project context, and extension setup as separate ruled panels, because each panel is a distinct job and separation keeps decisions readable.
- No stat cards and no dashboard shell: every number shown comes from an API response in place, because invented or decorative counts would mislead.
- Palette: system neutrals (near white surface, ink text, grey rules) because this is a local tool that should stay quiet behind the content.
- Accent: one deep teal, used only for primary actions, the selected conversation, links, focus, approval success, and a real online state, because a single restrained accent marks action and state without becoming decoration.
- Error colour: a dark red used only for error text and borders, always paired with a written cause and next action, because errors must be recognisable without relying on colour alone.
- Typography: plain system font stack because no fonts are downloaded, the stack matches the local operating system, and system fonts stay readable at small sizes for a local tool.
- Type sizes: one body size with a larger panel heading and title, because hierarchy comes from the thread and panel titles, not from display type.
- Spacing: one spacing rhythm throughout (RHYTHM 1), because uniform spacing is a deliberate calm choice and keeps many small forms scannable.
- Motion: hover and active state changes only (MOTION 1), because a polling operations page must not move content under the reader.
- Radius: small 4px corners on controls and 6px on panels, because a consistent small radius separates controls from panels without turning everything into pills.
- Borders instead of shadows, gradients, glass, or glow: rules separate panels clearly on a flat page, because elevation effects would add noise to a dense local tool.
- Buttons: rectangular, at least 44px tall, with specific labels such as "Send message", "Create task", and "Approve request", because tap targets must be reliable and labels must say what will happen.
- Status states: every data view shows loading, empty, and error text with a cause and a next action, because a blank or failed view must tell the user what happened and what to do next.
- Online and offline: shown with a small dot plus the words Online or Offline from the server response, because state must not rely on colour alone and must never be guessed by the page.
- No modals: all forms and results stay inline in their panels, because polling can change approvals and messages while a modal is open, and inline keeps the cause next to the action.
- Focus: a 3px teal outline on every focused control, because keyboard users must always see where focus is.
- Audience note: light theme only in this draft, because no direction was supplied and a light neutral page is the readable default for a local tool; production styling is pending direction.
- Responsive: panels and the conversation layout stack at breakpoints where columns would stop being readable, with controls full width on phones, because content must reflow instead of squeezing or scrolling sideways.
- Extension: the companion reads and sends inside the four chat sites only when the user turns auto-relay on for that tab, because the user asked for a real hands-off relay with safety breakers instead of permanent manual copy and paste.
- Icons: no decorative icons, because labels carry the meaning and a generic icon set would add a recognisable default look with no information.
- Copy: plain specific labels and sentences, because copy must describe the real action and state, and manager review of wording comes after this build without changing the visuals for copy fixes.
- Tab split into Chats, Waiting on You, Connections, and Tasks and Notes: one job per tab keeps the focal thread free of setup and operations clutter, and only the active tab re-renders on the refresh cycle so polling never rebuilds panels the user is not looking at.
- Waiting badge rule: the badge shows pending approvals plus pending relay messages, hidden at zero and unavailable when either source fails to load, with the same total always present in the tab aria-label as items waiting, because the count must stay truthful across both queues.
- Relay messages sit above approvals in Waiting on You: targeted session messages are waiting on a live conversation, so they surface before outbound sends that can wait their turn below.
- Rotate token confirm pattern: first click arms the button as "Click again to rotate" for 5 seconds and only the second click rotates, because rotation replaces the live token and a single stray click or a modal would be the wrong weight of protection for that consequence.
- Official API form placement in Connections rather than Chats: it is a channel and approval action rather than part of reading or replying in a thread, so keeping it out of the Chats tab protects the focal thread and groups it with the other connection setup.
- Remote MCP settings placement under the Gemini Developer Mode heading in Connections: remote access is connection setup for a specific provider surface, so it belongs with agents, token, and API settings rather than with chat work or waiting decisions.
- Cloudflared command shown in page next to the tunnel host field: the user has to run that command on this machine and bring the printed hostname back to this exact field, so putting the instruction at the point of need prevents a docs hunt and keeps the GUI port confusion out of the step.
- Automatic tunnel start placed above the tunnel host field: the button writes that field, so the result appears directly beneath the control that caused it and manual entry still reads as the second path for the same value.
- Dark-first workspace (deep slate page, panel cards, one teal accent): a chat tool used in long sessions needs low glare and one unmistakable action color, so everything except primary actions and focus stays slate.
- Chats as sidebar plus stage: the conversation list is the navigation, so it stays fixed width with status dots while the thread owns the remaining space and the composer stays pinned.
- Sender pills and right-aligned own messages: who said what must scan in under a second, so identity is a colored label on every bubble instead of small grey metadata text.
- Status dots: green Auto ON, amber Paused, grey Idle, because the eye reads color before words and the limit state is the one that needs attention.
- Pause banner inside the chat stage with Continue and Stop: the turn limit happens in this conversation, so the recovery action sits where the conversation stopped instead of in another tab.
- Plain-English renaming (Gemini connection, Waiting for your OK, Auto-Talk): the person using the page never needs protocol words, so technical names stay out of every visible label.
- Header status pills (Server, Tunnel, Connected tabs/agents): connection health is needed on every tab, so it lives in the header instead of behind the Connections tab.
- Mobile collapse: sidebar becomes a horizontal strip above the stage under 900px, because chat reading order matters more than the list when width runs out.
- Pair picker in New conversation: the pair is chosen when a chat is created, so the two tab pickers sit inside that form instead of in a separate setup step.
- Tab labels instead of raw tab codes: people read names like Claude 1 at a glance, so a friendly name is shown wherever a raw tab code would otherwise appear.
