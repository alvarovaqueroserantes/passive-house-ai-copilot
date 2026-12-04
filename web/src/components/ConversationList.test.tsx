/**
 * The search box, and the URL underneath it (U3).
 *
 * `GET /conversations` has accepted `q=` since before the rebuild — owner-scoped
 * and parameterised — and had no reader: `api.ts`'s `listConversations` sent
 * `?sort=updated&limit=N` and nothing else, while ProjectSidebar loaded 100 rows
 * against an account with 371 threads. These tests are the reader, at both
 * layers: what the component asks for, and what URL that becomes.
 *
 * The one that matters most is the literal-text pair. `%` and `100%` and
 * `snake_case` are ordinary things a user of THIS product types, and U2 made
 * them literal SERVER-side (`_like_contains` + `ESCAPE '\'`). A client that
 * quotes, strips or double-encodes them would undo that fix silently — the
 * search would simply return the wrong rows, with no error anywhere. So the
 * assertions here follow one string from the keystroke to the query string.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

import { DICTIONARIES, I18nProvider, LOCALES, translate } from "@/lib/i18n";
import type { ConversationSummary } from "@/lib/types";

// The component reaches the network through exactly these three. Everything
// else in api.ts stays REAL, because the second half of this file asserts the
// real `listConversations` against a stubbed `fetch` — a fully-mocked module
// would leave the URL, which is the actual contract with U2, untested.
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    listConversations: vi.fn(),
    deleteConversation: vi.fn(async () => {}),
    renameConversation: vi.fn(async () => {}),
  };
});

import { deleteConversation, listConversations, renameConversation } from "@/lib/api";
import { ConversationList, SEARCH_DEBOUNCE_MS, SEARCH_KEYS, SEARCH_LIMIT } from "./ConversationList";

// ── fixtures ──────────────────────────────────────────────────────────────────

const now = Math.floor(Date.now() / 1000);

function thread(id: string, title: string): ConversationSummary {
  return { id, title, created_at: now, updated_at: now };
}

/** The two threads the PARENT hands down — the "loose" group. */
const HANDED = [thread("h1", "Roof insulation"), thread("h2", "Airtightness plan")];

/** What the server returns for a search: note the second belongs to a PROJECT.
 *  `q=` is account-wide, which is the whole point — the 271 threads the sidebar
 *  cannot reach are not all loose ones. */
const FOUND = [
  thread("f1", "Ventilation losses"),
  { ...thread("f2", "Ventilation unit swap"), project_id: "p1" },
];

// ── harness ───────────────────────────────────────────────────────────────────

const onSelect = vi.fn();
const onChanged = vi.fn();

function mount(props: Partial<React.ComponentProps<typeof ConversationList>> = {}) {
  return render(
    <I18nProvider>
      <ConversationList
        threads={HANDED}
        onSelect={onSelect}
        onChanged={onChanged}
        emptyLabel="Nothing here."
        {...props}
      />
    </I18nProvider>,
  );
}

/** Advance fake time and flush the promises the timer released, inside `act`.
 *  Fake timers (not sleeps) are what let the debounce be asserted at a NUMBER
 *  instead of "eventually". */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function box(): HTMLInputElement {
  return screen.getByRole("searchbox") as HTMLInputElement;
}

async function type(value: string) {
  await act(async () => {
    fireEvent.change(box(), { target: { value } });
  });
}

/** The rendered rows, read off the per-row delete button's accessible name —
 *  one per row, exact, and unlike a text query it cannot accidentally match an
 *  ancestor. */
function rows(): string[] {
  return screen
    .queryAllByRole("button", { name: /^Delete .+/ })
    .map((b) => (b.getAttribute("aria-label") ?? "").replace(/^Delete /, ""));
}

function status(): string {
  return screen.getByRole("status").textContent ?? "";
}

/** A promise this test resolves by hand — for asserting what happens BETWEEN
 *  the request leaving and the answer arriving, and for landing two answers
 *  out of order on purpose. */
function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  vi.useFakeTimers();
  onSelect.mockClear();
  onChanged.mockClear();
  vi.mocked(listConversations).mockReset();
  vi.mocked(listConversations).mockResolvedValue(FOUND);
  vi.mocked(deleteConversation).mockClear();
  vi.mocked(renameConversation).mockClear();
  // Every assertion below names an English string, so pin the dictionary the
  // provider will detect rather than inheriting the machine's browser locale.
  localStorage.setItem("platform-locale", "en");
});

afterEach(() => {
  vi.useRealTimers();
});

// ── the controlled list is still controlled ───────────────────────────────────

describe("with an empty box, nothing about the old behaviour changes", () => {
  it("renders the threads it was handed and asks the server nothing at all", async () => {
    mount();
    await advance(5_000);
    expect(rows()).toEqual(["Roof insulation", "Airtightness plan"]);
    // The 2026-08-24 refactor made this a pure view. An idle search box must
    // not quietly turn it back into a self-fetching one.
    expect(listConversations).not.toHaveBeenCalled();
  });

  it("shows the group's own empty label when the group is empty", async () => {
    mount({ threads: [] });
    await advance(5_000);
    expect(screen.getByText("Nothing here.")).toBeTruthy();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("renders no box inside a project's nested list, so the sidebar gets exactly one", () => {
    // `dense` is ProjectSidebar's marker for "nested in a project group", and
    // `q=` has no project_id parameter — a per-project box would be a lie. This
    // is also what keeps five ConversationLists from rendering five boxes.
    mount({ dense: true });
    expect(screen.queryByRole("searchbox")).toBeNull();
  });

  it("renders the box for the top-level list", () => {
    mount();
    expect(screen.queryByRole("searchbox")).not.toBeNull();
  });

  it("can be forced off explicitly, without going through `dense`", () => {
    mount({ searchable: false });
    expect(screen.queryByRole("searchbox")).toBeNull();
  });
});

// ── the request ───────────────────────────────────────────────────────────────

describe("typing asks the endpoint that was already there", () => {
  it("sends q after the debounce and not one millisecond before", async () => {
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS - 1);
    expect(listConversations).not.toHaveBeenCalled();
    await advance(1);
    expect(listConversations).toHaveBeenCalledTimes(1);
    expect(listConversations).toHaveBeenCalledWith(SEARCH_LIMIT, "vent");
  });

  it("collapses a typing burst into ONE request carrying the final text", async () => {
    // The backend is one uvicorn worker on a 4 vCPU VPS that also serves /ask,
    // and search_conversations runs behind the same global SQLite lock a turn
    // needs to persist itself. Five keystrokes must not be five queries.
    mount();
    for (const s of ["v", "ve", "ven", "vent", "venti"]) {
      await type(s);
      await advance(50);
    }
    expect(listConversations).not.toHaveBeenCalled();
    await advance(SEARCH_DEBOUNCE_MS);
    expect(listConversations).toHaveBeenCalledTimes(1);
    expect(listConversations).toHaveBeenCalledWith(SEARCH_LIMIT, "venti");
  });

  it("asks for more rows than the sidebar loads, because that is the point", () => {
    // 271 of 371 threads are unreachable precisely BECAUSE the loader stops at
    // 100. A search capped at 100 too would leave them exactly as unreachable.
    expect(SEARCH_LIMIT).toBeGreaterThan(100);
  });

  it("treats a whitespace-only query as no query", async () => {
    mount();
    await type("   ");
    await advance(5_000);
    expect(listConversations).not.toHaveBeenCalled();
    expect(rows()).toEqual(["Roof insulation", "Airtightness plan"]);
  });
});

// ── the results ───────────────────────────────────────────────────────────────

describe("results replace the list, and say what they are", () => {
  it("renders what the server returned, not the group it was handed", async () => {
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(rows()).toEqual(["Ventilation losses", "Ventilation unit swap"]);
    expect(rows()).not.toContain("Roof insulation");
  });

  it("says the count, and that the search was account-wide", async () => {
    // The box sits under the "Loose conversations" heading but its results are
    // not limited to loose threads (FOUND's second row carries a project_id).
    // The line has to admit that, or the heading above it is a lie.
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(status()).toBe("2 matches — searched across all your conversations.");
  });

  it("says 'searching', not 'no matches', while the answer is still in flight", async () => {
    // `results === null` and `results === []` are different facts. Rendering the
    // second while the first is true is how a working search comes to look
    // broken, and it is the failure mode a debounce makes most likely.
    const d = deferred<ConversationSummary[]>();
    vi.mocked(listConversations).mockReturnValue(d.promise);
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(status()).toBe("Searching…");
    expect(rows()).toEqual([]);
    await act(async () => {
      d.resolve([FOUND[0]]);
      await d.promise;
    });
    expect(status()).toBe("1 match — searched across all your conversations.");
  });

  it("an empty result set says so and names the query, instead of looking broken", async () => {
    vi.mocked(listConversations).mockResolvedValue([]);
    mount();
    await type("ψ");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(status()).toBe("No conversation title contains “ψ”.");
    expect(rows()).toEqual([]);
  });

  it("does not ALSO show the group's empty label when a search finds nothing", async () => {
    // The group's own empty state belongs to the group, not to a search that
    // found nothing: "Nothing here." blames the wrong thing and contradicts the
    // status line right above it.
    //
    // This mounts with an EMPTY group on purpose. The first version of this
    // assertion lived in the test above, which mounts two threads — so
    // `threads.length === 0` was false, the label could not have rendered
    // whatever the code did, and the assertion passed against the mutant that
    // removes the `!searching` guard. Measured: mutant M8 scored 0 failures.
    vi.mocked(listConversations).mockResolvedValue([]);
    mount({ threads: [] });
    expect(screen.getByText("Nothing here.")).toBeTruthy();
    await type("ψ");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(status()).toBe("No conversation title contains “ψ”.");
    expect(screen.queryByText("Nothing here.")).toBeNull();
  });

  it("does not show the group's empty label while a search is still in flight", async () => {
    const d = deferred<ConversationSummary[]>();
    vi.mocked(listConversations).mockReturnValue(d.promise);
    mount({ threads: [] });
    await type("ψ");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(status()).toBe("Searching…");
    expect(screen.queryByText("Nothing here.")).toBeNull();
    await act(async () => {
      d.resolve([]);
      await d.promise;
    });
  });

  it("a failed search says so rather than showing a stale list", async () => {
    vi.mocked(listConversations).mockRejectedValue(new Error("500"));
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(status()).toBe("The search failed. Showing nothing rather than a stale list.");
    expect(rows()).toEqual([]);
  });

  it("opens the thread you click in the results", async () => {
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    // `^` anchors to the row button; the delete button's name starts "Delete ".
    fireEvent.click(screen.getByRole("button", { name: /^Ventilation unit swap/ }));
    // CORRECTED: this asserted `onSelect("f2")` alone, over a fixture whose row
    // carries `project_id: "p1"` — so it pinned the defect a reviewer measured.
    //
    // `GET /conversations?q=` is account-wide, so a result in the loose list is
    // routinely a PROJECT thread, and the parent cannot tell from the list it is
    // rendering. Opening one without its project left `file` and
    // `activeProjectId` untouched, and `_grounding`'s precedence
    // (`file_ids > file_id > the conversation's project files`) then
    // recalculated the CURRENTLY OPEN workbook inside that thread and cited it.
    // The row already knew; it just was not saying.
    expect(onSelect).toHaveBeenCalledWith("f2", "p1");
  });

  it("a slow earlier answer cannot overwrite a newer one", async () => {
    // The debounce cancels PENDING queries; it does nothing about one already
    // on the wire. Without the sequence guard, "a" landing after "ab" repaints
    // the list with results for a query the box no longer holds — and the box
    // being the only thing on screen, the reader has no way to tell.
    const slow = deferred<ConversationSummary[]>();
    const fast = deferred<ConversationSummary[]>();
    vi.mocked(listConversations)
      .mockReturnValueOnce(slow.promise)
      .mockReturnValueOnce(fast.promise);

    mount();
    await type("a");
    await advance(SEARCH_DEBOUNCE_MS);
    await type("ab");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(listConversations).toHaveBeenCalledTimes(2);

    await act(async () => {
      fast.resolve([thread("newer", "Answer for ab")]);
      await fast.promise;
    });
    await act(async () => {
      slow.resolve([thread("older", "Answer for a")]);
      await slow.promise;
    });

    expect(rows()).toEqual(["Answer for ab"]);
  });
});

// ── clearing ──────────────────────────────────────────────────────────────────

describe("clearing the box gives back the plain list", () => {
  it("restores the handed threads, and does not ask the server again", async () => {
    // A box that blanks the sidebar when you clear it is worse than no box.
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(rows()).toEqual(["Ventilation losses", "Ventilation unit swap"]);

    await type("");
    await advance(5_000);
    expect(rows()).toEqual(["Roof insulation", "Airtightness plan"]);
    expect(screen.queryByRole("status")).toBeNull();
    expect(listConversations).toHaveBeenCalledTimes(1);
  });

  it("the × clears it", async () => {
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    fireEvent.click(screen.getByRole("button", { name: "Clear the search" }));
    await advance(5_000);
    expect(box().value).toBe("");
    expect(rows()).toEqual(["Roof insulation", "Airtightness plan"]);
  });

  it("Escape clears it", async () => {
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    await act(async () => {
      fireEvent.keyDown(box(), { key: "Escape" });
    });
    await advance(5_000);
    expect(box().value).toBe("");
    expect(rows()).toEqual(["Roof insulation", "Airtightness plan"]);
  });

  it("an answer that arrives after the box is cleared does not repaint the list", async () => {
    const d = deferred<ConversationSummary[]>();
    vi.mocked(listConversations).mockReturnValue(d.promise);
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    await type("");
    await act(async () => {
      d.resolve(FOUND);
      await d.promise;
    });
    expect(rows()).toEqual(["Roof insulation", "Airtightness plan"]);
  });
});

// ── rename / delete inside a result set ───────────────────────────────────────

describe("editing a row while searching", () => {
  it("re-runs the query after a delete, because the parent cannot refresh results", async () => {
    // `threads` belongs to the parent; `results` does not. Firing only
    // `onChanged` would leave the deleted row on screen until the box is
    // retyped — the parent would refetch a list nobody is currently looking at.
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(listConversations).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Delete Ventilation losses" }));
    await act(async () => {
      // The dialog's own confirm button — exact name, so it cannot match a
      // row's "Delete {title}".
      fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    });
    await advance(SEARCH_DEBOUNCE_MS);
    await advance(SEARCH_DEBOUNCE_MS);

    expect(deleteConversation).toHaveBeenCalledWith("f1");
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(listConversations).toHaveBeenCalledTimes(2);
    expect(listConversations).toHaveBeenLastCalledWith(SEARCH_LIMIT, "vent");
  });

  it("re-runs the query after a rename", async () => {
    mount();
    await type("vent");
    await advance(SEARCH_DEBOUNCE_MS);

    fireEvent.doubleClick(screen.getByRole("button", { name: /^Ventilation losses/ }));
    const input = screen.getByLabelText("New title");
    await act(async () => {
      fireEvent.change(input, { target: { value: "Ventilation, revisited" } });
      fireEvent.keyDown(input, { key: "Enter" });
    });
    await advance(SEARCH_DEBOUNCE_MS);
    await advance(SEARCH_DEBOUNCE_MS);

    expect(renameConversation).toHaveBeenCalledWith("f1", "Ventilation, revisited");
    expect(listConversations).toHaveBeenCalledTimes(2);
  });
});

// ── the one that matters: literal text, keystroke to query string ─────────────

describe("what the user typed is what gets searched for", () => {
  // U2 made `%`, `_` and `\` literal on the SERVER (`_like_contains` doubles the
  // backslash first, then escapes % and _, and the SQL declares ESCAPE '\').
  // These assert the client does not undo it — by quoting, stripping, or
  // pattern-ifying on the way out.
  it.each([
    ["100%", "a percent sign in a real question about heating load"],
    ["%", "the LIKE wildcard, which used to return every thread"],
    ["snake_case", "an underscore, which used to match any character"],
    ["_", "the single-character wildcard, alone"],
    ["back\\slash", "a backslash, now the escape character"],
    ["ψ", "a non-ASCII letter this product's users type constantly"],
    ["50% + ψ_max", "all three at once"],
  ])("passes %j through untouched (%s)", async (typed) => {
    mount();
    await type(typed);
    await advance(SEARCH_DEBOUNCE_MS);
    expect(listConversations).toHaveBeenCalledWith(SEARCH_LIMIT, typed);
  });

  it("trims the edges but never the middle", async () => {
    mount();
    await type("  100% load  ");
    await advance(SEARCH_DEBOUNCE_MS);
    expect(listConversations).toHaveBeenCalledWith(SEARCH_LIMIT, "100% load");
  });
});

// ── the URL: the other half of the same path ──────────────────────────────────

describe("listConversations builds the query string U2 expects", () => {
  let realList: typeof import("@/lib/api").listConversations;
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    // The REAL implementation — the module mock at the top of this file replaces
    // it for the component tests, and the URL is exactly what that mock hides.
    ({ listConversations: realList } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api"));
    fetchMock = vi.fn(async () => new Response("[]", {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function url(): string {
    return String(fetchMock.mock.calls[0][0]);
  }

  it("omits q entirely with no query — the plain list request is byte-identical to before", async () => {
    await realList(100);
    // ProjectSidebar calls exactly this. The whole point of the U3 edit is that
    // it did not change.
    expect(url()).toBe("http://127.0.0.1:8011/conversations?sort=updated&limit=100");
  });

  it("omits q for a whitespace-only query", async () => {
    await realList(100, "   ");
    expect(url()).not.toContain("q=");
  });

  it("percent-encodes % for TRANSPORT only, so one percent sign arrives", async () => {
    await realList(200, "100%");
    expect(url()).toBe("http://127.0.0.1:8011/conversations?sort=updated&limit=200&q=100%25");
    // The decoded value is what FastAPI hands `search_conversations`. If this
    // were "100%%" or "100" the server's literal match would be searching for
    // something the user never typed.
    expect(new URL(url()).searchParams.get("q")).toBe("100%");
  });

  it.each([
    ["%", "%"],
    ["_", "_"],
    ["snake_case", "snake_case"],
    ["back\\slash", "back\\slash"],
    ["100% of the heating load", "100% of the heating load"],
    ["ψ_max", "ψ_max"],
  ])("round-trips %j to %j on the wire", async (typed, decoded) => {
    await realList(200, typed);
    expect(new URL(url()).searchParams.get("q")).toBe(decoded);
  });

  it("does not escape the LIKE metacharacters itself — that is the server's job, once", async () => {
    // Escaping here as well would double it: `_like_contains` would then see a
    // backslash the user never typed and escape THAT, and the search would look
    // for a string no title contains. One escape, in one place, is the contract.
    await realList(200, "100%");
    expect(url()).not.toContain("%5C"); // no backslash added
    expect(url()).not.toContain("%25%25"); // not doubled
  });
});

// ── the dictionaries ──────────────────────────────────────────────────────────

describe("every string the box can render is in both dictionaries", () => {
  // Iterated off SEARCH_KEYS, exported by the component, for the same reason
  // PhaseStrip exports STAGE_KEYS: a list hand-copied here would pass on the day
  // a ninth key lands and say nothing about it.
  it.each(LOCALES.flatMap((locale) => SEARCH_KEYS.map((key) => [locale, key] as const)))(
    "%s carries %s", (locale, key) => {
      expect(DICTIONARIES[locale][key]).toBeTruthy();
      // `translate` falls back locale → en → the key, so a key present in `en`
      // and missing from `es` still renders — in the wrong language, silently.
      // Reading the dictionary directly is what catches that.
      expect(translate(locale, key)).not.toBe(key);
    },
  );

  it.each(SEARCH_KEYS)("%s really is translated, not copied", (key) => {
    expect(translate("es", key)).not.toBe(translate("en", key));
  });

  it("keeps the interpolation slots each string promises", () => {
    for (const locale of LOCALES) {
      expect(translate(locale, "sidebar.searchNone", { q: "100%" })).toContain("100%");
      expect(translate(locale, "sidebar.searchMany", { n: 7 })).toContain("7");
      // A stray {q}/{n} left unfilled would render the brace to the user.
      expect(translate(locale, "sidebar.searchNone", { q: "x" })).not.toContain("{");
      expect(translate(locale, "sidebar.searchMany", { n: 1 })).not.toContain("{");
    }
  });

  it("renders the Spanish strings under the es dictionary", async () => {
    localStorage.setItem("platform-locale", "es");
    vi.mocked(listConversations).mockResolvedValue([]);
    mount();
    const input = screen.getByLabelText("Buscar conversaciones por título") as HTMLInputElement;
    // Shortened in F4: the field is 240px in the desktop sidebar and its text is
    // now 16px (the floor below which iOS Safari zooms on focus), so the long
    // form was clipped mid-word. The accessible name — the half that matters,
    // and the one this test looks the field up by — is unchanged and still says
    // what the field searches.
    expect(input.placeholder).toBe("Buscar…");
    await act(async () => {
      fireEvent.change(input, { target: { value: "100%" } });
    });
    await advance(SEARCH_DEBOUNCE_MS);
    expect(status()).toBe("Ningún título de conversación contiene «100%».");
  });
});
