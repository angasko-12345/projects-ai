# R-AGI identity

What R-AGI is, how it talks, and why it looks the way it does. `DESIGN_SYSTEM.md`
is the implementation manual; this file is the intent behind it.

## One sentence

R-AGI (Real AGI) is a local-first intelligence system designed to understand,
reason, learn from structured knowledge, solve complex problems, conduct
research, simulate scenarios, and autonomously execute verified tasks without
relying on or utilizing LLMs directly.

Everything below follows from that sentence. It is not a chatbot wrapper, not a
model front end, and not a demo of a personality. It is an instrument: rules,
curated knowledge, relational reasoning, documents, code analysis and local
diagnostics, all computed on this machine.

## Posture

The interaction model is familiar: a conversation column, a compact sidebar of
conversations and pages, a composer that grows as you type, plain-language
answers with visible sources when a source exists. Familiar is the point —
nobody should have to learn a novel interface to ask a question.

What is deliberately unfamiliar is the tone of the surface: no magic, no
sparkle, no "thinking…" theatre. When R-AGI is working, the interface shows the
real stage that is running. When it has nothing, it says so and offers the
actions that would give it something.

## Monochrome

The palette is a warm-tinted neutral base with an ink accent. On dark, ink is
near-white; on light, ink is near-black. There is no brand hue — no
periwinkle, no indigo, no purple, no gradient.

This is a product decision, not an aesthetic one:

- **Nothing decorative competes with the answer.** A coloured accent is a claim
  on attention. The only things allowed to take attention are the reply, the
  thing you are typing, and the control you are about to press.
- **Hue is reserved for state.** Green, amber, red and blue-grey appear only to
  mark a result: saved, degraded, failed, informational. They are desaturated so
  a warning reads as data rather than alarm.
- **A neutral surface survives long sessions.** Warm greys do not vibrate the way
  saturated dark blues do at 14 px on an LCD.
- **It does not look generated.** Saturated purple-on-near-black is the default
  costume of AI products; the work should look like a tool someone chose.

Both themes are first-class. Dark is the default because the app is used in
low light, but light is not a fallback: every surface, border, focus ring and
chart is specified in both.

## Visual grammar

- **Base:** warm neutral, tinted toward grey-brown, not blue. Canvas and surface
  differ by one small step; elevation is not simulated with glow.
- **Line:** one-pixel hairline borders define cards, inputs and the composer.
  Dividers separate sections. Shadows exist only on things that float: dialogs,
  menus, toasts.
- **Shape:** one radius family, 3–12 px. No pills except switches and status
  dots, where roundness carries meaning. No clipped corners, no glass, no blur.
- **Type:** the operating system's own UI face, 11–30 px, tighter tracking on
  display sizes, generous line height in prose. No webfont, no all-caps body
  text, no letterspaced eyebrow labels above every section.
- **Density:** desktop density with air. 60 px page headers, 24 px page margins,
  consistent 4/8/12/16/24 rhythm. Nothing is spaced to look spacious.
- **Motion:** 60–200 ms, linear-feeling easing. Fades and small slides. No
  bouncing, no staggered reveals, no animated backgrounds.
- **Iconography:** stroke SVGs at 1.8 px, 14–24 px, tinted from the palette. No
  emoji in chrome. No icon next to every heading.

## Voice

Plain, specific, unimpressed.

- Say what happened. "3 files imported" beats "Success! 🎉".
- Say what is missing. "No PDFs yet" beats a blank panel.
- Name the mechanism when it matters: "answered from the curated knowledge base",
  "computed with SymPy", "read from page 4 of notes.pdf".
- No hype, no exclamation marks, no "Let's dive in", no "As an AI".
- No fake capability. If a page cannot do a thing yet, the control is absent or
  disabled with a reason — never a button that lies.
- Humour is a setting, not the default surface.

## Honesty rules

1. **No theatre.** The typing indicator appears only while a real turn is in
   flight. No "thinking for 12 seconds" when the answer took 800 ms.
2. **No invented sources.** A citation is a real record: a knowledge key, a
   document page, a computed expression. Empty means none.
3. **No implied learning.** Memory stores what was said; it does not claim to
   have trained on anything.
4. **No fake progress.** Long work reports the stage that is actually running.
5. **Errors are text.** A failure explains itself in the same column as the
   answer, with the reason and the next step.

## What this is not

- Not a copy of ChatGPT or Claude. Their interaction model is familiar; their
  branding, copy and visual identity are not used.
- Not a shadcn showcase. Components are vendored and re-skinned to this token
  set; default slate, default radius and default focus rings are removed, not
  merely overridden where convenient.
- Not a redesign per page. One shell, one token source, one component
  vocabulary; pages differ by content, not by costume.

## Where the rules live

| Concern | Owner |
| --- | --- |
| Identity, voice, honesty | this file |
| Colours, type, spacing, radius, motion | `design/tokens.py` |
| Qt stylesheet | `design/stylesheet.py` |
| Web CSS variables | `web/src/styles/tokens.css` (generated) |
| Web component overrides | `web/src/styles/global.css` |
| Component anatomy and usage | `DESIGN_SYSTEM.md` |
