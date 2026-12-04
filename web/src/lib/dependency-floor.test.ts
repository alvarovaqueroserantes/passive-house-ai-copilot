/**
 * Security floors for the dependencies that ship to a browser.
 *
 * WHY A TEST AND NOT A DEPENDABOT RULE. `package.json` carries a caret range,
 * so the version that actually ships is whatever `package-lock.json` resolved —
 * and a lockfile is the one file nobody reads. On 2026-09-07 the lock held Next
 * 16.3.1 while 16.3.3 carried the fix for an unauthenticated RCE in a route
 * that exists by default. `npm audit --omit=dev` reported **0 vulnerabilities**
 * the whole time, and `tsc`, `next build` and 916 unit tests were green: every
 * gate this repository has was looking somewhere else.
 *
 * WHY IT READS THE LOCK AND NOT `package.json`. `"next": "^16.3.4"` is a
 * request; the lock is the answer. A floor asserted against the range would
 * pass while the installed tree sat below it — which is the same class of
 * defect as a check that cannot reach the code it guards.
 *
 * HOW TO RAISE A FLOOR: bump the constant, name the advisory, and say what an
 * attacker gets below it. Never lower one. A floor with no advisory behind it
 * is a preference, and preferences belong in `package.json`.
 *
 * House style: plain vitest matchers, no jest-dom.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { describe, expect, it } from "vitest";

const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const LOCK = path.join(WEB_ROOT, "package-lock.json");

interface Floor {
  /** The npm name, as it appears under `packages` in the lockfile. */
  readonly pkg: string;
  /** [major, minor, patch] — the first version that is not exposed. */
  readonly floor: readonly [number, number, number];
  /** What an attacker gets below the floor. Quoted in the failure. */
  readonly why: string;
}

/**
 * Runtime dependencies whose version is a security fact.
 *
 * Not a list of everything — a list of the things an advisory has already been
 * written about. `npm audit` covers the general case and found nothing here;
 * these are the ones where it is worth being unable to regress.
 */
const FLOORS: readonly Floor[] = [
  {
    pkg: "next",
    floor: [16, 3, 3],
    why:
      "GHSA-2xp9-vwfh-vxw4 (Critical, CVSS 9.5): unauthenticated remote code " +
      "execution in the Image Optimization API when it processes an AVIF file, " +
      "through libheif inside sharp. The route exists by default — this app " +
      "imports no next/image, but that removes the callers, not the endpoint — " +
      "and sharp is in the lock. 16.3.3 disables AVIF optimization; 16.3.4 " +
      "re-enables it on a fixed libheif.",
  },
];

/** The `packages` map keys direct dependencies as `node_modules/<name>`. */
function resolvedVersion(lock: string, pkg: string): string {
  const parsed = JSON.parse(lock) as {
    packages?: Record<string, { version?: string }>;
  };
  const entry = parsed.packages?.[`node_modules/${pkg}`];
  if (!entry?.version) {
    throw new Error(
      `package-lock.json has no resolved version for "${pkg}". Either the ` +
        `dependency was removed — in which case delete its floor — or the ` +
        `lockfile format moved, in which case this guard now checks nothing.`,
    );
  }
  return entry.version;
}

function parse(version: string): [number, number, number] {
  const m = /^(\d+)\.(\d+)\.(\d+)/.exec(version);
  if (!m) throw new Error(`cannot read a version out of "${version}"`);
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

/** Lexicographic on [major, minor, patch]. */
function below(version: readonly number[], floor: readonly number[]): boolean {
  for (let i = 0; i < 3; i += 1) {
    if (version[i] !== floor[i]) return version[i] < floor[i];
  }
  return false;
}

describe("dependency security floors", () => {
  const lock = readFileSync(LOCK, "utf8");

  it("the lockfile is readable and holds a packages map", () => {
    // A guard that cannot reach what it guards is indistinguishable from one
    // that passes, so assert the input exists before believing any result.
    const parsed = JSON.parse(lock) as { packages?: Record<string, unknown> };
    expect(Object.keys(parsed.packages ?? {}).length).toBeGreaterThan(100);
  });

  it.each(FLOORS)("$pkg is at or above its floor", ({ pkg, floor, why }) => {
    const resolved = resolvedVersion(lock, pkg);
    const version = parse(resolved);
    expect(
      below(version, floor),
      `package-lock.json resolves ${pkg}@${resolved}, below the floor ` +
        `${floor.join(".")}.\n\n${why}\n\n` +
        `Fix with \`npm install ${pkg}@^${floor.join(".")}\` and commit the lockfile.`,
    ).toBe(false);
  });
});

/**
 * Dependencies with no importer (F5.6, measured 2026-09-08).
 *
 * Six shipped in `package.json` and nothing under `src/` imported any of them:
 * three Radix primitives, `d3-color`, `d3-shape` and its types. `d3-shape` is
 * the instructive one — `d3-sankey` DOES need it, and resolves its own nested
 * `d3-shape@1.3.7`, so the root `^3.2.0` was a second copy that nothing used.
 * `d3-color` is still in the tree as a transitive of `d3-interpolate` and
 * `d3-transition`; what is gone is the direct dependency claiming we use it.
 *
 * The list is asserted rather than the count, so re-adding one deliberately is
 * an edit here and re-adding one by accident is a failure.
 */
describe("no dependency without an importer", () => {
  const REMOVED = [
    "@radix-ui/react-popover",
    "@radix-ui/react-scroll-area",
    "@radix-ui/react-tabs",
    "d3-color",
    "d3-shape",
  ];

  it("stays removed from package.json", () => {
    const pkg = JSON.parse(readFileSync(path.join(WEB_ROOT, "package.json"), "utf8"));
    const declared = { ...pkg.dependencies, ...pkg.devDependencies };
    const back = REMOVED.filter((name) => name in declared);
    expect(back, "add an importer or leave it out").toEqual([]);
    expect("@types/d3-shape" in declared).toBe(false);
  });

  it("d3-sankey still has the d3-shape IT needs", () => {
    // ANTI-VACUITY, and the reason the removal was safe: the Sankey diagram is a
    // live view. If this stops resolving, the removal took something real.
    const lock = JSON.parse(readFileSync(LOCK, "utf8"));
    const nested = Object.keys(lock.packages ?? {}).filter((k) =>
      k.includes("d3-sankey/node_modules/d3-shape"),
    );
    expect(nested.length).toBeGreaterThan(0);
  });

  it("declares the Node floor it is actually built on", () => {
    // The lockfile, CI and this developer all run 22. An unstated floor is a
    // floor nobody checks, and `next build` does not fail politely below it.
    const pkg = JSON.parse(readFileSync(path.join(WEB_ROOT, "package.json"), "utf8"));
    expect(pkg.engines?.node).toBe(">=22");
  });
});
