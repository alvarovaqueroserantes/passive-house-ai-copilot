import type { EvidenceRef, MaterialClaim, PublishedResult } from "./types";
import type { Turn } from "@/components/conversation/turn-model";

const HASH = /^[a-f0-9]{64}$/;
const DECIMAL = /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/;
const AUTHORITIES = new Set(["workbook_cached", "workbook_recalculated", "derived",
  "structured_reference", "source_quotation", "supplied_input", "recorded_project_statement"]);
const STATUSES = new Set(["validated", "partial", "blocked", "unverified"]);
const record = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === "object" && !Array.isArray(v);
const str = (v: unknown, max = 4096): v is string => typeof v === "string" && v.length <= max;
const strings = (v: unknown): v is string[] =>
  Array.isArray(v) && v.length <= 64 && v.every((s) => str(s));
const WORKBOOK_AUTHORITIES = new Set(["workbook_cached", "workbook_recalculated"]);

/** A limit block chooses the claim's label, so it must agree with the authority
 * the way `material_claims._limit_provenance` makes it: a BODYE constant is never
 * the workbook's, and a workbook limit is never "not from the workbook". */
function limitValid(limit: unknown, authority: string): boolean {
  if (limit === undefined) return true;
  if (!record(limit) || !str(limit.exactness, 64) || !limit.exactness) return false;
  if (limit.source === "bodye_constant")
    return authority === "structured_reference" && limit.exactness === "not_from_workbook";
  if (limit.source === "workbook")
    return WORKBOOK_AUTHORITIES.has(authority) && limit.exactness !== "not_from_workbook";
  return false;
}

function claimValid(value: unknown, ledger: Map<string, EvidenceRef> | undefined): value is MaterialClaim {
  if (!record(value) || !str(value.claim_id, 128) || !value.claim_id ||
    !str(value.authority) || !AUTHORITIES.has(value.authority) ||
    !limitValid(value.limit, value.authority) ||
    !record(value.subject) || !str(value.subject.key) || !value.subject.key ||
    !str(value.subject.label) || !value.subject.label || !record(value.context) ||
    !strings(value.assumptions) || !Array.isArray(value.evidence) || value.evidence.length > 96) return false;
  if (value.value !== undefined && !(str(value.value, 256) && DECIMAL.test(value.value))) return false;
  if (value.unit !== undefined && !str(value.unit, 128)) return false;
  if (value.quote !== undefined && !str(value.quote, 16000)) return false;
  if (value.derivation !== undefined && !record(value.derivation)) return false;
  if (value.value === undefined && !value.quote) return false;
  if (value.authority !== "supplied_input" && value.evidence.length === 0) return false;
  return value.evidence.every((e) => record(e) && str(e.ref_id, 128) &&
    str(e.snapshot_hash) && HASH.test(e.snapshot_hash) && ledger?.has(e.ref_id));
}

/** Browser consistency guard, NOT a second verifier. The server verifies hashes
 * and evidence snapshots before persistence/replay. Here the hash is checked for
 * shape only: a same-shaped malicious payload is not cryptographically verified. */
export function readPublication(value: unknown, text: string,
  ledger: Map<string, EvidenceRef> | undefined): PublishedResult | undefined {
  // Bounds include context and derivation as well as visible strings. API data
  // is acyclic JSON, but direct callers/tests must not make export stringify
  // crash or allow an unbounded object to reach the disclosure.
  try {
    if (JSON.stringify(value)?.length > 262144) return undefined;
  } catch {
    return undefined;
  }
  if (!record(value) || value.version !== 1 || !str(value.status) || !STATUSES.has(value.status) ||
    !str(value.rendered_text, 65536) || value.rendered_text !== text ||
    !str(value.content_hash) || !HASH.test(value.content_hash) ||
    !Array.isArray(value.claims) || value.claims.length > 96 ||
    !value.claims.every((c) => claimValid(c, ledger)) ||
    !Array.isArray(value.unresolved) || value.unresolved.length > 128 ||
    !value.unresolved.every((u) => record(u) && str(u.code, 128) && u.code &&
      (u.index === undefined || (Number.isInteger(u.index) && Number(u.index) >= 0))) ||
    !strings(value.limitations)) return undefined;
  const ids = value.claims.map((c) => (c as MaterialClaim).claim_id);
  if (new Set(ids).size !== ids.length) return undefined;
  if (value.status === "validated" && (ids.length === 0 || value.unresolved.length > 0)) return undefined;
  if ((value.status === "blocked" || value.status === "unverified") && ids.length > 0) return undefined;
  return value as unknown as PublishedResult;
}

export interface PublicationView {
  kind: PublishedResult["status"] | "legacy" | "invalid" | "pending";
  publication?: PublishedResult;
}

/** Used by the screen, copy action and saved document: none invent a stronger
 * result than the server supplied, and malformed new payloads are not legacy. */
export function publicationView(turn: Turn): PublicationView {
  if (turn.streaming) return { kind: "pending" };
  if (turn.publicationError) return { kind: "invalid" };
  if (turn.publication == null) return { kind: "legacy" };
  const publication = readPublication(turn.publication, turn.text ?? "", turn.ledger);
  return publication ? { kind: publication.status, publication } : { kind: "invalid" };
}

export function publicationText(turn: Turn, view: PublicationView,
  t: (key: string) => string): string {
  return view.kind === "invalid" ? t("publication.withheld") : view.publication?.rendered_text ?? turn.text ?? "";
}

/** A claim's authority in words, shared by the screen and the saved answer so the
 * two cannot disagree. As `material_claims._render_claim` does: a BODYE constant
 * REPLACES the authority word (`structured_reference` read as a BODYE dataset's own
 * figure), and a workbook limit keeps it and says it is a limit. */
export function claimAuthorityLabel(claim: MaterialClaim, t: (key: string) => string): string {
  if (claim.limit?.source === "bodye_constant") return t("publication.limit.bodye_constant");
  const authority = t(`publication.authority.${claim.authority}`);
  return claim.limit?.source === "workbook" ? `${authority} · ${t("publication.limit.workbook")}` : authority;
}

/** A limit's exactness when it is anything but `exact`, spelled as the payload
 * spells it so the reader can match it to the assumption sentence. */
export function claimLimitExactness(claim: MaterialClaim): string | undefined {
  return claim.limit && claim.limit.exactness !== "exact" ? claim.limit.exactness : undefined;
}

/** Allowlisted, plain-text historical identifiers; never flatten the owner's
 * private binding object or treat a stored snapshot as today's workbook. */
export function claimProvenance(claim: MaterialClaim): [string, string][] {
  return ["file_id", "workbook_hash", "scenario_id", "scenario_ids", "calculation_id", "calculation_version"]
    .flatMap((key): [string, string][] => {
      const value = claim.context[key];
      if (key === "scenario_ids" && strings(value) && value.length > 0) return [[key, value.join(" · ")]];
      return str(value, 4096) && value ? [[key, value]] : [];
    });
}
