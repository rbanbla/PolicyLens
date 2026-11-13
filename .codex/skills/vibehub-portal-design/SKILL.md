---
name: vibehub-portal-design
description: Apply the VibeHub portal visual system to a miniapp. Use only when the user explicitly asks for a design like the VibeHub portal, 바이브앱 포털, or 바이브앱 포탈, asks to match the Hub UI, or requests VibeHub design tokens. Do not use for generic requests such as making a UI pretty, minimal, modern, or dashboard-like, and do not blend this system into a different brand or explicitly requested visual style.
---

# VibeHub Portal Design

Apply this visual system only after the request has explicitly selected the VibeHub portal as the
design reference. Preserve the requested product workflow and framework while making the miniapp
feel continuous with the VibeHub shell.

## Working Method

1. Inspect the existing screen, components, responsive behavior, and host-provided theme data.
2. Keep the business workflow on the first screen: current state, inputs, results, and next action.
3. Map the tokens below to the project's existing styling mechanism. Do not add a component library
   when CSS or the existing design system is sufficient.
4. Use one Hub Blue accent. Reserve green, amber, and red for status and destructive actions.
5. Verify mobile layout, keyboard focus, long values, loading, empty, success, and error states.
6. Keep browser requests on same-origin relative paths or HTTPS according to the miniapp's platform
   contract. Do not weaken authentication, deployment, or runtime requirements while styling.

## Visual Direction

- Build a quiet, compact, Korean-first operational interface rather than a marketing landing page.
- Use a cool neutral canvas, white work surfaces, shallow depth, compact controls, and restrained
  rounded rectangles.
- Prefer borders, spacing, and surface contrast over heavy shadows, decorative gradients, glows,
  stock imagery, or nested cards.
- Avoid adding global navigation inside a miniapp unless the workflow genuinely has multiple
  sections. Prefer local tabs, segmented controls, or filter chips.
- Keep internal deployment terms, repositories, image tags, and Webhooks out of end-user screens.

## Color Tokens

| Role | Value | Use |
|---|---|---|
| Primary | `#2a6fdb` | Main CTA, focus, active state, important inline action |
| Primary hover | `#2562c2` | Hover state for primary controls |
| Primary active | `#1f55a8` | Pressed state for primary controls |
| Primary soft | `#eaf1fc` | Selected rows, soft buttons, focus halo |
| Primary soft 2 | `#dbe8fa` | Stronger selected or informational fill |
| Primary border | `#c3d8f5` | Border on soft blue surfaces |
| Primary text | `#1d52a8` | Text and icons on soft blue surfaces |
| Canvas | `#f7f8fa` | Page and embedded miniapp floor |
| Surface | `#ffffff` | Cards, panels, inputs, tables, dialogs |
| Surface 2 | `#fbfcfd` | Table heads, stat boxes, nested flat bands |
| Surface hover | `#f4f6f9` | Secondary row and ghost-control hover |
| Border | `#e7eaee` | Default 1px border |
| Strong border | `#d8dde3` | Inputs and emphasized separators |
| Divider | `#eef0f3` | Dense row separators |
| Text | `#16191e` | Primary text |
| Secondary text | `#434a54` | Labels and supporting copy |
| Muted text | `#6b7480` | Metadata and helper text |
| Disabled text | `#98a1ad` | Disabled and lowest-emphasis content |
| Success | `#1f8a5b` | Successful and running states only |
| Success soft/border | `#e6f4ec` / `#bfe2cf` | Success badge and message surfaces |
| Warning | `#b5710d` | Waiting and caution states only |
| Warning soft/border | `#fbf0dc` / `#f0dcb0` | Warning badge and message surfaces |
| Danger | `#c0392b` | Errors and destructive actions only |
| Danger soft/border | `#fbeae8` / `#f1c8c2` | Error badge and message surfaces |
| Code background/text | `#1b1f27` / `#cdd6e3` | Logs, code, IDs, command output |

## Typography

- Use `Noto Sans KR` for user-facing UI with system sans-serif fallbacks.
- Use `JetBrains Mono` only for logs, code, commands, IDs, and technical values.
- Use these sizes as a compact starting scale:
  - Page title: 26px / 700 / 1.22.
  - Section title: 16px / 700 / 1.3.
  - Card title: 15px / 700 / 1.35.
  - Body: 14px / 400 / 1.5.
  - Strong body: 14px / 600 / 1.5.
  - Label: 13px / 600 / 1.2.
  - Button: 13.5px / 600 / 1.
  - Metadata: 12px / 500 / 1.45.
  - Badge: 11.5px / 600 / 1.
  - Mono: 12.5px / 400 / 1.6.
- Avoid large display headlines. Lead with the task and its current state.

## Shape, Spacing, and Depth

- Use radii consistently: 5px for small inner controls, 7px for buttons and inputs, 10px for
  cards and log views, 14px for panels and empty states, 20px for a rare prominent internal
  grouping, and 999px for chips, badges, switches, and avatars.
- Use 12-18px gaps inside compact tools and 20-32px between major screen groups.
- Use 32px desktop page padding and 18-22px tablet/mobile padding.
- Cap wide content around 1180-1240px instead of stretching forms across an ultrawide screen.
- Use shallow shadows only when needed:
  - Resting card: `0 1px 3px rgba(20, 25, 33, 0.06), 0 1px 2px rgba(20, 25, 33, 0.04)`.
  - Hover card: `0 4px 14px rgba(20, 25, 33, 0.08), 0 1px 3px rgba(20, 25, 33, 0.05)`.
  - Pop surface: `0 8px 28px rgba(20, 25, 33, 0.16)`.

## Components

### Buttons and Inputs

- Make primary buttons 38px high on desktop and at least 44px on mobile, with 7px radius and
  white text on Primary. Use the hover and active tokens for pointer states.
- Make secondary buttons white with Strong border and Secondary text. Keep ghost buttons
  transparent until hover.
- Make inputs 40px high with Surface fill, Strong border, 7px radius, and 12px horizontal padding.
- Change the focus border to Primary and add a restrained Primary soft halo. Keep visible keyboard
  focus and do not rely on color alone for validation.
- Use short Korean action verbs such as 저장, 계산, 요청, 내보내기, 닫기.

### Cards, Panels, Tables, and Lists

- Use Surface, a 1px Border, 10px radius, and optional resting shadow for cards.
- Use 14px radius and slightly more padding for panels and empty states.
- Do not nest cards inside cards. Use a Surface 2 band or Divider for subordinate grouping.
- Use Surface 2 for table heads, 1px dividers, and 13-14px row text.
- Keep status and row actions aligned right on desktop, then stack labels and values on mobile.
- Handle long file names, IDs, and numbers with `min-width: 0`, `overflow-wrap: anywhere`, and
  deliberate truncation where appropriate.

### Chips, Badges, Navigation, and Feedback

- Use pill chips for filters and compact options. Prefer quiet neutral or Primary soft fills.
- Use pill badges only for status: success for running/saved, warning or soft primary for waiting,
  danger for failed, and neutral for inactive.
- Use an understated bottom rule for active tabs instead of a filled card.
- Keep empty states compact: muted icon well, short Korean title, one explanation, and at most one
  action.
- Keep loading, success, and failure feedback in the same workflow surface. State the outcome and
  the next useful action.
- Use the dark code tokens, JetBrains Mono, 10px radius, and horizontal overflow for technical
  logs and command output only.

## Responsive Behavior

- Below 640px, use one-column forms and grids, 18px page padding, 44px touch targets, and wrapping
  for long strings.
- From 640px to 1024px, allow two-up cards when readable and horizontally scroll local tabs if
  necessary.
- At 1024px and above, allow dense tables and multi-column grids while keeping the content cap.
- Preserve information order across breakpoints. Do not reshuffle the workflow on smaller screens.
- Ensure fields, buttons, labels, file names, and numeric values never overlap.

## CSS Variable Map

Use these variables when the project does not already have an equivalent token layer:

```css
:root {
  --bg: #f7f8fa;
  --surface: #ffffff;
  --surface-2: #fbfcfd;
  --surface-hover: #f4f6f9;
  --ink: #16191e;
  --ink-2: #434a54;
  --ink-3: #6b7480;
  --ink-4: #98a1ad;
  --line: #e7eaee;
  --line-strong: #d8dde3;
  --divider: #eef0f3;
  --accent: #2a6fdb;
  --accent-hover: #2562c2;
  --accent-active: #1f55a8;
  --accent-soft: #eaf1fc;
  --accent-soft-2: #dbe8fa;
  --accent-border: #c3d8f5;
  --accent-ink: #1d52a8;
  --success: #1f8a5b;
  --success-soft: #e6f4ec;
  --success-border: #bfe2cf;
  --warn: #b5710d;
  --warn-soft: #fbf0dc;
  --warn-border: #f0dcb0;
  --danger: #c0392b;
  --danger-soft: #fbeae8;
  --danger-border: #f1c8c2;
  --neutral-soft: #eef0f3;
  --code-bg: #1b1f27;
  --code-ink: #cdd6e3;
  --radius-xs: 5px;
  --radius-sm: 7px;
  --radius-md: 10px;
  --radius-lg: 14px;
  --radius-xl: 20px;
  --radius-pill: 999px;
  --shadow-card: 0 1px 3px rgba(20, 25, 33, 0.06), 0 1px 2px rgba(20, 25, 33, 0.04);
  --shadow-hover: 0 4px 14px rgba(20, 25, 33, 0.08), 0 1px 3px rgba(20, 25, 33, 0.05);
  --shadow-pop: 0 8px 28px rgba(20, 25, 33, 0.16);
  --font-ui: "Noto Sans KR", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  --font-mono: "JetBrains Mono", "SFMono-Regular", "Roboto Mono", ui-monospace, monospace;
}
```

If the VibeHub shell provides a runtime accent color, use it only when the request asks to inherit
the current app or portal accent. Otherwise use the exact Primary token above for a faithful portal
match. Keep standalone fallbacks so the miniapp remains visually coherent outside the iframe.