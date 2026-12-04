import { defineConfig } from "vitest/config";
import { fileURLToPath } from "node:url";

export default defineConfig({
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    // Playwright owns tests/ — vitest must never pick those up.
    exclude: ["tests/**", "node_modules/**"],
    coverage: {
      provider: "v8",
      // ALL OF `src/`, and the previous list is why this line has a paragraph.
      //
      // It named five files — `narrate.ts`, `citation-parse.tsx`, `replay.ts`,
      // `turn-model.ts` and `Conversation.tsx` — the unit under change when
      // coverage was first switched on. As a standing configuration that is a
      // curated denominator, and the config's own comment had already written
      // the rule it was breaking: "a coverage figure is a statement about a
      // denominator; leaving the subject of the change out of it makes the
      // figure true and the impression false."
      //
      // Measured 2026-09-09, both ways, same test run:
      //
      //     the five files      94.32 % of 282 lines
      //     all of src/         61.19 % of 2,518 lines
      //
      // 282 lines is 11 % of the client. The first number is not wrong; it is
      // an answer to a question nobody is asking any more.
      include: ["src/**/*.{ts,tsx}"],
      exclude: [
        // The tests themselves. A suite that counts its own lines reports the
        // coverage of its assertions, which is always high and means nothing.
        "src/**/*.test.{ts,tsx}",
        // Type-only modules compile to nothing, so v8 sees zero executable
        // lines and every one of them lands as an unreachable 0 %.
        "src/lib/types.ts",
      ],
      // `skipFull: false` at THIS level is inert — measured 2026-08-29: with all
      // four modules at 100% the text table printed nothing at all, not even the
      // "All files" row, so the coverage claim was unreadable from the command
      // that makes it. istanbul-reports takes skipFull as a REPORTER option, so
      // it has to be passed in the tuple form below.
      reporter: [["text", { skipFull: false }], ["text-summary", {}]],
    },
  },
});
