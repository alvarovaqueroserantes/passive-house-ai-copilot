/**
 * ESLint 9, flat config (F5.10).
 *
 * WHY THERE IS ONE AT ALL, when this repository deliberately prefers source-scan
 * TESTS to lint rules. Both `format-discipline.test.ts` and
 * `i18n-coverage.test.ts` open with that argument and it stands: the defects
 * they catch — a number formatted in the browser's locale, a string that renders
 * perfectly in the wrong language — are calls that WORK, and no general-purpose
 * linter has a rule for "asks the wrong question".
 *
 * This covers the other class, and the reason it is needed was already written
 * into the source: FOUR `eslint-disable` comments (`app/page.tsx:329`,
 * `Conversation.tsx:256` and `:595`, `conversation/use-live-edge.ts:95`), each
 * suppressing `react-hooks/exhaustive-deps` for a linter that did not run.
 * A disable comment for a rule nobody enforces is worse than no comment: it
 * states that a hazard was considered and handled, and nothing checked.
 *
 * `next lint` is NOT the entry point. Next 16 removed it — measured on this
 * tree, `npx next lint --file X` answers "unknown option '--file'" — so the
 * gate calls `eslint` directly and `package.json` has a `lint` script.
 *
 * The two shared configs are imported as flat arrays rather than through
 * `FlatCompat`: see the note on the imports below.
 *
 * WARNINGS ARE NOT ERRORS HERE, and `--max-warnings` is not set. The gate's job
 * is to keep the four suppressions honest and to catch the mechanical mistakes
 * (an unused import, a hook called conditionally); ratcheting a whole existing
 * codebase to zero warnings in the same change that introduces the linter is how
 * a lint step becomes something people pass with `--no-verify`.
 */
// Imported DIRECTLY, not through `FlatCompat`. `eslint-config-next@16` exports a
// native flat-config array from both subpaths; running it through the eslintrc
// bridge instead fails at load with "Converting circular structure to JSON"
// (measured on this tree — the compat layer JSON-stringifies the config to
// validate it, and the react plugin is self-referential).
import nextCoreWebVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";

export default [
  {
    // Build output, dependencies and Playwright's report — none of it authored
    // here, all of it large enough to make a run unreadable.
    ignores: [
      ".next/**",
      "node_modules/**",
      "playwright-report/**",
      "test-results/**",
      "next-env.d.ts",
    ],
  },
  ...nextCoreWebVitals,
  ...nextTypescript,
  {
    rules: {
      // `unknown` is this codebase's deliberate type for anything that arrived
      // from `JSON.parse` of a network stream — `ToolResultEvent.card`,
      // `data`, `usage` — and `ToolResultView.tsx` records the argument in its
      // own docstring: typing them narrower would make the runtime guards look
      // like dead code and a test for the malformed case unwritable without a
      // lie-cast. `any` is still an error; that is the rule that matters.
      "@typescript-eslint/no-explicit-any": "error",
      // An unused variable is a real finding, but a leading underscore is this
      // codebase's existing way of saying "declared to be checked, not used" —
      // `const _exhaustive: readonly CardKind[] = ALL_CARD_KINDS` is a
      // COMPILE-TIME assertion whose whole point is that nothing reads it.
      "@typescript-eslint/no-unused-vars": [
        "error",
        {
          argsIgnorePattern: "^_",
          varsIgnorePattern: "^_",
          caughtErrorsIgnorePattern: "^_",
        },
      ],

      // ── the React Compiler rules: WARN, and each one for a stated reason ────
      //
      // `eslint-plugin-react-hooks` v6 ships the compiler's own analyses as
      // ERRORS. The compiler is not enabled on this app, and on this tree the
      // four below fire 28 times across nineteen files — on the patterns the
      // codebase is BUILT from, several of which its own comments record as
      // required. Shipping them as errors would mean either a permanently red
      // gate or twenty-eight suppression comments, and a suppression comment is
      // a claim that somebody considered the hazard. Warnings keep them visible
      // and reviewable without either.
      //
      // `set-state-in-effect` (18 sites). The largest group is deliberate and
      // documented: `i18n.tsx`'s locale and `page.tsx`'s theme are hydrated from
      // `localStorage` IN AN EFFECT and never in a `useState` initialiser,
      // because the server has neither — `Conversation.tsx` states the rule and
      // `page.tsx` records the live hydration mismatch that taught it. The rest
      // is `await` then `setState`, which is what a data fetch is.
      "react-hooks/set-state-in-effect": "warn",
      // `refs` (8 sites). Reading a ref during render is a real hazard; here it
      // is a resize observer's element and a drag counter, plus a test harness
      // that reads one on purpose to assert about it.
      "react-hooks/refs": "warn",
      // `static-components` (1 site). `ToolResultView`'s `const View =
      // cardView(card)` is the registry dispatch this whole surface is built on
      // — a lookup in a frozen module-level map, so the identity is stable per
      // card. The rule cannot see that; rewriting the dispatch to satisfy it
      // would be worse code.
      "react-hooks/static-components": "warn",
      // `preserve-manual-memoization` (1 site). The compiler saying it could not
      // keep an existing `useMemo` — advice for enabling the compiler, not a
      // defect in code that does not use it.
      "react-hooks/preserve-manual-memoization": "warn",
    },
  },
  {
    // Tests read the filesystem, mount whole shells and reach for globals the
    // app never touches. `require`-style imports and `any` in a fixture are not
    // the same defect they are in `src/`.
    files: ["**/*.test.{ts,tsx}", "tests/**/*.ts"],
    rules: {
      "@typescript-eslint/no-explicit-any": "off",
    },
  },
];
