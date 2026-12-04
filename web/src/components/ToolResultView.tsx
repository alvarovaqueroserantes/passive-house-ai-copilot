/**
 * Structured renderers for the five tool payloads that carry the richest shape:
 * kpi_breakdown, change_plan, list_component_options, trace_impact, read_result.
 *
 * Mirrors the payload builders in ai-svc/app/toolkit.py verbatim (field names,
 * not shapes invented here) — kpi_breakdown() ~L465, change_plan() ~L1176,
 * list_component_options() ~L1298, trace_impact() ~L765, read_result() ~L4770.
 * `data` on the wire is `unknown` (ToolResultEvent.data); the interfaces below
 * are optional-field mirrors, not a contract the backend is bound to — every
 * read is defensive.
 *
 * Every other tool keeps the raw-JSON fallback, which lives in
 * conversation/ToolActivity.tsx — this line said "Conversation.tsx" until U5,
 * three waves after R3/W2 moved the card out of it.
 *
 * `read_result` (Wave 2 / T3, 2026-08-28) is here for a different reason from
 * the other four. They earn a card by being RICH; it earns one by being LONG —
 * its payload carries up to 5,000 characters of recovered text under `text`, and
 * the fallback path renders `JSON.stringify(data, null, 2).slice(0, 2000)`,
 * which shows a JSON-escaped fraction of the page (`\n` as two literal
 * characters) in a 200px box and drops the rest without saying so. It is also
 * the one payload where the surrounding facts ARE the content: which slice, of
 * what total, and whether anything is left.
 */
"use client";
import { Component, useState, type ComponentType, type ReactNode } from "react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Check, ChevronRight } from "lucide-react";
import { Badge, Card, TableScroll } from "@/components/ui";
import { SaveWorkbook } from "./conversation/SaveWorkbook";
import { BodyEConstantLimitTag } from "./SourceBadge";
import { formatCompact, formatCount, formatFixed, formatPercent } from "@/lib/format";
import type { Locale } from "@/lib/i18n";

/** What a structured view is rendered with.
 *
 *  `onCoordinateClick` is optional ON THE MAP'S VALUE TYPE rather than a
 *  parameter every member is obliged to declare, because `read_result` is the
 *  one member whose payload carries no coordinate. Giving `ReadResultView` a
 *  callback parameter it never calls would reintroduce, at the prop level, the
 *  same unlinked-declarations drift this map removes at the name level — so
 *  `ReadResultView` declares `{ data }` and nothing else.
 *
 *  The DISPATCH below still hands every view the same props, and that is the
 *  registry working rather than a leak: one call site, one shape, so a new view
 *  is one map entry and not an edit here. React drops a prop the callee does not
 *  destructure, and no view spreads its props onto a DOM node — measured by a
 *  reviewer at 1,204 render comparisons across 43 tool names and 14 payload
 *  shapes, 0 differences against the pre-registry tree.
 *
 *  This paragraph is here because the previous version of this comment argued
 *  the dispatch was conditional when it never was. A file whose subject is
 *  declarations that drift apart from their use must not ship a comment that
 *  has drifted from the line under it. */
interface ToolViewProps {
  data: Record<string, unknown>;
  onCoordinateClick?: (c: string) => void;
}

/** The CARD key domain, declared ONCE.
 *
 *  **Re-keyed from the tool NAME to the card the producer declared (Wave 3 /
 *  U5).** The map used to hold five tool names against 27 tools — a list
 *  somebody had to remember to edit when the 28th tool arrived, and the client
 *  deciding, on its own, which view a payload the backend built belongs in. The
 *  key is now `ToolResultEvent.card`, produced by `ToolSpec.presentation_meta`
 *  and emitted by `events.tool_result`. A tool knows the shape of its own
 *  output; this file knows how to draw seven shapes.
 *
 *  **The re-key is 1:1 and was measured, not assumed.** From `ai-svc/`:
 *
 *      ./.venv/Scripts/python.exe -c "import app.tool_specs; from app import \
 *        tool_spec; r = tool_spec.REGISTRY; print(len(r)); \
 *        [print(n, r.get(n).presentation_meta({}, {'x': 1})) for n in \
 *         sorted(r.names()) if r.get(n).presentation_meta]"
 *
 *  → 27 specs, of which exactly five declare a card, and they are exactly the
 *  five that had a view here: `change_plan {'card': 'recalc'}`,
 *  `kpi_breakdown {'card': 'kpis'}`,
 *  `list_component_options {'card': 'options'}`, `read_result {'card': 'text'}`,
 *  `trace_impact {'card': 'graph'}`. So no view is lost and none is gained — the
 *  same five payloads reach the same five components, by a key the producer
 *  chose. Re-keying BEFORE those declarations landed would have yielded `generic`
 *  for all 27 and deleted five working views; that ordering was the whole risk.
 *
 *  **Two of the seven card kinds are deliberately absent**, and their absence is
 *  the contract working rather than a gap: `generic` means "no declared view —
 *  render the payload plainly", so a key for it would be a contradiction; and
 *  `compliance` is declared by no spec today, so nothing can arrive carrying it.
 *  Both fall through to the caller's raw-JSON fallback, which is the same path an
 *  unrecognised card takes.
 *
 *  **One key domain, not two.** The tool name is NOT kept as a fallback key. Two
 *  keys with nothing relating them is precisely the drift R3 removed when it
 *  replaced a `STRUCTURED_TOOLS` Set and an unrelated `switch`: a name in the Set
 *  but missing from the switch made `ToolResultView` return `null` into an
 *  already-committed bordered panel, and the user got an empty expanded box.
 *  Adding a view is one entry here plus one `presentation_meta` there, and the
 *  backend's own group tests hold that biconditional (a spec declares a card if
 *  and only if its tool has a view) — so forgetting half of it is red, not blank.
 *
 *  **The constant keeps the name `TOOL_VIEWS` even though its keys are now
 *  cards, and that is a measured decision rather than an oversight.** FOUR
 *  backend test modules parse THIS FILE as source text — they cannot import TSX
 *  and will not make a Python gate depend on `node_modules` — and every one of
 *  them locates the literal by the string `const TOOL_VIEWS`. Measured
 *  2026-08-31, from `ai-svc/`:
 *
 *      ./.venv/Scripts/python.exe -m pytest -q -p no:randomly \
 *        tests/test_tool_specs_change_eval.py tests/test_tool_specs_compliance.py \
 *        tests/test_tool_specs_file_reading.py \
 *        tests/test_tool_specs_graph_and_compare.py tests/test_tool_specs_spill.py
 *
 *  with the constant renamed to `CARD_VIEWS`: **15 failed, 473 passed**. With the
 *  name kept and only the KEYS re-keyed: **5 failed, 483 passed**. The 10-test
 *  difference is entirely `test_tool_specs_file_reading.py` and
 *  `test_tool_specs_graph_and_compare.py`, whose authors deliberately built their
 *  lookup to accept EITHER key domain — file_reading's `_view_for` says so in as
 *  many words, "pinning the domain itself would turn this backend file red the
 *  moment the frontend does exactly what it was asked to do — in a file whose
 *  writer cannot edit this one." Renaming the constant would defeat that
 *  engineering for a cosmetic gain.
 *
 *  The residual 5 are irreducible and are NOT this unit's to fix: `change_eval`,
 *  `compliance` and `spill` assert the tool-NAME domain directly (`spec.name in
 *  views`, `views.get("read_result")`), which is the contract this re-key
 *  deliberately changes. `test_tool_specs_change_eval.py::_tool_views` says what
 *  is owed, in its own docstring: "If W3.2 replaces this registry with a
 *  card-keyed one, this raises, loudly and correctly: the rule below then has to
 *  be re-pointed at the new registry by hand." **Rename this constant only in the
 *  same edit that re-points all four parsers** — not before, and not alone.
 *
 *  Declared above the components it names on purpose — the shape of the file is
 *  unchanged and the key domain still reads at the top — and that is safe
 *  because `function` declarations are hoisted and initialised before any
 *  statement in the module body runs. */
/** `check_compliance` — the product's verdict surface, and until now a JSON blob.
 *
 * THE CARD KIND EXISTED AND NAMED NOTHING. `events.CardKind` has carried
 * `compliance` — "criteria, limits and pass/fail against a named standard" —
 * since the vocabulary was frozen at seven, and `tool_specs/compliance.py` says
 * in as many words why it stayed undeclared: *"NOT declared, because no such view
 * exists to name"*. That was the honest order — a card naming a panel nobody can
 * open is a contract with no other party — and this is the other half of it.
 *
 * What the payload does that a generic dump destroys:
 *
 *  * **`limits_source` is the two-brain rule made concrete.** A limit read out of
 *    the workbook and a limit read out of the BODYE corpus are different claims,
 *    and this platform's first rule is that the user is entitled to see which one
 *    is being made. It leads the card for that reason, not for symmetry.
 *  * **`binding_criterion` is the answer.** A table of eight rows where one of
 *    them decides the verdict is a table the reader has to solve; the binding one
 *    is called out above it.
 *  * **`unknowns` are not failures**, and a card that renders them as red rows
 *    would turn "we could not read this" into "this does not comply" — the exact
 *    confusion the `incomplete` verdict exists to prevent.
 *  * **`disclaimer` is required by the output schema** and is a guardrail, not a
 *    footer. It renders every time, unconditionally.
 */
function ComplianceView({
  data,
  onCoordinateClick,
}: { data: Record<string, unknown>; onCoordinateClick?: (c: string) => void }) {
  const { t, locale } = useI18n();
  // `Array.isArray`, for the reason the `steps` guard above records: `??`
  // admits a non-array and the `.map` then throws through the whole bubble.
  const criteria = Array.isArray(data.criteria)
    ? (data.criteria as Record<string, unknown>[])
    : [];
  const unknowns = Array.isArray(data.unknowns) ? (data.unknowns as unknown[]) : [];
  const binding = data.binding_criterion as Record<string, unknown> | undefined;
  const verdict = String(data.verdict ?? "");
  const standard = (data.selected_standard as Record<string, unknown> | undefined);

  // The eighth inline {c,bg,b} triple in this file — now the shared tone name.
  // Anything that is neither a pass nor a fail is a warn, deliberately: an
  // incomplete verdict must not be dressed as a passing one.
  const tone: "pass" | "fail" | "warn" =
    verdict === "pass" ? "pass" : verdict === "fail" ? "fail" : "warn";

  return (
    <div>
      {/* The verdict, and the standard it is a verdict against. Neither means
          anything without the other. */}
      <div className="flex items-baseline gap-2 flex-wrap mb-2.5">
        <Badge tone={tone} variant="tag" size="md" className="font-bold uppercase tracking-wide">
          {t(`tool.compliance.verdict.${verdict || "incomplete"}`)}
        </Badge>
        <span className="font-semibold">
          {/* `standard_name` FIRST. The object is `additionalProperties: false`
              with `standard_name` required and NO `label`, so this expression
              always fell through to the enum — the reader saw "enerphit" while
              the payload carried "30-BODYE Low Energy Building", which is the
              string the workbook's own selector holds. `label` is kept ahead of
              the enum in case a producer ever adds it, but it cannot be reached
              by today's schema. */}
          {String(standard?.standard_name ?? standard?.label ?? data.standard ?? "")}
        </span>
        {data.limits_source ? (
          <span
            title={String(data.limits_note ?? "")}
            className="ml-auto text-2xs text-text-muted border border-border-subtle rounded-sm py-px px-1.5"
          >
            {t("tool.compliance.limitsFrom", { source: String(data.limits_source) })}
          </span>
        ) : null}
      </div>

      <Note>{data.note as string}</Note>

      {/* The row that decides it, above the table rather than inside it. */}
      {binding ? (
        <Card
          level="flat"
          tone={tone}
          padding="none"
          className="mb-2.5 flex flex-wrap items-baseline gap-2 px-2.5 py-2"
        >
          <span
            className={cn(
              "text-2xs font-semibold uppercase tracking-widest",
              tone === "pass" ? "text-(--status-pass)" : tone === "fail" ? "text-(--status-fail)" : "text-(--status-warn)",
            )}
          >
            {t("tool.compliance.binding")}
          </span>
          <span className="font-semibold">{String(binding.criterion ?? "")}</span>
          <CoordButton coordinate={binding.coordinate as string} onCoordinateClick={onCoordinateClick} />
          <span className="tabular ml-auto font-bold">
            {fmtVal(binding.value, locale)}{" "}
            <span className="font-normal text-text-muted">/ {fmtVal(binding.limit, locale)}</span>
            {/* The file path's binding is its row, `limit_source` and all; the
                standard paths' limits are always the workbook's. */}
            <BodyEConstantLimitTag limitSource={binding.limit_source} className="ml-1.5" />
          </span>
        </Card>
      ) : null}

      {criteria.length === 0 ? (
        <p className="text-sm text-text-muted">{t("tool.compliance.noCriteria")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="border-collapse w-full text-sm">
            <tbody>
              {criteria.map((row, i) => {
                const v = String(row.verdict ?? row.status ?? "");
                const rc = v === "pass" ? "var(--col-pass)" : v === "fail" ? "var(--col-fail)" : "var(--col-text-muted)";
                return (
                  <tr key={i} style={{ borderTop: i ? "1px solid var(--col-border)" : "none" }}>
                    <td className="pt-1.5 pr-1.5 pb-1.5 pl-0 w-[3px]">
                      <span style={{ display: "block", width: "3px", height: "1.05rem", background: rc, borderRadius: "1px" }} />
                    </td>
                    <td className="pt-1.5 pr-2 pb-1.5 pl-0">
                      <div>{String(row.label ?? row.criterion ?? "")}</div>
                      {row.coordinate ? (
                        <CoordButton coordinate={row.coordinate as string} onCoordinateClick={onCoordinateClick} />
                      ) : null}
                    </td>
                    <td className="py-1.5 px-2 text-right tabular whitespace-nowrap">
                      {fmtVal(row.value, locale)} <span className="unit">{String(row.unit ?? "")}</span>
                    </td>
                    <td className="py-1.5 px-0 text-right tabular whitespace-nowrap text-text-secondary">
                      {t("tool.compliance.limit", { limit: fmtVal(row.limit, locale) })}
                      <BodyEConstantLimitTag limitSource={row.limit_source} className="ml-1.5" />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* NOT failures. A criterion the platform could not read is a gap in what
          it knows, and rendering it red would turn that into a claim about the
          building — which is what the `incomplete` verdict exists to prevent. */}
      {unknowns.length > 0 ? (
        <p className="mt-2 text-xs text-text-muted">
          {t("tool.compliance.unknowns", { n: unknowns.length })}
        </p>
      ) : null}

      {/* Required by the output schema, and a guardrail rather than a footer. */}
      {data.disclaimer ? (
        <p
          className="mt-2.5 pt-2 border-t border-border-subtle text-xs text-text-secondary leading-relaxed"
        >
          {String(data.disclaimer)}
        </p>
      ) : null}
    </div>
  );
}


/** `evaluate_change` and `sweep_changes` — the numbers this product exists to
 *  produce, and until now a JSON blob truncated at 2,000 characters.
 *
 * These two are the same kind of thing at two sizes: one recalculated variant, or
 * several ranked against each other. They share the `recalc` card because
 * `events.CardKind` glosses it as "a measured before/after from a real
 * recalculation", which is precisely and only what they are. That key was
 * occupied by `ChangePlanView` for three waves — a compromise its own docstring
 * recorded — and the cost was that a 55-second recalculation arrived at the
 * reader as an escaped fragment.
 *
 * FOUR THINGS THIS MUST NOT LOSE, each of them a guardrail rather than a nicety.
 * They are the difference between a card and a prettier dump:
 *
 *  1. **`verification.status` leads.** A recalculation that is not `verified`
 *     must never read like one that is. CLAUDE.md's `ventilation_hr_efficiency`
 *     case is a write that reported `applied`, `not_writable: []` and a verified
 *     recalc — and returned heating +25.5 kWh/(m²a), impossible for a heat
 *     recovery improvement, served as an exact number.
 *  2. **`not_writable` and `partial_write` sit beside the numbers, not under
 *     them.** The `Variants!G614` slot broke the model for any frame and that
 *     artefact reached three real answers. A card that renders the deltas and
 *     hides the slot that did not take is that failure with better typography.
 *  3. **`dead_end` and `dead_end_unproven` are different claims.** One means
 *     every slot was tried and the model broke; the other means the diagnosis
 *     budget was spent on an earlier variant and nobody looked. Rendering them
 *     alike tells the reader a change was tested when it was not.
 *  4. **The disclaimer renders unconditionally.**
 */
function RecalcView({
  data,
  onCoordinateClick,
}: { data: Record<string, unknown>; onCoordinateClick?: (c: string) => void }) {
  const results = data.results as Record<string, unknown>[] | undefined;
  return results
    ? <SweepRows data={data} results={results} />
    : <SingleRecalc data={data} onCoordinateClick={onCoordinateClick} />;
}

/**
 * How a recalculation went, coloured by whether its numbers may be believed.
 *
 * TWO VOCABULARIES REACH THIS CHIP, and it used to know one of them. The single
 * card sends `verification.status`, which `toolkit` builds as `verified` or
 * `no_changes_applied`. Every sweep ROW sends `recalc_status`, straight off
 * `phpp_graph_eval`, whose success value is **`exact`** — with `unverified`,
 * `failed` and `broken_by_change` for the three ways it does not succeed.
 *
 * The test was `status === "verified"`, so every successfully measured sweep
 * variant — the numbers a sweep exists to produce — was painted in the warn
 * palette and captioned "Not verified. Read these numbers as indicative, not
 * exact." The platform was under-claiming its own measurements, and doing it in
 * exactly the place a reader looks to find out whether a number is real. The
 * three failures got that same caption, so a variant that broke the model and a
 * variant that was measured perfectly looked alike.
 *
 * The safe-direction rule is unchanged and is the reason the table is explicit:
 * a status this client has never heard of is weaker than verified, never
 * stronger. Guessing reassuringly is the one mistake this chip must not make.
 */
const RECALC_STATUS: Record<string, { tone: "pass" | "warn" | "fail" }> = {
  // `evaluate_change`, toolkit.py — the unmodified copy reproduced its own cache.
  verified: { tone: "pass" },
  // `sweep_changes`, phpp_graph_eval.py — the same claim, spelled differently.
  exact: { tone: "pass" },
  // Nothing was attempted: warn, not fail. No lever could be written, which is a
  // fact about the request rather than about the workbook.
  no_changes_applied: { tone: "warn" },
  // The workbook does not reproduce outside Excel at all.
  unverified: { tone: "fail" },
  failed: { tone: "fail" },
  // THIS change broke the model; the file is fine. A different claim from
  // `unverified`, and rendering them alike tells the reader a change was tested
  // when it was not.
  broken_by_change: { tone: "fail" },
};

function VerificationChip({ status }: { status?: string }) {
  const { t } = useI18n();
  if (!status) return null;
  const known = RECALC_STATUS[status];
  return (
    <Badge
      tone={known?.tone ?? "warn"}
      variant="tag"
      size="sm"
      className="tracking-wide"
      title={
        known
          ? t(`tool.recalc.verification.${status}`)
          : t("tool.recalc.verification.unrecognised", { status })
      }
    >
      {/* The raw token when this client does not know the status: there is
          nothing honest to translate, and showing what arrived beats inventing
          a word for it. */}
      {known ? t(`tool.recalc.verification.${status}.label`) : status}
    </Badge>
  );
}

/** What did not take. Silent when everything did — but never silent when
 *  something did not, and never below the numbers it qualifies. */
function WriteWarnings({ data }: { data: Record<string, unknown> }) {
  const { t } = useI18n();
  const notWritable = Array.isArray(data.not_writable) ? (data.not_writable as unknown[]) : [];
  const partial = data.partial_write as Record<string, unknown> | undefined;
  // The third warning, and the one that was measured and then never shown. A
  // breaking slot is a write target that takes the WORKBOOK down — CLAUDE.md's
  // `Variants!G614` made PER "improve" by -99.06 and that number reached three
  // real answers. This component's own docstring makes "the slot that did not
  // take sits beside the numbers" its guardrail.
  //
  // `slot_diagnosis.breaking`, NOT `breaking_slots`. The first version read the
  // latter — the field `list_component_options` carries — and a recalc payload
  // has no such key, so the branch was dead on every call. A guard that cannot
  // fire is indistinguishable from one that is switched off, which is a shape
  // this repository has shipped before; the schema is what settled it.
  const diagnosis =
    typeof data.slot_diagnosis === "object" && data.slot_diagnosis !== null
      ? (data.slot_diagnosis as Record<string, unknown>)
      : {};
  const breaking = (Array.isArray(diagnosis.breaking) ? diagnosis.breaking : [])
    .map(String)
    .filter(Boolean);
  if (notWritable.length === 0 && !partial && breaking.length === 0) return null;
  return (
    <div
      className="mt-0 mx-0 mb-2 py-1.5 px-2 rounded-sm text-xs leading-snug text-(--status-warn) bg-(--status-warn-bg) border border-(--status-warn-border)"
    >
      {notWritable.length > 0 && (
        <div>{t("tool.recalc.notWritable", { levers: notWritable.map(String).join(", ") })}</div>
      )}
      {partial ? <div>{t("tool.recalc.partialWrite")}</div> : null}
      {breaking.length > 0 && (
        <div>{t("tool.recalc.breakingSlots", { slots: breaking.join(", ") })}</div>
      )}
    </div>
  );
}

function SingleRecalc({
  data,
  onCoordinateClick: _onCoordinateClick,
}: { data: Record<string, unknown>; onCoordinateClick?: (c: string) => void }) {
  const { t, locale } = useI18n();
  const before = (data.baseline_outputs as Record<string, number> | undefined) ?? {};
  const after = (data.exact_outputs as Record<string, number> | undefined) ?? {};
  const deltas = (data.deltas as Record<string, number> | undefined) ?? {};
  const verification = data.verification as Record<string, unknown> | undefined;
  const applied = Array.isArray(data.applied) ? (data.applied as unknown[]) : [];
  const keys = Object.keys(after).length ? Object.keys(after) : Object.keys(before);

  return (
    <div>
      {/* The customer's own file, with this change applied.
          Under the verification chip on purpose: the chip is the reason the
          button is allowed to exist. A change measured against a baseline the
          platform could not reproduce gets no KPI on screen, and a FILE is a
          stronger claim than a number. */}
      <SaveWorkbook
        fileId={typeof data.file_id === "string" ? data.file_id : undefined}
        changes={
          typeof data.changes === "object" && data.changes !== null
            ? (data.changes as Record<string, unknown>)
            : undefined
        }
        verified={verification?.status === "verified"}
        // The slots this measurement left alone. Without them the artefact's
        // write depends on a process-global cache being warm, and a cold worker
        // would write the slot the number beside this button excluded.
        skipTargets={
          (() => {
            const d =
              typeof data.slot_diagnosis === "object" && data.slot_diagnosis !== null
                ? (data.slot_diagnosis as Record<string, unknown>)
                : {};
            return Array.isArray(d.breaking) ? d.breaking.map(String) : [];
          })()
        }
      />
      <div className="flex items-baseline gap-2 flex-wrap mb-2">
        <VerificationChip status={verification?.status as string | undefined} />
        {applied.length > 0 && (
          <span className="text-sm">
            {t("tool.recalc.applied", { levers: applied.map(String).join(", ") })}
          </span>
        )}
      </div>

      <WriteWarnings data={data} />
      <Note>{data.effect as string}</Note>

      {keys.length === 0 ? (
        <p className="text-sm text-text-muted">{t("tool.recalc.noOutputs")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="border-collapse w-full text-sm">
            <thead>
              <tr className="text-text-muted text-2xs uppercase tracking-widest">
                <th className="text-left pt-0 pr-2 pb-1 pl-0 font-medium">{t("tool.recalc.kpi")}</th>
                <th className="text-right pt-0 px-2 pb-1 font-medium">{t("tool.recalc.before")}</th>
                <th className="text-right pt-0 px-2 pb-1 font-medium">{t("tool.recalc.after")}</th>
                <th className="text-right pt-0 px-0 pb-1 font-medium">{t("tool.recalc.delta")}</th>
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => {
                const d = deltas[k];
                const dc = typeof d === "number" && d !== 0
                  ? (d < 0 ? "var(--col-pass)" : "var(--col-fail)")
                  : "var(--col-text-muted)";
                return (
                  <tr key={k} className="border-t border-border-subtle">
                    <td className="pt-1.5 pr-2 pb-1.5 pl-0">{k}</td>
                    <td className="py-1.5 px-2 text-right tabular text-text-secondary">{fmtVal(before[k], locale)}</td>
                    <td className="py-1.5 px-2 text-right tabular font-semibold">{fmtVal(after[k], locale)}</td>
                    <td style={{ padding: "0.3rem 0", textAlign: "right", fontVariantNumeric: "tabular-nums", color: dc }}>
                      {typeof d === "number" ? `${d > 0 ? "+" : ""}${fmtVal(d, locale)}` : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {data.disclaimer ? (
        <p className="mt-2.5 pt-2 border-t border-border-subtle text-xs text-text-secondary leading-relaxed">
          {String(data.disclaimer)}
        </p>
      ) : null}
    </div>
  );
}

function SweepRows({
  data,
  results,
}: { data: Record<string, unknown>; results: Record<string, unknown>[] }) {
  const { t, locale } = useI18n();
  return (
    <div>
      <div className="flex items-baseline gap-2 flex-wrap mb-2">
        <span className="font-semibold text-sm">
          {t("tool.recalc.variants", { n: results.length })}
        </span>
        {data.ranked_by ? (
          <span className="text-xs text-text-muted">
            {t("tool.recalc.rankedBy", { key: String(data.ranked_by) })}
          </span>
        ) : null}
      </div>

      <Note>{data.note as string}</Note>

      {results.map((r, i) => {
        // A dead end nobody diagnosed is not a dead end. `dead_end` means every
        // slot was tried and the model broke; `dead_end_unproven` means the
        // diagnosis budget was spent on an earlier variant of the same lever.
        const proven = r.dead_end as Record<string, unknown> | undefined;
        const unproven = r.dead_end_unproven as Record<string, unknown> | undefined;
        const changes = (r.changes as Record<string, unknown> | undefined) ?? {};
        const deltas = (r.deltas as Record<string, number> | undefined) ?? {};
        return (
          <div
            key={i}
            className="border border-border-subtle rounded-md py-2 px-2.5 mb-1.5"
          >
            <div className="flex items-baseline gap-2 flex-wrap">
              <span className="text-sm font-semibold">
                {Object.entries(changes).map(([k, v]) => `${k} = ${String(v)}`).join(", ") || `#${i + 1}`}
              </span>
              <VerificationChip status={r.recalc_status as string | undefined} />
              <span className="ml-auto flex gap-2.5 tabular text-xs">
                {/* EVERY DELTA, not the first three. These are the measured
                    KPI changes a sweep exists to produce — the numbers this
                    product is for — and they were cut to three per variant with
                    no marker and no way to see the rest. A handful of KPIs is
                    not a list that needs a ceiling. */}
                {Object.entries(deltas).map(([k, d]) => (
                  <span key={k} style={{ color: d < 0 ? "var(--col-pass)" : d > 0 ? "var(--col-fail)" : "var(--col-text-muted)" }}>
                    {k} {d > 0 ? "+" : ""}{fmtVal(d, locale)}
                  </span>
                ))}
              </span>
            </div>
            <WriteWarnings data={r} />
            {proven ? (
              <p className="mt-1 mx-0 mb-0 text-xs text-(--status-fail)">
                {t("tool.recalc.deadEnd")}
              </p>
            ) : null}
            {unproven ? (
              <p className="mt-1 mx-0 mb-0 text-xs text-(--status-warn)">
                {t("tool.recalc.deadEndUnproven")}
              </p>
            ) : null}
          </div>
        );
      })}

      {data.disclaimer ? (
        <p className="mt-2.5 pt-2 border-t border-border-subtle text-xs text-text-secondary leading-relaxed">
          {String(data.disclaimer)}
        </p>
      ) : null}
    </div>
  );
}


// ── the three cards added 2026-09-01 ─────────────────────────────────────────
//
// `cells`, `passages` and `findings` take 7 of the 19 tools that reached the
// reader as a `<pre>` of raw JSON, clipped at 200 px by ToolActivity.
//
// Two shared primitives come first, and `CellTable` has TWO consumers on purpose:
// `CellsView`'s five producers and `FindingsView`'s `dormant_terms`, which is a
// cell list wearing another name. A primitive with one consumer is a function
// with extra steps.

interface CellRow {
  coordinate?: unknown;
  value?: unknown;
  label?: unknown;
  sheet?: unknown;
  formula?: unknown;
  named_range?: unknown;
  taxonomy?: unknown;
  reaches_kpi?: unknown;
  switched_off_by?: unknown;
}

/** The columns this particular set of rows actually carries.
 *
 *  DERIVED, not declared, because the five producers of `cells` do not agree on
 *  the row: `find_cells.cells[]` has no `sheet` and no `formula`;
 *  `locate_concept.results[]` carries thirteen fields. A fixed column list would
 *  draw an empty `Formula` column over every `find_cells` result — a column of
 *  em-dashes saying "we have no formula for this cell" when the truth is "this
 *  tool does not return formulas". */
const CELL_COLUMNS: readonly (keyof CellRow)[] = [
  // `switched_off_by` is here because `FindingsView` renders `dormant_note`
  // verbatim — "Check `switched_off_by` before judging which" — directly above
  // this table. The panel was instructing the reader to check a field it did not
  // show. The column is DERIVED like every other one (see below), so it costs
  // nothing on the rows that do not carry it.
  "coordinate", "value", "label", "sheet", "named_range", "taxonomy", "reaches_kpi",
  "switched_off_by",
];
const CELL_COLUMN_KEY: Record<string, string> = {
  coordinate: "tool.cells.coordinate",
  value: "tool.cells.value",
  label: "tool.cells.label",
  sheet: "tool.cells.sheet",
  named_range: "tool.cells.namedRange",
  taxonomy: "tool.cells.taxonomy",
  reaches_kpi: "tool.cells.reachesKpi",
  switched_off_by: "tool.cells.switchedOffBy",
};

/** `switched_off_by` is a LIST OF DICTS, not a string.
 *
 *  `derivation.py:723-746` builds it as `[{coordinate, value, label,
 *  named_range, is_input}]` and `tool_specs/file_reading.py`'s schema REQUIRES
 *  that object shape — so `cellText`'s closing `String(v)` rendered
 *  `[object Object],[object Object]` on the one card that carries the field. The
 *  test written beside it passed because it supplied a bare string, which no
 *  producer emits: a fixture production never sends, again.
 *
 *  Rendered as the COORDINATES, because that is exactly what the reader is told
 *  to look at — `dormant_note` says "Check `switched_off_by` before judging
 *  which" — and a coordinate is the part they can act on. A row that already
 *  holds a plain string still renders as itself.
 */
function switchedOffText(v: unknown): string {
  if (!Array.isArray(v)) return String(v ?? "");
  const out = v
    .map((e) =>
      e && typeof e === "object"
        ? String((e as Record<string, unknown>).coordinate ?? "")
        : String(e ?? ""),
    )
    .filter(Boolean)
    .join(", ");
  return out || "—";
}

function cellText(v: unknown, yes: string, key?: string): string {
  if (key === "switched_off_by") return switchedOffText(v);
  if (v == null || v === "") return "—";
  if (typeof v === "boolean") return v ? yes : "—";
  if (typeof v === "number") return Number.isFinite(v) ? String(v) : "—";
  return String(v);
}

function CellTable({
  rows,
  onCoordinateClick,
}: {
  rows: CellRow[];
  onCoordinateClick?: (c: string) => void;
}) {
  const { t } = useI18n();
  if (rows.length === 0) {
    return (
      <p className="my-1.5 mx-0 text-sm text-text-secondary">
        {t("tool.cells.none")}
      </p>
    );
  }
  const columns = CELL_COLUMNS.filter((c) =>
    rows.some((r) => {
      const v = r[c];
      // An EMPTY list is not a value. Without this an all-empty
      // `switched_off_by` would add a column of dashes to every dormant table.
      return v != null && v !== "" && !(Array.isArray(v) && v.length === 0);
    }),
  );

  return (
    <div className="overflow-x-auto">
      <table className="border-collapse w-full text-xs">
        <thead>
          <tr>
            {columns.map((c) => (
              <th
                key={String(c)}
                className="text-left pt-0.5 pr-2 pb-0.5 pl-0 font-semibold text-text-muted whitespace-nowrap border-b border-border-subtle"
              >
                {t(CELL_COLUMN_KEY[String(c)] ?? String(c))}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {columns.map((c) => (
                <td
                  key={String(c)}
                  style={{
                    padding: "3px 8px 3px 0",
                    verticalAlign: "top",
                    fontVariantNumeric: c === "value" ? "tabular-nums" : undefined,
                  }}
                >
                  {c === "coordinate" ? (
                    // The whole reason a cell list is worth a card rather than a
                    // <pre>: `page.tsx` wires `onCoordinateClick` to the Cell
                    // Inspector, so this is the entry point from a conversation
                    // into the workbook. A <pre> is not clickable.
                    <CoordButton
                      coordinate={typeof r.coordinate === "string" ? r.coordinate : undefined}
                      onCoordinateClick={onCoordinateClick}
                    />
                  ) : (
                    <span className="text-text-secondary">
                      {cellText(r[c], t("tool.cells.yes"), String(c))}
                    </span>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The completeness footer — the guardrail, where the table is the garnish.
 *
 *  A list that is a SAMPLE has to say so, and two of `cells`' five producers
 *  cannot say it themselves. `get_node_neighbors` emits `reached` and
 *  `truncated` as its fifth and sixth scalars, so `brain._summarise`'s four
 *  slots never reach them AND they sit past ToolActivity's 2,000-character
 *  slice, which prints no notice that it cut anything. `locate_concept` is
 *  worse: it has no truncation flag at all, and its `hit_count` is `len(rows)` —
 *  the count of what you are looking at, wearing the name of a count of what
 *  exists. Hence `shownOnly`, which relabels that number rather than repeating
 *  it. */
function ResultCount({
  returned,
  matchCount,
  reached,
  scanned,
  truncated,
  scanCapped,
  shownOnly,
}: {
  returned?: number | null;
  matchCount?: number | null;
  reached?: number | null;
  scanned?: number | null;
  truncated?: boolean;
  scanCapped?: boolean;
  shownOnly?: boolean;
}) {
  const { t, locale } = useI18n();
  const bits: { text: string; title?: string; warn?: boolean }[] = [];

  if (shownOnly && matchCount != null) {
    bits.push({
      text: t("tool.count.shownOnly", { n: fmtCount(matchCount, locale) }),
      title: t("tool.count.shownOnlyTitle"),
      warn: true,
    });
  } else {
    if (returned != null) bits.push({ text: t("tool.count.returned", { n: fmtCount(returned, locale) }) });
    if (matchCount != null && matchCount !== returned) {
      bits.push({ text: t("tool.count.of", { n: fmtCount(matchCount, locale) }) });
    }
  }
  if (reached != null) bits.push({ text: t("tool.count.reached", { n: fmtCount(reached, locale) }) });
  if (scanned != null) bits.push({ text: t("tool.count.scanned", { n: fmtCount(scanned, locale) }) });
  if (truncated) {
    bits.push({
      text: t("tool.count.truncated"),
      title: t("tool.count.truncatedTitle"),
      warn: true,
    });
  }
  if (scanCapped) bits.push({ text: t("tool.count.scanCapped"), warn: true });
  if (bits.length === 0) return null;

  return (
    <p
      className="mt-1.5 mx-0 mb-0 text-2xs flex gap-2.5 flex-wrap tabular text-text-secondary"
    >
      {bits.map((b, i) => (
        <span
          key={i}
          title={b.title}
          style={b.warn ? { color: "var(--col-warn)", fontWeight: 600 } : undefined}
        >
          {b.text}
        </span>
      ))}
    </p>
  );
}

/** `cells` — five producers: find_cells, search_nodes, trace_cell,
 *  get_node_neighbors, locate_concept.
 *
 *  Reads whichever row list the payload carries; the three graph tools call it
 *  `nodes`, `find_cells` calls it `cells`, `locate_concept` calls it `results`.
 *  First present wins, and no producer emits two. */
function CellsView({ data, onCoordinateClick }: ToolViewProps) {
  const { t, locale } = useI18n();
  const rowsRaw =
    (Array.isArray(data.cells) && data.cells) ||
    (Array.isArray(data.nodes) && data.nodes) ||
    (Array.isArray(data.results) && data.results) ||
    [];
  const rows = (rowsRaw as unknown[]).filter(
    (r): r is CellRow => typeof r === "object" && r !== null,
  );

  const center = typeof data.center === "string" ? data.center : null;
  const direction = typeof data.direction === "string" ? data.direction : null;
  const depth = intOrNull(data.depth);
  const edges = Array.isArray(data.edges) ? data.edges.length : null;
  const note = typeof data.note === "string" ? data.note : "";
  // `locate_concept` has no `truncated` and its `hit_count` is the SHOWN count.
  const shownOnly = data.truncated === undefined && intOrNull(data.hit_count) != null;

  return (
    <div>
      {(center || direction || depth != null) && (
        <p className="mt-0 mx-0 mb-1.5 text-xs text-text-secondary">
          {center && (
            <span className="mr-2.5">{t("tool.cells.center", { coord: center })}</span>
          )}
          {direction && (
            <span className="mr-2.5">
              {t("tool.cells.direction", { dir: direction })}
            </span>
          )}
          {depth != null && <span>{t("tool.cells.depth", { n: depth })}</span>}
        </p>
      )}

      <CellTable rows={rows} onCoordinateClick={onCoordinateClick} />

      <ResultCount
        returned={intOrNull(data.returned)}
        matchCount={intOrNull(data.match_count) ?? intOrNull(data.hit_count)}
        reached={intOrNull(data.reached)}
        scanned={intOrNull(data.scanned)}
        truncated={data.truncated === true}
        scanCapped={data.scan_capped === true}
        shownOnly={shownOnly}
      />

      {edges != null && edges > 0 && (
        // A STATED loss, not a silent one. `get_node_neighbors.edges[]` is the
        // only top-level edge list in the registry and a cell table cannot draw
        // topology; saying so costs one line, and splitting that tool into its
        // own card for one field costs more than it buys.
        <p className="mt-1.5 mx-0 mb-0 text-2xs text-text-muted">
          {t("tool.cells.edges", { n: fmtCount(edges, locale) })}
        </p>
      )}
      {note && (
        <p
          className="mt-1.5 mx-0 mb-0 text-xs text-text-secondary leading-relaxed"
        >
          {note}
        </p>
      )}
    </div>
  );
}

const GROUNDING_UI: Record<string, { key: string; tone: "pass" | "warn" | "fail" }> = {
  grounded: { key: "grounded", tone: "pass" },
  weak: { key: "weak", tone: "warn" },
  none: { key: "none", tone: "fail" },
  unavailable: { key: "unavailable", tone: "fail" },
};

/** `passages` — search_knowledge, and the only surface for Brain B.
 *
 *  Two things the JSON does not give the reader, and both are why this is a card.
 *
 *  `grounding` is a DICT, so `brain._summarise` cannot reach `grounding.level` —
 *  the collapsed line reads `query=…; hit_count=6` identically whether the corpus
 *  answered the question or missed it entirely. The badge is that distinction,
 *  and it goes above everything because it governs how the rest should be read.
 *
 *  And `licence` and `source` are REQUIRED on every passage.
 *  `data/knowledge/SOURCES.md` governs how licensed material may be SURFACED —
 *  short, attributed snippets — and 57% of the corpus is licence-internal. So
 *  attribution here is contractual, not decoration: the view that renders Brain B
 *  renders the attribution or it does not ship. */
function PassagesView({ data }: ToolViewProps) {
  const { t, locale } = useI18n();
  const passages = (Array.isArray(data.passages) ? data.passages : []).filter(
    (p): p is Record<string, unknown> => typeof p === "object" && p !== null,
  );
  const query = typeof data.query === "string" ? data.query : "";
  const note = typeof data.note === "string" ? data.note : "";
  const grounding =
    typeof data.grounding === "object" && data.grounding !== null
      ? (data.grounding as Record<string, unknown>)
      : null;
  const level = typeof grounding?.level === "string" ? grounding.level : null;
  const ui = level ? GROUNDING_UI[level] : undefined;

  return (
    <div>
      {ui && (
        <p className="mt-0 mx-0 mb-2">
          <Badge
            tone={ui.tone}
            variant="tag"
            size="sm"
            className="font-semibold uppercase tracking-wide"
            title={t("tool.passages.grounding." + ui.key + "Title")}
          >
            {t("tool.passages.grounding." + ui.key)}
          </Badge>
        </p>
      )}

      {query && (
        <p className="mt-0 mx-0 mb-1.5 text-xs text-text-secondary">
          {t("tool.passages.query", { q: query })}
        </p>
      )}

      {passages.length === 0 ? (
        <p className="m-0 text-sm text-text-secondary">
          {t("tool.passages.none")}
        </p>
      ) : (
        passages.map((p, i) => {
          const source = typeof p.source === "string" ? p.source : "—";
          const section = typeof p.section === "string" ? p.section : "";
          const licence = typeof p.licence === "string" ? p.licence : "";
          const text = typeof p.text === "string" ? p.text : "";
          const score = typeof p.score === "number" && Number.isFinite(p.score) ? p.score : null;
          // `authority` is emitted ONLY as a warning — the backend suppresses it
          // when the passage is fine, so its presence is the whole signal. It
          // says this passage is Platform prose ABOUT the standard rather than the
          // standard, and the producer's own comment records why it exists: one
          // generated summary of the certification criteria was ranking second
          // for EnerPHit queries, above the real 131-page PDF.
          //
          // Before this card existed, `search_knowledge` had no presentation and
          // fell through to the raw JSON dump — where this key sat at offset
          // 566-1466 of a 2,000-character slice, i.e. VISIBLE. The card removed
          // it. A view that shows the reader less than the dump it replaced is a
          // regression however much better it looks.
          const authority = typeof p.authority === "string" ? p.authority : "";
          return (
            <div
              key={i}
              style={{
                marginBottom: "0.6rem",
                paddingBottom: "0.5rem",
                borderBottom:
                  i === passages.length - 1 ? "none" : "1px solid var(--col-border)",
              }}
            >
              <p className="mt-0 mx-0 mb-0.5 text-xs font-semibold">
                {source}
                {section && (
                  <span className="font-normal text-text-secondary">
                    {" · "}
                    {section}
                  </span>
                )}
              </p>
              {authority && (
                <p
                  className="mt-0 mx-0 mb-1.5 py-1.5 px-2 rounded-sm text-2xs leading-snug text-(--status-warn) bg-(--status-warn-bg) border border-(--status-warn-border)"
                >
                  {authority}
                </p>
              )}
              <p
                className="mt-0 mx-0 mb-1 text-xs leading-relaxed text-text-secondary"
              >
                {text}
              </p>
              <p
                className="m-0 text-2xs text-text-muted flex gap-2.5 flex-wrap"
              >
                {licence && (
                  <span>
                    {t("tool.passages.licence")}: {licence}
                  </span>
                )}
                {score != null && (
                  <span className="tabular">
                    {t("tool.passages.score", { n: formatFixed(score, locale, 3) })}
                  </span>
                )}
              </p>
            </div>
          );
        })
      )}

      <ResultCount matchCount={intOrNull(data.hit_count)} returned={passages.length} />
      {note && (
        <p
          className="mt-1.5 mx-0 mb-0 text-xs text-text-secondary leading-relaxed"
        >
          {note}
        </p>
      )}
    </div>
  );
}

/** External web results. These are deliberately separate from PassagesView:
 * corpus passages describe BODYE knowledge, while web results are current,
 * untrusted sources with a URL and source-policy status. */
function WebResultsView({ data }: ToolViewProps) {
  const results = (Array.isArray(data.results) ? data.results : []).filter(
    (row): row is Record<string, unknown> => typeof row === "object" && row !== null,
  );
  const query = typeof data.query === "string" ? data.query : "";
  const note = typeof data.note === "string" ? data.note : "";

  return (
    <div>
      <p className="mt-0 mb-2 text-xs text-text-secondary">
        External web sources{query ? ` · ${query}` : ""}
      </p>
      {results.length === 0 ? (
        <p className="m-0 text-sm text-text-secondary">No approved web results.</p>
      ) : results.map((row, index) => {
        const url = typeof row.url === "string" && /^https?:\/\//i.test(row.url)
          ? row.url
          : null;
        return (
          <div key={`${String(row.url ?? index)}-${index}`} className="border-b border-border-subtle py-2 last:border-b-0">
            {url ? (
              <a href={url} target="_blank" rel="noreferrer" className="font-semibold text-sm underline underline-offset-2">
                {String(row.title ?? row.domain ?? url)}
              </a>
            ) : (
              <p className="m-0 font-semibold text-sm">{String(row.title ?? row.domain ?? "Web result")}</p>
            )}
            <p className="m-0 mt-0.5 text-2xs text-text-muted">
              {String(row.domain ?? "")} · {String(row.source_type ?? "unknown")} · terms: {String(row.terms_status ?? "unknown")}
            </p>
            <p className="m-0 mt-1 text-xs leading-relaxed text-text-secondary">{String(row.snippet ?? "")}</p>
          </div>
        );
      })}
      {note ? <p className="mt-2 mb-0 text-xs text-text-secondary">{note}</p> : null}
    </div>
  );
}

const VERDICT_KEY: Record<string, string> = {
  "problems found": "tool.findings.verdict.problems",
  "sound, with switched-off terms": "tool.findings.verdict.dormant",
  sound: "tool.findings.verdict.sound",
};
/** Severity rank, keyed the way the BACKEND SPELLS IT.
 *
 *  This table read `{ high, medium, low }` while `error_scanner.py:36-38` emits
 *  `"HIGH"` / `"MEDIUM"` / `"LOW"` and `file_reading.py:2046` ranks by exactly
 *  those. Every real finding therefore hit the `?? 3` fallback and the sort was a
 *  no-op — a HIGH structural defect could sit under two LOWs. The client's own
 *  test passed because it supplied lowercase, which the producer never emits: the
 *  duplicated rule diverged on CASE, which is the cheapest way for two copies of
 *  one fact to disagree while both look right.
 *
 *  Read through `severityRank`, which upper-cases first, so either spelling ranks.
 */
const SEVERITY_ORDER: Record<string, number> = { HIGH: 0, MEDIUM: 1, LOW: 2 };

function severityRank(v: unknown): number {
  return SEVERITY_ORDER[String(v ?? "").toUpperCase()] ?? 3;
}

/** The chip. `severity` was never DISPLAYED either, so even a correct sort left
 *  the reader with three visually identical findings in a meaningful order they
 *  had no way to see. Colour is not the only channel: the word is shown. */
// Was the fifth independent {fg,bg} map in this file. It is now the shared
// tone vocabulary, so HIGH here and a failing KPI in the briefing are the same
// red rather than two reds that happen to be close.
const SEVERITY_TONE: Record<string, "fail" | "warn" | "neutral"> = {
  HIGH: "fail",
  MEDIUM: "warn",
  LOW: "neutral",
};

function SeverityChip({ value }: { value: unknown }) {
  const { t } = useI18n();
  const key = String(value ?? "").toUpperCase();
  const tone = SEVERITY_TONE[key];
  if (!tone) return null;
  return (
    // Colour is not the only channel: the word is shown.
    <Badge tone={tone} variant="tag" size="sm" className="mr-1.5 font-bold tracking-widest align-middle">
      {t("tool.findings.severity." + key.toLowerCase())}
    </Badge>
  );
}

/** `findings` — audit_file, and defects in the FILE, never in the building.
 *
 *  The line under the verdict is load-bearing and is not a courtesy. This kind
 *  deliberately is NOT `compliance`: badging a spreadsheet-integrity defect with
 *  the building's verdict chip would tell a Passive House consultant that their
 *  BUILDING fails a standard, when what failed is their FILE. `audit_file` names
 *  no standard and has no limits.
 *
 *  Why a card at all: `verdict` is the LAST of eleven top-level keys, so it is the
 *  fifth scalar and `brain._summarise`'s four slots never reach it, and at ~156 KB
 *  roughly 1% of the payload clears ToolActivity's 2,000-character slice. The
 *  tool's own conclusion is unreachable at BOTH levels. Moving the key to the
 *  front recovers the conclusion; it does not recover the eight `rule_findings`,
 *  each with a severity and a `fix_suggestion`, which are what a reader acts on. */
function FindingsView({ data, onCoordinateClick }: ToolViewProps) {
  const { t } = useI18n();
  const [openDormant, setOpenDormant] = useState(false);
  const verdict = typeof data.verdict === "string" ? data.verdict : "";
  const vKey = VERDICT_KEY[verdict];
  // THE TWO PRODUCERS OF `cycles` DISAGREE ON ITS TYPE, and this card only ever
  // understood one of them. `read_file` (toolkit.py:868) emits a LENGTH;
  // `audit_file` (toolkit.py:1812) emits the LIST — and `audit_file` is the tool
  // that renders as a `findings` card. `intOrNull` returns null for an array, so
  // the circular-reference count never appeared on the one card that reports it.
  //
  // Handled here rather than by changing a producer: the output schema declares
  // the array, and a cycle's coordinates are worth more than its count. The card
  // wants a number, so it derives one from whichever shape it is given.
  const cycles = Array.isArray(data.cycles) ? data.cycles.length : intOrNull(data.cycles);
  const crashed = intOrNull(data.crashed);
  const unresolved = intOrNull(data.unresolved);
  const dormantCount = intOrNull(data.dormant_term_count);
  const dormantNote = typeof data.dormant_note === "string" ? data.dormant_note : "";
  const dormant = (Array.isArray(data.dormant_terms) ? data.dormant_terms : []).filter(
    (r): r is CellRow => typeof r === "object" && r !== null,
  );

  const findings = (Array.isArray(data.rule_findings) ? data.rule_findings : [])
    .filter((f): f is Record<string, unknown> => typeof f === "object" && f !== null)
    .slice()
    .sort((a, b) => severityRank(a.severity) - severityRank(b.severity));

  const counts: string[] = [];
  if (cycles) counts.push(t("tool.findings.cycles", { n: cycles }));
  if (crashed) counts.push(t("tool.findings.crashed", { n: crashed }));
  if (unresolved) counts.push(t("tool.findings.unresolved", { n: unresolved }));
  if (dormantCount) counts.push(t("tool.findings.dormant", { n: dormantCount }));

  // WHICH cells, not only how many. `crashed_cells` and `unresolved_names` are
  // REQUIRED fields of `audit_file`'s payload and the backend's own model-facing
  // render prints them; this card showed the counts alone. "4 crashed cells" is
  // a number a consultant cannot act on — `Ventilation!L32` is. Both lists were
  // inside the 2,000-character raw dump this card replaced, so removing them was
  // a net loss of information dressed as an improvement.
  //
  // The backend caps both at `_MAX_ROWS` before they leave, so there is no second
  // cap here; a cap in two places is a number that drifts.
  const crashedCells = (Array.isArray(data.crashed_cells) ? data.crashed_cells : [])
    .map(String)
    .filter(Boolean);
  const unresolvedNames = (Array.isArray(data.unresolved_names) ? data.unresolved_names : [])
    .map(String)
    .filter(Boolean);

  return (
    <div>
      {vKey && (
        <p className="mt-0 mx-0 mb-1">
          <Badge
            tone={verdict === "sound" ? "pass" : "warn"}
            variant="tag"
            size="sm"
            className="font-semibold uppercase tracking-wide"
          >
            {t(vKey)}
          </Badge>
        </p>
      )}
      <p
        className="mt-0 mx-0 mb-2 text-2xs text-text-muted leading-relaxed"
      >
        {t("tool.findings.aboutTheFile")}
      </p>

      {counts.length > 0 && (
        <p
          className="mt-0 mx-0 mb-2 text-xs text-text-secondary flex gap-3 flex-wrap tabular"
        >
          {counts.map((c, i) => (
            <span key={i}>{c}</span>
          ))}
        </p>
      )}

      {crashedCells.length > 0 && (
        <p className="mt-0 mx-0 mb-1.5 text-xs leading-relaxed">
          <strong className="text-text-muted">
            {t("tool.findings.crashedCells")}:
          </strong>{" "}
          {/* SAY WHEN IT IS A SAMPLE. The backend caps both lists at 25 while the
              counts line above prints the UNCAPPED total, so a workbook with 400
              crashed cells read "400 crashed cells" and then listed 25 — which a
              consultant reads as the whole set. */}
          {crashed != null && crashed > crashedCells.length && (
            <span className="text-(--status-warn)">
              {t("tool.count.shownOf", {
                n: String(crashedCells.length),
                total: String(crashed),
              })}{" "}
            </span>
          )}
          {crashedCells.map((c, i) => (
            <span key={c}>
              <CoordButton coordinate={c} onCoordinateClick={onCoordinateClick} />
              {i === crashedCells.length - 1 ? "" : ", "}
            </span>
          ))}
        </p>
      )}

      {unresolvedNames.length > 0 && (
        <p
          className="mt-0 mx-0 mb-1.5 text-xs leading-relaxed text-text-secondary"
        >
          <strong className="text-text-muted">
            {t("tool.findings.unresolvedNames")}:
          </strong>{" "}
          {unresolved != null && unresolved > unresolvedNames.length && (
            <span className="text-(--status-warn)">
              {t("tool.count.shownOf", {
                n: String(unresolvedNames.length),
                total: String(unresolved),
              })}{" "}
            </span>
          )}
          <span className="mono">{unresolvedNames.join(", ")}</span>
        </p>
      )}

      {findings.length === 0 ? (
        <p className="m-0 text-sm text-text-secondary">
          {t("tool.findings.none")}
        </p>
      ) : (
        findings.map((f, i) => (
          <div
            key={i}
            style={{
              marginBottom: "0.5rem",
              paddingLeft: "0.5rem",
              borderLeft: "2px solid var(--col-warn)",
            }}
          >
            <p className="mt-0 mx-0 mb-0.5 text-xs font-semibold">
              <SeverityChip value={f.severity} />
              {String(f.description ?? f.id ?? "—")}
            </p>
            <p
              className="mt-0 mx-0 mb-0.5 text-2xs text-text-secondary flex gap-2.5 flex-wrap tabular"
            >
              {f.detected_value != null && (
                <span>{t("tool.findings.detected", { v: String(f.detected_value) })}</span>
              )}
              {f.expected_range != null && (
                <span>{t("tool.findings.expected", { v: String(f.expected_range) })}</span>
              )}
              {f.confidence != null && (
                <span>{t("tool.findings.confidence", { v: String(f.confidence) })}</span>
              )}
            </p>
            {f.fix_suggestion != null && (
              <p
                className="m-0 text-xs text-text-secondary leading-relaxed"
              >
                <strong>{t("tool.findings.fix")}:</strong> {String(f.fix_suggestion)}
              </p>
            )}
          </div>
        ))
      )}

      {dormantNote && (
        <p
          className="mt-1.5 mx-0 mb-0 text-xs text-text-secondary leading-relaxed"
        >
          {dormantNote}
        </p>
      )}
      {dormant.length > 0 && (
        <div className="mt-1.5">
          <button
            onClick={() => setOpenDormant((o) => !o)}
            style={{
              background: "none",
              border: "none",
              padding: 0,
              cursor: "pointer",
              fontSize: "var(--fs-xs)",
              color: "var(--accent)",
              fontFamily: "inherit",
              display: "inline-flex",
              alignItems: "center",
              gap: "var(--space-3)",
            }}
          >
            <ChevronRight
              size={13}
              strokeWidth={2}
              aria-hidden
              className={cn(
                "shrink-0 transition-transform duration-(--motion-fast) ease-(--ease-out)",
                openDormant && "rotate-90",
              )}
            />
            {t("tool.findings.dormant", { n: dormant.length })}
          </button>
          {openDormant && (
            // The SECOND consumer of CellTable, and the one that justified naming
            // the primitive instead of inlining it into CellsView.
            <div className="mt-1.5">
              <CellTable rows={dormant} onCoordinateClick={onCoordinateClick} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── submission: would a certifier accept this evidence? ──────────────────────

/**
 * `review_certification_submission`, which asks a different question from
 * `check_compliance`: not "do the numbers meet the limits" but "is the
 * submission defensible". A workbook can pass every KPI and still be
 * unsubmittable.
 *
 * THE ARGUMENT FOR THIS VIEW IS IN THE PRODUCER'S OWN SOURCE.
 * `cert_review.review_submission` returns `summary` BEFORE `requirements`, and
 * says why: "the client slices the first 2,000 characters" and with the
 * requirement list first "the counts a reader needs to see (how many evidenced,
 * how many missing) sat past the cut". A producer arranging its payload around a
 * consumer's DEBUGGING FALLBACK is the clearest possible statement that the
 * fallback was doing a job it was never meant to do.
 *
 * FOUR STATUSES, KEPT APART, and that is this view's one guardrail:
 * `not_evaluable_by_platform` is NOT a gap the platform could close — there is
 * no certifier-accepted psi solver embeddable here — and rendering it beside
 * `missing` would promise work nobody can do. `defaulted` is a third thing
 * again: a value is present and it is the template's, which a certifier reads as
 * no claim at all.
 */
const SUBMISSION_TONE: Record<string, "pass" | "warn" | "fail" | "unknown"> = {
  evidenced: "pass",
  defaulted: "warn",
  missing: "fail",
  not_evaluable_by_platform: "unknown",
};

/** The four in a fixed order, strongest first — a summary row whose members move
 *  between calls is one a reader has to re-read every time. */
const SUBMISSION_STATUSES = [
  "evidenced", "defaulted", "missing", "not_evaluable_by_platform",
] as const;

interface SubmissionRequirement {
  id?: string;
  title?: string;
  status?: string;
  detail?: string;
  criterion_source?: string;
  evidence?: { coordinate?: string; value?: unknown; label?: string }[];
}

function SubmissionView({ data, onCoordinateClick }: ToolViewProps) {
  const { t, locale } = useI18n();
  const summary = (data.summary as Record<string, unknown> | undefined) ?? {};
  const requirements = (Array.isArray(data.requirements) ? data.requirements : [])
    .filter((r): r is SubmissionRequirement => typeof r === "object" && r !== null);
  const version = typeof data.criteria_version === "string" ? data.criteria_version : "";
  const claimed = typeof data.certification_class_claimed === "string"
    ? data.certification_class_claimed : "";

  return (
    <div>
      <p className="m-0 mb-2 text-sm font-semibold">{t("tool.submission.title")}</p>

      {/* The counts, before eleven requirements rather than after them. */}
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {SUBMISSION_STATUSES.map((k) => {
          const n = intOrNull(summary[k]);
          // A status the server did not count is not a zero. `summary` is built
          // from `_STATUSES`, so all four are always present today — but reading
          // an absent key as 0 would state a count nobody made.
          if (n === null) return null;
          return (
            <Badge key={k} tone={SUBMISSION_TONE[k]} variant="tag" size="sm">
              {n} {t("tool.submission." + k)}
            </Badge>
          );
        })}
      </div>

      {claimed && (
        <p className="m-0 mb-2 text-xs text-text-secondary">
          {t("tool.submission.claimed", { cls: claimed })}
        </p>
      )}

      {requirements.length === 0 ? (
        <p className="text-sm text-text-muted">{t("tool.submission.noRequirements")}</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {requirements.map((r, i) => {
            const status = typeof r.status === "string" ? r.status : "";
            const cells = (Array.isArray(r.evidence) ? r.evidence : [])
              .filter((e) => e && typeof e === "object");
            return (
              <li key={r.id ?? i} className="border-t border-border-subtle pt-2">
                <div className="flex flex-wrap items-baseline gap-2">
                  <Badge tone={SUBMISSION_TONE[status] ?? "unknown"} variant="tag" size="sm">
                    {t("tool.submission." + status)}
                  </Badge>
                  <span className="text-sm font-semibold">{r.title}</span>
                </div>
                {r.detail && (
                  <p className="m-0 mt-1 text-xs text-text-secondary">{r.detail}</p>
                )}
                {status === "not_evaluable_by_platform" && (
                  // Said out loud, not left to the tone. "Not evaluable here" and
                  // "missing" look alike to a reader skimming for gaps, and only
                  // one of them is work somebody can do.
                  <p className="m-0 mt-1 text-xs italic text-text-muted">
                    {t("tool.submission.notEvaluableNote")}
                  </p>
                )}
                {cells.length > 0 && (
                  <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs">
                    {cells.map((e, j) => (
                      <span key={e.coordinate + "-" + j} className="inline-flex items-baseline gap-1">
                        <CoordButton
                          coordinate={e.coordinate}
                          onCoordinateClick={onCoordinateClick}
                        />
                        <span className="tabular text-text-secondary">
                          {fmtVal(e.value, locale)}
                        </span>
                      </span>
                    ))}
                  </div>
                )}
                {r.criterion_source && (
                  <p className="m-0 mt-1 text-2xs text-text-muted">
                    {t("tool.submission.source", { source: r.criterion_source })}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {version && (
        <p className="m-0 mt-2 text-2xs text-text-muted">
          {t("tool.submission.criteria", { version })}
        </p>
      )}
      <Note>{data.disclaimer as string}</Note>
    </div>
  );
}

const RUN_STATE_TONE: Record<string, "pass" | "warn" | "fail"> = {
  started: "warn",
  running: "warn",
  done: "pass",
  // A search that did not finish. It used to arrive as `done` with an empty
  // `result`, so the card showed a GREEN chip over a blank panel — the strongest
  // "this worked" signal on the screen, for a run that produced nothing.
  failed: "fail",
};

/** `run` — work that has STARTED, which is not the same as an answer.
 *
 *  `search_design` is the first tool in the registry that does not answer. One
 *  exact recalculation is 30-56 s and a search needs six to twelve of them,
 *  against a 600 s turn deadline — so it starts a job and comes back with a
 *  handle. The reader has to be able to tell three states apart at a glance, and
 *  the raw JSON of the first two is the hardest thing on this screen to read:
 *  `{state, job_id, will_measure: [...], excluded: {...}}` has no numbers in it
 *  at all, so nothing about it looks like a result.
 *
 *  The `excluded` block is rendered rather than hidden, and that is a product
 *  decision. Two of those levers change WHICH STANDARD the building is judged
 *  against — a consultant looking at a search's proposal wants to know, without
 *  asking, that the platform did not consider relabelling their building.
 *
 *  THERE IS DELIBERATELY NO CANCEL BUTTON HERE, and the reason is worth writing
 *  down because it is not an omission. A review asked for one — `api.cancelJob`
 *  exists and has zero callers, which is this repository's own named failure
 *  shape. But read what it does: `POST /jobs/{id}/cancel` stops a job that has
 *  NOT STARTED and answers 409 for one that has, because nothing can interrupt a
 *  job body. The payload's `started` does not distinguish queued from running, so
 *  the control would succeed or 409 depending on a race the reader cannot see —
 *  a button that cannot do what it says, believed until it is pressed.
 *
 *  What bounds a runaway search is a CEILING, not a control:
 *  `design_search.MAX_SEARCH_SECONDS` (20 min, `PLATFORM_SEARCH_MAX_SECONDS`) stops it
 *  on the clock and reports everything measured up to that point as exact. That
 *  is the thing that was actually missing — the search had a call-count ceiling
 *  and no time bound at all, so one hung LibreOffice recalc held `LANE_WORKBOOK`
 *  and the single session slot indefinitely. */
function RunView({ data }: ToolViewProps) {
  const { t } = useI18n();
  const state = typeof data.state === "string" ? data.state : "";
  const tone = RUN_STATE_TONE[state] ?? "warn";
  const asked =
    typeof data.asked === "object" && data.asked !== null
      ? (data.asked as Record<string, unknown>)
      : {};
  const levers = (Array.isArray(data.will_measure) ? data.will_measure : []).map(String);
  const excluded =
    typeof data.excluded === "object" && data.excluded !== null
      ? (data.excluded as Record<string, unknown>)
      : {};
  const note = typeof data.note === "string" ? data.note : "";
  const result = typeof data.result === "string" ? data.result : "";

  return (
    <div>
      <p className="mt-0 mx-0 mb-1.5 flex items-baseline gap-2 flex-wrap">
        {/* RUN_STATE_TONE already spoke the pass/warn/fail vocabulary; it just
            had to re-derive the three colour pairs by hand. */}
        <Badge tone={tone} variant="tag" size="sm" className="font-semibold uppercase tracking-wide">
          {t(`tool.run.state.${state || "started"}`)}
        </Badge>
        {asked.kpi != null && (
          <span className="text-sm">
            {t("tool.run.target", {
              kpi: String(asked.kpi),
              limit: String(asked.limit ?? "—"),
            })}
          </span>
        )}
      </p>

      {note && (
        <p className="mt-0 mx-0 mb-2 text-xs leading-relaxed text-text-secondary">
          {note}
        </p>
      )}

      {result && (
        <pre
          style={{
            margin: "0 0 0.5rem",
            padding: "0.5rem",
            background: "var(--col-surface-inset)",
            borderRadius: "4px",
            fontSize: "0.72rem",
            lineHeight: 1.5,
            overflowX: "auto",
            maxHeight: "320px",
            color: "var(--col-text-secondary)",
            whiteSpace: "pre-wrap",
          }}
        >
          {result}
        </pre>
      )}

      {levers.length > 0 && (
        <p className="mt-0 mx-0 mb-1.5 text-xs text-text-secondary leading-relaxed">
          <strong>{t("tool.run.willMeasure", { n: String(levers.length) })}</strong>{" "}
          {levers.join(", ")}
        </p>
      )}

      {Object.keys(excluded).length > 0 && (
        /* Shown, never hidden. Two of these change which standard the building is
           judged against, and a consultant wants to see — without asking — that
           the platform did not consider relabelling their building. */
        <div className="mt-1.5">
          <p className="mt-0 mx-0 mb-0.5 text-xs font-semibold text-text-muted">
            {t("tool.run.excluded")}
          </p>
          {Object.entries(excluded).map(([lever, why]) => (
            <p
              key={lever}
              className="mt-0 mx-0 mb-0.5 text-2xs leading-snug text-text-muted"
            >
              <code className="mono">{lever}</code> — {String(why)}
            </p>
          ))}
        </div>
      )}

      {/* A GUARDRAIL, NOT A FOOTER — the phrase two sibling views in this file
          already carry, and the one this view did not. `done` delivers
          recalculated KPIs and rendered no disclaimer at all; the only branch
          that had one was `started`, which reports no numbers. CLAUDE.md's hard
          rule is "everywhere it appears", and the producer now emits it on all
          three states. */}
      {data.disclaimer ? (
        <p className="mt-2.5 pt-2 border-t border-border-subtle text-xs text-text-secondary leading-relaxed">
          {String(data.disclaimer)}
        </p>
      ) : null}
    </div>
  );
}

const TOOL_VIEWS: Record<string, ComponentType<ToolViewProps>> = {
  kpis: KpiBreakdownView,
  recalc: RecalcView,
  plan: ChangePlanView,
  options: ComponentOptionsView,
  graph: TraceImpactView,
  text: ReadResultView,
  compliance: ComplianceView,
  cells: CellsView,
  passages: PassagesView,
  findings: FindingsView,
  run: RunView,
  submission: SubmissionView,
  web: WebResultsView,
};

/** The one lookup both readers go through — own properties only, string only.
 *
 *  `card in TOOL_VIEWS`, and a bare `TOOL_VIEWS[card]`, walk the prototype
 *  chain: `"toString"`, `"constructor"`, `"valueOf"` and `"hasOwnProperty"`
 *  would answer as registered cards, and the first two would hand
 *  `ToolResultView` a non-component to render. `events.py` drops any card
 *  outside its seven before it reaches the wire, so none of that is reachable
 *  from our own backend — but the own-property test is what makes "no view for
 *  this card" true by construction rather than true-for-now.
 *
 *  **`unknown`, not `string`, and that is the frozen contract's one unambiguous
 *  clause made expressible.** It requires an unrecognised OR MALFORMED card to
 *  fall back to `generic` rather than throw. `card` arrives from `JSON.parse` of
 *  a network stream and nothing between the socket and this line validates it,
 *  so "a number, `null`, an object" is a state the runtime can reach and the
 *  wire type cannot describe — exactly as `data` two lines below is `unknown`
 *  for the same reason. Typing this `string` would make the `typeof` guard look
 *  like dead code to the next reader, and a test for the malformed case
 *  unwritable without a lie-cast. A clause no test can express is a clause
 *  nobody checks. */
function cardView(card: unknown): ComponentType<ToolViewProps> | undefined {
  if (typeof card !== "string") return undefined;
  return Object.prototype.hasOwnProperty.call(TOOL_VIEWS, card) ? TOOL_VIEWS[card] : undefined;
}

export function hasCardView(card: unknown): boolean {
  return cardView(card) !== undefined;
}

interface Props {
  /** The producer's declared view for this payload — `ToolResultEvent.card`.
   *  Was `name: string` (the tool name) until the U5 re-key above. */
  card: unknown;
  data: unknown;
  onCoordinateClick?: (coordinate: string) => void;
}

/** The dispatch. Its SELECTOR changed (`name` → `card`); what it hands the view
 *  did not, and must not: `ToolViewProps` is byte-identical, one call site, one
 *  shape, `onCoordinateClick` threaded to every member and out to the Cell
 *  Inspector. That props shape is what a reviewer's 1,204 render comparisons
 *  across 43 tool names and 14 payload shapes warranted at 0 differences, and
 *  changing it would void that warrant silently. Re-keying the lookup does not:
 *  the five components below receive the same props from the same line. */
/** One card's failure is one card's failure.
 *
 *  There was no error boundary ANYWHERE in this app, so a single throwing tool
 *  view took the whole conversation down — every other card, the answer, the
 *  composer. That was survivable while the views were few and their payloads
 *  well known; it stopped being survivable when four new views landed over
 *  payload shapes this client does not control. Every one of them reads fields
 *  off `JSON.parse` of a network stream, and the frozen contract's own clause is
 *  that a malformed payload must degrade rather than throw.
 *
 *  The boundary is HERE, per card, and not an `app/error.tsx`. A route-level
 *  boundary would replace the page — trading one broken card for a blank screen,
 *  which is a worse answer to the same failure. Wrapped this tightly, the rest of
 *  the conversation keeps rendering.
 *
 *  The fallback shows the RAW PAYLOAD, which is exactly what these cards
 *  replaced. A reader whose card cannot render still gets the data; the
 *  alternative — an apology with nothing under it — is strictly less than what
 *  the platform did before any of these views existed.
 */
class CardBoundary extends Component<
  { children: ReactNode; payload: Record<string, unknown>; message: string },
  { failed: boolean; seen: Record<string, unknown> | null }
> {
  state = { failed: false, seen: null as Record<string, unknown> | null };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  /** IT MUST FORGET. A boundary with no reset latches: once one payload throws,
   *  the same mounted instance shows the fallback for every payload after it.
   *  Measured with a rerender of the same position — a throwing payload, then a
   *  healthy one — `stillFallback = true, healthyShown = false`.
   *
   *  It is reachable: `ToolActivity` keeps one instance per tool-call id and its
   *  `result` goes from `undefined` to complete inside that instance, so a card
   *  that threw on a partial payload would never recover when the real one
   *  arrived. Comparing the payload by IDENTITY is enough — a new result object
   *  is a new render — and costs nothing per frame. */
  static getDerivedStateFromProps(
    props: { payload: Record<string, unknown> },
    state: { failed: boolean; seen: Record<string, unknown> | null },
  ) {
    if (props.payload !== state.seen) return { failed: false, seen: props.payload };
    return null;
  }

  componentDidCatch(error: unknown) {
    // Logged, not swallowed. A card that throws is a defect in THIS repository —
    // a producer changed a shape, or a view read a field without guarding it —
    // and the console is where the next person finds it.
    console.error("[ToolResultView] a card view threw; falling back to the payload", error);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div>
        {/* The fallback is rendered by a CLASS component, which cannot call the
            `useI18n` hook — so the sentence is looked up through the same
            dictionary by its key. It used to be a hard-coded English string in an
            app whose default locale is `es`: the one message a reader sees when
            the UI breaks, in the wrong language. */}
        <p
          className="mt-0 mx-0 mb-1.5 text-xs leading-snug text-(--status-warn)"
        >
          {this.props.message}
        </p>
        <pre
          style={{
            margin: 0,
            padding: "0.5rem",
            background: "var(--col-surface-inset)",
            borderRadius: "4px",
            fontSize: "0.72rem",
            lineHeight: 1.5,
            overflowX: "auto",
            maxHeight: "320px",
            color: "var(--col-text-secondary)",
            whiteSpace: "pre-wrap",
          }}
        >
          {safeStringify(this.props.payload)}
        </pre>
      </div>
    );
  }
}

/** `JSON.stringify` throws on a circular structure, and the fallback for a
 *  throwing card must not itself throw. */
function safeStringify(v: unknown): string {
  try {
    return JSON.stringify(v, null, 2) ?? "";
  } catch {
    return String(v);
  }
}

export function ToolResultView({ card, data, onCoordinateClick }: Props) {
  // The fallback sentence is resolved HERE and handed to the boundary as a prop:
  // `CardBoundary` is a class (only classes can catch render errors) and a class
  // cannot call `useI18n`. The string used to be hard-coded English in an app
  // whose default locale is `es` — the one message a reader sees when the UI
  // breaks, in the wrong language.
  const { t } = useI18n();
  if (!data || typeof data !== "object") return null;
  const d = data as Record<string, unknown>;
  const View = cardView(card);
  if (!View) return null;
  return (
    <CardBoundary payload={d} message={t("tool.card.fallback")}>
      <View data={d} onCoordinateClick={onCoordinateClick} />
    </CardBoundary>
  );
}

// ── shared bits ──────────────────────────────────────────────────────────────

function CoordButton({
  coordinate,
  onCoordinateClick,
  bold,
}: {
  coordinate?: string | null;
  onCoordinateClick?: (c: string) => void;
  bold?: boolean;
}) {
  const { t } = useI18n();
  if (!coordinate) return <span className="text-text-muted">—</span>;
  if (!onCoordinateClick) {
    return <span className="mono">{coordinate}</span>;
  }
  return (
    // The accessible name is the coordinate itself, and stays that way: the
    // smoke suite clicks `getByRole("button", { name: "Verification!I36" })`.
    <button
      onClick={() => onCoordinateClick(coordinate)}
      className={cn(
        "mono cursor-pointer border-0 bg-transparent p-0 text-accent",
        "underline decoration-dotted underline-offset-2",
        "hover:text-(--accent-hover) focus-ring",
        bold && "font-bold",
      )}
      // Was the hardcoded English `Inspect ${coordinate}` — the same control
      // everywhere else in the app already used this key.
      title={t("inspector.inspect", { coord: coordinate })}
    >
      {coordinate}
    </button>
  );
}

/** How a reach was established, and it is never a binary.
 *
 *  `exact` is a formula edge in the workbook's own graph — a proof. `table` is
 *  routed through a collapsed range's membership. `joined` is resolved through a
 *  value-mediated lookup and is the weakest of the three: it holds only under the
 *  values it was resolved with.
 *
 *  Testing `precision === "table"` and treating everything else as exact rendered
 *  `joined` in green as "a proof". That is the one claim this UI must never make on
 *  the platform's behalf, so unknown states now degrade to the weak side, not the
 *  strong one. */
/** Precision -> tone and DICTIONARY KEYS. The words themselves live in
 *  `lib/i18n.tsx`: this badge is the platform stating how strong a claim is,
 *  and it was doing that in English to every Spanish reader. */
const PRECISION_UI: Record<string, { key: string; tone: "pass" | "warn" }> = {
  exact: { key: "precision.exact", tone: "pass" },
  table: { key: "precision.table", tone: "warn" },
  joined: { key: "precision.joined", tone: "warn" },
};

function PrecisionBadge({ precision }: { precision?: string | null }) {
  const { t } = useI18n();
  if (!precision) return null;
  // An unrecognised state is not a proof. Defaulting to the strong side is how
  // `joined` came to be printed in green.
  const known = PRECISION_UI[precision];
  const ui = known
    ? { label: t(known.key), tone: known.tone, title: t(`${known.key}Title`) }
    : {
        label: precision,
        tone: "warn" as const,
        title: t("precision.unknownTitle", { precision }),
      };
  return (
    <Badge tone={ui.tone} variant="tag" size="sm" className="tracking-wide" title={ui.title}>
      {ui.label}
    </Badge>
  );
}

function Note({ children }: { children: React.ReactNode }) {
  if (!children) return null;
  return (
    <p className="mb-2.5 mt-0 text-xs italic leading-relaxed text-text-secondary">{children}</p>
  );
}

function fmtVal(v: unknown, locale: Locale): string {
  if (v == null) return "—";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return String(v);
    // This workbook's quantities span six orders of magnitude — thermal bridges at
    // 1e-3, annual demands in the thousands — so one rule cannot serve both. Fixed
    // two decimals printed a psi-value of 0.004 and a g-value of 0.0125 as "0.00";
    // significant digits alone rounded 10,533.93 to 10,530. Split on magnitude:
    // below one, keep the significant figures; at or above one, keep the units.
    return formatCompact(v, locale);
  }
  return String(v);
}

// These stay style OBJECTS rather than becoming the `TH`/`TD` components from
// the primitive layer, and that is a deliberate stopping point: there are around
// a hundred `style={TD}` cells across the twelve cards in this file, and
// converting them is a hundred-site edit in a file five backend test modules
// parse as source text. Re-pointing the two objects at the scale moves all
// twelve cards at once and touches two declarations.
//
// They agree with the primitive's values on purpose — same padding, same
// uppercase micro-label for a header, same muted colour — so a card converted
// later does not visibly jump.
const TH: React.CSSProperties = {
  textAlign: "left",
  padding: "var(--space-4) var(--space-5)",
  fontWeight: 600,
  color: "var(--text-muted)",
  fontSize: "var(--fs-2xs)",
  textTransform: "uppercase",
  letterSpacing: "0.05em",
  whiteSpace: "nowrap",
};
const TD: React.CSSProperties = {
  padding: "var(--space-4) var(--space-5)",
  verticalAlign: "top",
  color: "var(--text)",
  fontSize: "var(--fs-sm)",
  borderTop: "1px solid var(--border-subtle)",
};

// ── kpi_breakdown ────────────────────────────────────────────────────────────

interface BreakdownInput { coordinate?: string; header?: string; value?: unknown; unit?: string }
interface BreakdownRow {
  coordinate?: string; label?: string; value?: unknown; unit?: string;
  share?: number; formula?: string; inputs?: BreakdownInput[];
}
interface BreakdownGroup {
  coordinate?: string; label?: string; total?: unknown; unit?: string;
  row_count?: number; truncated?: boolean; over_time_series?: boolean;
  contributors?: BreakdownRow[];
}

function KpiBreakdownView({
  data,
  onCoordinateClick,
}: { data: Record<string, unknown>; onCoordinateClick?: (c: string) => void }) {
  const { t, locale } = useI18n();
  const target = data.target as Record<string, unknown> | undefined;
  const groups = Array.isArray(data.groups) ? (data.groups as BreakdownGroup[]) : [];

  return (
    <div>
      <Note>{data.note as string}</Note>
      {target && (
        <div className="mb-2.5 flex items-baseline gap-2 flex-wrap">
          <CoordButton coordinate={target.coordinate as string} onCoordinateClick={onCoordinateClick} bold />
          <span className="text-text-secondary text-sm">{String(target.label ?? "")}</span>
          <span className="ml-auto font-bold tabular">
            {fmtVal(target.value, locale)} <span className="unit">{String(target.unit ?? "")}</span>
          </span>
        </div>
      )}
      {groups.length === 0 && (
        <p className="text-sm text-text-muted">{t("tool.noContributors")}</p>
      )}
      {groups.map((g, gi) => (
        <div key={gi} className="mb-3 border border-border-subtle rounded-lg overflow-hidden">
          <div
            className="flex items-center gap-2 py-1.5 px-2 bg-surface-sunken border-b border-border-subtle text-sm font-semibold"
          >
            <CoordButton coordinate={g.coordinate} onCoordinateClick={onCoordinateClick} />
            <span>{g.label ?? "group"}</span>
            {g.over_time_series && (
              <span className="text-2xs text-text-muted font-normal">{t("tool.monthlySeries")}</span>
            )}
            <span className="ml-auto tabular">
              {fmtVal(g.total, locale)} <span className="unit">{g.unit}</span>
            </span>
          </div>
          {g.contributors && g.contributors.length > 0 && (
            // One of the three tables in this file that had no scroll wrapper
            // at all, next to five that did. Six columns in a card that is
            // itself inside a 768px reading column does not fit a phone.
            <TableScroll label={`Contributors to ${g.label}`}>
            <table className="w-full border-collapse" aria-label={`Contributors to ${g.label}`}>
              <thead>
                <tr>
                  <th style={TH}>{t("tool.cell")}</th>
                  <th style={TH}>{t("tool.contributor")}</th>
                  <th style={TH}>{t("tool.drivingInputs")}</th>
                  {/* `table.value`, not `tool.value` — there is no `tool.value` key in
                      either dictionary, and `translate` falls back to the key itself, so
                      this header rendered the literal text "tool.value" to every user in
                      both locales. Found 2026-08-28 by diffing the `t("…")` calls in this
                      file against the two dictionaries; it is the only one. `table.value`
                      already exists and is already "Value" / "Valor". */}
                  <th style={{ ...TH, textAlign: "right" }}>{t("table.value")}</th>
                  <th style={{ ...TH, textAlign: "right" }}>{t("tool.share")}</th>
                </tr>
              </thead>
              <tbody>
                {g.contributors.map((row, ri) => (
                  <tr key={ri}>
                    <td style={TD}><CoordButton coordinate={row.coordinate} onCoordinateClick={onCoordinateClick} /></td>
                    <td style={TD}>{row.label ?? row.coordinate}</td>
                    <td style={TD}>
                      {(row.inputs ?? []).map((inp, ii) => (
                        <span key={ii} className="inline-flex items-baseline gap-0.5 mr-2 whitespace-nowrap">
                          {inp.header && <span className="text-text-muted text-2xs">{inp.header}:</span>}
                          <CoordButton coordinate={inp.coordinate} onCoordinateClick={onCoordinateClick} />
                          <span className="tabular text-xs">{fmtVal(inp.value, locale)}{inp.unit ? ` ${inp.unit}` : ""}</span>
                        </span>
                      ))}
                    </td>
                    <td style={{ ...TD, textAlign: "right", fontVariantNumeric: "tabular-nums" }}>
                      {fmtVal(row.value, locale)} <span className="unit">{row.unit}</span>
                    </td>
                    <td style={{ ...TD, textAlign: "right", fontVariantNumeric: "tabular-nums", fontWeight: 600 }}>
                      {typeof row.share === "number" ? formatPercent(row.share, locale) : "—"}
                      {typeof row.share === "number" && (
                        <div
                          aria-hidden
                          style={{
                            marginTop: "3px", height: "4px", borderRadius: "2px",
                            background: "var(--col-surface-inset)", overflow: "hidden",
                          }}
                        >
                          <div style={{ width: `${Math.min(100, row.share * 100)}%`, height: "100%", background: "var(--col-accent)" }} />
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </TableScroll>
          )}
        </div>
      ))}
    </div>
  );
}

// ── change_plan ──────────────────────────────────────────────────────────────

interface ChangeInsteadRow { coordinate?: string; label?: string; value?: unknown; why?: string }
interface PlanStep {
  action?: string; write_at?: string; writable?: boolean; mechanism?: string;
  quantity?: string; verb?: string; current_value?: unknown; shown_at?: string;
  lever?: string; write_via?: string; refusal?: string;
  editable?: string; protection?: string;
  options?: { option_count?: number; usable_count?: number; some_values?: string[]; source?: string };
  change_instead?: ChangeInsteadRow[];
}

function EditableBadge({ editable }: { editable?: string }) {
  if (!editable) return null;
  // Was the seventh {c,bg,b} map in this file — a third spelling of the same
  // three fields. An unrecognised value falls to `locked`, which is the
  // cautious side: claiming a cell is writable when it is not is the mistake
  // that costs somebody a refused write halfway through a plan.
  const map: Record<string, "pass" | "warn" | "fail"> = {
    input: "pass",
    override: "warn",
    locked: "fail",
  };
  return (
    <Badge tone={map[editable] ?? "fail"} variant="tag" size="sm">
      {editable}
    </Badge>
  );
}

function PlanStepCard({
  step,
  blocked,
  onCoordinateClick,
}: { step: PlanStep; blocked?: boolean; onCoordinateClick?: (c: string) => void }) {
  const { t, locale } = useI18n();
  return (
    <div
      className={cn(
        "mb-2 rounded-lg border border-border px-3 py-2.5",
        blocked ? "bg-surface-sunken" : "bg-surface",
      )}
    >
      <div className="flex items-center gap-2 flex-wrap mb-1.5">
        <CoordButton coordinate={step.write_at} onCoordinateClick={onCoordinateClick} bold />
        <EditableBadge editable={step.editable} />
        {step.lever && (
          <Badge tone="accent" variant="tag" size="sm" className="mono">
            lever: {step.lever}
          </Badge>
        )}
        {step.write_via === "manual" && (
          <span className="text-2xs text-text-muted">{t("tool.manual")}</span>
        )}
        <span className="ml-auto text-xs text-text-secondary">{step.quantity}</span>
      </div>
      <p className="mt-0 mx-0 mb-1.5 text-sm text-foreground">
        {step.action}
        {step.current_value != null && (
          <span className="text-text-muted"> {t("tool.current", { value: fmtVal(step.current_value, locale) })}</span>
        )}
      </p>
      {step.refusal && (
        <div
          role="note"
          className="mb-1.5 rounded-md border border-(--status-fail-border) bg-(--status-fail-bg) px-2.5 py-1.5 text-sm text-(--status-fail)"
        >
          {step.refusal}
        </div>
      )}
      {step.options && step.options.some_values && step.options.some_values.length > 0 && (
        <p className="mt-0 mx-0 mb-1.5 text-xs text-text-secondary">
          {t("tool.choices", {
            n: step.options.usable_count ?? step.options.some_values.length,
            list: step.options.some_values.slice(0, 3).join(", ") + ((step.options.usable_count ?? 0) > 3 ? "…" : ""),
          })} via <code className="mono">list_component_options</code>
        </p>
      )}
      {step.change_instead && step.change_instead.length > 0 && (
        <div>
          <p className="mt-1.5 mx-0 mb-0.5 text-2xs font-bold uppercase tracking-wide text-text-secondary">
            {t("tool.changeInstead")}
          </p>
          <div className="flex flex-col gap-0.5">
            {step.change_instead.map((c, i) => (
              <div key={i} className="flex items-baseline gap-1.5 text-sm">
                <CoordButton coordinate={c.coordinate} onCoordinateClick={onCoordinateClick} />
                <span>{c.label}</span>
                {c.value != null && <span className="tabular text-text-muted">= {fmtVal(c.value, locale)}</span>}
                {c.why && <span className="text-text-muted italic">— {c.why}</span>}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function ChangePlanView({
  data,
  onCoordinateClick,
}: { data: Record<string, unknown>; onCoordinateClick?: (c: string) => void }) {
  const { t } = useI18n();
  // `Array.isArray`, not `?? []`. A payload whose `steps` is an object or a
  // string satisfies `??` and then throws `steps.map is not a function`,
  // which takes down the WHOLE assistant bubble — not just this card. Found
  // by fuzzing the views with malformed payloads; the three newest already
  // guarded this way and these three did not.
  const steps = Array.isArray(data.steps) ? (data.steps as PlanStep[]) : [];
  const blocked = Array.isArray(data.blocked) ? (data.blocked as PlanStep[]) : [];
  return (
    <div>
      <Note>{data.note as string}</Note>
      {steps.length > 0 && (
        <div className="mb-3">
          <p className="mt-0 mx-0 mb-1.5 text-xs font-bold uppercase tracking-wide text-(--status-pass)">
            {t("tool.writable", { n: steps.length })}
          </p>
          {steps.map((s, i) => <PlanStepCard key={i} step={s} onCoordinateClick={onCoordinateClick} />)}
        </div>
      )}
      {blocked.length > 0 && (
        <div>
          <p className="mt-0 mx-0 mb-1.5 text-xs font-bold uppercase tracking-wide text-(--status-fail)">
            {t("tool.refused", { n: blocked.length })}
          </p>
          {blocked.map((s, i) => <PlanStepCard key={i} step={s} blocked onCoordinateClick={onCoordinateClick} />)}
        </div>
      )}
      {steps.length === 0 && blocked.length === 0 && (
        <p className="text-sm text-text-muted">{t("tool.noPlan")}</p>
      )}
    </div>
  );
}

// ── list_component_options ──────────────────────────────────────────────────

function ComponentOptionsView({
  data,
  onCoordinateClick,
}: { data: Record<string, unknown>; onCoordinateClick?: (c: string) => void }) {
  const { t } = useI18n();
  // See the note on `steps` above: `??` admits a non-array and the `.map`
  // below then throws through the whole bubble.
  const options = Array.isArray(data.options) ? (data.options as string[]) : [];
  // `ranked_by_u` and `breaking_slots` are REQUIRED fields of this payload that
  // had zero hits anywhere in `web/src`.
  //
  // The card is glossed "certified components the workbook itself offers for ONE
  // lever" and the list below renders `options` as an unordered chip cloud. The
  // payload carries the RANKING — and CLAUDE.md records that payload compaction
  // was changed specifically to keep `ranked_by_u` for the MODEL, on the finding
  // that the model could not choose without it. The human was still being shown
  // the version the model was judged unable to work from.
  const ranked = (Array.isArray(data.ranked_by_u) ? data.ranked_by_u : []).filter(
    (r): r is Record<string, unknown> => typeof r === "object" && r !== null,
  );
  // A slot known to BREAK this workbook when written. CLAUDE.md records
  // `Variants!G614` as the artefact that reached three real answers across tests
  // 2, 4 and 5 — a frame swap that "improved" PER by -99.06 because one write
  // slot took the model down. The platform measures it per file and per value;
  // until now it told nobody.
  //
  // ROWS OF OBJECTS, `{coord, breaks_with, note}` — not strings. The first
  // version mapped them through `String()` and rendered the warning as
  // "Write slot [object Object] is known to break this workbook", which names
  // nothing and is worse than silence: it tells a reader there is a hazard and
  // then withholds which one. Found by review, and the schema said so all along.
  const breaking = (Array.isArray(data.breaking_slots) ? data.breaking_slots : [])
    .map((b) =>
      typeof b === "string"
        ? b
        : typeof b === "object" && b !== null && typeof (b as { coord?: unknown }).coord === "string"
          ? String((b as { coord: string }).coord)
          : "")
    .filter(Boolean);
  // Derived, like `CellTable`'s: a glazing has Uf/Ug/g, a ventilation unit has
  // HR efficiency and electrical power. A fixed column list would draw a
  // column of em-dashes over whichever kind of component this lever takes.
  const RANKED_COLS = ["value", "uf", "ug", "g", "hr_efficiency", "electric_w_per_m3h"] as const;
  const rankedColumns = RANKED_COLS.filter((c) => ranked.some((r) => r[c] != null));
  const current = data.current as string | undefined;
  const applyWith = data.apply_with as { tool?: string | null; changes?: Record<string, unknown>; how?: string } | undefined;
  const writeTargets = Array.isArray(data.write_targets) ? (data.write_targets as string[]) : [];

  return (
    <div>
      <Note>{data.note as string}</Note>
      <div className="flex items-center gap-2 flex-wrap mb-2">
        <CoordButton coordinate={data.coordinate as string} onCoordinateClick={onCoordinateClick} bold />
        <span className="text-xs text-text-secondary">{String(data.option_list ?? "")}</span>
        <span className="ml-auto text-xs text-text-muted">
          {t("tool.usableOf", {
            n: String(data.usable_count ?? options.length),
            m: String(data.option_count ?? options.length),
          })}
          {data.truncated ? t("tool.showing", { n: String(data.returned ?? options.length) }) : ""}
        </span>
      </div>
      <div
        className="flex flex-wrap gap-1.5 mb-2.5 max-h-56 overflow-y-auto p-2 border border-border-subtle rounded-lg"
        aria-label={t("tool.legalOptions")}
      >
        {options.map((o, i) => {
          const isCurrent = o === current;
          return (
            <Badge
              key={i}
              tone={isCurrent ? "accent" : "neutral"}
              variant="tag"
              size="md"
              className={isCurrent ? "font-bold" : undefined}
              title={isCurrent ? t("tool.currentPick") : undefined}
            >
              {/* The current pick was marked with a "●" prefix inside the text,
                  so it was part of what a screen reader read out. It is an icon
                  beside the text now, and the `title` still names it. */}
              {isCurrent && <Check size={12} strokeWidth={3} aria-hidden />}
              {o}
            </Badge>
          );
        })}
        {options.length === 0 && <span className="text-sm text-text-muted">{t("tool.noOptions")}</span>}
      </div>
      {applyWith && (
        <p className="text-xs text-text-secondary">
          {applyWith.tool
            ? <>{t("tool.applyWith", { tool: applyWith.tool })}{applyWith.changes ? <> · <code className="mono">{JSON.stringify(applyWith.changes)}</code></> : null}</>
            : applyWith.how}
        </p>
      )}
      {writeTargets.length > 0 && (
        <p className="text-xs text-text-muted">
          {t("tool.writes")} {writeTargets.map((w, i) => (
            <span key={w}>{i > 0 ? ", " : ""}<CoordButton coordinate={w} onCoordinateClick={onCoordinateClick} /></span>
          ))}
        </p>
      )}
      {breaking.length > 0 && (
        // Named, never silent: this is a write target that takes the workbook
        // down, and the reader is about to choose from a list that contains it.
        <p
          className="mt-2 mx-0 mb-0 py-1.5 px-2 rounded-sm text-xs leading-snug text-(--status-warn) bg-(--status-warn-bg) border border-(--status-warn-border)"
        >
          {t("tool.options.breakingSlots", { slots: breaking.join(", ") })}
        </p>
      )}
      {ranked.length > 0 && (
        <div className="mt-2.5 overflow-x-auto">
          <p className="mt-0 mx-0 mb-1.5 text-xs text-text-muted">
            {t("tool.options.rankedBy")}
          </p>
          <table className="border-collapse w-full text-xs">
            <thead>
              <tr>
                {rankedColumns.map((c) => (
                  <th
                    key={c}
                    style={{
                      textAlign: c === "value" ? "left" : "right",
                      padding: "3px 8px 3px 0", fontWeight: 600,
                      color: "var(--col-text-muted)", whiteSpace: "nowrap",
                      borderBottom: "1px solid var(--col-border)",
                    }}
                  >
                    {t("tool.options.col." + c)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ranked.map((r, i) => (
                <tr key={i}>
                  {rankedColumns.map((c) => (
                    <td
                      key={c}
                      style={{
                        textAlign: c === "value" ? "left" : "right",
                        padding: "3px 8px 3px 0", verticalAlign: "top",
                        fontVariantNumeric: c === "value" ? undefined : "tabular-nums",
                        color: "var(--col-text-secondary)",
                      }}
                    >
                      {r[c] == null ? "—" : String(r[c])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ── trace_impact ─────────────────────────────────────────────────────────────

interface AffectedKpi {
  kpi?: string; coordinate?: string; current_value?: unknown; unit?: string;
  precision?: string; reached_via?: string[]; reaches_kpi?: boolean;
}

function TraceImpactView({
  data,
  onCoordinateClick,
}: { data: Record<string, unknown>; onCoordinateClick?: (c: string) => void }) {
  const { t, locale } = useI18n();
  const traced = data.traced as Record<string, unknown> | undefined;
  const kpis = Array.isArray(data.affected_kpis) ? (data.affected_kpis as AffectedKpi[]) : [];
  const bySheet = (data.downstream_by_sheet as { sheet: string; cells: number }[] | undefined) ?? [];

  return (
    <div>
      <Note>{data.note as string}</Note>
      {traced && (
        <div className="flex items-baseline gap-2 flex-wrap mb-2">
          <CoordButton coordinate={traced.coordinate as string} onCoordinateClick={onCoordinateClick} bold />
          <span className="text-xs text-text-secondary">
            {String(traced.named_range ?? "")} = {fmtVal(traced.current_value, locale)}
          </span>
          <span className="ml-auto text-xs text-text-muted">
            {String(data.downstream_cell_count ?? 0)} downstream cells · {String(data.sheets_touched ?? 0)} sheets
          </span>
        </div>
      )}

      {kpis.length > 0 ? (
        <TableScroll label={t("a11y.kpisReached")} className="mb-2">
        <table className="w-full border-collapse" aria-label={t("a11y.kpisReached")}>
          <thead>
            <tr>
              <th style={TH}>{t("tool.kpi")}</th>
              <th style={TH}>{t("tool.cell")}</th>
              <th style={{ ...TH, textAlign: "right" }}>{t("tool.current2")}</th>
              <th style={TH}>{t("tool.precision")}</th>
            </tr>
          </thead>
          <tbody>
            {kpis.map((k, i) => (
              <tr key={i}>
                <td style={TD}>
                  {k.kpi}
                  {k.reaches_kpi === false && (
                    <Badge
                      tone="fail"
                      variant="tag"
                      size="sm"
                      className="ml-1.5 font-semibold"
                      // Was a hardcoded English tooltip beside a label that
                      // already went through t().
                      title={t("tool.dormantPathHelp")}
                    >
                      {t("tool.dormantPath")}
                    </Badge>
                  )}
                </td>
                <td style={TD}><CoordButton coordinate={k.coordinate} onCoordinateClick={onCoordinateClick} /></td>
                <td style={{ ...TD, textAlign: "right", fontVariantNumeric: "tabular-nums" }}>{fmtVal(k.current_value, locale)} <span className="unit">{k.unit}</span></td>
                <td style={TD}><PrecisionBadge precision={k.precision} /></td>
              </tr>
            ))}
          </tbody>
        </table>
        </TableScroll>
      ) : (
        <p className="text-sm text-text-muted">{t("tool.noKpiReached")}</p>
      )}

      {bySheet.length > 0 && (
        <div className="flex gap-1.5 flex-wrap">
          {bySheet.slice(0, 8).map((s) => (
            <Badge key={s.sheet} tone="neutral" variant="tag" size="sm" className="tabular">
              {s.sheet} · {s.cells}
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}

// ── read_result ──────────────────────────────────────────────────────────────
//
// The 27th tool (Wave 2 / T3). Payload fields mirror
// `app/tool_specs/spill.py:READ_RESULT_SCHEMA` — every one of them is required
// there, and every read here is still defensive, because `data` is `unknown` on
// the wire and a card is not the place to discover a contract breach.

interface ReadResultData {
  locator?: unknown;
  chars?: unknown;
  lines_total?: unknown;
  offset?: unknown;
  shown_chars?: unknown;
  next_offset?: unknown;
  line_from?: unknown;
  line_to?: unknown;
  frame_boundary?: unknown;
  text?: unknown;
}

/** A payload integer, or `null` when the field is missing or not a number.
 *
 *  `null` rather than 0: this card states counts, and a `0` invented for an
 *  absent field is the exact failure the platform's doctrine names — a number
 *  nobody measured, printed as if somebody had. Every caller below renders "—"
 *  for `null` instead. `Number.isFinite` also rejects `NaN` and the booleans
 *  `typeof v === "number"` would let through. */
function intOrNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? Math.trunc(v) : null;
}

/** Thousands separators, in the viewer's own locale. `chars` reaches six digits
 *  on a real spill (a 20x `sweep_changes` render measured 138,722 characters),
 *  and an unseparated six-digit run is what makes a slice unreadable. */
function fmtCount(v: number | null, locale: Locale): string {
  return v == null ? "—" : formatCount(v, locale);
}

function ReadResultView({ data }: { data: ReadResultData }) {
  const { t, locale } = useI18n();
  const chars = intOrNull(data.chars);
  const offset = intOrNull(data.offset);
  const shown = intOrNull(data.shown_chars);
  const nextOffset = intOrNull(data.next_offset);
  const lineFrom = intOrNull(data.line_from);
  const lineTo = intOrNull(data.line_to);
  const linesTotal = intOrNull(data.lines_total);
  const text = typeof data.text === "string" ? data.text : "";
  const locator = typeof data.locator === "string" ? data.locator : "";
  // `next_offset` is `null` at the end of the text and a number otherwise —
  // that is the payload's own way of saying "there is more", so the card reads
  // the field rather than re-deriving `offset + shown < chars`, which would
  // disagree with it the moment a page ends on a frame boundary.
  const hasMore = nextOffset != null;
  // Inclusive-exclusive, matching the payload: `offset` is the first character
  // on the page and `offset + shown_chars` is the first character that is NOT.
  const lastChar = offset != null && shown != null ? offset + shown : null;

  return (
    <div>
      <div
        className="flex items-baseline gap-2 flex-wrap mb-1.5"
      >
        <span
          className="mono"
          style={{
            fontFamily: "var(--font-mono)", fontSize: "0.75rem",
            color: "var(--col-text-secondary)", wordBreak: "break-all",
          }}
          title={locator}
        >
          {locator || "—"}
        </span>
        <span
          className="ml-auto text-2xs font-semibold py-px px-1.5 rounded-sm text-(--status-warn) bg-(--status-warn-bg) border border-(--status-warn-border) whitespace-nowrap"
          title={t("tool.readResult.noIdsTitle")}
        >
          {t("tool.readResult.noIds")}
        </span>
      </div>

      <p
        className="mt-0 mx-0 mb-1.5 text-xs text-text-secondary tabular"
      >
        {t("tool.readResult.chars", {
          from: fmtCount(offset, locale),
          to: fmtCount(lastChar, locale),
          total: fmtCount(chars, locale),
        })}
        {lineFrom != null && lineTo != null && lineFrom > 0 && (
          <>
            {" · "}
            {t("tool.readResult.lines", {
              from: fmtCount(lineFrom, locale),
              to: fmtCount(lineTo, locale),
              total: fmtCount(linesTotal, locale),
            })}
          </>
        )}
      </p>

      {data.frame_boundary === true && (
        // Not decoration: the page END was moved so an <untrusted-content> block
        // was not cut in half. That is why `shown_chars` can be smaller than the
        // `limit` that was asked for, and saying so is cheaper than letting a
        // reader conclude the tool truncated arbitrarily.
        <Note>{t("tool.readResult.frameBoundary")}</Note>
      )}

      {text ? (
        <pre
          style={{
            margin: "0 0 0.4rem", padding: "0.5rem 0.6rem",
            background: "var(--col-surface-inset)",
            border: "1px solid var(--col-border)", borderRadius: "4px",
            fontSize: "0.72rem", lineHeight: 1.5,
            color: "var(--col-text)",
            // The stored text is a tool RENDER: its line breaks and its column
            // alignment are the shape it was written in, so it is shown
            // pre-formatted and wrapped rather than re-flowed. `overflowX` keeps
            // a long unbroken run inside its own scroller, per the page rule
            // that the body must never scroll sideways.
            whiteSpace: "pre-wrap", wordBreak: "break-word",
            maxHeight: "320px", overflowY: "auto", overflowX: "auto",
          }}
        >
          {text}
        </pre>
      ) : (
        <p className="text-sm text-text-muted">
          {t("tool.readResult.emptyPage")}
        </p>
      )}

      <p className="m-0 text-xs text-text-muted">
        {hasMore
          ? t("tool.readResult.continues", { next: fmtCount(nextOffset, locale) })
          : t("tool.readResult.end")}
      </p>
    </div>
  );
}
