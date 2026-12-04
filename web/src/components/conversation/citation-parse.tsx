/**
 * Citation parsing — the bracket tokens in model prose, resolved against the
 * turn's evidence ledger: a ledger ref becomes a chip, a coordinate becomes a
 * cell link, an id the ledger does not know becomes a muted `[?]`, and the
 * server's own scrub marker becomes a loud, labelled `[!]`.
 *
 * The last two are the ones that must never be confused (D2). `[!]` is the
 * platform's own finding that a citation was FABRICATED — the id was destroyed
 * server-side and is gone for good. `[?]` is this client saying it has not been
 * told about an id the server itself accepted; after D1 that is a carried ref or
 * a streaming race, i.e. usually a true citation. The louder marker is the one
 * that is certainly wrong, and it is the only one of the two that used to render
 * as bare unmarked prose.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W1). Two regions of
 * that file (the parser, and `makeCiteRenderer`, which sat on the far side of
 * `CitationChip`) are joined here by one blank line and are otherwise unchanged.
 */
"use client";
import { Children } from "react";
import type { EvidenceRef } from "@/lib/types";
import { CitationChip } from "./CitationChip";
import { COORD_BTN } from "./atoms";

// ── Citation parsing ──────────────────────────────────────────────────────────

// Mirrors the backend: legacy IDs and identity-bound material IDs use 8–15 hex.
const REF_ID_RE = /^[a-z][0-9a-f]{8,15}$/;

// Matches sheet coordinates like "Heating!O45" or "O74" (bare).
// Used to detect [Sheet!Cell, Cell2] style brackets that the model emits as citations.
const COORD_RE = /^[A-Za-z][A-Za-z0-9_]*![A-Z]+\d+$|^[A-Z]+\d+$/;

// What the SERVER writes where a citation did not resolve. `brain._CitationScrub`
// substitutes this literal for the id (`brain.py:1587,1595`) and `main.py` names
// the same constant `_BOUNDARY_SCRUB_MARKER = "[?]"` (:2351) — exactly these
// three characters, no whitespace variant, so an equality test is the whole
// contract.
const SCRUB_MARKER_INNER = "?";

// The fabricated-citation marker: --col-fail is the token this design system
// reserves for "fail / non-compliant" (globals.css:10), and a citation the
// platform has PROVED points at nothing is the only citation state that has
// failed. Deliberately not the muted grey below it: these are two different
// facts and a reader who cannot tell them apart learns to ignore both.
const FABRICATED_STYLE: React.CSSProperties = {
  fontSize: "0.72rem",
  fontFamily: "var(--font-mono)",
  fontWeight: 600,
  color: "var(--col-fail)",
  background: "var(--col-fail-bg)",
  border: "1px solid var(--col-fail-border)",
  borderRadius: "3px",
  padding: "0 3px",
  cursor: "default",
};

// Splits a raw text node into segments of plain text and bracketed tokens.
// Each token is either a ledger ref, a coordinate citation, or an unresolved bracket.
/** The split that finds bracket tokens in a rendered text node.
 *
 *  EXPORTED so the exporter tokenizes exactly as the screen does. It is a global
 *  regex used with `String.split`, which does not advance `lastIndex`, so a single
 *  module-level instance is safe here — `.test()` on this object would not be, and
 *  nothing calls it that way. */
export const CITATION_TOKEN_RE = /(\[[^\]]{1,120}\])/g;

/** What a bracket IS, decided once for every renderer.
 *
 *  The precedence is the load-bearing part and it is why this is a function
 *  rather than a comment. `scrub` is checked FIRST and cannot be shadowed by the
 *  ledger: `_CitationScrub` destroyed the id on purpose before the text left the
 *  server, so no later `evidence` event, no `done` and no reload can ever resolve
 *  that bracket. It means "the model named a source that does not exist" — a
 *  different fact from `unknown`, which after D1 usually means "the server accepts
 *  this id, this client has not been told about it yet".
 *
 *  `parseCitations` returns `React.ReactNode[]` and closes over `onCoordinateClick`
 *  and `t`, so it genuinely cannot emit a string. Sharing the classification —
 *  rather than the rendering — is what lets a saved document make the same
 *  judgement about the same bracket without duplicating this precedence, which is
 *  the half a second implementation would get wrong. */
export type CitationKind = "scrub" | "ref" | "unknown" | "coord" | "text";

export function classifyCitation(
  inner: string,
  ledger: Map<string, EvidenceRef> | undefined,
): { kind: CitationKind; ref?: EvidenceRef; coords?: string[] } {
  if (inner === SCRUB_MARKER_INNER) return { kind: "scrub" };

  const direct = ledger?.get(inner);
  if (direct) return { kind: "ref", ref: direct };

  if (REF_ID_RE.test(inner)) return { kind: "unknown" };

  const coords = inner.split(/\s*,\s*/);
  if (coords.length > 0 && coords.every((c) => COORD_RE.test(c.trim()))) {
    return { kind: "coord", coords: coords.map((c) => c.trim()) };
  }

  // The model periodically wraps a real id in syntax of its own invention. The
  // anchors are the safety: unanchored, this recovered an id out of the MIDDLE of
  // a longer token and rendered a VERIFIED chip for a coordinate nobody cited.
  // False verification is strictly worse than a missing marker.
  const embedded = inner
    .match(/(?<![0-9a-z])[a-z][0-9a-f]{8,15}(?![0-9a-z])/g)
    ?.find((id) => ledger?.has(id));
  if (embedded) return { kind: "ref", ref: ledger!.get(embedded)! };

  return { kind: "text" };
}

export function parseCitations(
  raw: string,
  ledger: Map<string, EvidenceRef> | undefined,
  onCoordinateClick: (c: string) => void,
  indexMap: Map<string, number> | undefined,
  t: (key: string, vars?: Record<string, string | number>) => string,
): React.ReactNode[] {
  // Match any [...] bracket — we classify them below.
  const parts = raw.split(/(\[[^\]]{1,120}\])/g);
  return parts.map((part, i) => {
    if (!part.startsWith("[") || !part.endsWith("]")) {
      return part;
    }
    const inner = part.slice(1, -1);

    // The server's own marker, and the loudest thing this parser renders.
    //
    // It is checked FIRST and cannot be shadowed by the ledger, because there is
    // nothing for a ledger to say about it: `_CitationScrub` destroyed the id on
    // purpose before the text left the server, so no later `evidence` event, no
    // `done`, and no reload can ever resolve this bracket. It means one thing —
    // the model named a source that does not exist — and the platform already
    // counted it (`usage.unresolved_citations`, `boundary_scrubbed_markers`).
    //
    // It is a DIFFERENT fact from the muted `[?]` below, which after D1 means
    // "the server accepts this id, this client has not been told about it yet"
    // and is usually a true citation. Hence a different glyph AND a different
    // colour: colour alone is not a channel every reader has.
    //
    // `role="img"` is load-bearing, not decoration. On a bare <span> the role is
    // generic, `aria-label` is not supported there, and assistive tech may drop
    // it — which is how this case came to say nothing at all. `img` makes the
    // element a leaf whose accessible name IS the label, so the marker is spoken
    // rather than skipped. There is no `title` id to append: it was destroyed.
    // ── ONE classifier, and this is the call that makes that true ───────────
    //
    // The precedence used to be written out again below this line, and
    // `classifyCitation` was a second copy that only the exporter used — while a
    // comment in `export-answer.ts` claimed "imported, never reimplemented".
    // That is the duplicated-rules failure this repository has a name for,
    // sitting in the file whose docstring says it was avoided.
    //
    // The rendering stays here, per kind, because it is React and closes over
    // `onCoordinateClick` and `t`. The JUDGEMENT — scrub before ledger, anchored
    // embedded-id recovery, coordinate lists — is made once, in one place, by
    // both readers.
    const c = classifyCitation(inner, ledger);

    // The server's own marker, and the loudest thing this parser renders.
    //
    // It is FIRST inside `classifyCitation` and cannot be shadowed by the ledger,
    // because there is nothing for a ledger to say about it: `_CitationScrub`
    // destroyed the id on purpose before the text left the server, so no later
    // `evidence` event, no `done`, and no reload can ever resolve this bracket.
    // It means one thing — the model named a source that does not exist — and the
    // platform already counted it (`usage.unresolved_citations`).
    //
    // It is a DIFFERENT fact from the muted `[?]` below, which after D1 means
    // "the server accepts this id, this client has not been told about it yet"
    // and is usually a true citation. Hence a different glyph AND a different
    // colour: colour alone is not a channel every reader has.
    //
    // `role="img"` is load-bearing, not decoration. On a bare <span> the role is
    // generic, `aria-label` is not supported there, and assistive tech may drop
    // it — which is how this case came to say nothing at all. `img` makes the
    // element a leaf whose accessible name IS the label, so the marker is spoken
    // rather than skipped. There is no `title` id to append: it was destroyed.
    if (c.kind === "scrub") {
      return (
        <span
          key={i}
          role="img"
          title={t("conv.citationFabricated")}
          style={FABRICATED_STYLE}
          aria-label={t("conv.citationFabricated")}
        >
          [!]
        </span>
      );
    }

    // A resolved ref — either named directly, or recovered from syntax the model
    // invented around it. `classifyCitation`'s recovery is ANCHORED, and the
    // anchors are the whole safety of it: unanchored, it resolved an id out of the
    // MIDDLE of a longer token and rendered a VERIFIED chip for a coordinate
    // nobody cited. False verification is strictly worse than a missing marker.
    if (c.kind === "ref" && c.ref) {
      return (
        <CitationChip
          key={i}
          ref_={c.ref}
          index={indexMap?.get(c.ref.ref_id)}
          onCoordinateClick={onCoordinateClick}
        />
      );
    }

    // Looks like a ref id and the ledger does not have it.
    if (c.kind === "unknown") {
      return (
        <span
          key={i}
          title={`Unverified citation: ${inner}`}
          style={{
            fontSize: "0.72rem",
            color: "var(--col-text-muted)",
            fontFamily: "var(--font-mono)",
            opacity: 0.6,
            cursor: "default",
          }}
          aria-label={t("conv.unverified")}
        >
          [?]
        </span>
      );
    }

    // Coordinate-style bracket: "Heating!O45, O74" — one link per coordinate.
    if (c.kind === "coord" && c.coords) {
      const coords = c.coords;
      return (
        <span key={i}>
          {coords.map((coord, j) => (
            <button
              key={j}
              onClick={() => onCoordinateClick(coord)}
              style={COORD_BTN}
              title={`Inspect ${coord}`}
              aria-label={t("conv.inspectCellAria", { coord })}
            >
              {j === 0 ? "[" : ""}{coord}{j === coords.length - 1 ? "]" : ", "}
            </button>
          ))}
        </span>
      );
    }

    // Not a known citation format — pass through as literal text so prose isn't garbled.
    return part;
  });
}

// Citations are resolved on the rendered text nodes rather than on the raw answer,
// because a citation can land inside a table cell or a bold run, and rewriting the
// string before it is parsed would break the surrounding markdown.
export function makeCiteRenderer(
  ledger: Map<string, EvidenceRef> | undefined,
  onCoordinateClick: (c: string) => void,
  indexMap: Map<string, number> | undefined,
  t: (key: string, vars?: Record<string, string | number>) => string,
) {
  return (children: React.ReactNode): React.ReactNode =>
    Children.map(children, (child) =>
      typeof child === "string"
        ? parseCitations(child, ledger, onCoordinateClick, indexMap, t)
        : child,
    );
}
