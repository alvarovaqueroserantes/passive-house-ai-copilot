/**
 * Lane → brain, declared once, exhaustively.
 *
 * Brain A is the user's own uploaded workbook — its formula graph and its exact
 * LibreOffice recalculation. Brain B is the BODYE corpus and the reference
 * datasets. Keeping them visibly apart is the product's central promise: a limit
 * printed by a file tool is never a source for that limit, only the corpus can
 * cite the standard, and a chip that renders a non-file source as file-derived
 * is exactly the confusion the split exists to prevent. Brain C is explicitly
 * recorded project history, with its own owner, author and temporal provenance.
 *
 * Before R3/W4 that classification was written THREE times in THREE shapes —
 * a pair of `Set`s in `Conversation.tsx`, a byte-identical pair in
 * `EvidenceTable.tsx`, and `LANE_META` in `SourceBadge.tsx` — with nothing
 * relating them. `LANE_BRAIN` is keyed on the `Lane` union itself, so a lane
 * added to that union without a brain is a compile error rather than a lane
 * that quietly renders as somebody else's evidence. That is the whole value of
 * this file; the two predicates below are conveniences over it.
 *
 * `LANE_META` in `SourceBadge.tsx` is deliberately NOT folded in here: two
 * backend gates regex it out of that file, and the duplicated label is a
 * cosmetic cost worth paying to keep those locators stable.
 */
import type { EvidenceRef, Lane } from "@/lib/types";

/** Which brain or independent evidence class a lane belongs to. */
export type Brain = "A" | "B" | "C" | "other" | "analytic";

/**
 * The one table. Exhaustive over `Lane` by construction — `Record<Lane, Brain>`
 * is what makes a new lane a `tsc` error here instead of a silent default
 * somewhere downstream.
 *
 * `supplied_doc` is `"other"`, and that is a measurement, not a shrug: it maps a
 * document the USER handed us, which is neither the workbook's arithmetic nor
 * the BODYE corpus, and `ai-svc/app/evidence.py`'s `document_ref` — the only thing
 * that can mint one — has zero callers in `ai-svc/app` (grepped 2026-08-29; the
 * only callers are three test modules). So no stream carries it today, and
 * `"other"` reproduces exactly what the two `Set`s did with it: `LaneSummary`
 * renders only its A and B groups, `EvidenceTable` already has an `other`
 * bucket, and `CitationChip` branches on B alone.
 *
 * THIS LINE CONTROLS TWO OF THOSE THREE, AND THE THIRD IS THE ONE THAT MATTERS
 * MOST. Measured by a reviewer against a real `document_ref` payload, rendering
 * each setting:
 *
 *     LANE_BRAIN.supplied_doc   CitationChip      LaneSummary        EvidenceTable
 *     "other"  (shipped)        Brain A chip      nothing            Otros
 *     "A"                       Brain A chip      "Tu archivo"       your file
 *     "B"                       Brain B chip      BODYE group          BODYE knowledge
 *
 * `CitationChip` has exactly two shapes — `isBrainB ? B : A` — and no third, so
 * a user-supplied datasheet renders inline with the WORKBOOK chip's typography
 * and no marker that it is an unverified user document. `"other"` is the best
 * available value ("A" would file it under "Tu archivo", which is worse), but it
 * does not buy the chip.
 *
 * So: the day something emits one, this line decides two of the three surfaces —
 * visibly, in advance, instead of
 * being discovered in a rendered answer.
 */
export const LANE_BRAIN: Record<Lane, Brain> = {
  file_graph:     "A",
  exact_recalc:   "A",
  derived:        "A",
  corpus:         "B",
  reference_data: "B",
  supplied_doc:   "other",
  web:            "other",
  // `DOC 07 §16`: a causal estimate is an analytical lane, not a fifth brain — and
  // not the `other` an upload gets either. `DOC 07 §7` requires a what-if and an
  // intervention never to be worded with the same exactness, and a chip that read
  // "other" for both would be the first place that distinction was lost.
  causal_analysis: "analytic",
  // Explicit project history is its own authority lane (Brain C).
  project_context: "C",
};

/**
 * Both predicates take a plain `string`, not a `Lane`: one caller
 * (`LaneSummary`) reads its keys out of the `done` event's
 * `Record<string, number>` lane counts and genuinely has only a string. An
 * unrecognised lane answers `false` from both — which is precisely what
 * `BRAIN_A_LANES.has(...)` / `BRAIN_B_LANES.has(...)` did before this file, so
 * the substitution is behaviour-preserving at every call site.
 */
export function isBrainA(lane: string): boolean {
  return LANE_BRAIN[lane as Lane] === "A";
}

export function isBrainB(lane: string): boolean {
  return LANE_BRAIN[lane as Lane] === "B";
}

export function isProjectContext(lane: string): boolean {
  return LANE_BRAIN[lane as Lane] === "C";
}

/**
 * Moved verbatim from `Conversation.tsx` (R3/W4). Still `Record<string, string>`
 * and still missing `supplied_doc` on purpose: `LaneSummary` reads it as
 * `LANE_LABELS[lane] ?? lane`, so an unlabelled lane falls back to its own name,
 * and widening this to `Record<Lane, string>` would force a label to be invented
 * for a lane nothing emits — a behaviour change inside a behaviour-preserving
 * unit. The exhaustiveness that matters is on `LANE_BRAIN` above.
 */
export const LANE_LABELS: Record<string, string> = {
  exact_recalc:   "file · exact",
  file_graph:     "file · cached",
  derived:        "computed",
  corpus:         "BODYE ref",
  reference_data: "BODYE data",
  web:            "web source",
  project_context: "project context",
};

/**
 * Whether a passage is quoted under a licence rather than owned.
 *
 * `data/knowledge/SOURCES.md` is the authority: the PHPP manual, the MosArt course
 * material and the PHPP templates are licensed, not owned, and may be surfaced only
 * as short attributed snippets. The backend enforces the length half of that in
 * `rag._allocate_snippets`; this is the half the reader can see. A user who copies a
 * quotation out of an answer has no way to know it came from a licensed book unless
 * the answer says so.
 *
 * Kept in step with `rag.LICENSED_SNIPPET_LICENCES` by a guard in
 * `ai-svc/tests/test_wiring_invariants.py`: two lists of licence labels that must
 * agree, in two languages, is exactly the shape that drifts.
 */
export const LICENSED_LICENCES = [
  "bodye-licensed-internal",
  "mosart-licensed-internal",
] as const;

export function isLicensed(licence?: string): boolean {
  return (LICENSED_LICENCES as readonly string[]).includes(licence ?? "");
}

/** The short badge shown on a licensed citation chip, or null. */
export function licenceBadge(licence?: string): string | null {
  if (!isLicensed(licence)) return null;
  return licence === "bodye-licensed-internal" ? "BODYE" : "MosArt";
}

/**
 * Whether a ref is a Passive House constant this platform applied because the
 * workbook states no limit — `evidence.record_ref(..., limit_source="bodye_constant")`,
 * minted by `read_file` and `check_compliance`.
 *
 * Like `isLicensed`, a question about the ref and never about its brain. Its lane
 * is `reference_data` and stays Brain B in `LANE_BRAIN`, but a surface that says
 * "BODYE knowledge" because of that lane has flattened the one distinction CLAUDE.md
 * says must be carried: the figure is not from this workbook, and it is not a
 * citation of the standard — only the corpus can cite the standard. Every surface
 * that names a ref's source asks this first.
 *
 * Saved threads carry an older shape. From 9569135 (2026-09-18) `read_file`
 * minted the same fallback record with no `limit_source` at all — the field
 * arrived with #197 — and a persisted ledger is replayed as it was stored. That
 * record is recognisable by its dataset, which only the two fallback call sites in
 * `toolkit.py` mint; `test_web_limit_publication_fixture.py` holds this string to
 * theirs.
 */
export const BODYE_CONSTANT_DATASET = "platform BODYE Classic fallback limits";

export function isBodyEConstantLimit(
  ref: Pick<EvidenceRef, "limit_source" | "kind" | "dataset">,
): boolean {
  if (ref.limit_source === "bodye_constant") return true;
  return ref.limit_source == null && ref.kind === "record" && ref.dataset === BODYE_CONSTANT_DATASET;
}
