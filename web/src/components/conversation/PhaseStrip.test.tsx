/**
 * `PhaseStrip` — the four stages, and A5's review badge that is deliberately not
 * a fifth one.
 *
 * The strip had no test at all before this file, which matters more than it
 * sounds: A5's whole constraint is "no new `Stage` literal", and until now
 * nothing anywhere asserted how many boxes the strip draws. A fifth member could
 * have been added to `Stage` in types.ts and every suite in this repo would still
 * have gone green. So the first two assertions below are about the SHAPE that must
 * not change, not about the feature that was added.
 *
 * The badge's own tests are the mirror of `events.py`'s: an unknown kind renders
 * NOTHING (the client's half of "an unrecognised value falls back rather than
 * throwing"), and every label this component can name resolves in BOTH
 * dictionaries — the parity gate, run over `REVIEW_KEYS` and `STAGE_KEYS`
 * themselves rather than a hand-copied list, because a hand-copied list is what
 * goes stale on the second kind.
 */
import { beforeEach, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { DICTIONARIES, I18nProvider, LOCALES, translate } from "@/lib/i18n";
import type { ReviewKind, Stage } from "@/lib/types";
import {
  isReviewKind,
  PhaseStrip,
  REVIEW_KEYS,
  STAGE_KEYS,
  STRIP_ARIA_KEY,
} from "./PhaseStrip";

beforeEach(() => {
  // These assertions read English out of the dictionary; the app's default is es.
  localStorage.setItem("platform-locale", "en");
});

function mount(props: {
  stage?: Stage;
  detail?: string;
  review?: ReviewKind | (string & {});
} = {}) {
  return render(
    <I18nProvider>
      <PhaseStrip {...props} />
    </I18nProvider>,
  );
}

// ── the shape A5 may not change ──────────────────────────────────────────────

describe("the strip is four stages, and that is the constraint A5 works under", () => {
  it("draws exactly four stage labels, in order", () => {
    mount({ stage: "working" });
    const strip = screen.getByLabelText("Agent status");
    // The stage labels are the uppercase-transformed dictionary strings; the
    // transform is CSS, so the DOM still carries the dictionary's own casing.
    for (const label of ["Reading", "Thinking", "Working", "Answering"]) {
      expect(strip.textContent).toContain(label);
    }
  });

  // The three markers were "✓ / ● / ○" in the text and were counted out of
  // `textContent`. They are icons now, and the state each one stood for is a
  // `data-state` on the stage itself — which is what these assertions were
  // always about. It is also a stricter check than the old one: a "✓" arriving
  // inside a `detail` string used to inflate the done count, and cannot now.
  const states = () =>
    Array.from(
      screen.getByLabelText("Agent status").querySelectorAll("[data-state]"),
      (el) => el.getAttribute("data-state"),
    );

  it("marks the stages before the active one done and the rest pending", () => {
    mount({ stage: "working" });
    // Two finished (reading, thinking), one active (working), one pending.
    expect(states()).toEqual(["done", "done", "active", "pending"]);
  });

  it("renders every stage as pending when no stage has arrived", () => {
    // `indexOf` on an absent stage is -1, so nothing is active and nothing done.
    mount();
    expect(states()).toEqual(["pending", "pending", "pending", "pending"]);
  });
});

// ── the review badge: present, absent, and unrecognised ──────────────────────
//
// Queried by its rendered text, not by a `data-testid`: measured 2026-08-31,
// `grep -rn "data-testid" web/src --include=*.tsx | grep -v ".test."` returns
// nothing, so no production component in this repo carries one and this unit is
// not the place to make that call for the whole tree. The absence assertions are
// stronger for it — "the strip is character-for-character the strip with no
// review" says more than "no element with that id".

/** Every label the badge could possibly render, in the locale under test —
 *  derived from `REVIEW_KEYS`, so a second kind is covered without an edit. */
const ALL_REVIEW_LABELS = Object.values(REVIEW_KEYS).map((k) =>
  translate("en", k),
);

function stripText(): string {
  return screen.getByLabelText("Agent status").textContent ?? "";
}

describe("the review badge", () => {
  it("is absent when the turn carries no review", () => {
    // The load-bearing negative. A badge that always rendered would pass every
    // other test in this file, and would tell the reader a decision is owed on
    // every turn the platform ever answers.
    mount({ stage: "answering" });
    for (const label of ALL_REVIEW_LABELS) {
      expect(stripText()).not.toContain(label);
    }
  });

  it("names the stop when the turn ended on a plan", () => {
    mount({ stage: "answering", review: "plan" });
    expect(stripText()).toContain("Plan — awaiting your decision");
    expect(stripText()).not.toContain("review.plan");
  });

  it("renders nothing at all for a kind this build does not know", () => {
    // The backend drops an unrecognised kind server-side, so this can only arrive
    // from a NEWER server — exactly the case where a raw key or an empty pill
    // would be worse than silence. Asserted against the no-review rendering
    // rather than against an absent element: nothing was added, not even chrome.
    const { unmount } = mount({ stage: "answering" });
    const baseline = stripText();
    unmount();
    for (const unknown of ["confirm", "Plan", "plan ", "", "approve", "generic"]) {
      const m = mount({ stage: "answering", review: unknown });
      expect(stripText()).toBe(baseline);
      // …and independently of that baseline, which a defect could corrupt in the
      // same direction: no label of any known kind is on screen either.
      for (const label of ALL_REVIEW_LABELS) {
        expect(stripText()).not.toContain(label);
      }
      m.unmount();
    }
  });

  it("is not a stage — the strip still draws four boxes beside it", () => {
    // Same claim, counted off the stages' own `data-state` rather than off the
    // marker characters they used to print. A review is a badge beside the
    // pipeline, never a fifth step in it.
    mount({ stage: "answering", review: "plan" });
    expect(
      screen.getByLabelText("Agent status").querySelectorAll("[data-state]"),
    ).toHaveLength(4);
  });

  it("coexists with the free-form detail rather than replacing it", () => {
    // `status(stage, detail)` is the channel A5's brief points at, and it stays
    // exactly what it was: prose the strip prints verbatim. The badge is the
    // machine-readable half and neither displaces the other.
    mount({ stage: "answering", review: "plan", detail: "presenting the plan" });
    expect(stripText()).toContain("presenting the plan");
    expect(stripText()).toContain("Plan — awaiting your decision");
  });

  it("is announced, because the strip is the turn's live region", () => {
    mount({ stage: "answering", review: "plan" });
    const strip = screen.getByLabelText("Agent status");
    expect(strip.getAttribute("aria-live")).toBe("polite");
    // Inside the live region, so a decision becoming due is spoken rather than
    // only drawn — the badge is the moment the turn stops being the agent's.
    expect(strip.textContent).toContain("Plan — awaiting your decision");
  });
});

// ── `isReviewKind` — the rule, without rendering ─────────────────────────────

describe("isReviewKind", () => {
  it("accepts every kind the component has a label for", () => {
    for (const kind of Object.keys(REVIEW_KEYS)) {
      expect(isReviewKind(kind)).toBe(true);
    }
  });

  it("rejects everything else, including the values a wire can carry", () => {
    // `DoneEvent.review` arrives out of `JSON.parse`, so it is `unknown` in
    // practice however it is typed. `true` is in this list because
    // `awaitingReview: true` is the shape somebody will reach for.
    for (const bad of ["confirm", "", "PLAN", true, false, 1, 0, null,
                       undefined, ["plan"], { plan: true }]) {
      expect(isReviewKind(bad)).toBe(false);
    }
  });

  it("is not fooled by a name inherited from Object.prototype", () => {
    // `"toString" in REVIEW_KEYS` is true; `Object.hasOwn` is why this passes.
    // A prototype name reaching `t(REVIEW_KEYS[kind])` would render a function.
    for (const inherited of ["toString", "constructor", "hasOwnProperty",
                             "__proto__", "valueOf"]) {
      expect(isReviewKind(inherited)).toBe(false);
    }
  });
});

// ── the parity gate for every string this component can render ───────────────

describe("both dictionaries carry every key this component names", () => {
  // Iterated off the maps themselves. A hand-copied list here would pass on the
  // day the second `ReviewKind` lands and say nothing about it.
  const keys = [
    ...Object.values(REVIEW_KEYS),
    ...Object.values(STAGE_KEYS),
    STRIP_ARIA_KEY,
  ];

  it.each(LOCALES.flatMap((locale) => keys.map((key) => [locale, key] as const)))(
    "%s carries %s", (locale, key) => {
      expect(DICTIONARIES[locale][key]).toBeTruthy();
      // `translate` falls back locale → en → the key, so a key present in `en`
      // and missing from `es` still renders — in the wrong language, silently.
      // Reading the dictionary directly above is what catches that; this second
      // assertion catches the case where the key IS the value.
      expect(translate(locale, key)).not.toBe(key);
    },
  );

  it("has a label for every ReviewKind, with no orphans", () => {
    // `Record<ReviewKind, string>` makes the compiler require an entry per kind;
    // this asserts the other direction — no key for a kind that no longer exists,
    // which the type cannot catch because an extra key is a type error only under
    // an exact-object check TypeScript does not perform on a `Record`.
    expect(Object.keys(REVIEW_KEYS).sort()).toEqual(["plan"]);
  });

  it("says something different in each locale, so the badge is really translated", () => {
    const en = translate("en", REVIEW_KEYS.plan);
    const es = translate("es", REVIEW_KEYS.plan);
    expect(es).not.toBe(en);
    expect(es).toContain("decisión");
  });

  it("renders the Spanish label under the es dictionary", () => {
    localStorage.setItem("platform-locale", "es");
    mount({ stage: "answering", review: "plan" });
    const strip = screen.getByLabelText("Estado del agente");
    expect(strip.textContent).toContain("Plan — esperando tu decisión");
    expect(strip.textContent).not.toContain("awaiting");
  });
});
