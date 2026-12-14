# AYVID Design System

Single source of truth for AYVID UI. Tokens live in `frontend/src/app/globals.css`;
this file describes how to use them. AYVID has two registers that share one palette:
the **studio** register for the public site and the **instrument** register for the
research workspace and console.

## 1. Registers

### Studio (public site: `/`, `/approach`, `/about`, `/notes`, `/contact`, 404)

A white-slate studio. The home page opens on deep navy with a real-time market surface
(Three.js, `components/marketing/studio/fieldScene.ts`): a halftone field of points that
tells the product's story as you scroll. The surface breathes like a quiet market, gives
way where a shock lands and sends ripples outward (rose), stills while the exposure graph
draws itself one, two and three steps out from the shock (lime pulses, ticker labels),
and finally flattens into one rising trend line. The rest of the page slides up over it
on a light sheet (`.studio-paper`).

- Light everywhere except the home story (`.studio-story`), which uses light type on navy
  and one lime call to action. Glass chrome (`.studio-pill`, `.studio-glass-btn`,
  `.studio-card`), Raleway display, JetBrains Mono labels in `[ brackets ]`, a dark
  rounded footer.
- Motion: a one-off loader per session, 1.5s blur-up reveals, a weighty wheel glide.
  All of it switches off for `prefers-reduced-motion`, and the page works without
  WebGL or JavaScript.
- Three.js loads at runtime from a pinned CDN build, only on the home page.

### Instrument (workspace `/research…` and console `/console…`)

**Ink on paper.** A research workspace is a reading instrument, not a dashboard:
slate-white or neutral-950 surfaces, hairline rules, one restrained cobalt accent.

Never in the instrument: neon, gradients, glowing orbs, glassmorphism, decorative
illustration, badges on every sentence, fade-in on scroll. Never anywhere: invented
customers, quotes or figures.

## 2. Colour tokens (HSL channels, use `hsl(var(--x))`)

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | #F7FAFC slate-white | #0A0A0A neutral-950 | page |
| `--panel` / `--panel-2` | #FFFFFF / #F3F6FB | #121317 / #17191E | cards, drawer |
| `--bg-sunken` | #EEF2F8 | #17191E | inputs, table heads, code |
| `--fg` / `--fg-muted` / `--fg-subtle` | #0A0A0A → #4B5263 → #7D8496 | #F5F7FB → #A0A7B8 → #646B7C | text tiers |
| `--border` / `--border-strong` | #DDE3EE / #C3CBDB | #23262E / #343946 | 1px rules only |
| `--brand` | cobalt #0E2AC5 | #5175FF | focus ring, primary action, citation pill hover. ≤ 5% of pixels |
| `--brand-2` | #2F69FF | #8AA4FF | hover, the logo's point |
| `--pos` | #16865A | #2FBF7F | healthy / not-triggered / positive change |
| `--neg` | #E0294A | #FF4D6D | triggered / refusal / negative change |
| `--warn` | #C07A06 | #F2A93B | STALE, DEGRADED, UNKNOWN |

Home story (navy): background `#020820` to `#0E2AC5` with a `#2F69FF` glow; surface points
`#2F69FF` to `#F5F7FB`; shock `#FF4D6D`; exposure pulses and the call to action `#D7FF5A`.

Semantic colour is always paired with a text label (never colour alone).

## 3. Type

- `--font-display` **Raleway** (medium, tight tracking) — headlines on the public site,
  page titles and the executive synthesis heading in the workspace.
- `--font-sans` **Inter** — all UI and body prose. 14px workspace body, 15–16px answer prose.
- `--font-mono` **JetBrains Mono** — IDs (`US:NASDAQ:NVDA`), accession numbers, hashes,
  citation pills, and every number column. Numbers always use `.num`
  (`tabular-nums lining-nums`).
- Eyebrows: `.label-mono` 11px uppercase, +0.12em tracking.
- Headings use `text-wrap: balance`. Ellipsis is `…`.

## 4. Space & density

Fibonacci scale `--s-1..--s-8` (4, 8, 13, 21, 34, 55, 89, 144). Workspace uses
`--s-2..--s-5`; marketing may use the upper steps. Table rows 32px. Radius 6px on
cards, 4px on pills/inputs, never fully rounded except status dots.

## 5. Workspace layout

```
┌ Left rail 248px ┬──────── Centre (max 860px measure) ────────┬ Evidence drawer 400px ┐
│ + New research  │ Query bar + instrument resolver              │ Source │ Calc │ Prov │ │
│ nav             │ Pipeline stepper                             │ Edge                  │
│ Saved theses ●  │ Answer blocks (synthesis, data, exposures,   │                       │
│ Recent          │ bull/bear, uncertainty, monitor)             │                       │
│ Data mode · LLM │ Action bar: Save as thesis                   │                       │
└─────────────────┴──────────────────────────────────────────────┴───────────────────────┘
```

- < 1024px: rail and drawer become slide-over sheets (`role="dialog"`, Esc closes,
  `overscroll-behavior: contain`).
- Drawer opens when any `[S#]`, `[CALC-#]`, metric cell or edge row is activated.

## 6. Epistemic status

Five labels, rendered as small mono text tags at the *start of a block*, not per sentence:

| Label | Mark | Meaning |
|---|---|---|
| REPORTED | `RPT` ink | figure from a filing / market data |
| CALCULATED | `CALC` cobalt | deterministic Python output, auditable |
| MANAGEMENT | `MGMT` muted | statement by the company |
| INTERPRETATION | `INTERP` muted italic | model/engine reasoning |
| HYPOTHESIS | `HYP` amber | unverified; needs evidence |

## 7. States (every data view must handle all five)

`loading` (skeleton + "Loading…"), `empty` (what to do next), `stale`
(amber `STALE DATA (as of YYYY-MM-DD)`), `degraded` (amber banner naming the failed
provider and the sources used), `error` (terracotta, request ID shown).
UNKNOWN is never rendered as 0 or "Not triggered".

## 8. Interaction

- Keyboard first: `⌘K` / `/` focuses the query bar, `Esc` closes drawer/sheets,
  every control reachable by Tab with a visible cobalt `:focus-visible` ring.
- `<button>` for actions, `<Link>` for navigation. Icon-only buttons get `aria-label`.
- State that matters is in the URL (`/research/[id]`, `?tab=`, `?period=`).
- Motion: 200ms `--ease-monument` on colour/transform only; `prefers-reduced-motion`
  disables it. No `transition: all` in new code.
- Async results announce via `aria-live="polite"`.

## Brand mark

**The A and its point.** The wordmark is "AYVID" drawn from straight strokes of one
weight, with a single curve in the D. The A has no crossbar: a cobalt point (#2F69FF)
sits where the crossbar would be, the one decision the evidence leads to. That point is
the only colour in the logo.

- **Wordmark** (`wordmark-horizontal-light.svg` / `-dark.svg`): ink #0A0A0A on light,
  #F5F7FB on dark. Never recolour the point.
- **Symbol** (`mark-light.svg` / `mark-dark.svg`): the A and its point alone.
- **App tile** (`favicon.svg`, `apple-touch-icon.png`, `icon-192/512.png`): ivory A on a
  neutral-950 tile with 22.5% corner radius. Small sizes use a heavier A and a larger point
  so they stay readable at 16px.
- **Share image** (`og-image.png`, 1200×630): PNG, because LinkedIn, X, Slack and
  WhatsApp don't render SVG previews.
- Clear space around the wordmark is half the cap height on every side.
- Don't stretch, outline, add effects to, or put the logo on a busy image.

Every file is built from one geometry source: `python3 frontend/scripts/brand/build.py`.
Change `frontend/scripts/brand/geo.py`, rebuild, and commit the outputs.
