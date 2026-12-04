/**
 * Unit tests for components/conversation/citation-parse.tsx — the module the
 * plan names as having "no test at any level", including the three paths it
 * calls out by name: the `[?]` unverified-citation path, the coordinate-bracket
 * path, and the embedded-id recovery path.
 *
 * These render for real (jsdom + @testing-library/react) rather than poking at
 * React element props, because the product claim under test is what the reader
 * SEES: a ledger ref becomes a chip, an unknown id becomes a visible `[?]`, and
 * a coordinate becomes a button that opens the cell inspector.
 *
 * D2 added the fifth branch and the last section of this file: the literal `[?]`
 * the SERVER writes where it destroyed a fabricated id. It used to fall through
 * every branch and reach the reader as bare prose — the one citation state the
 * platform has proved wrong was the one it did not mark. The tests for it assert
 * both halves of the fix: that it is now marked, and that it is marked LOUDER
 * than the client-side `[?]`, which after D1 is usually a true citation.
 */
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { parseCitations, makeCiteRenderer } from "./citation-parse";
import { translate } from "@/lib/i18n";
import type { EvidenceRef } from "@/lib/types";

const t = (k: string, v?: Record<string, string | number>) => translate("en", k, v);

const cellRef = (ref_id: string, coordinate = "Heating!O21"): EvidenceRef => ({
  ref_id,
  kind: "cell",
  lane: "file_graph",
  label: coordinate,
  coordinate,
});

const passageRef = (ref_id: string): EvidenceRef => ({
  ref_id,
  kind: "passage",
  lane: "corpus",
  label: "EnerPHit criteria, Table 2",
});

const ledgerOf = (...refs: EvidenceRef[]) =>
  new Map<string, EvidenceRef>(refs.map((r) => [r.ref_id, r]));

/** Render a ReactNode[] the way AnswerText does. */
function show(nodes: React.ReactNode[]) {
  return render(<p>{nodes}</p>);
}

const A = "c9f3a1b2c7d"; // ledger ref id shape: one lowercase letter + 10 hex
const B = "d1234567890";

describe("parseCitations — plain text", () => {
  it("text with no brackets comes back as one unchanged string", () => {
    const out = parseCitations("Heating demand is 15 kWh.", undefined, () => {}, undefined, t);
    expect(out).toEqual(["Heating demand is 15 kWh."]);
  });

  it("prose around a bracket is preserved on both sides", () => {
    const out = parseCitations(`before [${A}] after`, ledgerOf(cellRef(A)), () => {}, undefined, t);
    expect(out[0]).toBe("before ");
    expect(out[2]).toBe(" after");
  });

  it("an unrecognised bracket is passed through verbatim, brackets included", () => {
    const out = parseCitations("see [Figure 4] there", undefined, () => {}, undefined, t);
    expect(out.join("")).toBe("see [Figure 4] there");
  });

  it("a bracket longer than 120 characters is not split at all", () => {
    const raw = `[${"x".repeat(121)}]`;
    expect(parseCitations(raw, undefined, () => {}, undefined, t)).toEqual([raw]);
  });
});

describe("parseCitations — a ledger ref becomes a chip", () => {
  it("renders a Brain A chip with the coordinate as its label", () => {
    show(parseCitations(`[${A}]`, ledgerOf(cellRef(A)), () => {}, undefined, t));
    expect(screen.getByText("Heating!O21")).toBeTruthy();
  });

  it("renders a Brain B chip with the § prefix, never the raw id", () => {
    const { container } = show(
      parseCitations(`[${A}]`, ledgerOf(passageRef(A)), () => {}, undefined, t),
    );
    expect(container.textContent).toContain("§");
    expect(container.textContent).not.toContain(A);
  });

  it("passes the index from indexMap through to the chip", () => {
    const { container } = show(
      parseCitations(`[${A}]`, ledgerOf(cellRef(A)), () => {}, new Map([[A, 7]]), t),
    );
    expect(container.textContent).toContain("7");
  });

  it("clicking a Brain A chip opens the cell inspector for its coordinate", async () => {
    const onCoordinateClick = vi.fn();
    show(parseCitations(`[${A}]`, ledgerOf(cellRef(A)), onCoordinateClick, undefined, t));
    screen.getByText("Heating!O21").click();
    expect(onCoordinateClick).toHaveBeenCalledWith("Heating!O21");
  });
});

describe("parseCitations — the [?] unverified-citation path", () => {
  it("an id in ref_id shape that the ledger does not know renders a visible [?]", () => {
    show(parseCitations(`[${A}]`, ledgerOf(cellRef(B)), () => {}, undefined, t));
    expect(screen.getByText("[?]")).toBeTruthy();
  });

  it("the [?] carries the fabricated id in its title so it can be audited", () => {
    show(parseCitations(`[${A}]`, undefined, () => {}, undefined, t));
    expect(screen.getByText("[?]").getAttribute("title")).toBe(`Unverified citation: ${A}`);
  });

  it("the [?] is labelled for a screen reader from the dictionary, not hard-coded", () => {
    show(parseCitations(`[${A}]`, undefined, () => {}, undefined, t));
    expect(screen.getByLabelText("Unverified citation")).toBeTruthy();
    expect(translate("es", "conv.unverified")).not.toBe("conv.unverified");
  });

  it("an empty ledger and a missing ledger behave identically", () => {
    const a = show(parseCitations(`[${A}]`, new Map(), () => {}, undefined, t));
    const b = show(parseCitations(`[${A}]`, undefined, () => {}, undefined, t));
    expect(a.container.innerHTML).toBe(b.container.innerHTML);
  });

  it("11 characters that are not hex do not take this path", () => {
    // 'z' is not a hex digit, so this is prose, not a fabricated id.
    const out = parseCitations("[zzzzzzzzzzz]", undefined, () => {}, undefined, t);
    expect(out).toEqual(["", "[zzzzzzzzzzz]", ""]);
  });
});

describe("parseCitations — the coordinate-bracket path", () => {
  it("a single sheet-qualified coordinate becomes one button", () => {
    const onCoordinateClick = vi.fn();
    show(parseCitations("[Heating!O45]", undefined, onCoordinateClick, undefined, t));
    const btn = screen.getByRole("button", { name: "Open cell Heating!O45" });
    expect(btn.textContent).toBe("[Heating!O45]");
    btn.click();
    expect(onCoordinateClick).toHaveBeenCalledWith("Heating!O45");
  });

  it("a bare coordinate becomes a button too", () => {
    show(parseCitations("[O74]", undefined, () => {}, undefined, t));
    expect(screen.getByRole("button", { name: "Open cell O74" })).toBeTruthy();
  });

  it("a comma-separated list becomes one button per coordinate, bracketed once", () => {
    const { container } = show(
      parseCitations("[Heating!O45, O74, Verification!I36]", undefined, () => {}, undefined, t),
    );
    const btns = screen.getAllByRole("button");
    expect(btns.length).toBe(3);
    expect(container.textContent).toBe("[Heating!O45, O74, Verification!I36]");
  });

  it("each button in a list reports its own coordinate, trimmed", () => {
    const onCoordinateClick = vi.fn();
    show(parseCitations("[Heating!O45 ,   O74]", undefined, onCoordinateClick, undefined, t));
    screen.getAllByRole("button")[1].click();
    expect(onCoordinateClick).toHaveBeenCalledWith("O74");
  });

  it("one bad member makes the whole bracket plain text — no half-linked list", () => {
    const out = parseCitations("[Heating!O45, not a cell]", undefined, () => {}, undefined, t);
    expect(out.join("")).toBe("[Heating!O45, not a cell]");
  });

  it("a ledger ref wins over the coordinate shape when both could match", () => {
    // The ledger is consulted first, so a coordinate that is also a ledger key
    // renders as a chip with provenance rather than a bare inspector link.
    const ref = { ...cellRef(A), ref_id: "O74" };
    show(parseCitations("[O74]", ledgerOf(ref), () => {}, undefined, t));
    expect(screen.queryByRole("button", { name: "Open cell O74" })).toBeNull();
  });
});

describe("parseCitations — the embedded-id recovery path", () => {
  it("recovers an id the model wrapped in syntax of its own invention", () => {
    show(parseCitations(`[ref: ${A}]`, ledgerOf(cellRef(A)), () => {}, undefined, t));
    expect(screen.getByText("Heating!O21")).toBeTruthy();
  });

  it("recovers an id the model padded with whitespace", () => {
    show(parseCitations(`[ ${A} ]`, ledgerOf(cellRef(A)), () => {}, undefined, t));
    expect(screen.getByText("Heating!O21")).toBeTruthy();
  });

  it("recovers the FIRST embedded id the ledger knows, skipping ones it does not", () => {
    show(parseCitations(`[${B} ${A}]`, ledgerOf(cellRef(A)), () => {}, undefined, t));
    expect(screen.getByText("Heating!O21")).toBeTruthy();
  });

  it("an embedded id the ledger does not know is left as literal text", () => {
    const out = parseCitations(`[ref: ${A}]`, ledgerOf(cellRef(B)), () => {}, undefined, t);
    expect(out.join("")).toBe(`[ref: ${A}]`);
  });

  it("DEFECT: a bracket citing two known refs renders only the first", () => {
    // Both ids are in the ledger. The direct lookup misses (the key is the whole
    // bracket), REF_ID_RE misses (the comma), the coordinate check misses — so
    // the embedded path fires and `.find()` returns ONE id. The second citation
    // is dropped from the prose with no [?] and no text: the reader is shown one
    // source for a sentence that claimed two.
    const { container } = show(
      parseCitations(`[${A}, ${B}]`, ledgerOf(cellRef(A), cellRef(B, "Heating!O22")), () => {}, undefined, t),
    );
    expect(container.textContent).toContain("Heating!O21");
    expect(container.textContent).not.toContain("Heating!O22");
    expect(screen.getAllByRole("button").length).toBe(1);
  });
});

describe("what the backend actually sends — the two citation markers", () => {
  it("with no ledger a real id is marked unverified; with one it is a chip — both correct", () => {
    // NOT INVERTED, RENAMED — and every assertion below is the one it shipped
    // with. This test used to be named
    //   "DEFECT: while a turn streams, every REAL citation renders as
    //    'Unverified citation'"
    // and its comment blamed `parseCitations`. It never was this function's
    // defect: handed no ledger, marking an id-shaped bracket unverified is the
    // only honest thing it can do, and both halves below assert exactly that.
    // The defect was that Conversation.tsx HANDED it `undefined` for the whole
    // answering phase — `case "evidence"` was an empty `break` whose comment
    // claimed refs "are accumulated here" and none were. That is fixed, and it
    // is proved at the level it lived at, in components/Conversation.test.tsx
    // ("a citation of a ref the `evidence` event delivered is a CHIP
    // mid-stream", which goes red if the accumulation is removed).
    //
    // So this stays as the contract for the FUNCTION: the ledger is the only
    // arbiter, and no-ledger still means unverified. Deleting it would remove
    // the guarantee that the fix widened what resolves without weakening the
    // check.
    const streamed = `Heating demand is 80.9 kWh/(m²a) [${A}].`;

    // no ledger — e.g. a turn replayed from a row that predates ledger storage
    const live = show(parseCitations(streamed, undefined, () => {}, undefined, t));
    expect(live.getByText("[?]").getAttribute("title")).toBe(`Unverified citation: ${A}`);
    expect(live.getByLabelText("Unverified citation")).toBeTruthy();
    live.unmount(); // RTL binds its queries to document.body, not to container

    // the same text, once a ledger carries the id — from `evidence` now, or `done`
    const settled = show(parseCitations(streamed, ledgerOf(cellRef(A)), () => {}, undefined, t));
    expect(settled.getByText("Heating!O21")).toBeTruthy();
    expect(settled.queryByText("[?]")).toBeNull();
  });

  it("the backend's own [?] is marked — the fabricated citation is no longer bare prose", () => {
    // INVERTED, not deleted. This test shipped as
    //   "DEFECT: the backend's own [?] is plain text — the accessible marker
    //    never fires for a fabricated citation"
    // and every assertion below is the same assertion with its expectation
    // flipped to the fixed behaviour, so the pair reads as one history.
    //
    // brain.py's `_CitationScrub` replaces an unknown id with the literal string
    // "[?]" before it leaves the server (`brain.py:1587,1595`; `main.py:2351`
    // names the same constant `_BOUNDARY_SCRUB_MARKER`), so THAT is what a
    // fabricated citation looks like on the wire. It used to take none of the
    // four branches and fall through to the literal-text return: no title, no
    // aria-label, no styling — the one citation the platform had PROVED false
    // was the only one it did not mark, and assistive tech could not tell it
    // from prose. It now takes a branch of its own.
    //
    // Was: `.some(n => typeof n !== "string")` -> false (all bare strings).
    const out = parseCitations("Heating is 80.9 [?].", ledgerOf(cellRef(A)), () => {}, undefined, t);
    expect(out.some((n) => typeof n !== "string")).toBe(true);

    const { getByLabelText, queryByLabelText, container } = show(out);
    // NOT inverted, and it now says something new: the loud marker must not
    // borrow the quiet one's label. "Unverified" is this client's ignorance;
    // this is the server's finding.
    expect(queryByLabelText("Unverified citation")).toBeNull();
    expect(getByLabelText(translate("en", "conv.citationFabricated"))).toBeTruthy();

    // Was: textContent -> "Heating is 80.9 [?]." — the server's glyph passed
    // through untouched. The prose either side is still exactly preserved.
    expect(container.textContent).toBe("Heating is 80.9 [!].");
  });

  it("the fabricated marker names no id, because the server destroyed it", () => {
    // The asymmetry that makes these two markers different facts: the [?] span
    // can put the id in its title for auditing, and this one cannot — `_resolve`
    // substitutes the literal marker for the id and keeps the id only in its own
    // `unknown` set, which never reaches the client. A title that invented one
    // would be a fabrication about a fabrication.
    show(parseCitations("Heating is 80.9 [?].", undefined, () => {}, undefined, t));
    const marker = screen.getByText("[!]");
    expect(marker.getAttribute("title")).toBe(translate("en", "conv.citationFabricated"));
    expect(marker.getAttribute("title")).not.toContain("?");
    expect(marker.getAttribute("title")).not.toMatch(/[0-9a-f]{10}/);
  });

  it("the fabricated marker is spoken, not skipped — role=img carries its name", () => {
    // A bare <span> has role `generic`, where `aria-label` is not supported and
    // may be dropped: that is how this case came to tell a screen-reader user
    // nothing at all. `img` makes the element a leaf whose accessible name is
    // the label, so the marker is announced in place of its glyph.
    show(parseCitations("[?]", undefined, () => {}, undefined, t));
    expect(
      screen.getByRole("img", { name: translate("en", "conv.citationFabricated") }),
    ).toBeTruthy();
  });

  it("the fabricated marker is translated, in Spanish and not by falling back to English", () => {
    // `translate` resolves `es[key] ?? en[key] ?? key`, so asserting only
    // `!== key` would pass on an English fallback and prove nothing about es.
    expect(translate("es", "conv.citationFabricated")).not.toBe("conv.citationFabricated");
    expect(translate("es", "conv.citationFabricated")).not.toBe(
      translate("en", "conv.citationFabricated"),
    );
    const es = (k: string, v?: Record<string, string | number>) => translate("es", k, v);
    show(parseCitations("[?]", undefined, () => {}, undefined, es));
    expect(screen.getByLabelText(translate("es", "conv.citationFabricated"))).toBeTruthy();
  });

  it("no ledger can shadow the server's marker — it is resolved before the lookup", () => {
    // `?` is not in the ref_id domain (`evidence.py:115` mints one letter + 10
    // hex), so a ledger keyed on it cannot arise; the branch order is what makes
    // that structural instead of incidental. A later `evidence` event or `done`
    // must never turn a proved-fabricated citation into a chip.
    const impostor = { ...cellRef(A), ref_id: "?" };
    show(parseCitations("[?]", ledgerOf(impostor), () => {}, undefined, t));
    expect(screen.getByText("[!]")).toBeTruthy();
    expect(screen.queryByText("Heating!O21")).toBeNull();
  });

  it("the two markers do not look alike, and the fabricated one is the louder", () => {
    // The product rule this unit exists to enforce: a marker that fires on the
    // wrong things teaches the reader to ignore it. `[?]` is this client's
    // ignorance of an id the SERVER accepted — after D1 a carried ref or a
    // streaming race, i.e. usually a true citation — and must stay quiet. `[!]`
    // is the platform's own proof that the source does not exist.
    const fabricated = show(parseCitations("[?]", undefined, () => {}, undefined, t));
    const loud = fabricated.getByText("[!]") as HTMLElement;
    fabricated.unmount();
    const unconfirmed = show(parseCitations(`[${A}]`, undefined, () => {}, undefined, t));
    const quiet = unconfirmed.getByText("[?]") as HTMLElement;

    // Different glyph: colour alone is not a channel every reader has.
    expect(loud.textContent).not.toBe(quiet.textContent);

    // Different colour, and the loud one wears the token this design system
    // reserves for "fail / non-compliant" (globals.css:10) rather than muted grey.
    expect(loud.style.color).toBe("var(--col-fail)");
    expect(quiet.style.color).toBe("var(--col-text-muted)");

    // Not faded, and not weaker than the marker for a citation that is probably
    // true. This is the "do not make the second one louder than the first" rule
    // written down as an assertion.
    expect(loud.style.opacity).toBe("");
    expect(quiet.style.opacity).toBe("0.6");

    // …and different accessible names, so the distinction survives with no
    // colour and no glyph at all.
    expect(loud.getAttribute("aria-label")).not.toBe(quiet.getAttribute("aria-label"));
  });

  it("a scrubbed citation mid-sentence leaves the prose either side untouched", () => {
    const out = parseCitations(
      "Load is 31.5 W/m² [?] and PER is 119.4.",
      ledgerOf(cellRef(A)),
      () => {},
      undefined,
      t,
    );
    expect(out[0]).toBe("Load is 31.5 W/m² ");
    expect(out[2]).toBe(" and PER is 119.4.");
    expect(show(out).container.textContent).toBe("Load is 31.5 W/m² [!] and PER is 119.4.");
  });

  it("two scrubbed citations in one answer are both marked", () => {
    // `_resolve` substitutes every unresolved bracket, so a turn that fabricated
    // twice arrives with two markers; one shared element would under-count them.
    show(parseCitations("A [?] and B [?].", undefined, () => {}, undefined, t));
    expect(screen.getAllByLabelText(translate("en", "conv.citationFabricated")).length).toBe(2);
  });
});

describe("makeCiteRenderer", () => {
  it("parses string children", () => {
    const out = makeCiteRenderer(ledgerOf(cellRef(A)), () => {}, undefined, t)(`[${A}]`);
    render(<p>{out}</p>);
    expect(screen.getByText("Heating!O21")).toBeTruthy();
  });

  it("leaves non-string children untouched", () => {
    const child = <strong data-testid="kept">80.9 kWh</strong>;
    const out = makeCiteRenderer(undefined, () => {}, undefined, t)(child);
    render(<p>{out}</p>);
    expect(screen.getByTestId("kept").textContent).toBe("80.9 kWh");
  });

  it("handles a mixed array of children, parsing only the strings", () => {
    const out = makeCiteRenderer(ledgerOf(cellRef(A)), () => {}, undefined, t)([
      "heating is 80.9 ",
      <strong key="s" data-testid="kept">kWh</strong>,
      ` [${A}]`,
    ]);
    render(<p>{out}</p>);
    expect(screen.getByTestId("kept")).toBeTruthy();
    expect(screen.getByText("Heating!O21")).toBeTruthy();
  });

  it("survives null and undefined children", () => {
    const r = makeCiteRenderer(undefined, () => {}, undefined, t);
    expect(() => render(<p>{r(null)}</p>)).not.toThrow();
    expect(() => render(<p>{r(undefined)}</p>)).not.toThrow();
  });
});
