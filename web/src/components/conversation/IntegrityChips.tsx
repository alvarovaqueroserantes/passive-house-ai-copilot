/**
 * Integrity chips (Wave 3 / U10) — the four counters the backend already
 * publishes per turn, shown to the person who asked the question.
 *
 * NO NEW ROUTE, and that is the whole design. `/ops/turns` totals
 * `citation_value_mismatches`, `unresolved_citations`, `tool_failures` and
 * `refused_calls` for an operator (main.py:876-877); the same four keys ride on
 * every `done.usage` (brain.py:5057, 5066, 5115, 5117) and are persisted per
 * message in `usage_json`. Until now the client folded four of that dict's keys
 * into one boolean (`turnCut`) and dropped the rest at the `Turn` boundary. This
 * is a pure read of what was already there — see `Turn.usage`.
 *
 * **A ZERO MUST NOT RENDER AS A CHIP.** These are integrity signals; a permanent
 * "0 mismatches" badge is decoration, and decoration in the place a warning
 * appears is how a reader learns to stop looking there. `integrityFlags` returns
 * only counters that have something to say, and `IntegrityChips` renders nothing
 * at all when the list is empty. The *sentence* "no integrity flags on this
 * turn" is not suppressed — it lives in the trajectory panel, which the reader
 * opens deliberately and where the absence of flags is an answer to a question
 * they asked.
 *
 * TWO SEVERITIES, because these four are not one kind of fact. A citation whose
 * value contradicts its ref, or a ref the model invented, is the ANSWER being
 * wrong about its own evidence — the failure this platform exists to prevent,
 * and it takes the fail palette. A tool that failed or a call the platform
 * refused before dispatch is the LOOP coping, which is expected, visible in the
 * activity cards already, and takes the warn palette. Flattening the two into
 * one colour would make a refused call — routine, and often the loop being
 * clever — look exactly like a fabricated number.
 */
"use client";
import { useState } from "react";
import { useI18n } from "@/lib/i18n";
import { formatCompact } from "@/lib/format";

/** How loudly a counter should read. `answer` = the answer contradicted its own
 *  evidence; `operational` = the loop hit something and coped. */
export type IntegritySeverity = "answer" | "operational";

export interface IntegrityCounter {
  /** The key in `done.usage` / `messages.usage_json`. */
  usageKey: string;
  labelKey: string;
  titleKey: string;
  severity: IntegritySeverity;
}

/** The four, most severe first. Fixed order: a chip row whose members move
 *  around between turns is one a reader has to re-read every time. */
export const INTEGRITY_COUNTERS: readonly IntegrityCounter[] = [
  {
    usageKey: "citation_value_mismatches",
    labelKey: "integrity.citationValueMismatches",
    titleKey: "integrity.citationValueMismatchesTitle",
    severity: "answer",
  },
  {
    usageKey: "unresolved_citations",
    labelKey: "integrity.unresolvedCitations",
    titleKey: "integrity.unresolvedCitationsTitle",
    severity: "answer",
  },
  {
    usageKey: "tool_failures",
    labelKey: "integrity.toolFailures",
    titleKey: "integrity.toolFailuresTitle",
    severity: "operational",
  },
  {
    usageKey: "refused_calls",
    labelKey: "integrity.refusedCalls",
    titleKey: "integrity.refusedCallsTitle",
    severity: "operational",
  },
] as const;

export interface IntegrityFlag extends IntegrityCounter {
  n: number;
}

// ── which figures, not how many ───────────────────────────────────────────────

/**
 * One figure that contradicted the ref cited for it.
 *
 * `brain.py` has published these since the counter existed — `_value_mismatches`
 * returns `{figure, ref, value, label}` per mismatch and `usage
 * ["citation_value_mismatch_details"]` carries the first
 * `MAX_MISMATCH_DETAILS` (8) of them. Its own comment says why: "The count is
 * the metric; the pairs are what makes it auditable. Test 7 left 6 mismatches
 * across four turns and no way to see which sentences they were."
 *
 * The client read the count and dropped the pairs, so the reader was told an
 * answer contradicted its evidence and given no way to find out where.
 */
export interface MismatchDetail {
  figure: number;
  ref: string;
  value: number;
  label: string;
}

/** The usage key whose chip can be opened. One today; the list is the contract. */
const DETAILED: Record<string, string> = {
  citation_value_mismatches: "citation_value_mismatch_details",
};

/**
 * The details for a counter, or `[]`.
 *
 * Every field is checked, and nothing is coerced — the same rule
 * `integrityFlags` states for the counts, and for the same reason: a row here
 * names a figure the answer printed and a value a cell holds, so a repaired one
 * would be this component inventing the very kind of claim it exists to expose.
 * A malformed entry is dropped, not patched.
 */
export function mismatchDetails(
  usage: Record<string, unknown> | undefined,
  usageKey: string,
): MismatchDetail[] {
  const key = DETAILED[usageKey];
  if (!usage || !key) return [];
  const raw = usage[key];
  if (!Array.isArray(raw)) return [];
  const out: MismatchDetail[] = [];
  for (const entry of raw) {
    if (typeof entry !== "object" || entry === null) continue;
    const e = entry as Record<string, unknown>;
    if (typeof e.figure !== "number" || !Number.isFinite(e.figure)) continue;
    if (typeof e.value !== "number" || !Number.isFinite(e.value)) continue;
    if (typeof e.ref !== "string" || !e.ref) continue;
    out.push({
      figure: e.figure,
      ref: e.ref,
      value: e.value,
      label: typeof e.label === "string" ? e.label : "",
    });
  }
  return out;
}

/**
 * The counters worth showing for this turn — those, and only those, that the
 * server stated AND that are greater than zero.
 *
 * `typeof v === "number"` and nothing looser, deliberately. These values are
 * `json.dumps` of Python ints; anything else in that slot is a wire defect, and
 * the coercions a looser rule would drag in are all wrong here — `Number("")`
 * and `Number(" ")` are `0`, `Number(true)` is `1`, and a chip reading
 * "1 unresolved citation" produced by a boolean would be a fabricated count
 * standing exactly where a real one belongs. A display must not repair its
 * input; it must show what arrived, or nothing.
 *
 * `undefined` in, `[]` out — same as a clean turn, and callers that need to tell
 * "clean" from "not stated" check `usage` itself. `Turn.usage` is absent on a
 * streaming turn, a stopped or errored turn, and a pre-Wave-0 stored row.
 */
export function integrityFlags(
  usage: Record<string, unknown> | undefined,
): IntegrityFlag[] {
  if (!usage) return [];
  const out: IntegrityFlag[] = [];
  for (const c of INTEGRITY_COUNTERS) {
    const v = usage[c.usageKey];
    if (typeof v !== "number" || !Number.isFinite(v) || v <= 0) continue;
    out.push({ ...c, n: v });
  }
  return out;
}

const PALETTE: Record<IntegritySeverity, { fg: string; bg: string; border: string }> = {
  answer: {
    fg: "var(--col-fail)",
    bg: "var(--col-fail-bg)",
    border: "var(--col-fail-border)",
  },
  operational: {
    fg: "var(--col-warn)",
    bg: "var(--col-warn-bg)",
    border: "var(--col-warn-border)",
  },
};

export function IntegrityChips({ usage }: { usage?: Record<string, unknown> }) {
  const { t, locale } = useI18n();
  /** The counter whose details are open, if any. One at a time: two open lists
   *  of contradicted figures in a turn footer is a wall, not a disclosure. */
  const [open, setOpen] = useState<string | null>(null);
  const flags = integrityFlags(usage);
  if (flags.length === 0) return null;

  const openFlag = flags.find((f) => f.usageKey === open);
  const openDetails = openFlag ? mismatchDetails(usage, openFlag.usageKey) : [];

  return (
    <div className="flex flex-col items-start gap-1.5">
    <ul
      // Explicit: Safari drops the implicit list role from a `ul` whose
      // `list-style` is `none`, taking every chip's listitem role with it —
      // and `aria-label` on a role-less element announces nothing.
      role="list"
      aria-label={t("integrity.title")}
      className="m-0 flex list-none flex-wrap items-center gap-1.5 p-0"
    >
      {flags.map((f) => {
        const label = t(f.labelKey);
        const colors = PALETTE[f.severity];
        const details = mismatchDetails(usage, f.usageKey);
        const isOpen = open === f.usageKey;
        return (
          <li
            key={f.usageKey}
            // The visible chip is "{n} {label}" — U8 kept every label a bare
            // noun phrase precisely so the number could sit beside it, rather
            // than encoding singular/plural agreement for two languages inside
            // one string. `aria-label` restates it as "{label}: {n}" for a
            // reader who gets no visual grouping. `listitem` takes an
            // accessible name, so this needs no role hack.
            aria-label={t("integrity.chipAria", { label, n: f.n })}
            title={t(f.titleKey)}
            className="inline-flex cursor-help items-baseline gap-1 rounded-full border px-2 text-2xs"
            style={{ color: colors.fg, background: colors.bg, borderColor: colors.border }}
          >
            <span aria-hidden className="tabular font-bold">
              {f.n}
            </span>
            <span aria-hidden>{label}</span>
            {details.length > 0 && (
              // A BUTTON INSIDE the chip, not the chip made clickable. The `li`
              // carries the accessible name of the count; a control nested in it
              // gets its own name and its own `aria-expanded`, and a reader
              // tabbing the footer finds one thing to press rather than a list
              // item that happens to react.
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? null : f.usageKey)}
                className="ml-0.5 cursor-pointer border-0 bg-transparent p-0 text-2xs underline decoration-dotted underline-offset-2 focus-ring"
                style={{ color: colors.fg }}
              >
                {t(isOpen ? "integrity.mismatchDetailsHide" : "integrity.mismatchDetails")}
              </button>
            )}
          </li>
        );
      })}
    </ul>
    {openFlag && openDetails.length > 0 && (
      <div
        className="max-w-(--measure) rounded-md border border-(--status-fail-border) bg-(--status-fail-bg) px-2.5 py-2"
        style={{ color: "var(--col-fail)" }}
      >
        <p className="m-0 mb-1 text-2xs font-semibold uppercase tracking-widest">
          {t("integrity.mismatchTitle")}
        </p>
        <ul className="m-0 flex list-none flex-col gap-1 p-0 text-xs">
          {openDetails.map((d, i) => (
            <li key={`${d.ref}-${i}`}>
              {/* The ref id when the ledger gave the ref no label. `sp_`-style
                  ids mean nothing to a reader, which is why the labelled form is
                  preferred — but an unlabelled mismatch is still one the reader
                  is entitled to see. */}
              {t(d.label ? "integrity.mismatchRow" : "integrity.mismatchRowBare", {
                figure: formatCompact(d.figure, locale),
                value: formatCompact(d.value, locale),
                label: d.label,
                ref: d.ref,
              })}
            </li>
          ))}
        </ul>
        {openFlag.n > openDetails.length && (
          // The server keeps at most `MAX_MISMATCH_DETAILS` (8). A list shorter
          // than the count is not a list with something missing silently.
          <p className="m-0 mt-1 text-2xs opacity-80">
            {t("integrity.mismatchCapped", { n: openFlag.n })}
          </p>
        )}
      </div>
    )}
    </div>
  );
}
