/**
 * Without this, @testing-library/react never unmounts between tests: its
 * auto-cleanup only registers when a global `afterEach` exists, which vitest
 * only provides under `globals: true`. The symptom is not an error — it is
 * `getByText` finding the same chip from three tests ago.
 */
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";

afterEach(cleanup);

/**
 * jsdom implements no `ResizeObserver`, and `cmdk` (the command palette)
 * constructs one on mount. Without this the palette throws
 * `ReferenceError: ResizeObserver is not defined` before rendering a single row.
 *
 * A no-op stub is the right shape here, not a working implementation: nothing
 * under test asserts on a resize, and a fake that never fires its callback
 * cannot make a layout assertion pass that would fail in a browser. Real
 * resize behaviour belongs to the Playwright suite, which runs a real one.
 */
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

/**
 * Same story: jsdom defines no `Element.prototype.scrollIntoView`, and `cmdk`
 * calls it to keep the selected row in view as the arrow keys move. Scrolling
 * is not something jsdom can meaningfully do, so a no-op is the honest stub.
 */
if (typeof Element !== "undefined" && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = function scrollIntoView() {};
}

/**
 * And `Element.prototype.scrollTo`, for the same reason and with the same
 * caveat: jsdom implements no layout, so it cannot scroll and a no-op is the
 * honest stub. `use-live-edge` calls it to follow a streaming answer.
 *
 * What this stub CANNOT tell you is whether the thread actually moved — that
 * is Playwright's job, on a real engine. What a test CAN assert against it is
 * the DECISION: whether the hook chose to follow, which is the only part that
 * has a rule.
 */
if (typeof Element !== "undefined" && !Element.prototype.scrollTo) {
  Element.prototype.scrollTo = function scrollTo() {};
}
