# R-AGI Design System

The visual language behind R-AGI. One set of tokens, one generated stylesheet,
one theming pipeline, and a component library that consumes them. Nothing in the
interface invents its own colour, spacing or type size.

**Source of truth**

| Concern | File |
| --- | --- |
| Colours, type, spacing, radius, elevation, motion | `design/tokens.py` |
| Live theme state, persisted mode, Qt stylesheet application | `design/theme_manager.py` |
| Complete QSS for every widget and state | `design/stylesheet.py` |
| SVG icon paths and runtime tinting | `design/icons.py` |
| Safe Markdown subset for chat bubbles | `design/richtext.py` |
| Reusable widgets | `design/components/` |
| Screens assembled from those widgets | `interface/` |
| Generated CSS for the web client | `web/src/styles/tokens.css` |
| Token exporter | `scripts/export_web_tokens.py` |

> Hard-coding a hex value, pixel padding or font size in an interface module is a
> bug. Add a token or a component property instead.

---

## Contents

1. [Principles](#principles)
2. [Design tokens](#design-tokens)
3. [Theming](#theming)
4. [Component library](#component-library)
5. [Screens and layout](#screens-and-layout)
6. [Iconography](#iconography)
7. [Interaction and motion](#interaction-and-motion)
8. [Accessibility](#accessibility)
9. [Writing new UI](#writing-new-ui)
10. [Quality checklist](#quality-checklist)

---

## Principles

1. **Calm surfaces, ink accent.** Backgrounds are warm-tinted neutral: near-black
   in dark, off-white in light. The accent is ink, not a hue — near-white on dark,
   near-black on light — and it marks primary actions and focus. Semantic colour
   appears only for status and is desaturated one step.
2. **Hierarchy before decoration.** Size, weight, spacing and surface elevation
   establish order; borders and shadows are restrained.
3. **One source of truth.** Tokens → QSS → components. No local styling.
4. **Readable by default.** Body text is 13–14 px with generous line height;
   secondary text is a deliberate step down, not an accident of grey.
5. **Quiet motion.** Short fades and subtle presses; no bouncing, parallax or
   attention-seeking loops except loading indicators.
6. **Density with air.** Dense desktop tooling, but never cramped: 16–32 px
   section rhythm, 44 px settings rows, 66 px page headers.
7. **Keyboard-first.** Every primary action has a shortcut or a visible focus
   path. Nothing is hover-only.
8. **No emoji as interface icons.** All glyphs are stroke SVGs tinted per theme.

Reference feel: the working posture of current chat desktop apps — a quiet
conversation column, a compact sidebar, little decorative chrome — expressed in a
monochrome palette of our own. No other product's identity is copied; the
reasoning is in `DESIGN.md`.

---

## Design tokens

All values live in `design/tokens.py` as frozen dataclasses and dictionaries.

### Colour

Each theme provides a full `Palette` with identical keys. Components ask for a
role (`accent`, `surface`, `error`), never a literal.

**Canvas and surfaces**

| Role | Dark | Light | Used for |
| --- | --- | --- | --- |
| `bg` | `#0B0B0A` | `#F4F3EF` | Window, page background |
| `bg_elevated` | `#101010` | `#FBFAF7` | Sidebar, headers, dialogs |
| `surface` | `#141413` | `#FDFCF9` | Cards, bubbles, composer |
| `surface_hover` | `#1B1B19` | `#F2F0EA` | Hovered rows and ghost buttons |
| `surface_active` | `#232320` | `#E7E4DC` | Selected rows, pressed states |
| `surface_sunken` | `#0E0E0D` | `#EDEBE5` | Code blocks, inset areas |
| `overlay` | `rgba(8,8,7,62%)` | `rgba(24,23,20,26%)` | Modal scrim |

**Lines and text**

| Role | Dark | Light | Used for |
| --- | --- | --- | --- |
| `border` | `#262624` | `#DFDCD3` | Default component border |
| `border_strong` | `#34342F` | `#C9C5BA` | Hover border, separators |
| `border_accent` | `rgba(232,230,225,38%)` | `rgba(26,26,24,34%)` | Focus ring, active outline |
| `divider` | `#1E1E1C` | `#E6E3DA` | Horizontal rules |
| `text_primary` | `#ECEAE6` | `#1B1A17` | Headings, body |
| `text_secondary` | `#A9A6A0` | `#56534D` | Supporting copy |
| `text_muted` | `#8E8B83` | `#69645C` | Metadata, placeholders |
| `text_inverse` | `#131311` | `#FBFAF7` | Text on accent fills |

**Accent**

| Role | Dark | Light |
| --- | --- | --- |
| `accent` | `#E8E6E1` | `#1A1A18` |
| `accent_hover` | `#F5F3EE` | `#2E2D29` |
| `accent_active` | `#D5D2CB` | `#0C0C0B` |
| `accent_soft` | `rgba(232,230,225,12%)` | `rgba(26,26,24,7%)` |
| `accent_text` | `#131311` | `#FBFAF7` |
| `secondary_accent` | `#8C8A84` | `#6E6A62` |
| `secondary_accent_soft` | `rgba(140,138,132,12%)` | `rgba(110,106,98,9%)` |

`secondary_accent` is a neutral, kept for the few places that need a second
weight (charts, the brand mark). It is not a second brand colour.

**Semantic** — each has a solid and a soft variant for tinted backgrounds:

| Role | Dark | Light | Meaning |
| --- | --- | --- | --- |
| `success` | `#7FA98C` | `#2E6B4F` | Saved, healthy, connected |
| `warning` | `#C6A86B` | `#8A6614` | Optional add-on missing, caution |
| `error` | `#C98A85` | `#A33A32` | Failed action, invalid expression |
| `info` | `#8FA6B8` | `#3E6079` | Neutral status, tips |

**Effects** — `selection`, `shadow`, `scrollbar`, `scrollbar_hover` complete the
palette. Selection uses ink at 16–24% alpha; scrollbars have a 10 px hit area
with a 32 px minimum thumb.

### Typography

Preferred families, in fallback order:

```text
UI:         Segoe UI Variable Text → Segoe UI → Inter → SF Pro Text → Helvetica Neue → Arial
Display:    Segoe UI Variable Display → Segoe UI Semibold → Segoe UI → Inter → Arial
Monospace:  Cascadia Code → JetBrains Mono → Consolas → SF Mono → monospace
```

| Token | px | Typical use |
| --- | --- | --- |
| `xs` | 11 | Uppercase section labels, badges |
| `sm` | 12 | Metadata, timestamps, hints |
| `base` | 13 | Secondary body, sidebar rows |
| `md` | 14 | Body copy, inputs, chat |
| `lg` | 16 | Card titles, composer |
| `xl` | 19 | Page titles |
| `2xl` | 24 | Dialog titles, metrics |
| `3xl` | 30 | Empty-state headlines |

Weights: `regular 400`, `medium 500`, `semibold 600`, `bold 700`. Line heights:
tight `1.2`, normal `1.5`, relaxed `1.65`. Tracking: tight `-0.2`, normal `0`,
wide `+0.4`, wider `+1.0` px (used for uppercase labels).

### Spacing

A 2-px-based scale: `2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 56`.
Use `xs` 4 for glyph gaps, `md` 8 for control internals, `lg` 12–`xl` 16 for
component padding, `2xl`–`3xl` 20–24 for card/section gaps, and `4xl`+ for page
rhythm. Never mix arbitrary values such as 7 or 13.

### Radius

| Token | px | Use |
| --- | --- | --- |
| `xs` | 3 | Badges, tiny chips |
| `sm` | 4 | Inputs, small buttons |
| `md` | 6 | Buttons, suggestions |
| `lg` | 8 | Cards, nav rows |
| `xl` | 10 | Panels, composer |
| `2xl` | 12 | Dialogs, hero cards |
| `pill` | 999 | Switches and status dots only |

### Layout and sizing

| Token | px |
| --- | --- |
| Sidebar expanded / collapsed | 264 / 68 |
| Page max width | 1080 |
| Chat column max width | 780 |
| Bubble max width | 660 |
| Header height | 60 |
| Page margin | 24 |
| Card max width | 760 |
| Button sm / md / lg | 28 / 32 / 38 |
| Input height | 34 |
| Icon button / small | 30 / 26 |
| Avatar | 28 |
| Composer max height | 168 |
| Scrollbar | 10 |

### Icons

`14, 16, 18, 20, 24, 28, 36` px. Defaults: 16 px inside compact controls, 18 px
in primary buttons, 20–24 px in headers and navigation.

### Elevation

Rendered with `QGraphicsDropShadowEffect` only where depth communicates layering
— dialogs, menus and toasts. Cards use borders and surface contrast instead.

| Level | Blur | Y offset | Opacity |
| --- | --- | --- | --- |
| `none` | 0 | 0 | 0 |
| `low` | 12 | 2 | 0.16 |
| `medium` | 22 | 4 | 0.20 |
| `high` | 34 | 8 | 0.26 |
| `overlay` | 48 | 12 | 0.30 |

### Motion

Durations: `60` instant, `110` fast, `150` base, `200` slow, `300` slower (ms).
Easing names map to Qt curves: standard `OutCubic`, emphasized `OutQuint`,
decelerate `OutQuart`, accelerate `InCubic`, spring `OutBack` (toggle knob only).
Hover and press transitions are fast; page fades use base.

### Opacity

`disabled 0.45`, `muted 0.7`, `strong 0.92`.

---

## Theming

### Lifecycle

```text
SQLite preference "theme"
        │
        ▼
ThemeManager.set_mode("dark" | "light")  ── persists ──▶ Database
        │
        ├─ builds Palette (tokens.palette_for)
        ├─ generates QSS (stylesheet.build_stylesheet)
        ├─ applies to QApplication
        ├─ writes tinted SVG assets (checkboxes, dropdown arrows)
        ├─ emits theme_changed(palette)
        └─ updates application/window icon
                │
                ▼
Every component listens: re-tints icons, repaints custom widgets,
re-renders rich text, then repolishes its subtree.
```

`ThemeManager` is a singleton (`get_theme_manager()`), a `QObject`, and emits:

- `theme_changed(Palette)` — full palette switch.
- `mode_changed(str)` — "dark"/"light" for selectors and toggles.

`attach(app)` applies the QSS, base font and palette once at startup. Components
connect in their constructor and disconnect automatically when destroyed (Qt
signal semantics), so no manual teardown is needed.

### What changes without a restart

- QSS colours, borders, focus rings, scrollbars, selection.
- Custom-painted widgets (`ToggleSwitch`, `Sparkline`, brand mark, badge dots).
- SVG icon tints (`get_theme_manager().icon(name, role, size)`).
- Chat bubble rich text and code block colours.
- Window and taskbar icon.
- Checkbox/radio and dropdown-arrow assets generated into
  `data/theme_assets/` from the active palette.

### Rules

1. Read colours from `ThemeManager.palette` or use role names in QSS.
2. Never cache a `QColor` at import time; themes can change at runtime.
3. Custom paint events must connect to `theme_changed` and `update()`.
4. Icons must be requested through the manager, not loaded from disk directly.
5. New QSS belongs in `design/stylesheet.py`, next to the other rules.
6. The web client reads the same tokens through generated CSS. After editing
   `design/tokens.py`, run
   `PYTHONPATH=. python scripts/export_web_tokens.py --write`; a test fails while
   the CSS is stale.

---

## Component library

All widgets live in `design/components/` and are re-exported from
`design.components`.

| Group | Components | Notes |
| --- | --- | --- |
| Buttons | `BaseButton`, `PrimaryButton`, `SecondaryButton`, `GhostButton`, `DangerButton`, `DangerGhostButton`, `LinkButton`, `ChipButton`, `IconButton`, `SendButton` | Variants, sizes, optional icon, tooltips, pressed/hover/focus states; icon-only buttons require accessible names |
| Inputs | `TextInput`, `TextArea`, `SearchField`, `Composer` | Height 34, focus ring, placeholder role, search icon + clear, composer grows to 168 px |
| Cards | `Card`, `SectionCard`, `IconTile`, `MetricCard` | Border + surface, optional title/description/action, metric value + trend |
| Chat | `ChatMessage`, `TypingIndicator` | Role avatars, timestamps, copy/speak actions, Markdown-lite body, max-width bubbles; user bubbles right-aligned |
| Badges | `Badge` | Neutral/accent/success/warning/error, optional status dot |
| Toggles | `ToggleSwitch` | Custom-painted, animated knob, keyboard checkable, focus ring |
| Dropdowns | `Select` | Styled `QComboBox` with themed chevron asset |
| Dialogs | `BaseDialog`, `ConfirmDialog`, `PromptDialog`, `MessageDialog` | Scrim, elevation, draggable card, esc to close, initial focus on the primary field |
| Feedback | `ToastManager`, `Spinner`, `LoadingLabel` | Stacked toasts bottom-right, auto-dismiss with pause on hover; spinner and animated ellipsis |
| Navigation | `BrandHeader`, `BrandMark`, `NavItem`, `SectionLabel` | Collapsible compact mode, checkable pages, selected accent bar |
| Layout | `Divider`, `VerticalDivider`, `Field`, `InfoRow`, `PageHeader` | Label/description/control composition, consistent page headers |
| Scroll | `ScrollArea`, `ScrollColumn` | Thin themed scrollbar, transparent viewport, centered content column |
| Empty states | `EmptyState` | Icon tile, title, description, optional action |
| Data viz | `Sparkline` | Lightweight paint-based chart for diagnostics |

### Usage examples

```python
from design.components import PageHeader, PrimaryButton, ScrollArea, ScrollColumn

header = PageHeader("Documents", "Import text or PDF files, search them and build summaries.")
button = PrimaryButton("Import file", self, icon_name="plus", size="md")
scroll = ScrollArea(self)
content = ScrollColumn(scroll)
```

```python
from design.theme_manager import get_theme_manager

manager = get_theme_manager()
send_icon = manager.icon("send", role="accent", size=18)
```

```python
from design.components import Badge, Card

card = Card(parent=self)
badge = Badge("Saved", tone="success", parent=card)
```

### Component construction standards

- Accept `parent` as the first optional argument; no stray top-level widgets.
- Prefer `objectName` and dynamic Qt properties over per-instance stylesheets.
- Expose state through methods (`setText`, `setChecked`, `set_compact`), not by
  reaching into children from outside.
- Emit signals with typed payloads.
- Keep painting inside `paintEvent`; never launch blocking work there.
- Every interactive widget must have a visible focus state and a tooltip if it is
  icon-only.

---

## Screens and layout

### Window shell

```text
┌──────────────┬──────────────────────────────────────────────┐
│ Sidebar      │ Page header: title · subtitle · actions      │
│  brand       ├──────────────────────────────────────────────┤
│  new chat    │                                              │
│  search      │   Page content, max 1080 px, 24 px margins   │
│  recents     │                                              │
│  navigation  │                                              │
│  theme/reset │                                              │
└──────────────┴──────────────────────────────────────────────┘
```

Minimum window 1040×680, default 1300×860. Sidebar collapses to 76 px and keeps
icon tooltips. The content column is centered and capped; it never stretches chat
lines to full-screen width.

### Chat

- Centered transcript, max 860 px, 20 px gaps between turns.
- Assistant messages: 30 px avatar + name + time, bubble on `surface`.
- User messages: right aligned, no avatar, accent-soft bubble, role text.
- Bubble max 660 px; code blocks use monospace, sunken surface and horizontal
  scroll, never clipped.
- Composer: 14 px radius, attachment/document chip above the input, toolbar with
  mic, TTS and send; hint line under the field.
- Empty state: brand mark, short promise, four suggestion cards, shortcut hint.
  Suggestions insert text, they do not fake a conversation.
- Typing indicator appears only while a worker is pending and respects the
  "typing indicator" preference.

### Documents

Two columns above 900 px: library list (left) and preview (right). Preview uses a
read-only text view with page labels. Summary and search results occupy a
dedicated results pane with a spinner while working. Empty state offers Import.

### Diagnostics

Metric cards in a responsive grid: CPU, memory, disk, uptime, Python, OS, then
capability rows. Values refresh on demand; no continuous polling.

### Settings

Grouped cards with 44 px rows: label and description on the left, control on the
right. Destructive actions (clear conversations, clear memory, reset settings)
are isolated in a danger card and require confirmation.

### Dialogs

Scrim over the window, elevated card (up to 460 px wide), title, message, cancel
and confirm. Enter confirms; Esc cancels; the primary action is focused.

---

## Iconography

- 24×24 viewbox, 1.8 px stroke, round caps and joins.
- Paths are defined once in `design/icons.py`. Current set:
  - **Navigation/actions:** `panel-left`, `panel-right`, `plus`, `minus`,
    `search`, `send`, `arrow-up`, `arrow-right`, `external`, `more`, `expand`,
    `chevron-down`, `chevron-up`, `chevron-left`, `chevron-right`, `check`, `x`.
  - **Content:** `message`, `file`, `folder`, `book`, `list`, `edit`, `copy`,
    `trash`, `download`, `eye`.
  - **Status/feedback:** `info`, `alert`, `shield`, `lock`, `power`, `refresh`,
    `clock`, `calendar`, `activity`, `chart`, `sparkles`, `user`.
  - **System/preferences:** `settings`, `keyboard`, `terminal`, `cpu`,
    `database`, `sun`, `moon`.
  - **Media:** `mic`, `stop`, `volume`, `volume-off`.
  - Additional glyphs: `minus-circle`.
- Colour is applied by substituting `currentColor` with a palette role and
  rendering through QtSvg with a 2× device pixel ratio.
- Never use emoji, text glyphs or Unicode arrows as interface icons. (Math
  answers may contain Unicode symbols; that is content, not chrome.)

---

## Interaction and motion

- **Hover:** surface lightens one step; icon tint shifts secondary → primary.
- **Press:** moves to `surface_active`, scale is not used (text stays crisp).
- **Focus:** 2 px `border_accent` ring, offset inside the control.
- **Disabled:** 45% opacity, no hover response, tooltip explains why if useful.
- **Selection:** nav items show an accent rail and `surface_active`; conversation
  rows show accent text and a subtle fill.
- **Toasts:** slide/fade in bottom-right, stack up to three, pause dismissal on
  hover, success/info/warning/error tones with a 3 px accent rail.
- **Typing:** three dots with staggered opacity while a reply is pending.
- **Loading:** rotating arc for indeterminate work; labels use animated dots.
- **Pages:** quick fade/slide on switch, no long transitions.
- **Voice:** mic button becomes a checked danger state while listening; a stop
  button replaces speak while TTS is active.

Motion never delays input. Timers are stopped when widgets hide or the window
closes.

---

## Accessibility

- **Focus visibility:** every interactive control has a visible focus ring; focus
  is never removed without a replacement.
- **Keyboard:** all controls are reachable with Tab; Enter activates dialogs; Esc
  closes overlays; global shortcuts are listed in Settings and the README.
- **Labels:** icon-only buttons set accessible names/tooltips. Search, composer
  and inputs have descriptive placeholders plus labels where the placeholder is
  not self-explanatory.
- **Colour is never the only signal:** badges pair colour with text; errors use
  text and icons; selected nav items also move and gain weight.
- **Contrast:** body and heading text target WCAG AA against their surfaces in
  both themes; muted text is reserved for non-essential metadata.
- **Text size:** base 13–14 px, no text below 11 px; the font scale setting is
  applied at the application level.
- **Readability:** max line measure for chat, generous line height, no all-caps
  body text.
- **Reduced cognitive load:** one primary action per view; destructive actions
  require confirmation; empty states explain what to do next.
- **Selection:** chat text is selectable (bubbles use selectable labels), with a
  themed selection colour.

---

## Writing new UI

1. **Check the inventory.** Most screens are compositions of existing
   components. Reuse before creating.
2. **Need a value?** Use an existing token. If genuinely new, add it to
   `design/tokens.py` with both palettes in mind, then document it here.
3. **Need a style?** Add a role-based rule to `design/stylesheet.py`, keyed by
   `objectName` or a dynamic property. Never call `setStyleSheet` with literals in
   a screen module.
4. **Need a colour at runtime?** Read `get_theme_manager().palette` when painting.
   Connect to `theme_changed` and call `update()`.
5. **Need an icon?** Add an SVG path to `design/icons.py`; request it through the
   manager with a role and size.
6. **Need motion?** Use `MOTION_MS` and a named easing; stop timers when hidden.
7. **Need a custom widget?** Subclass `QWidget`/`QFrame`, set an `objectName`,
   honour `sizeHint`, implement `paintEvent` with palette roles, support keyboard
   focus and both themes.
8. **Need a dialog?** Subclass `BaseDialog`; set title, message and primary
   action; keep the card under 460 px.

### Theme parity checklist

For every new visual element, verify in **both** themes:

- [ ] Surface contrast is intentional and readable.
- [ ] Border, divider and focus colours come from the palette.
- [ ] Hover, pressed, checked, disabled and focus states are visible.
- [ ] Icons are tinted by role and remain legible.
- [ ] Custom paint uses the current palette after a live switch.
- [ ] No clipped text at 100% and 150% scaling.
- [ ] Keyboard focus reaches it; icon-only controls have tooltips/names.

---

## Quality checklist

A screen is ready when:

- [ ] It uses tokens and components only; no literal colours, radii or paddings.
- [ ] It has a header with a clear title, one-line description and relevant action.
- [ ] It has an informative empty state, a loading state and an error state.
- [ ] Long work runs on a worker; the UI never blocks.
- [ ] Destructive actions confirm first and can be cancelled.
- [ ] Tab order is logical; focus is visible; shortcuts are documented.
- [ ] It survives both themes, window resizing from 1040×680 to full screen,
  sidebar collapse, and a font-scale change.
- [ ] Text is selectable where users may want to copy it.
- [ ] No emoji, no placeholder "lorem ipsum", no disabled feature presented as
  complete.
