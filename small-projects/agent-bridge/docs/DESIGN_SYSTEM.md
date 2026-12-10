# Design system

Agent Bridge styling is token driven. One file owns every raw color value,
one file owns the reusable primitives, and component stylesheets only
reference variables. This page is the map. Token values themselves live in
`agent_bridge/static/tokens.css`.

## Files and load order

1. `agent_bridge/static/tokens.css` defines ramps, semantic aliases, space,
   radius, fonts, focus ring, and shadows.
2. `agent_bridge/static/primitives.css` defines `.btn`, `.pill`, `.badge`,
   `.card`, `.drawer`, `.kbd`, `.toast`, `.input`, `.select`, and `.field`
   using token variables only.
3. `agent_bridge/static/styles.css` holds page and component rules. It maps
   legacy variable names (such as `--panel` and `--muted`) onto tokens so
   existing markup and JS emitted classes keep working.

The extension mirrors the first two files. `extension/sidepanel.html` sets
`data-theme="light"` on the `<html>` element, links `extension/tokens.css`
and `extension/primitives.css`, then `extension/sidepanel.css`. The panel
stays light because every token resolves to its light value there.

## Color ramps

Five ramps, twelve steps each. Steps 1 and 2 are app backgrounds, 3 to 5
are element fills, 6 and 7 are borders, 8 is a strong element tone, 9 is
the solid status color, 10 is the solid hover, 11 is text on a dark or
tinted surface, and 12 is the highest contrast text.

### Dark (default on `:root`)

| Step | Slate | Blue | Green | Amber | Red |
| --- | --- | --- | --- | --- | --- |
| 1 | #0b1220 | #0a192f | #0a1f14 | #1d1505 | #1d0b0f |
| 2 | #0f172a | #0c213c | #0d2a1a | #271d06 | #281017 |
| 3 | #111827 | #0e2d52 | #103823 | #352708 | #37151e |
| 4 | #1e293b | #103a6b | #12462c | #453208 | #481824 |
| 5 | #243146 | #124885 | #155536 | #573f0a | #5a1c2a |
| 6 | #2b3a52 | #155aa5 | #186741 | #6b4d0e | #6e212f |
| 7 | #334155 | #1968bd | #1c7a4c | #856114 | #882936 |
| 8 | #475569 | #2476d1 | #208c57 | #a1761a | #a23340 |
| 9 | #64748b | #2f7de1 | #2da15e | #efa315 | #d93a44 |
| 10 | #94a3b8 | #3b8bf0 | #37ad68 | #f7b73e | #e5535e |
| 11 | #cbd5e1 | #7db8f5 | #7cc79b | #ffcb3d | #f28b95 |
| 12 | #f1f5f9 | #dcecfb | #d7f2e1 | #ffefc2 | #ffd9de |

### Light (`:root[data-theme="light"]`)

| Step | Slate | Blue | Green | Amber | Red |
| --- | --- | --- | --- | --- | --- |
| 1 | #f8fafc | #f0f8ff | #f2fbf4 | #fffbf2 | #fff7f7 |
| 2 | #f1f5f9 | #e6f3ff | #e8f7ec | #fff6e6 | #ffeded |
| 3 | #e2e8f0 | #d8ecff | #d8f1de | #ffeec9 | #ffdcd9 |
| 4 | #e8edf3 | #c8e1ff | #c2e8ce | #ffe3a8 | #ffc8c5 |
| 5 | #dbe3ec | #b3d4ff | #a9dcb9 | #ffd27e | #ffb3ad |
| 6 | #cbd5e1 | #95c3fb | #8cc9a2 | #ffbf52 | #f9938b |
| 7 | #94a3b8 | #6caef5 | #68b384 | #eaa11f | #f2766b |
| 8 | #64748b | #3b96ec | #3e9c66 | #d98a0b | #e64f44 |
| 9 | #475569 | #0090ff | #1e9e52 | #c77806 | #dc3b40 |
| 10 | #334155 | #007de8 | #178243 | #ad6603 | #c92a32 |
| 11 | #1e293b | #0068d8 | #177245 | #8a5200 | #a81e26 |
| 12 | #0f172a | #0d3f79 | #0a3622 | #462b00 | #5c1216 |

## Semantic roles

Components use these names, never ramp steps directly, except where a rule
is deliberately tied to one step such as `--status-idle`.

| Token | Dark step | Light step | Job |
| --- | --- | --- | --- |
| `--bg` | slate 2 | slate 2 | App background |
| `--surface-1` | slate 3 | slate 1 | Panels and cards |
| `--surface-2` | slate 4 | slate 2 | Raised or inset rows |
| `--surface-3` | slate 5 | slate 3 | Highest surface step |
| `--surface-inset` | slate 1 | slate 3 | Inputs and wells |
| `--surface-hover` | slate 4 | slate 3 | Hover fill for rows |
| `--border-subtle` | slate 6 | slate 6 | Default borders |
| `--border-strong` | slate 7 | slate 7 | Inputs, emphasized borders |
| `--text-primary` | slate 12 | slate 12 | Main text |
| `--text-secondary` | slate 11 | slate 11 | Supporting text |
| `--text-muted` | slate 10 | slate 9 | Quiet text |
| `--text-placeholder` | slate 9 | slate 8 | Placeholder text |
| `--accent` | blue 9 | blue 9 | Primary actions, links get `--accent-text` |
| `--accent-hover` | blue 10 | blue 10 | Primary hover |
| `--accent-text` | blue 11 | blue 11 | Link and accent text |
| `--on-accent` | white | white | Text on `--accent` |
| `--success` | green 9 | green 9 | Running status |
| `--warning` | amber 9 | amber 9 | Waiting status |
| `--danger` | red 9 | red 9 | Danger actions and errors |
| `--danger-hover` | red 10 | red 10 | Danger hover |
| `--on-warning` | amber 1 | white | Text on `--warning` |
| `--on-danger` | white | white | Text on `--danger` |
| `--status-idle` | slate 9 | slate 8 | Idle dot |
| `--focus-ring` | blue 8 | blue 8 | `:focus-visible` outline, offset 2px |

Tint helpers (`--success-bg`, `--warning-bg`, `--danger-bg`,
`--accent-bg-subtle`, the border subtle variants, and `--shadow-1` /
`--shadow-2`) are also defined in `tokens.css` and are the only sanctioned
way to get translucent color. They use `color-mix` over a ramp step, so
the tint follows the theme with no extra hex values.

Only five hues may carry meaning: slate for idle and neutral surfaces,
blue for primary, green for running, amber for waiting, and red for
danger. Status in markup is `data-status="idle|running|waiting|danger"`
on `.pill`, `.badge`, and `.toast`. Legacy JS classes (`.dot-green`,
`.dot-amber`, `.badge-running`, `.badge-waiting`, `.badge-idle`,
`.conv-badge`) stay supported through aliases in `styles.css` and
`primitives.css`.

## Spacing, radius, and type

- Space comes from `--space-1` to `--space-6`: 4, 8, 12, 16, 24, and 32px.
  New rules should use these tokens instead of raw pixel gaps.
- Radius comes from `--radius-xs` (4px), `--radius-sm` (8px),
  `--radius-md` (10px), `--radius-lg` (12px), `--radius-xl` (16px), and
  `--radius-pill` (999px).
- UI text uses `--font-ui` ("Segoe UI Variable Text", "Segoe UI",
  system-ui, then fallbacks). Code and keyboard hints use `--font-mono`
  ("Cascadia Mono", "Cascadia Code", Consolas, monospace). No web fonts.
- Numeric, time-shaped text uses `font-variant-numeric: tabular-nums`.
  This already applies to `.turn-counter`, `.conv-time`, `.bubble-time`,
  and `.meta-line`.
- Focus is `--focus-ring` with `outline-offset: 2px`, applied globally on
  `:focus-visible` in `primitives.css` and repeated in the host sheets.

## Primitives in use

- Buttons: `.btn` with `.btn-primary`, `.btn-ghost`, `.btn-danger`, and
  `.btn-sm`. The legacy `.button` plus `.primary`, `.secondary`, `.danger`,
  `.small`, and `.is-armed` classes keep working and are styled from the
  same tokens.
- Status: `.pill` and `.badge` with `data-status`, `.card` for grouped
  content, `.drawer` for a fixed right panel that opens with
  `data-open="true"`, `.kbd` for keyboard hints, `.toast` inside a
  `.toast-stack` for transient messages, and `.input`, `.select`, and
  `.field` for forms.

## Adding a color

1. Extend or adjust a ramp inside `tokens.css` only. Keep the twelve steps
   monotonic in each theme and keep step 9 readable with its on-color.
2. Point the semantic alias at the ramp step, in both theme blocks.
3. If a translucent tint is needed, add a `color-mix` alias next to the
   other semantic tokens. Never write a raw hex or rgba value in
   `styles.css`, `sidepanel.css`, or `primitives.css`.
4. Audit before finishing: search component stylesheets for hex values.
   The only file allowed to contain hex values is `tokens.css` (and its
   extension copy). The markdown tables above should be updated in the
   same change.

## Sync rule for the extension copies

`extension/tokens.css` and `extension/primitives.css` are copies of the
static files. Edit `agent_bridge/static/` first, then copy the change to
`extension/` so only the sync header comment at the top differs. A quick
check is comparing the two files past their headers; they must match.

## Before and after

Before: one teal accent, raw hex and rgba literals scattered through
`styles.css`, a second duplicated hex palette for the light theme at the
end of that file, and a separate private palette in `sidepanel.css`.

After: a blue primary on a slate workspace, every value in `tokens.css`,
status carried only by green, amber, red, slate, and blue, component CSS
free of raw hex, the light theme resolved by token substitution instead
of a second component palette, and the extension panel rendering the same
light tokens under `data-theme="light"`. Legacy class names and variable
names were kept as aliases, so no markup or JS changes were needed.
