/**
 * Following a streaming answer.
 *
 * jsdom implements no layout, so it cannot scroll — the setup file stubs
 * `scrollTo` and says so. What is testable here is the only part with a RULE:
 * whether the hook chose to follow. Every assertion below is about that
 * decision, never about a pixel.
 *
 * House style: `fireEvent` and plain vitest matchers, no jest-dom.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render } from "@testing-library/react";
import { isAtLiveEdge, useLiveEdge } from "./use-live-edge";

describe("isAtLiveEdge — a threshold, not an equality", () => {
  it("is true at the exact bottom", () => {
    expect(isAtLiveEdge({ scrollTop: 900, clientHeight: 100, scrollHeight: 1000 })).toBe(true);
  });

  it("is true a few pixels short of it", () => {
    // `scrollTop + clientHeight` never lands exactly on `scrollHeight`:
    // sub-pixel layout, a fractional device pixel ratio and the last line's
    // leading all leave a remainder. An equality test would read "not at the
    // bottom" for a reader looking straight at it.
    expect(isAtLiveEdge({ scrollTop: 880, clientHeight: 100, scrollHeight: 1000 })).toBe(true);
  });

  it("is false once the reader has genuinely scrolled away", () => {
    expect(isAtLiveEdge({ scrollTop: 400, clientHeight: 100, scrollHeight: 1000 })).toBe(false);
  });

  it("is true when there is nothing to scroll", () => {
    // A short thread is always at its own end.
    expect(isAtLiveEdge({ scrollTop: 0, clientHeight: 500, scrollHeight: 500 })).toBe(true);
  });
});

// ── the decision ─────────────────────────────────────────────────────────────

/** A scroller whose geometry the test controls, because jsdom's is all zeros. */
function Harness({ deps }: { deps: unknown[] }) {
  const edge = useLiveEdge(deps);
  return (
    <div ref={edge.ref} data-testid="scroller">
      <button onClick={edge.jumpToEdge}>jump</button>
      <output data-testid="at-edge">{String(edge.atEdge)}</output>
    </div>
  );
}

function geometry(el: HTMLElement, g: { scrollTop: number; clientHeight: number; scrollHeight: number }) {
  Object.defineProperty(el, "scrollTop", { value: g.scrollTop, configurable: true, writable: true });
  Object.defineProperty(el, "clientHeight", { value: g.clientHeight, configurable: true });
  Object.defineProperty(el, "scrollHeight", { value: g.scrollHeight, configurable: true });
}

describe("useLiveEdge", () => {
  let scrollTo: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    scrollTo = vi.fn();
    Element.prototype.scrollTo = scrollTo as unknown as Element["scrollTo"];
  });

  it("follows new content while the reader is at the edge", () => {
    const { rerender, getByTestId } = render(<Harness deps={[1]} />);
    geometry(getByTestId("scroller"), { scrollTop: 900, clientHeight: 100, scrollHeight: 1000 });
    scrollTo.mockClear();
    rerender(<Harness deps={[2]} />);
    expect(scrollTo).toHaveBeenCalled();
  });

  it("STOPS following the moment the reader scrolls away", () => {
    // The whole point. Scrolling up is the reader saying they are reading
    // something else; nothing may move them again until they ask.
    const { rerender, getByTestId } = render(<Harness deps={[1]} />);
    const el = getByTestId("scroller");
    geometry(el, { scrollTop: 100, clientHeight: 100, scrollHeight: 1000 });
    act(() => {
      fireEvent.scroll(el);
    });
    expect(getByTestId("at-edge").textContent).toBe("false");

    scrollTo.mockClear();
    rerender(<Harness deps={[2]} />);
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it("resumes following after the reader asks to go back", () => {
    const { rerender, getByTestId, getByText } = render(<Harness deps={[1]} />);
    const el = getByTestId("scroller");
    geometry(el, { scrollTop: 100, clientHeight: 100, scrollHeight: 1000 });
    act(() => {
      fireEvent.scroll(el);
    });
    act(() => {
      fireEvent.click(getByText("jump"));
    });
    expect(getByTestId("at-edge").textContent).toBe("true");

    scrollTo.mockClear();
    rerender(<Harness deps={[2]} />);
    expect(scrollTo).toHaveBeenCalled();
  });

  it("follows with `auto`, never `smooth`", () => {
    // A smooth scroll re-triggered every few frames by a token stream never
    // arrives, and the thread visibly lags the text it is following.
    const { rerender, getByTestId } = render(<Harness deps={[1]} />);
    geometry(getByTestId("scroller"), { scrollTop: 900, clientHeight: 100, scrollHeight: 1000 });
    scrollTo.mockClear();
    rerender(<Harness deps={[2]} />);
    expect(scrollTo.mock.calls[0][0]).toMatchObject({ behavior: "auto" });
  });

  it("goes back smoothly, because that one IS a deliberate journey", () => {
    const { getByText } = render(<Harness deps={[1]} />);
    scrollTo.mockClear();
    act(() => {
      fireEvent.click(getByText("jump"));
    });
    expect(scrollTo.mock.calls[0][0]).toMatchObject({ behavior: "smooth" });
  });
});
