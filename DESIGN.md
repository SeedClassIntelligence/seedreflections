# SeedReflections Design System — Mercury Operational

Adapted from the MIT-licensed Mercury `DESIGN.md` (`VoltAgent/awesome-design-md`) and tuned for SeedReflections' **Daylight Operational** workspace (Operate mode for Dashboard, Workspace, Prompt Engine, Auth, and Admin; clean Persuade mode for public pages).

## Visual Philosophy
- **Daylight-first operational clarity:** Every surface opens in a crisp, near-white alabaster world (`#FBFCFD`) with pure white cards (`#FFFFFF`), whisper-cool neutral chrome (`#F4F5F9`), hairline borders (`#E4E6EF`), and deep deep charcoal ink (`#171D1B`).
- **One confident action accent:** SeedReflections Green (`#16794B`, white label `#FFFFFF`) carries primary actions, active states, and focus rings. Everything else stays quiet so content, conversations, and work artifacts own the screen.
- **Zero cartoony emojis in UI chrome:** All navigation, wizard cards, platform chips, focus checklists, workspace skills, and admin controls use uniform monochrome inline SVGs (`1.75px` stroke, `currentColor`, `aria-hidden="true"`).
- **Optional Mercury Night toggle:** Users who explicitly switch to dark mode get Mercury's refined deep ink-violet (`#171721` canvas / `#1E1E2A` raised surface / `#EDEDF3` text / `#16794B` indigo) rather than harsh `#06080F` black.

## Color Tokens

### Daylight Operational (Default)
- `--sr-canvas`: `#fbfcfd` (page canvas)
- `--sr-surface`: `#ffffff` (cards, primary containers, inputs on chrome)
- `--sr-surface-subtle`: `#f4f5f9` (toolbars, table headers, sidebars, secondary wells)
- `--sr-surface-hover`: `#eceef5` (subtle hover fill)
- `--sr-accent-wash`: `#ebf7f0` / `rgba(22, 121, 75, 0.09)` (selected rows, active tabs, subtle badges)
- `--sr-border`: `#e4e6ef` (default 1px hairline border)
- `--sr-border-strong`: `#cdd1e0` (hover border, form inputs)
- `--sr-ink`: `#171d1b` (primary text & headings)
- `--sr-ink-secondary`: `#4a5551` (secondary body copy, labels)
- `--sr-ink-muted`: `#68736f` (metadata, hints, placeholders)
- `--sr-primary`: `#16794b` (primary CTA, active indicator, focus ring)
- `--sr-primary-hover`: `#11623c`
- `--sr-on-primary`: `#ffffff`
- `--sr-success`: `#16794b` (wash `#ecfdf3`, border `#bbe5cd`)
- `--sr-warning`: `#b45309` (wash `#fef6e7`, border `#f5d59c`)
- `--sr-danger`: `#c23030` (wash `#fef2f2`, border `#f7c4c4`)

### Mercury Night (Optional Dark Mode Toggle)
- `--sr-canvas`: `#171721`
- `--sr-surface`: `#1e1e2a`
- `--sr-surface-subtle`: `#252534`
- `--sr-surface-hover`: `#2d2d3f`
- `--sr-accent-wash`: `rgba(22, 121, 75, 0.16)`
- `--sr-border`: `rgba(237, 237, 243, 0.10)`
- `--sr-border-strong`: `rgba(237, 237, 243, 0.18)`
- `--sr-ink`: `#ededf3`
- `--sr-ink-secondary`: `#b4b4c7`
- `--sr-ink-muted`: `#8b8ba1`
- `--sr-primary`: `#22995a`
- `--sr-primary-hover`: `#2ab068`
- `--sr-on-primary`: `#ffffff`

## Typography & Geometry
- **UI & Body:** `'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif`
- **Code & Technical Data:** `'JetBrains Mono', ui-monospace, SFMono-Regular, Consolas, monospace`
- **Weights:** 400 (body), 500 (UI labels, nav, metadata), 600 (buttons, card headings), 700 (page titles). Avoid `900` heavy weights in operational UI.
- **Numerals:** `font-variant-numeric: tabular-nums` on all counters, metrics, prices, and tables.
- **Radii:** Cards `12px–14px`, inputs/buttons `8px–10px`, pills/badges `999px`.
- **Elevation:** Prefer `1px solid` hairline borders over heavy shadows; reserve soft shadows (`0 2px 10px rgba(23, 29, 27, 0.05)`) for elevated cards and popovers (`0 16px 36px rgba(23, 29, 27, 0.12)`).

## Iconography Rules
- Use monochrome inline SVGs (`14px`–`18px`, `stroke="currentColor"`, `stroke-width="1.75"`, `fill="none"`, `stroke-linecap="round"`, `stroke-linejoin="round"`).
- Never use raw Unicode emojis (`🔍`, `🧠`, `🔮`, `🚀`, `🌱`, `📋`, `🛡️`, `⚔️`, etc.) in navigation, buttons, cards, or skill pills.
- Decorative icons always carry `aria-hidden="true"` so accessible button names stay clean.
