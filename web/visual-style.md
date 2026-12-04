---
name: "Passive House Copilot — Evidence Blue"
version: "1.0"
source: "web/src/app/globals.css"
style_prompt_short: >
  A calm, blue-native engineering interface: one hue (OKLCH H=264) carries structure,
  neutrals are desaturated blues rather than greys, semantic colour is rationed to
  pass/warn/fail, and every number sits in tabular figures beside the evidence it came from.

style_prompt_full: >
  Design in a single-hue system built on OKLCH hue 264 — a blue that reads as instrument,
  not decoration. The neutrals are that same hue desaturated to chroma 0.004–0.028, never
  true grey, so surfaces, borders and text all belong to one family and the interface
  reads as one object rather than a grid of parts. Surfaces are near-white in light
  (#FFFFFF, #F9FAFD, #F2F4F8) and near-black-blue in dark (#0C1019, #161C26, #060A13);
  elevation is signalled by three things together — a value step, a hairline border, and a
  soft shadow — never by one alone.

  The brand blue appears as a full 11-step ramp from #F3F7FF to #0E2150 with #2C65F5 as
  the primary action. It fills a button, rings a focus state, underlines a coordinate.
  It never fills a decorative panel.

  Semantic colour is scarce and load-bearing: green means a criterion passes, amber means
  partial, red means fail, and each one always ships with a word beside it — colour is a
  second channel and never the only one.

  Typography is Inter for the interface and JetBrains Mono for anything a reader must
  compare: coordinates, formulas, values. Eight absolute sizes from 11px to 28px, never
  relative, so nothing compounds. Three weights only. Every number that sits in a column
  is tabular.

  Geometry is quiet: radii of 6/8/12/16px, spacing on a 4px base, borders one pixel. A
  control is never smaller than 44px where a thumb has to find it. Motion is 120–240ms,
  ease-out, on transform and opacity only, and exists to confirm an action — never to
  decorate one.

  The mood is a precision instrument that happens to be pleasant: dense where the work is
  dense, generous where the reading is, and absolutely literal about where every number
  came from.

colors:
  primary:
    - name: "Brand 600"
      hex: "#2C65F5"
      oklch: "oklch(0.560 0.225 264)"
      role: "the primary action — filled buttons, focus ring, active state. 4.90:1 on white."
    - name: "Brand 700"
      hex: "#2052D3"
      oklch: "oklch(0.492 0.205 264)"
      role: "hover on the primary. 6.54:1."
    - name: "Brand 400"
      hex: "#6FA0FF"
      oklch: "oklch(0.720 0.165 264)"
      role: "accent text, icons and focus ring on dark surfaces. 7.38:1 on #0C1019."
  accent:
    - name: "Brand 50"
      hex: "#F3F7FF"
      role: "selection wash, subtle hover, the fill behind a citation chip"
    - name: "Brand 200"
      hex: "#C8DDFF"
      role: "the hairline on an accent-toned card or chip"
  neutrals:
    - name: "Surface"
      hex: "#FFFFFF"
      role: "the page. Dark: #0C1019."
    - name: "Surface raised"
      hex: "#F9FAFD"
      role: "a card lifted off the page. Dark: #161C26."
    - name: "Surface sunken"
      hex: "#F2F4F8"
      role: "a table header band, a code block, a recessed panel. Dark: #060A13."
    - name: "Border"
      hex: "#D3D7DF"
      role: "card and panel edges — decorative, no contrast threshold. Dark: #272E3B."
    - name: "Border control"
      hex: "#90959F"
      role: "the edge of an input, a button, a checkbox. 3.01:1 — WCAG 1.4.11. Dark: #59606E."
    - name: "Text"
      hex: "#181E2B"
      role: "body. 16.67:1. Dark: #EDF0F6."
    - name: "Text secondary"
      hex: "#4A505C"
      role: "supporting prose. 8.10:1. Dark: #B5BBC5."
    - name: "Text muted"
      hex: "#666C78"
      role: "units, timestamps, hints. 5.27:1 — a real threshold, not a soft grey. Dark: #8C929F."
  semantic:
    - name: "Pass"
      hex: "#15803D"
      role: "a criterion is met. Always with the word."
    - name: "Warn"
      hex: "#B45309"
      role: "partial, unverified, or a claim weaker than a proof."
    - name: "Fail"
      hex: "#B91C1C"
      role: "a criterion is not met, or a citation was fabricated."

typography:
  display:
    family: "Inter"
    weights: [600, 700]
    role: "surface titles and the welcome screen. text-wrap: balance."
  body:
    family: "Inter"
    weights: [400, 500, 600]
    sizes:
      text-2xs: "11px — metadata labels, counters"
      text-xs: "12px — chips, badges, card footers"
      text-sm: "13px — dense table and briefing text"
      text-base: "14px — the interface default"
      text-md: "16px — answer prose, and the floor for any field a thumb types into"
      text-lg: "18px — card titles"
      text-xl: "22px — surface titles"
      text-2xl: "28px — the welcome screen"
    leading: "1.25 titles · 1.45 interface · 1.65 prose"
  mono:
    family: "JetBrains Mono"
    role: >
      coordinates, formulas, and any figure a reader compares. Tabular figures are
      mandatory wherever numbers share a column — a number that does not line up
      cannot be read at a glance, and this product is mostly numbers.

layout:
  grid: "4px base. Steps 2 · 4 · 6 · 8 · 12 · 16 · 20 · 24 · 32 · 40 · 48 · 64."
  radii: "6px sm · 8px md · 12px lg · 16px xl · full"
  elevation: >
    Four levels — flat (border only), raised (border + xs shadow), overlay (lg shadow),
    modal. Never one signal alone: a value step, a border where it earns its place, and
    a shadow.
  reading_measure: "48rem (768px) for conversation prose; the composer shares it exactly."
  breakpoints: "900px — the sidebar becomes an off-canvas drawer and the surface switcher wraps to its own row."
  tap_target: "44px minimum where a thumb has to find a control; 24×24 is the hard floor (WCAG 2.5.8)."

motion:
  durations: "120ms fast · 180ms base · 240ms slow"
  easing: "cubic-bezier(0.16, 1, 0.3, 1)"
  properties: "transform and opacity only. Never `transition: all`."
  principle: >
    Motion is feedback, never decoration, and only when the reader wants it —
    prefers-reduced-motion flattens every duration to 0.01ms.

iconography:
  set: "Lucide"
  stroke: 1.5 (2–2.5 for micro sizes)
  sizes: "16 / 20 / 24px"
  rules: >
    No emoji, ever. No typographic glyph standing in for an icon — a glyph renders with
    the system font, changes shape per platform, takes no stroke weight, and is read aloud
    by some screen readers. Decorative icons carry aria-hidden; an icon-only button carries
    an aria-label.

mood:
  keywords: ["instrument", "traceable", "quiet", "dense-where-it-matters", "single-hue", "engineering"]
  avoid: >
    Gradients as decoration. Saturated fills on large areas. Colour as the only signal.
    Generic AI-chat furniture. Anything that makes a number look approximate.

principles:
  - "Numbers come from tools, never from prose — and the interface must never make an estimate look certified."
  - "Colour is a second channel. The word is the first."
  - "One hue for structure, three for meaning, nothing else."
  - "Elevation needs three signals or it needs none."
  - "Every value below 4.5:1 is a bug, not a style."
  - "A control a thumb must find is 44px."

x_tailwind_v4:
  approach: "@theme inline over CSS custom properties; three layers — base ramp, semantic, component."
  dark_mode: "@custom-variant dark; the theme class lands on <html> before hydration, so there is no flash."
  compat: >
    Legacy --col-* names are kept as aliases onto the semantic layer, so a component can
    migrate file by file without a moment where the app is half-styled.
