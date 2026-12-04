# Handoff — cognitive evolution, phase by phase

This file exists so that **a session that has never seen the conversation which produced this work
can pick it up**. It records, for each phase: what was built, what was verified and with which
measured number, what could **not** be verified on the machine that wrote it, and what remains.

A phase is not "done" because it is deployed. A phase is done when its code is on `dev`, the gates
that the writing machine can run are green *with their numbers recorded here*, and every gate it
could not run is listed below with the exact command and the result it must produce.

## Read this first — current operating contract

The dated PR and gate counts below are historical evidence for their named SHAs, not a claim
about the current `dev` or production image. Check the remote SHA, its CI and deployment run,
and the production posture before making a release claim. The release procedure is in
[deployment.md](deployment.md); the current gate command is in [development.md](development.md).

The canonical licensed-workbook gate has **four** phases: preflight, serial performance,
grouped workbook checks and broad offline checks. Retrieval's 109-query evaluation runs
separately on relevant `dev` changes and on demand. The AKTUELL project workbook is required.
The empty template and Flora workbook are optional: absent files skip only their explicitly
identified `slow` tests. Any unrelated `slow` skip is a gate failure. Thus a green reduced
gate proves less workbook coverage than a green run with all optional files present; record
which files and skips were present for each run. The 25 checked ledger rows below refer to
their dated full-workbook result, not to every later SHA.

`turn.route` has a flag-gated reader of `active_threshold` in
`ai-svc/app/cognition/turn_tasks.py`. It is inert with routing disabled, but it is no
longer accurate to call the threshold unread. Jev shadow observations must not delay
durable turn persistence or completion. Do not turn on `PLATFORM_JEV_ROUTING` from a shadow
agreement count: the labelled cohort and end-to-end comparison in this file remain distinct.

## Historical promotion checkpoint — PR #170 (review snapshot 2026-09-28)

The checkout was pulled from `origin/dev` at `56ad069909c74844c48b774c5ea3479a54abbdc8`; this review
then pushed the TLS-posture fix and status refresh as `4de26f79ef11d7778edb30817530ec595519f330`.
PR #170 promotes `dev` to `main` and remains open,
non-draft and unmerged. Current-head PR CI passed in
run 36352667559: backend **7,393
passed, 38 skipped, 0 failed**; frontend, Rust, image, advisory and secret checks also passed. The
follow-up SHA was deployed to the isolated dev stack in
run 36352663427; the strict public
TLS posture assertion passed. Production remains on `main` SHA
`33155a4e90c81a6c236b7accc4883b1cd93e1a05`; this review did not merge or deploy to it.

The canonical Linux gate, with `PLATFORM_REQUIRE_REAL_WORKBOOKS=1` and the licensed PHPP mount, passed on
exact SHA `56ad069`:

| Phase | Passed | Skipped | Failed | Time |
|---|---:|---:|---:|---:|
| Preflight | 57 | 0 | 0 | 6.89 s |
| Isolated performance guards | 10 | 1 | 0 | 10:30 |
| Grouped workbook/export checks | 12 | 1 | 0 | 6:02 |
| Broad offline suite, two workers | 7,660 | 11 | 0 | 1:13:02 |
| Retrieval evaluation | 9 | 1 | 0 | 39:37 |
| **Total** | **7,748** | **14** | **0** | — |

JUnit reports are in `ai-svc/phpp-graph/build/gate-reports/` in the review checkout (build output is
gitignored). The offline phase emitted 215 non-failing warnings. The 14 skips are recorded in the
JUnit reports: platform-specific Windows cases, tests whose live/fixture precondition is absent, and
the optional Margerita PDF collection skip. `PLATFORM_REQUIRE_REAL_WORKBOOKS=1` was active, so the count
does not hide missing PHPP workbooks. The gate uses `-x` in every phase; no failure was present to
allow the later phase to continue after.

The 109-query CPU retrieval evaluation actually used the reranker and matched the frozen reference:
recall@6 **88/109 = 0.81** (95% CI **0.72–0.87**), MRR **0.645**; the regression tests reported no
fixed, broken or demoted questions. One documented Dutch corpus-coverage miss was excluded from the
scored denominator. This reranked result does not describe dev's memory-limited reranker-off profile.

The follow-up at `4de26f7` changes only the public deployment certificate check and operational
documentation. Its focused deploy-guard suite passed **58/58**, documentation-reference validation
passed (**262 paths, 0 broken**), and its exact-head PR CI and dev deployment passed as recorded above.
The five-phase licensed-workbook gate below is on the immediately preceding application revision
`56ad069`; the follow-up did not change workbook, retrieval, or answer-serving code.

Live host evidence on 2026-09-27, after deploying `4de26f7`:

- The current dev SHA `4de26f7` is deployed. `/api/ready` and `/api/health` return HTTP 200, `ready: true`,
  `blocking: []`; protected sample routes return 302. Health explicitly reports
  `reranker_unavailable` and `backup_offsite_unconfigured`. These are dev-profile degradations, not
  proof of production behavior.
- Following a protected dev route to Google ends at `redirect_uri_mismatch` for
  `https://dev.169.58.239.246.sslip.io/oauth2/callback`. No signed-in workbook acceptance run was
  possible. Production's current `main` host has no health degradations and reaches Google's sign-in
  page, but that does not validate the new code on production.
- The JEV live probe ran on this exact code in a disposable worktree with the credential supplied
  only as the process variable `TYPESAFE_API_KEY`. **3 passed**, ten provider calls, pinned
  `jev-1.13.0`, n=8, agreement **0.75**, unavailable **0**, mean confidence **0.72**, p95 **372.754
  ms**, and **2 disagreements**. The provider SDK's correct variable is `TYPESAFE_API_KEY`; the
  supplied label `TYPESAFE_AI_API_KEY` is not an alias. The key was not persisted. This validates
  adapter reachability, not model correctness, hosted key configuration, or real-traffic shadowing.

**Promotion disposition:** current-head CI, the follow-up deployment, the preceding exact-head
licensed-workbook gate, and the focused TLS tests are green, and PR #170 is open for human review.
Do not describe it as a fully accepted release yet: register the dev Google OAuth
callback (or supply a separate dev OAuth client), deploy that setting, then complete authenticated
upload → cited workbook answer → recalculation/export on this candidate. Production's health currently
shows its reranker and off-site backup configured, but the real restore drill remains open; the local
SQLite drill is synthetic. Jev shadow and `PLATFORM_SEMANTIC_GRAPH_ENABLED` remain off by default. The
disagreements require human labels before any claim that Jev improves decisions or should control a
route.

## Semantic graph implementation from PR #169 — merged into `dev` 2026-09-27

The implementation was developed on `codex/phpp-rdf-semantic-kg`, created from the then-current
`origin/dev` commit `39332f0e091d0bb9f23490cc22e5cc7e15438e96`. It adds the canonical Turtle ontology,
SHACL validation, owner/project-scoped RDF snapshots, typed read-only queries, the
`project_context` evidence lane, and a feature-gated planner/solver runner. The configured data
volume holds RDF snapshots; no separate graph service is introduced.

Validation on the implementation branch: `.venv/Scripts/python.exe -m pytest -n 4 -q -m "not slow"`
completed with **7,392 passed, 50 skipped, 0 failed** in 306.02 s (10 RDFLib deprecation warnings).
`npm run typecheck` passed, and the focused citation/export tests passed (27 tests). The semantic
planner/runner/tool wiring tests also pass with the feature flag both disabled and enabled.

The canonical licensed-workbook gate was not run: neither `testdata/` nor `ai-svc/testdata/` is
present in this checkout. Therefore workbook binding coverage, licensed workbook parity, and
service-level RDF build/load/query measurements remain unverified. The fast-suite result does not
close those gates or constitute a production shadow comparison.

The feature flag `PLATFORM_SEMANTIC_GRAPH_ENABLED` defaults to `false`. PR #169 merged this work into
`dev` at `849e991`; the lane is present in `dev` but inactive by default. Licensed-workbook
coverage, shadow answer comparison, service-level build/load/query measurements, and production
rollout review remain open. Do not describe this lane as active in production until those gates are
closed.

Implementation review details and data boundaries are in [semantic-graph.md](semantic-graph.md).
The living architecture registry is updated in [cognitive-contracts.md](cognitive-contracts.md).

## Historical readiness checkpoint — fetched `dev` base `849e991` (2026-09-27)

The review checkout fast-forwarded from `39332f0` to exact remote `dev` tip
`849e991c2190758ca59914e6e6b63645ff79e090` after PR #169 merged. The PR's six required checks
passed in CI run 36305155635.
On the merged SHA, the later push CI run 36305607719
completed successfully, including the backend fast suite. Hosted retrieval gate
36305607731 was still running at
the latest check; its score is not yet final.
The actual dev deployment 36305607746
completed successfully on 2026-09-27 and its public posture probes returned HTTP 200 with
`ready: true` and no blocking checks. Health still reports degraded retrieval/backup state and no
loaded workbook measurements; this is a deployment and process-readiness result, not proof of a
licensed-workbook answer flow, OAuth acceptance, backup restoration, or cognitive improvement.
Focused verification on the review worktree based on `849e991` passed: **57/57** deploy/environment
preflight guards; **58/58** semantic graph, feature wiring, runner and planner/solver tests; **48/48**
fast input/protection and change-plan tests; **5/5** selected licensed-workbook checks in **8:13**
(roof plan, N50, template refusal, protection state and 50 named-range write targets); and **84/84**
claims, supervisor, turn-task and handoff consistency tests. Documentation references passed for
262 paths with no citation errors. The canonical full offline gate has not run on this review tree.
PR #169 adds the feature-gated RDF/SHACL semantic graph. PR #168 adds a CUDA retrieval lane and
test-runtime changes. The earlier exact-head CI run 36239672778
and deployment run 36239672790 passed.
The hosted retrieval run 36239672761
was cancelled on 2026-09-26 while still in progress, to stop waiting on another long run before
diagnosing the local failure. It is neither a pass nor a quality failure.

On the Windows RTX 5070 machine, the isolated CUDA lane completed the full retrieval gate: **9
passed**, 109 scored questions, recall@6 **88/109 (0.8073)**, MRR **0.64465**, and no per-question
rank changes against the frozen reranked reference; encoder and reranker both reported `CUDAExecutionProvider`.
The first 18-question CPU diagnostic matched those ranks and took 8:14, while GPU took 1:27
including cold initialization. It was intentionally stopped after that category and is not a full
CPU result. CUDA accelerates retrieval only; LibreOffice/PHPP workbook tests remain CPU-bound.
The same GPU gate with `PLATFORM_RAG_RERANK=0` measured a local GPU run of dev's first-stage-only profile at
recall@6 **75/109 (0.6881)** and MRR **0.5102** in 59 seconds. It meets that profile's aggregate
floors by only 0.01 MRR and passes 7/9 assertions, but the per-question and category comparisons
fail against the reranked `retrieval_hits.json`: 5 fixed, 18 lost, 24 demoted, with seven
categories losing answers. These are cross-profile comparisons, not a CI regression; the score
still documents the dev mode's weaker retrieval. Keep the reranked frozen vector intact.

The prior licensed-workbook gate was manually interrupted on the local review working tree based
on `39332f0`, including uncommitted test-guard and Compose changes; it did not use fail-fast and was
not an exact-head rerun of remote `dev`. The first reported failure was
`test_real_file_roof_plan_names_writable_cells_and_refuses_the_formula`: 2,426 ms against a 2,000 ms
ceiling while its worker logged a 705 s workbook compile. That run ended **1 failed, 848 passed, 13
skipped in 52:22**, not a gate pass. A later fail-fast run stopped in the serial-first phase at the
same guard, now at 2,099 ms (1 failed, 1 skipped, 7,671 deselected in 429 s); the xdist phase did
not start. This disproved the assumption that parallel contention alone explained the overrun.

Profiling found that `change_plan`'s cold call indexed all unlocked cells in all 42 workbook sheets
through `build_protection_model`, although the plan only queries a few cells. That model now reads
cell editability lazily by sheet; its `summary()` still forces a complete map. Against the licensed
project workbook, model construction plus four target lookups measured **0.447 s**; full summary
still reported **150,681 unlocked cells**. Post-fix verification: the focused real-workbook
`change_plan` guard passed **1/1 in 3:23 including session compilation**, and the fast tests in
`test_resolve_input.py` plus `test_change_plan.py` passed **48/48**. The synthetic protection tests
and real-workbook protection summary passed **3/3**. The full post-fix serial phase then passed
**9 tests, skipped 1, failed 0 in 10:41**; its report is in
`ai-svc/phpp-graph/build/gate-reports/serial.xml`. Three additional real-workbook safety/plan
checks passed **3/3 in 6:56**: 50 named-range targets wrote no formula cells, N50 resolved to the
active variant column, and the template correctly reported no assembly. The parallel offline
phase ran once after this fix and stopped at its first reported failure after **59:43**: **1 failed,
2,555 passed, 1 skipped** at 32%. `test_every_infra_script_is_executable_in_git` could not inspect
tracked modes because the Linux container could not resolve the Windows absolute path stored in
this checkout's `.git` worktree pointer. This is a local test-environment failure, not evidence of
a product-code regression. The new Windows wrapper mounts the worktree Git dir and shared Git dir
read-only; the four guards that inspect Git passed **4/4 in 5.02s** through it. The full offline
phase has not yet been rerun with that mount, so the combined gate is still **not green**.

Both latency probes are marked `serial_perf`; the canonical gate first runs the fast deploy and
environment guard module (57 tests, measured at 5.87s), then that serial phase, grouped non-retrieval
`xdist_group` tests in a fresh process, the broad offline suite with two workers, and the CPU-heavy
109-query `retrieval_eval` phase last. Every phase uses `-x`, and `set -e` prevents later phases from
starting after a failure. The grouped, broad and retrieval phases
print per-test names/results for progress; the canonical Compose run also writes JUnit failure
details and captured logs to the ignored
`ai-svc/phpp-graph/build/gate-reports/preflight.xml`, `serial.xml`, `grouped.xml`, `offline.xml` and
`retrieval.xml`, clearing those five prior files at startup. On Windows, use `infra/run-gate.ps1`;
pass failing pytest node IDs with `-PytestArgs` to write a fresh `focused.xml` and rerun only that
test or module. Fix and verify the first failure before another full gate. The GPU lane does not
close this CPU-bound gate.

Public dev `/api/ready` and `/api/health` returned HTTP 200 with `ready: true` and no blocking checks.
Health still reports `reranker_unavailable` (dev deliberately disables it under its memory limit)
and `backup_offsite_unconfigured`; `workbook_measurements.count` is zero. The frontend sign-in
redirect currently reaches Google OAuth `Error 400: redirect_uri_mismatch` for
`https://dev.169.58.239.246.sslip.io/oauth2/callback`, so signed-in browser acceptance against the
shared dev host is blocked pending the OAuth redirect configuration. No auth setting was changed.

The disposable local browser target passed **6 Playwright checks**: initial Conversation surface,
real workbook briefing, >8 MiB chunked upload, KPI cell inspector, graph DAG, and inspector
accessibility. Separately, initial server compilation of the 9.73 MB workbook produced 589,838
graph nodes in 226.44 seconds; the browser upload could take the content-addressed warm-cache path,
which the test explicitly allows. This target disables required owner auth and reranking and has no provider key; it does not prove
OAuth, a live Jev shadow, an LLM answer with citations, recalc from an answer, or export. The smoke
specs have no dedicated recalc/export assertions.

A local disposable backup/restore drill passed SQLite integrity and row-count checks using a
synthetic database, but it did not exercise dev data, uploads, off-site storage, or the live restore
path. The dev health probe independently confirms that no off-site destination is configured. Keep
production promotion blocked on the combined workbook gate, a successful authenticated workbook
journey, and a real off-site backup/restore drill. See [architecture.md](architecture.md),
[deployment.md](deployment.md) and [development.md](development.md) for the current diagram, host
state and reproducible test commands.

## Branch status, checked 2026-09-25

At the start of this review, remote `dev` was `dd66aecc631f525e577d77c2ce3ed5713d569c94`
and contained **only #133/F0** from the cognitive stack. All 27 PRs were marked merged on
GitHub, but #134–#161 had merged into their feature-branch bases, not into `dev`.
GitHub had not retargeted those PRs to `dev`. The old instruction below to merge
the table top-down and expect retargeting was therefore wrong for this repository.

PR #162 merged the corrective integration branch into `dev` on 2026-09-25.
The resulting `dev` commit was `12eaea8c748953fba059d480725999f8afa8f9b0`:
it combines the cumulative F1–J6 code with the durable UI job work that landed
separately through #141. F1–J6 is now **in `dev`**, but that does not mean it is
deployed or that every deferred evidence gate is closed. The earlier full Linux gate
passed on the cumulative review tip (7,640 passed, 28 skipped, 0 failed), before
the merge with #141. The **canonical gate on the integrated `dev` tree** at
`250cacda2b674055986271002bb57ce15bd361f4` then passed on 2026-09-25:
**7,645 passed, 28 skipped, 0 failed in 3:04:59**. Its container had all three
licensed PHPP workbooks mounted and `PLATFORM_REQUIRE_REAL_WORKBOOKS=1`, which turns
any skipped `slow` test into a failure. This closes the 25 canonical-gate rows,
but not their separate host, traffic, browser or labelled-cohort rows.

PR #163 merged the Jev and LibreOffice live evidence into `dev` on 2026-09-25.
PR #164 then merged the documentation and retrieval-workflow correction into
`dev` at `a998b39e37806a4ff2e0a37e81a50e28d92b4edb`. CI and deployment
succeeded on that commit; its public `/api/ready` and `/api/health` returned 200.
The full gate above measured its immediately preceding integrated code tree;
#164 changed documentation, manifest wording and the workflow timeout, not the
answer-path implementation.

PR #165 and then PR #166 merged. Immediately after PR #166, the `dev` SHA was
`586612b8c5533168e616dd107196e36af59e91a2`. Its deployment succeeded
(run 36133442225);
the public readiness and health probes both returned HTTP 200. Health still reports
the documented `reranker_unavailable` and `backup_offsite_unconfigured` degradations.
The corresponding CI run
(36133442195)
failed only `test_every_reference_route_stops_answering[/climate/coverage-params6]`:
**7,348 passed, 40 skipped, 1 failed in 9:59**. The conservative selector correctly
ran the full fast suite because the merged change touched tests/configuration. The
test's eight requests take 98.29 seconds against a 60-second limiter window because
`climate_coverage` scans every Body E station pair; expired hits make its expected 429
impossible. A local fix isolates that test's store to empty data while keeping the
real route and limiter active. On Linux, the focused case passed in 3.93 seconds and
the complete rate-limit module passed **24/24 in 95.27 seconds**. This local change
is now in PR #167. Its native
GitHub CI passed all six checks; the backend fast suite completed **7,349 passed,
40 skipped, 0 failed in 9:37** (10:26 for the whole job). The PR deliberately did
not write the shared test-impact map: `.github/workflows/ci.yml` restricts cache
writes to successful pushes on `dev`. The first successful `dev` push after merge still
needed to seed that map before a later safe source-only change could show selector
savings; PR #167's successful `dev` CI run completed that step, as recorded below.
The complete fast suite was also run locally in this Windows-linked worktree through
Linux Docker: **7,368 passed, 17 skipped, 4 failed in 8:37**. All four failures were
Git-inspection guards because the mounted `.git` worktree pointer names a Windows
path the Linux container cannot resolve. Rerunning those exact four tests with the
shared Git directory mounted read-only passed **4/4 in 7.44 seconds**. This is not
a second local full-suite pass; the PR's native Linux CI is the clean confirmation
that the fast suite passes with the patch.

The test-runtime review found a separate omission in the canonical full-gate command:
`ai-svc/pytest.ini` documents `-n 4`, but `infra/gate.compose.yml` omitted it. The
3:04:59 full gate recorded above therefore ran serially. A same-container pilot on the
three real LibreOffice recalculation tests passed **3/3 in 114.86 seconds serial** and
**3/3 in 62.22 seconds with four workers** (1.85× on that small sample). PR #166 then
added `-n 4` to Compose. On the exact `99ab6bc` tree, that setting reached 75% before an
xdist worker was killed at the 12 GiB container limit. The three-worker full run then
completed on 2026-09-25 in **6,850.95 seconds (1:54:10): 7,644 passed, 28 skipped,
1 failed**. All real-workbook tests ran with `PLATFORM_REQUIRE_REAL_WORKBOOKS=1`. The sole
failure was `test_the_index_is_built_once_and_stays_proportionate`: wall-clock build time
was 49.57 s against a 20 s threshold while other xdist workers were recalculating PHPP
books. Running that exact test alone on the same workbook passed (**1 passed in 133.31 s**).
This confirms the wall-clock assertion was load-sensitive; it did not establish an index
regression. The test now guards process CPU time and retains wall time as diagnostic data.
The canonical Compose and direct full-gate commands are set to three workers because the
four-worker run OOM-killed on this machine. The updated guard has not yet been through a
second full-gate run, so do not call the final working tree's canonical gate green.
PR #166's test-impact selector covers only the fast backend job, so it does not shorten
this licensed-workbook gate or the hosted retrieval benchmark. PR #167's successful
`dev` fast-suite job saved the test-impact map; no source-only change has yet measured
selector savings.

The TypeSafe key supplied for this review was tested on 2026-09-25 against the
pinned `jev-1.13.0`: `tests/test_jev_live.py` passed **3/3**, with eight route
cases, six rule agreements, zero unavailable calls, mean confidence `0.75875`
and p95 latency `829.583 ms`. All eight observations remain unlabelled. This
verifies provider connectivity and the adapter contract, not decision accuracy
or readiness for active control. The key was used as a process variable, not
committed. The credential was also shared in this review conversation; the
rotation policy in [deployment.md](deployment.md) treats conversation transcripts
as public, so rotate it before another paid probe and inject the replacement only
through the environment/secret store. `infra/docker-compose.dev.yml` and `infra/docker-compose.prod.yml`
now explicitly pass the provider key and shadow settings into the backend;
without those mappings, an env file on the host could never enable the shadow.

The F0 exact-recalculation probe also ran on 2026-09-25 against the same
`PHPP_EN_V10.6_Variants_AKTUELL.xlsx` on Windows LibreOffice 26.2.5.2 and
the gate image's LibreOffice 25.2.3.2. All eight reported KPI values agreed
to the probe's nine-decimal output, including `specific_heating_demand`
`80.9877408`, `primary_energy` `218.583519303` and `peak_heating_load`
`31.491265162`. This closes F0-3 for those two versions and that workbook;
it is not a blanket guarantee for every workbook.

The deployed `dev` endpoint returned HTTP 200 from `/api/health` and `/api/ready`
on 2026-09-25.
It reported `reranker_unavailable` and `backup_offsite_unconfigured`:
`infra/docker-compose.dev.yml` deliberately disables the reranker under its
`2560m` backend limit, while its snapshots have no off-site destination.
`workbook_measurements.count` was zero during the probe, so this does not
measure a loaded workbook session or close F15-2. The reranked corpus benchmark
in `docs/rag.md` describes the evaluated configuration, not this dev stack.

The hosted model-backed retrieval gate
for the integrated `dev` commit
`12eaea8c748953fba059d480725999f8afa8f9b0` was cancelled at its
90-minute job limit on 2026-09-25 while still processing the Spanish questions.
Its log showed steady per-question progress and no failed score assertion before
the cancellation. A repeat on the exact subsequent `dev` tree
with a 120-minute limit completed **99 of 109 scored queries**; query 100 had
started when the run was cancelled at the limit. Its 99 completed query calls took
a mean of **71.54 s** (median **73.21 s**, range **33.421–142.062 s**). The run
did not reach the final quality assertions and has no final recall result. The
later 150-minute workflow run
on `c7012b8c6f036e1303c38f47ea43170f4fc6bd15` was cancelled after **4/109**
queries completed; query 5 had started. Those four took 52.585, 27.910, 32.701
and 29.772 seconds, too small an early sample to project a full-run duration.
That run ended after about three minutes rather than reaching its timeout, so it
does not establish whether 150 minutes is sufficient. The configured limit remains
150 minutes; count hosted retrieval evidence only after all 109 queries and the
frozen per-question assertions complete. The local canonical gate above did pass
its model-backed retrieval assertions on the same corpus.

The harness's `data/rag/eval.py::_eval_set` calls `rag.search` serially once per
query, logs each call's duration and records the per-question rank vector. That
explains why pytest's `-n 4` change does not shorten this one evaluation loop.
Profile the hosted search stages and their CPU/thread use before changing its
query semantics or increasing runner time; the 120-minute run recorded **33.421–
142.062 seconds per completed query**, which points to runtime variability, not a
retrieval-quality failure.

PR #167 merged into `dev` at `99ab6bcf1f2cc7483d4f1246a16c3c3d4d4999d7` on
2026-09-25. Its exact-head CI run 36154970615
passed: **7,349 passed, 40 skipped, 0 failed in 6:01** in the backend fast suite.
The log shows a cache miss for the test-impact map, so the selector correctly took its
conservative **full fast-suite fallback**; this run kept full fast-suite coverage and is
not evidence of selector savings. It then saved the map for this `dev` SHA. The first
safe application-source-only change after this point will measure whether selection
reduces runtime while staying green; no selector speedup is claimed yet.
The 6:01 wall time is about 37% below PR #167's 9:37 run with the same pass/skip
counts, but those were separate hosted runners. Record this as one observed timing;
the three-worker full-gate measurement is recorded below and needs a green rerun
after the timing-guard correction before it can validate the updated whole-suite gate.
The dev deployment run 36154970792
also succeeded. On the same date, public `/api/ready` returned `ready: true` with no
blocking checks; `/api/health` returned `ok` but reported `reranker_unavailable` and
`backup_offsite_unconfigured`. The probe saw zero loaded workbook measurements and
does not verify the deployed Jev flag or key.

The exact-head hosted retrieval gate 36154970620
passed on 2026-09-25: **109 scored questions**, reranker active, recall@6 **88/109 = 0.807**
(95% CI 0.72–0.87), MRR **0.645** (random baselines: recall 0.00, MRR 0.002), and no
question was fixed, broken or demoted against the frozen rank vector. All **9 retrieval
assertions passed in 2:08:02**. This measures the hosted reranked index; the deployed dev health probe still
reports the reranker unavailable, so it does not establish dev's first-stage-only live
retrieval quality.

The full-gate result, resource limit, and isolated timing-test rerun are recorded above.
It is **not green on the final local working tree** because the CPU-time guard and
three-worker config were updated after the `99ab6bc` full run; run that canonical gate
before merging these local review edits. A green test gate still does not close the 30
separate live-evidence rows or prove an answer improvement for customers.

The pipeline overview in `ai-svc/app/rag.py` also carried an uncited `~100–300 ms`
CPU estimate for the cross-encoder. I removed that precision: the hosted per-query
timer covers dense/sparse retrieval and reranking together, so it cannot validate
that stage alone. `docs/rag.md` separately records 5.2–6.9 seconds across three
successive 30-passage rerank calls for its arena comparison; that is a different
measurement context, not a direct comparison with the hosted end-to-end query.
Collect stage timings before assigning the hosted delay to the reranker.

---

## Start here

If you are a new session picking this up, read in this order:

1. **[README.md](README.md)** — the documentation index. One document per component.
2. **This file**, section *Phase index* — where the work currently stands.
3. **[cognitive-contracts.md](cognitive-contracts.md)** — one canonical name per type, table, lane,
   operator and metric. Read it before writing any cognitive-layer code; the design corpus it
   derives from specifies several artefacts more than once, under different names.
4. The living document for the layer you are about to touch, per the routing table in
   `CLAUDE.md`.

To find out where the repository actually is, without asking anyone:

```bash
git log --oneline -15                        # what landed last
git branch -a                                # is a phase branch still open
grep -n '^## [FJ][0-9]' docs/HANDOFF.md      # the 23 phase entries, in order
awk '/^## Deferred verification ledger/,/^## Rules that outlive/' docs/HANDOFF.md \
  | grep -c '☐'                              # deferred verifications still open
```

Both of those commands were wrong until the final review, and in the way this programme
keeps catching: `grep '^## F'` finds **sixteen** entries and there are **twenty-three** —
the seven J phases were invisible to the first command a new session runs. A bare
`grep -c '☐'` over the whole file is not the pending count: it sees duplicated phase
rows and occurrences in prose as well as the ledger. The ledger is the single source;
the `awk` range is what counts pending verifications.

**The design corpus is not in this repository.** It is a separate knowledge base of 19 documents
(`PLATFORM_Cognitive_Evolution_KB_2026`), cited throughout as `DOC NN §S`. It is a **proposal**: it
describes a target architecture, not deployed capability, and it must not be ingested into the
knowledge corpus as though it were implemented. If you do not have it, `cognitive-contracts.md`
carries every decision that binds implementation.

---

## The two machines

This programme is written on one machine and verified on another. That is deliberate, and it is the
single most important thing to understand before trusting a status in this file.

| | **Machine A — development** | **Machine B — deployed** |
|---|---|---|
| Role | writes and commits 100% of the code | verifies what A cannot, and deploys |
| OS | macOS | Linux |
| Licensed PHPP workbooks | absent | present |
| Web-search provider key | absent locally | configured |
| Retrieval model weights | cached | baked into the image |
| Can deploy | no | yes — push to `main`, a human checkpoint |

So a phase has **two** completion states, and they are not the same thing:

- **`complete in A`** — code on `dev`, A's gates green, deferred rows still open.
- **`complete`** — every deferred row below it is ticked.

A status of `complete in A` is not a defect. Reporting it as `complete` is.

### Why the canonical gate cannot run on machine A

`infra/gate.compose.yml` sets `PLATFORM_REQUIRE_REAL_WORKBOOKS=1`, and the `pytest_runtest_makereport`
hook in `ai-svc/conftest.py` **rewrites any skipped `slow` test to `failed`**. Without the licensed
workbooks the gate therefore goes red, not amber. That is the intended behaviour: it is what stops a
run from looking green while silently skipping the tests that exercise a real workbook.

---

## Historical PR stack and the failed merge assumption

These 27 PRs formed one linear chain and are now marked merged. Only #133 targeted
`dev`; each later PR targeted the branch below it. GitHub retained those base
branches, so merging in the order below did **not** put their changes in `dev`.
The table is a reading order for the phase rationale, not a merge procedure.

| # | PR | What it is | Rows |
|---:|---|---|---|
| 1 | #133 | F0 — canonical contracts and the frozen baseline | 4 |
| 2 | #134 | F1 — cognitive types and the durable task graph | 1 |
| 3 | #135 | F2 — observability, twelve spans | 2 |
| 4 | #136 | F3 — evidence-gap planner and logical solver | 2 |
| 5 | #137 | F4 — the canonical semantic layer | 2 |
| 6 | #138 | F5 — Brain C, the temporal context graph | 2 |
| 7 | #139 | F6 — research missions, and the 35th tool | 3 |
| 8 | #140 | F7 — memory consolidation | 2 |
| 9 | #143 | F8 — Brain D, experience and skills | 2 |
| 10 | #144 | F9 — six specialist agents | 2 |
| 11 | #145 | F10 — long-horizon supervision | 2 |
| 12 | #146 | F11 — multimodal event memory | 2 |
| 13 | #147 | F12 — the optimisation lab | 2 |
| 14 | #148 | F13 — the meta agent graph | 2 |
| 15 | #149 | F14 — causal decision intelligence, and the eighth lane | 3 |
| 16 | #150 | **not a phase** — the guard that stopped guarding, and the finding that Brain C and D reach no answer | 1 |
| 17 | #151 | F15 — scale-out: the budget and the boundary | 2 |
| 18 | #152 | J0 — the decision contract | 2 |
| 19 | #153 | J1 — the provider behind a flag. **The key unblocks this one** | 3 |
| 20 | #154 | J2 — low-risk routing and the promotion gate | 2 |
| 21 | #155 | **not a phase** — the context assembly shadow, closing the actionable half of #150 | 2 |
| 22 | #156 | **not a phase** — this section. Documentation only, and it omitted itself from its own table, which #157 fixed | 0 |
| 23 | #157 | J3 — five decisions that describe rules already running, and the state projector | 3 |
| 24 | #158 | J4 — the semantic evidence layer, and the critical floor nothing counted | 3 |
| 25 | #159 | J5 — long-horizon supervision, and `§7.12`, which `§13` assigns to no phase | 3 |
| 26 | #160 | J6 — the policy bundle, and the two words in `§18` that would have inverted it | 3 |
| 27 | #161 | **not a phase** — the production-DB guard: a hand-run `python -c` is a probe now, and every store's guard is checked | 0 |

### This table is history; the next section is the live one

The table above records the order the phases were built. All those PRs are now
marked merged; #162 is the commit that actually brought their cumulative code
into `dev`. Use the table to read the rationale in sequence, not to choose the
next merge.

What stays live after the merge is three things, in this order:

1. **`What is built and not wired`**, immediately below — the consequential gaps,
   each one already decided rather than overlooked.
2. **The deferred verification ledger** at the end of this file, which is the work.
3. **`docs/cognitive-contracts.md §15`**, the open design items — things that need a
   decision, not code.

The per-phase entries stay worth reading for *why* something is the way it is, and
each ends with a **What remains** that `tests/test_handoff_counts.py` now enforces.

### How to read them, and in what order

Each pull request carries a block titled **`▶ MACHINE B — what is left, as commands`** with
its own deferred rows and their exact commands, so **one can be validated without reading the
other twenty**. The body above that block is the phase's reasoning; the matching entry in this
file is the durable record, and the two agree deliberately.

Reviewing them in this order is reviewing the programme in order. Three things are worth
checking that no gate can:

1. **Every phase entry ends with a *What remains*.** They name deferred design, conscious debt
   and, in several cases, defects the phase found and did not fix. An empty one is the
   suspicious one — F0's was missing entirely until the review that produced this section.
2. **The two entries that are not phases**, #150 and #155, carry the most consequential fact in
   this file: **Brain C and Brain D are built, tested, and reach no answer.** #155 closed the
   part of that which closes without changing an answer, and says explicitly which part it did
   not close. Read both before deciding what to build next.
3. **The fast-suite counts reconcile.** Every entry records one, they form a monotonic
   sequence, and each delta equals the tests its phase added. A jump that does not reconcile
   means a suite was lost — F11 caught exactly that, and only because the *whole-suite* count
   was reconciled rather than the new module's.

### Where this stands, and one correction

**Every phase of the plan is written: F0–F15 and J0–J6.** What is left is not a phase.

**A claim in the first version of this section was wrong and is worth naming**, because it was
the stated reason for stopping. It read: *J3 would route toward two brains that reach no
answer.* `DOC 18 §7.9` and `§7.10` are **ingestion-side** triage — which relation two facts
have, which trajectories are worth reflecting on — and #150's finding is about what leaves
Brain C and Brain D, not about what enters them. The two do not meet. J3 was buildable, and
the check that would have caught the error earlier is the one this programme applies to code
and had not applied to its own prose: read the section rather than the section number.

The current position is:

- **J1-2 has run twice on review hosts.** The latest result is recorded at the top of this file.
  It proves the provider answers and the pin holds. J1-3 still needs a representative shadow
  population with random human labels, including agreements; the eight boundary fixtures are
  neither a population nor accuracy evidence.
- **J3 is declared, not switched on**, and its own gate (`mejora verificable` in four benchmark
  families) still needs measured traffic and labelled outcomes for its policies.

**J4 changed that assessment, and it is worth saying why the earlier reading was too
pessimistic.** It was written that J4 *adds declared capability and no evidence*, on the
grounds that `unsupported_claim_rate` is a measurement like every other gate. Half of that
is wrong: the metric is **deterministic**, it needs no provider, and building it revealed
that `DOC 16 §4`'s `fabricated_exact_number` floor had never been counted at all. The
capability was declared; a bounded proxy counter runs on every turn. It covers
unit-bearing values and a narrow set of explicit unitless assertions, but it does not
establish that every numeric claim is detected. A phase whose gate needs traffic can
still close a hole that needed none.

With the integration on `dev`, the highest-value next actions are these open rows:

- **J1-3** — sample and label answered shadow traffic for the pinned model and policy cohort.
- **CS-2** and **J4-2** — need only traffic, no key. Between them they turn the two largest
  *unknown*s in this document into numbers: what context injection would cost, and whether a
  critical floor has been holding.

**J5 also took `§7.12`** — the one integration `§13` assigns to no phase at all, whose
benchmark family was the last of the nine with no policy. **J6 closed the plan.**

So the question is no longer *which phase next*. It is **which measurement first**, and the
ledger answers it in a way that is worth reading before picking:

| Row | Needs | Why it is first |
|---|---|---|
| **J1-3** | representative shadow traffic and random human labels | Distinguishes rule agreement from correctness, calibrates a pinned cohort and supplies the evidence later promotion gates need |
| **J4-2** and **CS-2** | a working day of traffic, **no key** | Both measure something nobody has measured. J4-2 measures the covered subset of a `DOC 16 §4` critical floor; CS-2 is whether F7's context budgets bind |
| **J6-2** | the deployed configuration | Records the baseline every later trial diffs against. Cheap, and it has to happen before J6-3 can mean anything |

And three things no command closes, recorded so they are decided rather than drifted into:
the **evidence lane for a Brain C fact**, which keeps four operators unreachable and which no
phase in the plan owns; **Brain D's promotion path**, which is the flywheel of `DOC 15 §19`
open at exactly one link; and whether the semantic verifier should run **inline** as `§7.7`
draws it, which J4 deferred because the only inline site is inside the streaming answer path.

---

## What is built and not wired

**Read this before opening the code**, and read the warning at the end before running
a call-graph over it.

Twenty-three phases built a great deal that nothing calls yet. In every case below
that was a decision with a reason, not an oversight, and the reason is in the phase
entry — this table is the index so the reasons do not have to be hunted for.

| What | Where | Why it is not wired, and what would wire it |
|---|---|---|
| The **context assembler** | `cognition/assembler.py` | Injecting assembled context changes **every answer the platform gives**, so it is a phase and not a wiring job. `cognition/context_shadow.py` is its caller today and measures what it would inject. **CS-2** produces the number that phase needs |
| **Brain D retrieval** | `cognition/experience.py` | The store is write-only in production: `record_evaluation`, `verdict` and `promote` are implemented, tested, and called by nothing. `RETRIEVABLE` is `{"approved"}`, so `retrieve` can never return a row. This is `DOC 15 §19`'s flywheel open at exactly **one link**, and F12's O3 (**F12-2**) closes it |
| **Four Brain C operators** | `cognition/operators.py` `BLOCKED` | `RETRIEVE_PROJECT_CONTEXT`, `RETRIEVE_TEMPORAL_FACT`, `TRACE_FACT_HISTORY`, `FIND_CONTRADICTIONS` have no tool because **the evidence lane for a Brain C fact is undecided** — see `cognitive-contracts.md §15`. It is the one open item **no phase in the plan owns**, and F14 measured what taking the decision costs: eight edits and a re-frozen baseline |
| **`active_threshold`** (J2) | `decision_models/promotion.py` | `cognition/turn_tasks.py` reads it only behind `PLATFORM_JEV_ROUTING` for `turn.route`. With the flag off, a promotion cannot change the live route; the end-to-end comparison still precedes enabling that flag |
| **Four of J3's five decisions** | `decision_models/policies.py` | Only `experience.deep_reflection` has a call site, in the offline extractor. The other four sit in paths an answer runs through — retrieval, a mission, `assert_fact`, the assembler — and still need call sites and per-slice measured cohorts before active use |
| **`supervisor.band`** (J5) | `cognition/supervisor.py` | Same shape as `active_threshold`: the risk-capped band is built and closed until **J5-2** measures the arms |
| **The tool-call risk gate** (J5) | `cognition/risk.py` | `classify` is pure and correct and nothing asks it. Asking it means putting it in front of tool dispatch, which is `brain.py` — the one module this layer refuses to enter, because a provider call on the answer path can cost a reader their answer |
| **`policy_bundle_now`** (J6) | `decision_models/bundles.py` | Recording a baseline is a **deployment action** and belongs on the machine whose configuration it hashes. That is row **J6-2**, and it needs no key |
| **`data/schema.sql`** | repository root | Parked before this programme and still parked. `schema.sql`'s "no migrations" note was corrected in F15 — alembic exists behind `PLATFORM_DATABASE_URL`, and the deployed image carries neither it nor a Postgres driver, so setting the variable gives a clear error rather than a migration |

### The same question, answered by a test instead of by this table

The table above is the *consequential* list — the ten gaps that are decisions with
reasons. The mechanical question underneath it, **is anything built and reachable
from nothing**, used to be answered here in prose because the repository could not
answer it. It can now: `ai-svc/tests/reachability.py`, guarded by
`tests/test_reachability.py`.

The old arithmetic in this section (**200/330**, then 182, 173, 25, and zero) was
not a valid population measurement. It keyed definitions by short name, collapsing
same-named functions and classes from different modules; it also failed to follow
package re-exports such as `D.LLMDecisionModel`. The new guard independently parses
the source inventory and preserves each `(module, name, kind)`:

| Classification | Definitions | Meaning |
|---|---:|---|
| `production` | 150 | referenced by another application module |
| `returned` | 40 | a reachable function declares the type it returns |
| `internal` | 10 | used only in its defining module; a pinned naming observation |
| `test_only` | 188 | exercised only by tests, intentionally allowed for audit and reader surfaces |
| `unreferenced` | **0** | no recognized application or test reference |
| **Total** | **388** | 388 distinct definitions; no short-name collapse |

Closing that gap surfaced real issues that the previous zero hid. The service now
closes each cognitive store after jobs quiesce; if a lane times out, it leaves the
connections open for the still-running work. `operators.implemented`
and `operators.unmapped_tools` now serve their existing policy and meta-graph callers.
The unsupported `concepts.by_type`, `bindings.init_db`, and
`context_shadow.init_db` wrappers were removed; their real operations already open
their stores through the guarded lazy connector. The package-export resolver keeps
`LLMDecisionModel` classified as `test_only`, which matches its actual tests.

The population assertion is built from a second AST walk in
`tests/test_reachability.py`; a count threshold alone had let 56 same-named
definitions disappear unnoticed. The same test pins the distinct `route` and `close`
definitions and checks the direct, imported, dotted-string, package-export and return-
type paths. The ten `internal` definitions remain pinned by qualified module/name,
so a duplicate name in another module cannot satisfy or erase one.

---

## The machine B runbook

**Read this before running anything.** The deferred ledger at the end of this file has 57 rows and
30 remain open after the J1-2 live result, F0-3 recalc parity and the integrated
canonical gate recorded above. Of the 57 rows,
**twenty-five of them are the same command.** Every phase that added a
table wrote its own "canonical gate" row, which was the right bookkeeping per phase and is the
wrong instruction to hand somebody. One gate run over the merged stack discharges all twenty-five.
That run is now recorded and the corresponding rows are checked.

What remains is **the host/traffic/cohort measurements below and one human labelling job.**
The count of gate rows is **derived and asserted** by
`tests/test_handoff_counts.py`, because it was written by hand three times and was
wrong twice — off by one in both directions.
J0-2 used to be counted as a second decision — *who labels ≥1 000 microdecisions* — and a
review against the provider's own documentation separated the official benchmark from
J2's exploratory gate. See `docs/cognitive-contracts.md §15`: label a random sample of
answered rows, including agreements; the 1,000-label bar remains for the official
benchmark and active control. J2's end-to-end success/cost/latency comparison itself
needs no labels.

### Step 0 — prerequisites, and what each one unblocks

| Prerequisite | Without it | Rows it blocks |
|---|---|---|
| Required licensed project workbook under `<PLATFORM_WORKBOOK_DIR>/phpp/`: `PHPP_EN_V10.6_Variants_AKTUELL.xlsx` | collection aborts with a missing-required-workbook error; the reference graph cannot be built | every `-1` row |
| Optional licensed workbooks in the same directory: `PHPP_EN_V10.6_Variants_Empty.xlsx` and `034_PHPP_EN_V10.6_easyPH_New2.2_FloraWindows.xlsx` | only their explicitly identified `slow` tests skip; a run with just AKTUELL is a reduced gate, and adding them restores their checks | template and Flora coverage |
| Docker, on Linux | `rag._private_copy` fails on macOS over Qdrant's lock file | every `-1` row |
| A provider key with balance | the live agent evaluation cannot run, and it spends real money | F0-2, F6-2 |
| `BRAVE_SEARCH_API_KEY` | the four egress tools refuse `WEB_UNAVAILABLE` | F6-2 |
| Both servers plus a compiled workbook | Playwright has nothing to drive | F0-4, F14-2 |
| `TYPESAFE_API_KEY` | the live probe skips and the decision shadow never runs; nothing is spent. **`PLATFORM_JEV_ENABLED` is needed only to shadow real traffic**, not to run the probe | J1-2, J1-3 |
| A deployed host | `vps_posture.sh` has nothing to check | deployment, not a ledger row |
| Longitudinal multi-project data | there is nothing to measure | F14-3, and it is nobody's command |

Where these examples invoke a host Python environment, use `ai-svc/.venv/Scripts/python.exe`
from Windows PowerShell or `ai-svc/.venv/bin/python` from Linux/WSL. The canonical compose gate
always runs in Linux; the Windows form is for a Windows review or development host, while the
deployed Machine B in the table above is Linux.

The gate builds `ai-svc/phpp-graph/build/compiled_graph.json.gz` and `knowledge.json.gz` from the
mounted workbooks, and reuses them on later runs only while `build/build_manifest.json` matches the
current `phpp/` source, workbook, parser and schema (`python -m phpp.build --if-stale`, run on every
gate); otherwise it rebuilds both (~73 s). No separate prebuilt graph is required; if graph
compilation fails, the gate stops there. The compose environment points all workbook lookups at the mounted `phpp/`
directory, including Flora, whose local default outside Docker is `data/`.

### Step 1 — the one run that closes twenty-five rows

```bash
docker compose -f infra/gate.compose.yml run --rm --build gate
```

Green, with **zero unexplained `slow` skips** (optional-workbook skips are permitted only when
those files are absent, and must be recorded). A reduced-mode green run validates the
current release against the available workbook; it does not reproduce the original
all-workbook coverage. To repeat the historical 25-row full-workbook closure, mount all
three and require zero `slow` skips. That full result discharges F0-1, F1-1, F2-1, F3-1, F4-1, F5-1,
F6-1, F7-1, F8-1, F9-1, F10-1, F11-1, F12-1, F13-1, F14-1, G-1, F15-1, J0-1, J1-1, J2-1, CS-1, J3-1, J4-1, J5-1 and J6-1 — because each of
those rows says *canonical gate after this phase's tables*, and the tables are all present once the
stack is merged. Run it on the **merged tip**, in a clean `git worktree`, never in a shared tree.

If it is red, the phase to blame is whichever tables the failing test touches; the per-phase entries
say which tables each phase added.

### Step 2 — the measurements, in the order their cost allows

| # | Command | What must come out |
|---|---|---|
| F2-2 | set `PLATFORM_OTEL_EXPORTER=console`, take one real turn on the host | a span whose `turn_id` matches that turn's rows in `turn_events`. `DOC 08 §3`'s reconciliation criterion, demonstrated rather than asserted |
| F15-2 | `docker stats` with one compiled session, and `free -h` | the ~4.0 GiB peak and ~3.9 GiB session that `docs/deployment.md` records and `ai-svc/tests/deployment_map.py` is built on. **Every headroom answer depends on these two numbers** |
| F0-4, F14-2 | `cd web && npx playwright test` | green. Needs both servers and a compiled workbook; it writes to the live database, so prefer the isolated `./infra/run-e2e.ps1` |
| F0-2 | `cd ai-svc && PLATFORM_EVAL_LIVE=1 .venv/Scripts/python.exe -m pytest -q tests/test_agent_eval.py -m "" -s` | per-dimension scores. **Spends real money**, and never beside the container gate — LibreOffice is single-writer |
| F0-3 | `python infra/checks/recalc_probe.py` | host and container LibreOffice agreeing, which is what `verified_baseline` rests on |
| J1-2 | `cd ai-svc && PLATFORM_JEV_LIVE=1 .venv/Scripts/python.exe -m pytest -q tests/test_jev_live.py -m "" -s` | agreement with the rule over eight boundary states, the confidence distribution, p95 latency and the failure rate, written to `ai-svc/jev_live_run.json`. **Ten provider calls total**: eight route states, one pinned-model check and one Boolean/Noul check. `TYPESAFE_API_KEY` is the only prerequisite — not even `PLATFORM_JEV_ENABLED`, which only governs shadowing real traffic. This is the row that makes J2 decidable |
| F6-2 | the four gold missions of `DOC 06 §18`, with a search key | the nine metrics, including `primary_source_rate` and `contradiction_recall` |

### Step 3 — the rows that are not commands

Four rows cannot be closed by running anything, and saying so is the point of listing them:

| # | What it actually needs |
|---|---|
| F3-2, F7-2, F8-2, F9-2, F10-2, F11-2, F12-2, F13-2 | **real traffic.** Each is a measurement over turns that have happened — shadow comparisons, `write_amplification`, whether the extractor finds anything, per-agent trajectory metrics, the three supervision arms, the multimodal gold set, the first optimised candidate, attribution against a person's diagnosis. No amount of local running produces them |
| F4-2, F6-3 | a real PHPP workbook, for concept binding coverage. F6-3 subsumes F4-2 |
| F5-2 | a real turn, for block history and Brain C's cost on the host |
| **F14-3** | **a longitudinal multi-project cohort that does not exist.** `DOC 07 §14`'s seven evaluations and benchmark family J's four data cases. This is not machine B work: it is the phase's honest boundary, and it closes when the platform has the data |
| **J0-2** | **a decision about who labels `DOC 18 §11`'s ≥1 000 microdecisions.** Until somebody does, every `auto_action_threshold` stays at 1.01 and no decision may act |

### What Codex should check, beyond the commands

The PRs are stacked, so reviewing them in order is reviewing the programme in order. Three things
are worth checking that no gate can:

1. **Every phase's "What remains" section is honest.** Each entry ends with one. They name deferred
   design, conscious debt and, in several cases, defects the phase found and did not fix. If a
   phase's remains section is empty, that is the suspicious one.
2. **The findings that are not phases.** `## Between phases — the guard that stopped guarding`
   records that Brain C and Brain D are built, tested and reachable from no answer, and that F7's
   context assembler has no caller. That is the single most consequential fact in this file for
   deciding what to build next.
3. **The measured numbers are reproducible.** Every phase entry records a fast-suite count. They
   should form a monotonic sequence whose deltas equal the tests each phase added; a jump that does
   not reconcile means a suite was lost. F11 caught exactly that, and only because the whole-suite
   count was reconciled rather than the new module's.

---

## Phase index

Phases map one-to-one onto the waves of the design corpus (`DOC 14`), with the decision-fabric
phases of `DOC 18` after them. One pull request per phase.

| Phase | Subject | Design corpus | Status |
|---|---|---|---|
| **F0** | Canonical contracts and verifiable baseline | `DOC 14` W0, `DOC 13 §10`, `DOC 16 §1–7` | **complete in A** — 2 rows deferred |
| F1 | Cognitive types and the durable task graph | `DOC 01 §10`, `DOC 03 §4`, `DOC 14` W1 | **complete in A** — 0 rows deferred |
| F2 | Observability first | `DOC 08`, `DOC 14` W2 | **complete in A** — 1 row deferred |
| F3 | Evidence-gap planner and logical solver | `DOC 03`, `DOC 14` W3 | **complete in A** — 1 row deferred |
| F4 | Canonical semantic layer | `DOC 01 §6`, `DOC 15 §5`, `DOC 14` W4 | **complete in A** — 1 row deferred |
| F5 | Temporal context (Brain C) | `DOC 02`, `DOC 14` W5 | **complete in A** — 1 row deferred |
| F6 | Research missions | `DOC 06`, `DOC 14` W6 | **complete in A** — 2 rows deferred, and it is the phase machine A can verify least |
| F7 | Memory consolidation | `DOC 09`, `DOC 14` W7 | **complete in A** — 1 row deferred |
| F8 | Experience and skills (Brain D) | `DOC 04`, `DOC 14` W8 | **complete in A** — 1 row deferred |
| F9 | Specialist agents | `DOC 15 §3`, `DOC 14` W9 | **complete in A** — 1 row deferred |
| F10 | Long-horizon supervision | `DOC 11`, `DOC 14` W10 | **complete in A** — 1 row deferred |
| F11 | Multimodal event memory | `DOC 12`, `DOC 14` W11 | **complete in A** — 1 row deferred |
| F12 | Optimisation lab | `DOC 05`, `DOC 14` W12 | **complete in A** — 1 row deferred |
| F13 | Meta agent graph | `DOC 10`, `DOC 14` W13 | **complete in A** — 1 row deferred |
| F14 | Causal decision intelligence | `DOC 07`, `DOC 14` W14 | **complete in A** — 2 rows deferred. C1 and C3 of `DOC 07 §15`; C2, C4 and C5 wait on a cohort |
| F15 | Scale-out | `DOC 01 §32–34`, `DOC 15 §16–17` | **complete in A** — 1 row deferred. The boundary and the budget, deliberately not seven processes |
| **J0** | Decision contract, policies, calibration | `DOC 18 §5`, `§6`, `§10`, `§13` | **complete in A** — 1 row deferred. Nothing imports it, and that is the gate |
| **J1** | Jev adapter and decision shadow | `DOC 18 §11`, `§12`, `§13`, `§20` | **complete in A** — 1 row deferred. The live provider probe and canonical gate ran; human labels remain |
| **J2** | Low-risk routing, and the promotion gate | `DOC 18 §7.2`, `§7.3`, `§7.4`, `§9`, `§12`, `§13` | **complete in A** — 1 row deferred. Nothing is promoted, and that is the gate working |
| **J3** | Retrieval, research, Brain C and D triage, context selection | `DOC 18 §7.5`, `§7.8`–`§7.10`, `§7.13`, `§14`, `§19`, `§24` | **complete in A** — 2 rows deferred. Five decisions that each describe a rule already running, plus the state projector `§24` criterion 10 asks for |
| **J4** | The semantic evidence layer | `DOC 18 §7.6`, `§7.7`, `§13`; `DOC 16 §4` | **complete in A** — 2 rows deferred. It found that `fabricated_exact_number` was unmeasured and adds a deterministic, bounded proxy counter to every turn; live coverage and semantic agreement remain unmeasured |
| **J5** | Long-horizon supervision, and the tool-call risk gate | `DOC 18 §7.11`, `§7.12`, `§13`; `DOC 11 §3`, `§10`, `§13` | **complete in A** — 2 rows deferred. A second gating axis — risk caps confidence, per option — and `§7.12`, which `§13` assigns to **no phase** |
| **J6** | The decision policy bundle, and its gate | `DOC 18 §18`, `§10`, `§13`, `§19`; `DOC 05 §3`, `§6`, `§10` | **complete in A** — 2 rows deferred. **The last phase.** Two words in `§18` would have inverted the optimiser; the bundle and the gate are built and nothing has been optimised |
| J3–J6 | System-One decision fabric | `DOC 18 §13` | not started |

Between F14 and F15 there is one entry that is **not** a phase: *the guard that stopped
guarding*. Read it before F15 — it records that Brain C and Brain D are built, tested and
reachable from no answer, which is the thing that decides whether more layers are worth
adding on top.

Dependency order is the graph of `DOC 14`: `F0 → F1 → F2`, then `F1 → F3 → F4 → F5`, with
`F2 → F8 → F9`, `F5 → F6 → F10`, `F5 → F7 → F11`, `F2 + F8 → F12 → F13`, `F5 → F14`, `F9 → F15`,
and the decision fabric last. **No phase requires the ones after it** — each leaves the product
usable and better measured.

---

## F0 — Canonical contracts and verifiable baseline

**Status:** complete in A · **branch:** `feature/cognitive-f0-contracts-baseline` · **PR:** #133
**Design corpus:** `DOC 14` Wave 0 · `DOC 13 §10` · `DOC 16 §1–7` · `DOC 00 §7` · `DOC 01 §41`

### What it is for

Two halves. The first is not in the design corpus and is the reason this phase exists at all.

**F0.A — resolve the contracts.** An inventory of the corpus's concrete artefacts found twenty
places where two documents specify the same thing under different names or incompatible shapes: the
cognitive package has two paths, the provenance row has four names, the evidence contract has three
shapes, and `DOC 14` Wave 2 requires an `operator_id` that appears in no schema anywhere. Code
cannot be written against that. `CLAUDE.md` already requires locking a contract before dependent
work starts; [cognitive-contracts.md](cognitive-contracts.md) is that lock.

**F0.B — freeze the baseline.** Without a measured "before", every later claim of improvement is an
opinion (`DOC 14` Wave 0 gate: *can you answer "is the new architecture better than the old?" with
data*).

### What was built

| Artefact | Notes |
|---|---|
| [cognitive-contracts.md](cognitive-contracts.md) | The canonical registry: package layout, lanes, task and contract types, knowledge tables, the five graphs, the operator algebra, the four relation axes, scopes and promotion, causality vocabulary, agents, the metric registry, the telemetry counters, the decision-fabric contract, and the open design items |
| This file | The continuity contract |
| `ai-svc/tests/baseline.py` + `baseline_f0.json` | The frozen *before*: every tool mapped to a digest of its own schema, every prompt section to a digest of its text, the cost classes, the lane vocabulary. Per item, not one hash — a single hash cannot see a swap |
| `ai-svc/tests/test_f0_baseline.py` | The gate on that snapshot. Names the tool that appeared, the one that vanished, and the prompt section that changed |
| `ai-svc/tests/benchmark_families.py` + `test_benchmark_families.py` | The eleven families of `DOC 16 §2` mapped onto the tests that actually cover them, with every gap naming the phase that owns it |
| Lane dimension on the agent gold set | `expects_lanes` on `GoldTurn`, `lane_violations`, and per-dimension scoring in the live harness |

### Verified on machine A

Measured on machine A, 2026-09-21, at `f34261d` plus this branch.

| Gate | Command | Measured |
|---|---|---|
| Test inventory | `pytest --collect-only -q -m ""` from `ai-svc/` | **6 485** collected · fast **6 202** · `slow` **271** · `agent_eval` **12** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 186 passed, 1 failed, 35 skipped, 283 deselected in 195.0 s** — 6 167 before this phase, so the 19 tests it adds are all accounted for |
| Retrieval baseline | `data/knowledge/retrieval_hits.json` (tracked) | recall@6 **0.8073**, MRR **0.6446**, n=109, 13 categories, 5 998 corpus chunks, measured 2026-09-17 with the reranker on |
| Tool inventory | `tool_spec.load_specs()` | **34** registered, plus the loop-owned `exit_plan_mode` and the discovery verbs |
| F0 baseline gate | `pytest -q tests/test_f0_baseline.py` | **7 passed**. Snapshot frozen at 34 tools, 23 prompt sections, 7 lanes |
| Benchmark family gate | `pytest -q tests/test_benchmark_families.py` | **7 passed**. 3 of 11 families COVERED, 5 PARTIAL, 3 with nothing |
| Agent-eval harness, offline | `pytest -q tests/test_agent_eval.py` | **17 passed**, 12 live rows deselected. 5 of the 17 are new |
| Frontend | `npx tsc --noEmit && npx vitest run` | **verified in CI, not runnable here.** `web/node_modules` is a partial install: `vitest` and `@testing-library/react` are absent while `next`, `react` and `@playwright/test` are present. `npm ci` fixes it. CI's `frontend` job is green, and nothing in this phase touches `web/`. **F14 was the first phase that did**, and the lesson it recorded is that the CI job is the gate to read for a `web/` change — it runs `npm ci`, `tsc`, `eslint`, `next build` and `vitest` — while machine A can only offer a no-new-errors comparison against `HEAD` |
| CI | PR #133 | **6 passing, 0 failing**, mergeable and clean — which is also the measurement that settled the six-jobs correction above |

**The one failure is environmental, not a defect.**
`tests/test_spill.py::test_the_owner_directory_does_not_spell_out_the_owner` asserts that no owner
name appears in a spill path. On this machine the developer's account name is part of pytest's own
`tmp_path` (`/private/var/.../pytest-of-<name>/...`), so the assertion sees it there rather than in
anything the code wrote. It passes in the container, which is why the canonical gate is the authority
on this test and a local run is not.

**Fixed in F4** — the guard's detector was scoped to the segments the spill layer actually builds,
so the fast suite is green here from F4 onwards. F0 through F3 record it because it is what those
runs measured; do not go hunting for it on a current checkout.

**A trap that cost a run here, so it does not cost one again.** `CLAUDE.md` tells you to export
`PLATFORM_DB_PATH` before running anything by hand — that rule is for plain scripts, and applying it to
pytest breaks `tests/test_production_db_guard.py::test_a_pytest_process_outside_this_tree_is_refused`:
the guard test spawns a subprocess which inherits the variable, so the production path it expects to
be refused is never reached and the refusal never fires. Test isolation under pytest is already
handled by `ai-svc/conftest.py`, which monkeypatches the settings rather than the environment. Run
pytest with `PLATFORM_DB_PATH` **unset**.

Frozen artefacts that later phases compare against, and must not be silently regenerated:
`data/knowledge/retrieval_hits.json` is the **per-question** vector. An aggregate cannot see a swap —
recall@6 reads the same whether the same 86 questions are answered or a different 86. Every family
added by a later phase copies that shape: comparison by named case, never an aggregate.

### DEFERRED to machine B — pending

*F0 wrote this heading before the convention settled; every later phase uses the
form above, and `tests/test_handoff_counts.py` reads it — so a heading that is
merely title-cased made F0's four rows invisible to the check that the ledger and
the phase entries hold the same set.*

| # | Command | Must produce | Done |
|---|---|---|---|
| F0-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green, and **zero skipped `slow` tests** (271 of them must run) | ☑ |
| F0-2 | `cd ai-svc && PLATFORM_EVAL_LIVE=1 .venv/bin/python -m pytest -q tests/test_agent_eval.py -m "" -s` | the live agent evaluation, committed as `agent_eval_run.json`; scored **per dimension**, not on an aggregate | ☐ |
| F0-3 | `python infra/checks/recalc_probe.py` on host **and** in the container | 2026-09-25: Windows 26.2.5.2 and image 25.2.3.2 agreed on all eight KPI values from `PHPP_EN_V10.6_Variants_AKTUELL.xlsx` to nine decimal places (heating demand `80.9877408`, primary energy `218.583519303`, peak load `31.491265162`) | ☑ |
| F0-4 | `cd web && npx playwright test` | green. Writes to the live local database; the isolated alternative is `infra/docker-compose.e2e.yml` | ☐ |

### Documentation corrections made in this phase

Prose that disagreed with the code. The documentation gate cannot catch these — it checks paths,
line citations and the identity header, not claims about behaviour.

| Corrected | Was | Measured |
|---|---|---|
| `slow` test count | `ci.yml` 221 · `infra/gate.compose.yml` 225 · `docs/development.md` "a handful of modules" | **271** (and 6 485 collected in total, against the "2,136" in `ci.yml`'s comment) |
| CI triggers and jobs | `deployment.md`: "pushes to `main`, `dev` and `rebuild/**`", "Three jobs" | `push: [dev]` + `pull_request` + `workflow_dispatch`; **five** jobs: `backend`, `frontend`, `image`, `audit`, `secrets` |
| Registered job types | `backend.md`: "Two types are registered, both needing a workbook"; `api.md` names two | **three**: `graph_compile`, `design_search`, `web_research` — and the third needs **no** workbook |

### The joint scoring of answer and citation

Closed, and worth stating precisely because the obvious reading of it is wrong.

The platform already refuses a figure whose cited reference holds a *different* value
(`citation_value_mismatches`), a bracket that resolves to nothing (`unresolved_citations`), and a
number absent from the ledger (`unbacked_numbers`). What none of those catches is a figure that is
**right and cites the wrong kind of source** — a limit quoted correctly off a workbook cell, where
only the corpus may cite the standard. Every existing check passes and the claim is still ungrounded.

`GoldTurn.expects_lanes` and `lane_violations` close that, as a subset assertion: a turn may draw on
more lanes than its row names, never fewer. Seven of the twelve gold rows now carry one — `corpus`
for the three criterion rows, `file_graph` for the two workbook rows, `exact_recalc` for the what-if
and the sweep.

**What it does not do:** prove the turn cited the right *passage*. That needs a per-passage gold set,
which belongs to family D and phase F4. A lane is the coarsest check that is honest, and it refuses
the failure the platform actually has.

Scoring is now **per dimension** — `tools`, `guarantees`, `row_usage`, `numbers`, `lanes`, `kpi` —
reported separately rather than as one verdict, because an aggregate hides the finding worth acting
on: a mean of 0.85 with 0.62 on one dimension reads as a pass, and the 0.62 is the story.

All five new checks were proved to go red for the right reason by breaking them on purpose:
neutering `lane_violations` reddens the wrong-source test, neutering `dimension_report` reddens the
report test, and a gold row naming a lane `app.evidence` cannot mint is rejected by name.

### Decisions this phase took

**Prompt identity** — closed. `DOC 05 §4` requires that a prompt cannot be held without identity, or
it cannot be rolled back by version. `baseline.prompt_sections()` gives each of the 23 sections a
text digest and `baseline_f0.json` freezes them, so a prompt change names the section it changed. A
whole-render hash was rejected for the reason a whole-catalogue hash was: it detects a change and
tells you nothing about it.

**Telemetry counters** — closed as a *contract*, in
[cognitive-contracts.md](cognitive-contracts.md), not as a module. Fifteen counters that nothing
increments would be one more half-feature; each is now assigned to the phase that produces the event
it counts. Two of them already exist in production under other names and must not be duplicated.

### Decisions this phase prepared but did not take

These need Alvaro's call, because each is either irreversible or changes the product surface.

**The four remaining orphan tables.** `workspaces` holds **147 rows** (`id`, `data`, timestamps) and
the other three — `monitoring_data`, `qa_blower_door`, `qa_joint_penalties` — are empty and together
form a commissioning-QA surface no current code creates or reads. Dropping a table with live rows is
destructive and outside what this phase should do unilaterally. `agent_checkpoints` is empty but its
columns (`ledger_step_id`, `state_json`) record the resumption shape that was intended, so it is
evidence for F1 rather than dead weight and should stay.

### What remains in F0

Every other phase entry ends with a section under this name, and F0 did not — which a reviewer
scanning the file would read as *nothing open*, the opposite of the truth. F0's remains are
written above under two headings it invented before the shape settled, and they are still open:

- **Four orphan tables**, one of which (`workspaces`) holds 147 live rows. Dropping it is
  destructive and is not a phase's call to make unilaterally.
- **The frozen baseline is a per-item vector, not an aggregate.** It has been deliberately
  re-frozen twice since — F6 added the 35th tool, F14 the eighth evidence lane — and each
  re-freeze named what moved. A re-freeze that does not is the failure mode.

### Prior art for F1 — read this before designing the task graph

The task ledger removed on 2026-09-08 was removed under a claim that it *"held 0 rows"*. Measured
2026-09-21 against the production database, read-only: it holds **372 ledgers and 1,179 steps**,
written between **2026-07-24 and 2026-08-17**. It was therefore wired at some point, ran for about
three and a half weeks against real turns, and was deleted on a false statement about its contents.
The table survives, orphaned. `ai-svc/app/memory.py` now carries the correction.

The step shape was:

```json
{"id": "3", "title": "Compute current overheating performance",
 "kind": "compute", "deps": ["1"], "status": "done",
 "result_summary": "Current overheating: 33.4% (limit ≤10%) — 3.3× over."}
```

What the data says, and it is two separate things:

| Measurement | Value | Reading |
|---|---|---|
| Ledgers using step dependencies | **364 of 372 (97%)** | the DAG was not theoretical — it was the normal case |
| Dependency edges | **870** | median 3 steps per ledger, max 7 |
| `kind` distribution | compute 564 · answer 317 · research 174 · propose 124 | matches `memory.STEP_KINDS` exactly |
| Ledgers marked `done` | 253 | |
| …of those, still holding `pending` steps | **144 (56%)** — 247 steps | **the plan was written and not driven to completion** |
| Steps ever marked `failed` | **1**, with a real reason | the status field was barely used to record trouble |

So the schema is not what needs redesigning; F1 can adopt this shape almost as-is, and should, because
870 real dependency edges are better evidence than a fresh design. What needs fixing is the half that
was missing: **nothing advanced the steps, and the ledger could be marked complete while most of them
stayed pending.** A plan object nothing drives is decoration, and this repository has now produced
that outcome twice — once here, once with the jobs runner that had no submission half. F1's
completion rule must therefore be a gate, not a convention: a task cannot reach `grounded` while a
dependency of it is unfinished, and `cognitive_tasks` must make that checkable in a query rather than
by reading prose.

---

## F1 — Cognitive types and the durable task graph

**Status:** complete in A · **branch:** `feature/cognitive-f1-task-graph` (stacked on F0)
**Design corpus:** `DOC 01 §9, §10, §24, §26` · `DOC 03 §1, §2, §4, §13` · `DOC 15 §2.4` · `DOC 14` W1

### What it is for

F0 read the 372 ledgers the deleted plan store left behind, and they settle the schema
question while posing a different one. The shape was right: 364 of 372 used step
dependencies, 870 edges, median three steps — the model itself plans in a DAG. The shape was
not driven: 144 of the 253 ledgers marked `done` still held steps at `pending`, 247 of them,
and exactly one step in 1,179 was ever `failed`.

So this phase is not a table with a status column. **It is the refusal.**

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/types.py` | `CognitiveTask`, `EvidenceRequirement`, the nine states of `DOC 01 §10` and a **closed** transition table |
| `app/cognition/task_graph.py` | The store. `cognitive_tasks`, `cognitive_task_deps`, `cognitive_task_evidence` |
| `app/cognition/operators.py` | All 34 operators of `DOC 03 §2`, mapped onto the tools that already exist |
| `app/cognition/turn_tasks.py` | The caller: records a durable turn as a task graph |
| Wiring in `app/async_turns.py` | `POST /ask/jobs` opens, records and closes the graph |

**The gate, in two independent halves.** `advance` refuses: the transition table is closed, so
nothing skips from `planned` to `grounded`, and reaching `grounded` with an unsatisfied
dependency raises `DependencyNotSatisfied`. And `audit_grounded_without_dependencies` finds a
violation anyway — one join, no Python — because a write path can be bypassed by a migration, a
manual repair or a future writer. **A non-empty audit result is a defect, not a report.** That
second half is what the last attempt had no way to do: finding out those 144 plans were wrong
took a script written three weeks after the store was deleted.

`SATISFIED_STATES` is one state, not five. Five are terminal; only `grounded` means the
obligation was met.

### Decisions worth knowing before extending it

**The dependency is a row, not a JSON list.** `cognitive_task_deps` exists so the gate is a
join. An invariant only Python can check is an invariant a migration can break.

**`jobs` could not just grow a column.** It is flat *and* it is a queue — one row per unit of
execution, content-keyed so a duplicate compile is refused. A task is a unit of obligation, and
one durable turn is one job and many tasks. Adding edges there would have made the queue's
dedupe logic answer questions about evidence.

**The recorded edges are not sequential, on purpose.** Making each tool call depend on the
previous one would be fabrication: the 870 real edges were written by a model *declaring* a
plan, and observing that `check_compliance` ran after `read_file` says nothing about whether it
needed it. The edge that is real is that the turn's answer depends on every result admitted into
it, so the root gains one dependency per operation. When a tool fails the turn cannot be
grounded — it ends `insufficient`, honestly.

**The caller is the durable path, not `POST /ask`.** `DOC 01 §40` keeps the interactive answer
path unchanged in this wave, and a recorder in a streaming turn can cost a reader an answer.
`test_turn_tasks.py` asserts both directions: that `async_turns.py` still calls the recorder,
and that `brain.py` does **not**.

**The recorder swallows its own failures.** Every entry point returns `None` rather than raising
into `run()`. The trade is one-directional and deliberate: losing a task row is an observability
gap, losing a turn that was already computed and paid for is a defect.

**Six live tools map to no operator** and `for_tool` returns `None` for them. A false
`operator_id` on a span is worse than none.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| Task graph | `pytest -q tests/test_task_graph.py` | **24 passed** |
| The wiring | `pytest -q tests/test_turn_tasks.py` | **13 passed** |
| Wave 1 exit criterion | `pytest -q tests/test_wave1_representability.py` | **37 passed** — all **12 of 12** critical intents represented, driven to terminal through the real machine, and blocked by the gate while an operation is unfinished |
| Isolation unaffected | `pytest -q tests/test_isolation_order.py tests/test_production_db_guard.py tests/test_conversations.py tests/test_memory.py tests/test_db.py` | **93 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 260 passed, 1 failed, 35 skipped, 283 deselected in 202.2 s** — 6 186 before this phase, so the 74 tests it adds are all accounted for. The one failure is the same environmental one recorded under F0 |

The gate was proved load-bearing by breaking it three ways: widening `SATISFIED_STATES` to all
terminal states makes unfinished work read as done; opening the transition table reproduces the
previous store's bug directly; and in both cases the audit query still finds the violation.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F1-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F1 adds a table to the shared database, so the `slow` suites that touch it are the ones this cannot verify here | ☑ |

### What remains in F1

- `operator_id` has a definition — the step id of a logical form — and **nothing writes one yet**,
  because no logical form exists until F3. `record_operation` sets it to `None` rather than
  inventing a value. `DOC 14` Wave 2 needs it on a span; F2 should read it from the task row.
- Concept ids are named in Wave 1's list and belong to F4's canonical layer; nothing here mints
  one, and inventing an id scheme before the layer that owns it would be the wrong order.
- Typed agent messages (`DOC 01 §24`) wait for agents to exist (F9).
- No route exposes the graph. Deliberate: the first reader should be F2's traces, not a
  speculative endpoint.

---

## F2 — Observability first

**Status:** complete in A · **branch:** `feature/cognitive-f2-observability` (stacked on F1)
**Design corpus:** `DOC 08` complete · `DOC 14` W2 · `DOC 16 §3` · `DOC 17 §8`

### What it is for

The largest verified gap in the repository. `app/otel.py` was 139 lines of no-op whose
docstring claimed it emitted `agent.turn`, `chat` and `execute_tool` spans. It emitted none,
nothing called it, and the exporter defaulted to off — so the claim survived for months because
no test could contradict it. `settings.py` had already recorded the discrepancy in a comment.

Without traces there is no Brain D, no optimisation lab, no meta graph, and no way to show that
any later phase worked. It goes after F1 because a span has to carry a `task_id`, and F1 is what
makes one exist.

### What was built

| Artefact | Notes |
|---|---|
| `app/otel.py`, rewritten | The twelve span names of `DOC 08 §2` as a **closed** vocabulary, the eight `arx.*` attributes of §4, the eight shared ids of §3, and the three privacy modes of §6 |
| `settings.OTEL_PRIVACY` | Read through `settings.py`, not `os.environ`, so `PLATFORM_OTEL_PRIVACY=` means unset rather than a mode called empty string |
| Instrumentation | `brain.py` (turn, tool, evidence admission), `rag.py` (retrieval), `cognition/turn_tasks.py` (task, verify) |
| A `memory` exporter | Which is what makes `DOC 08 §17`'s criteria assertable in CI with no collector |

### The one design trade worth understanding

**Spans on the loop are linked by shared id, not by OTEL parent context.** `stream_reply` is a
~1,700-line async generator that yields from inside its round loop. Wrapping it in a `with` would
mean re-indenting the whole answer path — the one thing `DOC 01 §40` says this wave must not touch
— and holding an OTEL context across `yield` boundaries in a generator a consumer may abandon is
its own class of bug.

So `otel.record()` emits a finished span carrying `turn_id`, and reconstruction is a query over
`turn_id` and `task_id` rather than a walk of a parent pointer. That is what `DOC 08 §3` asks for
anyway — the same two ids in the trace, in `turn_events` and in `cognitive_tasks` — and it is what
makes a trace joinable to the record of what a turn was allowed to claim. **The cost, stated:** a
viewer will not draw a nesting tree for the loop's spans, only for the ones opened with `span()`.

### The three promises, and how they were proved

1. **Tracing off changes nothing.** Proved on a real turn, not in the abstract: the same scripted
   loop runs twice, tracing off then on, and the event streams are compared event for event.
2. **A span can never break a turn.** A failing exporter, a hostile attribute, a rejected status —
   the body still runs, and an exception from the body still propagates. Proved by installing a
   tracer that raises on every call.
3. **No secret, no PII, no raw owner.** An allow-list, not a deny-list: a deny-list of
   secret-looking names is a guess about what the next caller will pass. Proved by opening the
   allow-list and watching `api_key` reach the exporter, and by replacing
   `owner_scope_class` with the identity function and watching an email address become an
   attribute.

An exception's **type** is recorded, never its message: an exception string carries paths, cell
values and occasionally a provider's echo of the prompt.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The six criteria of `DOC 08 §17` | `pytest -q tests/test_otel.py` | **25 passed** |
| The loop is unharmed | `pytest -q tests/test_brain.py` | **217 passed** |
| Settings AST gate accepts the new variable | `pytest -q tests/test_settings.py` | **282 passed** |
| Overhead | in `test_otel.py` | under **2 ms** per recorded span; under **50 µs** per call with tracing off |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 287 passed, 1 failed, 35 skipped, 283 deselected in 193.4 s** — 6 260 before this phase. The +27 is 25 from `test_otel.py` and **2 the settings gate grew by itself**, because it parametrises over the env vars `settings.py` declares and `PLATFORM_OTEL_PRIVACY` is one more |

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F2-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks: this phase touches `brain.py` and `rag.py`, so the `slow` suites are the ones it cannot verify here | ☑ |
| F2-2 | `PLATFORM_OTEL_EXPORTER=console` against a real turn on the deployed host | spans in the container log carrying a `turn_id` that matches the same turn's rows in `turn_events`. **The reconciliation criterion of `DOC 08 §3` can be asserted in-process here but only demonstrated there** | ☐ |

### A guard that already existed, and caught this phase

`tests/test_telemetry.py` held two checks written when the spans did not exist, and both fired.
Neither was wrong in spirit; both had premises F2 invalidated, and updating them was part of the
work rather than an obstacle to it.

`_span_sites()` looked for `start_as_current_span(`, `start_span(` and `otel.tracer` — the shapes a
caller would use against a tracer **object**. The facade exposes functions instead, precisely
because the old global was rebound inside `setup_otel()`. The detector now knows `otel.span(` and
`otel.record(` as well, and finds six call sites. The old shapes stay in the pattern: reaching
around the facade is still worth detecting.

`test_the_tracer_default_matches_whether_anything_traces` asserted that once spans exist the
default must stop being `none`. That was right when there was no reason not to export. F2 has one,
so the assertion was rewritten around the invariant that actually matters: **spans must not be
unexercised.** If they exist, something must drive them through a real exporter in a gate — which
is what `memory` is for — and the test now checks that by recording a span and reading it back.
Production keeping `none` is allowed and must be *explained*, which the failure message asks for.

`test_no_document_claims_spans_that_do_not_exist` fired on this very file, because explaining what
the old docstring got wrong means naming `agent.turn` and `execute_tool`. The trigger is now the
claim verb beside the name on one line, rather than the name anywhere in the file — so a document
may discuss a name it must not assert. Proved still able to fail by appending `emits
\`agent.turn\`` to a live document and watching it go red by name.

### What remains in F2

- **Five of the twelve spans are declared and unemitted**, because what they describe does not
  exist yet: `cognitive.route` and `planner.decompose` (F3), `experience.retrieve` (F8),
  `agent.invoke` (F9), `research.mission` (F6). `answer.synthesize` is folded into the turn span
  for now — the loop has no separable synthesis step to wrap.
- **No exporter reaches a collector.** `otlp` is deliberately refused rather than silently
  falling back to console, because the package is not in `requirements.lock.txt` and a collector
  is a *resident* process on a host with roughly 1.2 GiB of headroom. Wiring one is a deployment
  decision with a memory budget — and by this plan's own rule, a resident component pulls F15
  forward rather than riding along.
- **The datasets and evaluators of `DOC 08 §7–§8` are not built.** Six named datasets and seven
  deterministic evaluators belong with the optimisation lab that consumes them (F12); building
  them here would be six empty registries.
- **Phoenix is not integrated and must not be imported.** `DOC 17 §8` records its Elastic
  License 2.0, and `DOC 08 §15` requires the backend to serve with it down.

---

## F3 — Evidence-gap planner and logical solver

**Status:** complete in A · **branch:** `feature/cognitive-f3-planner-solver` (stacked on F2)
**Design corpus:** `DOC 03` complete · `DOC 13 §4` · `DOC 14` W3 · `DOC 05 §8`

### What it is for

`DOC 03 §0` splits the work: the planner asks *what evidence is missing*, the solver asks *what
typed operations obtain it*, and `DOC 13 §4` insists these are layers rather than alternatives —
PIKE is not chosen instead of KAG. `DOC 03 §13` R3 requires the solver to run **in shadow** while
the existing loop executes, which is also what keeps the answer path untouched in this wave.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/logical_form.py` | The plan as a validated structure. `LogicalForm`, `Step`, and the refusals |
| `app/cognition/pure.py` | The seven pure operators, the only ones with no tool |
| `app/cognition/planner.py` | Routes and contracts — doctrine as types |
| `app/cognition/solver.py` | Obligation → cheapest operator that actually discharges it |
| `app/cognition/recovery.py` | Error code → authorised recovery, keyed on codes the platform emits |
| `app/cognition/shadow.py` | The comparison Wave 3's gate is written in |

### Why the planner is deterministic

The obvious build is an LLM that proposes obligations. Three reasons it is the wrong first version,
and none is caution: it would be **unverifiable on this machine**, so its behaviour would be a
claim; `DOC 03 §13` orders contracts before the thing that fills them; and `DOC 05 §8` names task
decomposition as optimisation target D, which needs a measured predecessor or the comparison has
nothing on its left-hand side.

### Two bugs the smoke test found, and what they revealed

Running the solver over the five routes and reading what it chose found both. They are pinned as
tests.

**It picked `CHECK_COMPLIANCE` to answer "why is this number what it is".** Cheap, correct lane,
and an answer about criteria rather than about the path. Six workbook operators mint `file_graph`
and they answer different questions — so a **lane is too coarse to choose with**.
`EvidenceRequirement` gained an `operators` field, which is **not in `DOC 03 §4`**: cost is the
tie-breaker among operators that actually answer the obligation, which is what `DOC 03 §11` means
and not quite what it says.

**It picked `SEARCH_DESIGN` to produce a KPI.** That operator mints `exact_recalc` and its cost
class is `cheap` — because it returns a **job handle** rather than a number. On price alone it wins
every optimisation obligation and the plan never sees a KPI. `Operator` gained `asynchronous`, and
such operators are excluded unless an obligation names one.

### The recovery table is not the corpus's

`DOC 03 §10` lists eight failures. Measured against `evidence.ERROR_CODES`: **four do not exist** —
`NO_MATCH`, `WEAK_RETRIEVAL`, `CONTRADICTED_EVIDENCE`, `TEMPORAL_AMBIGUITY` — while the platform
emits **26** codes, 22 unmentioned by the document. Building the documented table would have wired
recovery for errors that never fire while leaving the real ones unhandled, which is the old gold
set's failure exactly. So the table is keyed on real codes, the four absentees are recorded as
mappings (`NO_MATCH` → `UNKNOWN_TARGET` / `AMBIGUOUS_TARGET`, which the platform keeps apart) or as
F5, and **13 of the 26 have no policy** and are reported rather than improvised.

**A permission refusal never has a recovery.** `OWNER_SCOPE` and `FS_SANDBOX_DENIED` are terminal
with an empty operator tuple, asserted over the set so a security code added later inherits the
rule. `RECALC_UNVERIFIED` is terminal for a different reason: if the unmodified copy cannot
reproduce its own values the platform reports **no KPI at all**, so there is nothing to recover to.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| Plan body | `pytest -q tests/test_logical_form.py` | **27 passed** |
| Pure operators | `pytest -q tests/test_pure_operators.py` | **22 passed** |
| Planner, solver, recovery | `pytest -q tests/test_planner_solver.py` | **41 passed** |
| Shadow mode | `pytest -q tests/test_shadow.py` | **22 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 399 passed, 1 failed, 35 skipped, 283 deselected in 208.9 s** — 6 287 before this phase, and the +112 is exactly 27+22+41+22 |

`ARITHMETIC`'s minted refs were checked end to end against the O3 admission the platform already
runs — accepted with their inputs present, refused without them.

### Two more existing guards fired, and both detectors were conflating two things

`test_tool_timeout_has_exactly_one_producer` matched `Recovery(code="TOOL_TIMEOUT", …)` in the
recovery table. That table **declares a policy** for the code and produces none of them, and the
regex cannot tell "I emit this" from "my policy for this". Excluded by module name with the reason
stated — the same distinction `test_telemetry._span_sites()` already makes by excluding `otel.py`,
because the module that defines spans is not a site that creates one. Excluded rather than
loosened, so a second real producer still turns it red; proved by adding one elsewhere.

`test_every_production_computed_ref_names_a_reviewed_input_expression` is the strongest guard in
the repository and it says how to satisfy it: *not* by editing the dict, but by running the
producer, handing its published evidence to `unresolved_computed_inputs`, checking the result is
empty, and then recording where the named refs are published.

Done that way, and `op_arithmetic` is the first site that **does not publish its own inputs** —
worth reading rather than pattern-matching against the rows above it. `refs` comes from the
`ref_id` of each input row, and every row is evidence the turn already admitted: the operator
computes over the ledger rather than producing anything to go in it, so it has nothing to publish.
The inputs resolve against the turn's own ledger, which is what `brain._admit_refs` already passes
as `resolvable`. A row carrying a `ref_id` the turn never admitted is refused at admission, which
is the outcome it should have, and `test_pure_operators.py` asserts both directions.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F3-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks | ☑ |
| F3-2 | Read the shadow comparisons from real turns on the host | **Wave 3's actual gate**: contract completion up and unplanned operators down against the pre-F3 baseline. The comparison is computed here; only real traffic supplies the population | ☐ |

### What remains in F3

- **The solver is in shadow and must stay there this wave.** `test_shadow.py` asserts `brain.py`
  does not import the planner or the solver, in both directions.
- **Independence is not checked.** `research` declares `min_count=2` for corroboration and
  `satisfied_by` counts refs **in the lane**, not distinct sources, so two passages from one page
  satisfy it. That is `CROSS_VALIDATE_CLAIM` and it is F6.
- **Recovery is a table, not a loop.** Nothing consumes it yet: the agent loop owns retry and
  background landing with its own budget, and a second retry policy that could not see the same
  deadline would double-spend it. Wiring it belongs with the executor.
- **The step arguments are empty.** `solve` emits steps with `args={}` — the operator is chosen,
  the coordinates are not, because filling them needs the concept layer (F4) to turn a word into a
  coordinate. A plan with invented arguments would validate and then fail on contact.

---

## F4 — The canonical semantic layer

**Status:** complete in A · **branch:** `feature/cognitive-f4-semantic-layer` (stacked on F3)
**Design corpus:** `DOC 01 §6, §12.1, §26` · `DOC 15 §5` · `DOC 02 §2.2` · `DOC 03 §2, §12` · `DOC 14` W4

### What it is for

`DOC 15 §5`'s bridge: one concept resolves to its binding in Brain A, its definition in Brain B,
its project context in Brain C and its skills in Brain D — **without mixing authority**. Wave 4's
exit criterion is that last clause, so it is what the tests are built around. Resolving three
facets is bookkeeping; resolving them into three separately-labelled answers is what stops a
workbook cell from answering a question about Body E.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/concepts.py` | 15 concepts, namespaced `phpp.*`, each with a unit family, PHPP's defined names, corpus vocabulary and the user's words in three languages. `validate()` runs at import |
| `app/cognition/bindings.py` | `workbook_bindings`, `knowledge_concepts`, `knowledge_aliases`. `resolve()` returns one field per brain |
| `solver._args_for` | A workbook coordinate comes only from a reviewed binding; corpus queries come from Brain B. An unbound or unknown explicit concept is refused instead of becoming an argument the selected tool does not accept |
| `concepts.corpus_query(…, related_to=…)` | What makes `SEMANTIC_GRAPH_PATH` reachable — the only use of a semantic path this phase permits |

### The gate is an absence

`Resolution` has `brain_a`, `brain_b_query`, `brain_c`, `brain_d` and **no merged field**. The
cheapest way to violate Wave 4's criterion is a convenience property returning "the answer", which
would then be a workbook cell answering a question about the standard — so `.value`, `.answer`,
`.best`, `.result` and `.merged` are asserted absent over the dataclass, not merely unwritten.

A relation never widens the workbook facet either. `resolve(…, related_to=…)` widens **only** the
Brain B query: answering about shading with the solar-gains cell because the two are related would
flatten authority along a second axis that the no-merged-field test cannot see.

`locate_concept` accepts a natural-language `query` and returns ranked workbook candidates. Those
candidates are not reviewed bindings. The solver does not yet express a lookup → review → read
dependency, so it must refuse a plan whose chosen workbook operator has no binding; it cannot put
the concept id in an argument and claim the operator will resolve it. When the caller explicitly
chooses `LOCATE_CONCEPT`, `_args_for` supplies its required `query` field.

### No embeddings, and it is not caution

Inherited from `phpp_concepts.py`, which refused them on a measurement: the runtime encoder is
`bge-small-en-v1.5`, it is English-only, and it has no representation of `Verschattung`. A
localised PHPP is full of those. So this layer **extends the existing lexicon by key** rather than
restating it — the two cannot drift, and a `lexicon_key` typo is a hard import failure rather than
a concept that silently has no workbook vocabulary, which would look exactly like a workbook that
does not mention it.

### The gap the smoke test found

`"puente termico"` resolved to **nothing** — on a platform with a Spanish end-to-end spec and a
Spanish row in its agent gold set. Now there is `user_terms`, kept deliberately apart from the
workbook `aliases`: PHPP itself is English and German, and a Spanish word in the alias table would
claim a defined name exists under a name Body E never shipped. Three languages resolve; the Spanish
vocabulary is only as wide as the terms that are unambiguous.

### Wire-or-delete, applied to my own code

`concepts.path_between()` had **zero callers outside its tests** — the pattern this repository has
been bitten by twice. It is `SEMANTIC_GRAPH_PATH`, the operator F4 owns, and it has no tool and
mints no lane on purpose (`DOC 03 §12`: a relation in the graph is not evidence). So its only
legitimate use is widening a corpus **query** along a reviewed path, and that is now wired through
`variables["relates_to"]` → `resolve` → `corpus_query` → a step's argument.

**Capped at one intermediate, and the cap is a measurement.** 23 of the 105 concept pairs are
joined only by a two-intermediate path, and those are connectivity rather than explanation:
`shading → heating_demand` runs through `windows → thermal_bridge`, so an uncapped query asks the
corpus about `f_Rsi` to answer a question about solar shading. Beyond one hop the endpoints alone
are the honest query — the concepts are related and this table does not know how.

F1 wrote seventeen `owner_phase` strings and **nothing ever read them**, so a phase could ship
while still naming itself as future work. `test_concepts.py::test_no_operator_still_names_a_phase_that_has_shipped`
now closes that, with `CLOSED_PHASES` to extend as each phase lands.

### Two bugs the tests found in this phase's own code

`validate()` compared `len(_BY_ID)` against `len(CONCEPTS)` — a stale import-time index, which
masked the three checks below it. And `bind()` stored the raw `concept_id` (`"roof"`) while every
reader normalises (`"phpp.roof"`), so rows were written and silently never found again.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| Concepts, bindings, the F4 gate | `pytest -q tests/test_concepts.py` | **46 passed** |
| Cognition, all eight modules | `pytest -q tests/test_concepts.py tests/test_planner_solver.py tests/test_logical_form.py tests/test_pure_operators.py tests/test_shadow.py tests/test_task_graph.py tests/test_concept_index.py tests/test_benchmark_families.py` | **200 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 446 passed, 0 failed, 35 skipped, 283 deselected in 206.3 s** — 6 400 selected before this phase, and the +46 is exactly `test_concepts.py` |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |
| Test isolation, **measured not assumed** | inspect `data/arx.sqlite3` after the suite | **27 tables, none of them F1's or F4's.** The plan records that `phpp_graph_store` bypassed `guard_production_db` and put 2 212 rows and 31 MB of artefacts into the live database from tests. Adding `task_graph` and `cognition_bindings` to `conftest.py`'s `stores` tuple held: the live file's mtime never moved through any of these runs |

**Zero failures for the first time in this sequence.** F0 through F3 each recorded "1 failed" as
environmental: `test_spill.py::test_the_owner_directory_does_not_spell_out_the_owner` scanned the
whole absolute path for the owner's name, and this machine's home directory **is** a person's name
— `pytest-of-user` made it red while the owner segment was a perfectly good digest.
The guard was right and its detector over-reached into ancestors the spill layer does not build;
it is now scoped to the owner directory and the file name, and proved still able to fail by making
`_owner_dir` return the raw address. Machine B should no longer expect that row.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F4-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F4 adds three tables to the shared database | ☑ |
| F4-2 | `cd ai-svc && .venv/bin/python -m pytest -q -m "" tests/test_concepts.py` then seed from the target workbook's named ranges | Report binding coverage for the exact workbook being deployed. On the locally available `034_PHPP_EN_V10.6_easyPH_New2.2_FloraWindows.xlsx`, seeding its **2,244** defined names binds **1/15** concepts (`phpp.heating_demand`); the target CEO workbook remains to be measured | ☐ |

### What remains in F4

- **Fifteen concepts is a start, not the vocabulary.** The registry covers the KPIs, the envelope
  and the four criteria; PHPP has hundreds of named ranges. Widening it is data entry against the
  workbook, and each addition must carry its `lexicon_key`, its unit family and its corpus terms
  or `validate()` refuses it.
- **Only one of fifteen concepts binds in the local PHPP sample.** The measurement above is specific
  to that workbook and its hand-written defined-name list; do not present it as coverage on other
  PHPP versions. Until each target workbook is measured, unbound Brain A facets stay empty and the
  solver refuses workbook reads for them.
- **The Spanish terms are the unambiguous ones only.** Widening that list is work for someone who
  reads Passive House Spanish; a wrong alias resolves a user's question to the wrong concept, which
  is worse than not resolving it.
- **`solar_gains` does not exist, and its absence is visible.** Shading affects heating demand
  through solar gains, so the shortest prescribed path detours through the window and its thermal
  bridge. The cap makes that harmless rather than correct. The fix is a concept, not a longer path.
- **One concept variable per plan.** A compliance plan wants two — the value and its limit — and
  `variables` carries one, so the corpus step gets the value's query rather than the criterion's.
  A weaker query, not a wrong one: both terms sit in the same corpus neighbourhood. A per-step
  concept belongs with the planner that decides steps.
- **`brain_c` and `brain_d` are always empty**, and say so through `pending_facets`. They are F5
  and F8. The fields exist now so that filling them cannot become a merge.
- **Unit conversion does not exist.** The families are enumerated and kept apart; nothing converts
  between them, because nothing needs to yet and a conversion table written before its caller
  drifts from the workbook's own arithmetic.

---

## F5 — Brain C, the temporal context graph

**Status:** complete in A · **branch:** `feature/cognitive-f5-temporal-context` (stacked on F4)
**Design corpus:** `DOC 02` complete · `DOC 01 §20–22` · `DOC 06 §5` · `DOC 13 §2` · `DOC 14` W5

### What it is for

`DOC 02 §1` opens with the representation it wants replaced — `Product X.lambda = 0.032` — and the
reason is not tidiness. A store that keeps only the latest value cannot answer *what did we believe
when we advised this*, and that question is the whole of decision audit.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/temporal.py` | The store: episodes, entities, facts, fact relations, fact-episode attestations. Bitemporal, tenant-scoped, append-only |
| `app/cognition/project_history.py` | The caller. A memory-block write becomes an episode and a fact, so the previous value survives |
| `GET /memory/{scope}/{label}/history` | The read. Every value a block has held, with dates and followable sources |
| `memory.upsert_block(..., owner=…)` | One optional argument, and the write is otherwise unchanged |

Five tables. Three are `DOC 02 §6`'s; two are not, and both are recorded in
`docs/cognitive-contracts.md §6` with the reason.

### The defect it fixes, which was already deployed

`app/memory.py` keeps five blocks per project, two of them named `decisions_log` and `assumptions`
— two of the twenty-one entity types `DOC 02 §2.2` prescribes. Its write is
`ON CONFLICT(scope, label) DO UPDATE SET value = excluded.value`. It **overwrites**, so when a
project's airtightness target moved from 0.60 to 0.45 the 0.60 was gone, and so was the date. That
is `DOC 02 §1`'s incorrect representation sitting in the one store whose content is literally
decisions.

Brain C does not replace it (`DOC 02 §4` — *no replica*). The block stays pinned, capped at 800
characters and read by the answer path exactly as before; the history is the new part.

### Two arguments, not one, and the bug that proved why

`facts_at(as_of=…, known_at=…)`. A single-argument `as_of` reads as bitemporal and is not: it
answers *what was true then according to everything we know now*, which silently uses information
that did not exist yet — the trap `DOC 16 §2` family E is built around and one of `DOC 02 §14`'s
eight gates.

The first version wrote the naive pair: the valid window, AND `invalidated_at > known_at`. Smoke
tested on `DOC 02 §3`'s own example it answered **nothing was true in August**, when what Platform
believed in August was the April datasheet. `valid_to` is itself a datum and it was written at a
system time: this store closed April's window in September, retroactively, when May's spec turned
up. So valid time is read *through* the system clock — the closure applies only if it was known.
The four-row truth table is pinned in `test_the_bitemporal_truth_table`.

### The second bug, same method

Restating the same value created a **second open fact**. Three statements of one target left three
rows all claiming to be current and `facts_at` returned the value twice. `DOC 02 §7`'s first
outcome is *same → attach evidence*: the existing fact gains another provenance, which a single
`source_episode_id` cannot hold. Hence `knowledge_fact_episodes`, and `independent_sources` counting
**content hashes** — the same datasheet behind a mirror is one document, and counting it twice is
the appearance of corroboration rather than corroboration.

Both were found by printing what the store answered instead of asserting the shape it returned.

### `trust_tier` is closed, and it is not a score

An open design item assigned to this phase. `DOC 06 §5` gives eight source classes and one sentence
that decides the design: *jerarquía contextual, no score único* — the manufacturer is the authority
on its own declared dimensions and **not** on an independent comparison of its own performance. So
`trust_tier` resolves to the source class, which is a property of the episode, and the ranking lives
in a table keyed by claim kind. `prefers(a, b, claim_kind=…)` returns `None` for two sources of the
same class, because two distributors disagreeing is not resolved by authority and returning one of
them would collapse the conflict.

A project's own note is `forum_community`, the weakest class. `DOC 06 §5` has no class for *our own
project record*, and the consequence of choosing the nearest honest one is that a project note can
never outrank a datasheet for a product fact.

### What my own test found

`source_ref(fact_id)` and `corroboration(fact_id)` took an id and returned somebody's source URI
with **no owner anywhere** — safe only because the ids are random, which is not an authorisation
model. It is the shape of the `/memory/{scope}` incident recorded in `app/main.py`: *a 200 for
anybody who could name a scope*. Every id-keyed call is owner-checked now, reads and writes both.

Isolation is one SQL predicate that every scoped read uses, asserted by parsing the module rather
than by behaviour — a query that forgets half the predicate passes every behavioural test that
happens not to exercise the shape it forgot. `assert_fact` is exempt **because its comparison must
be narrower**: it excludes `approved_global`, since one project restating a value must not close a
globally approved fact's window. Both halves of the predicate break their own test independently.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The store | `pytest -q tests/test_temporal.py` | **32 passed** |
| The caller | `pytest -q tests/test_project_history.py` | **12 passed** |
| Owner isolation, whole matrix | `pytest -q tests/test_owner_scoping.py` | **216 passed** — 213 before, and the 3 are the new route in the authorisation matrix |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 493 passed, 0 failed, 35 skipped, 283 deselected in 198.6 s** — 6 446 before, and 32+12+3 = 47 |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Six of `DOC 02 §14`'s eight gates are asserted here. *Retrieval above baseline* needs a population
and is deferred; *memory and latency within budget* is deferred because a number from this machine
is not a number from the VPS.

### Two existing guards fired, both right

`test_logical_form.py::test_an_unimplemented_operator_is_refused_and_names_its_phase` spelled `"F5"`
by hand. The refusal works and now names F6; the expected phase is read from the registry, which is
all the test ever meant to assert.

`test_owner_scoping.py::test_every_owner_taking_route_is_covered_by_a_case_or_named_as_an_exception`
caught the new route immediately. It got a case rather than an exemption: the history publishes
strictly more than the block does, so it must be scoped at least as tightly.

### A trap in the break-on-purpose method, worth knowing before the next phase

Proving a guard can still fail means breaking it, running it, and restoring. If the restored file
has the **same byte size** as the broken one and lands in the **same second**, CPython validates the
cached bytecode by `(mtime, size)` and loads the broken `.pyc` — so a guard that was fixed reads as
still red. It happened here on a precedence table where the break reordered the same eight strings.
Call `os.utime(path, None)` after restoring, or clear `__pycache__`.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F5-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F5 adds five tables to the shared database | ☑ |
| F5-2 | With the stack up: write a memory block through the copilot, then `GET /memory/{scope}/{label}/history` | **the history on a real turn**, and the memory and latency half of `DOC 02 §14`'s gate: the store adds five tables and one write per block to a host with ~1.2 GiB of headroom. A number from machine A is not that number | ☐ |

### What remains in F5

- **The four temporal operators are unimplemented and now name F6**, not F5, and the reason is one
  thing in each case: an **evidence lane**. Every one has a store call behind it, but an operator is
  something a plan executes, so it needs a tool, and a tool returning a fact needs a lane to admit
  it under. A project's recorded decision is none of the seven deployed lanes, and guessing would
  put it in the same lane as a Body E passage. Recorded as an open design item assigned to F6, where a
  temporal read first has a consumer: cross-validating a research claim against what the project
  already believes.
- **No fact extraction from text.** `DOC 02 §11` wants `web_research` to produce episodes with
  extracted claims and `DOC 02 §12` wants project documents to do the same. Both need
  `EXTRACT_CLAIMS`, which needs a model. Everything written here is written by a caller that
  already knows the subject, the predicate and the object.
- **Entity resolution is exact-match only.** T3 of `DOC 02 §13` needs a merge record, an approver
  and an undo, which `docs/cognitive-contracts.md §15` still lists as undesigned. An exact match
  cannot merge two suppliers by accident; a fuzzy one with no undo can.
- **T5 and T6 are untouched on purpose.** The graph-backend benchmark against Graphiti, FalkorDB
  and Neo4j is an implementation choice (`DOC 13 §11`) to be decided by measurement against the platform's
  own corpus. T1 requires the first phase to run without a graph server, and it does.
- **`promote` has no route.** Global promotion is never autonomous (`DOC 02 §10`,
  `docs/cognitive-contracts.md §14`), so it is a function a person's action calls — and the person
  has no button yet. The admin review queue for `web_knowledge` is the precedent to follow.
- **History starts when the recording starts.** A scope written before F5, or written without an
  owner, has an empty history. Back-filling it would mean inventing dates. Measured on this
  machine's copy of the database: **65 `memory_blocks` rows already exist**, and each one's timeline
  begins at its next write — so the first few days after this deploys will show current values with
  no past, which is correct rather than broken.
- **The live database is untouched by these runs**, checked rather than assumed: 27 tables, none of
  them F5's, and the file's mtime never moved. F5 is the first phase to wire a write into a
  production path, so `conftest.py`'s isolation mattered more here than anywhere before it.

---

## F6 — Research missions

**Status:** complete in A · **branch:** `feature/cognitive-f6-research-missions` (stacked on F5)
**Design corpus:** `DOC 06` complete · `DOC 01 §20, §31` · `DOC 02 §8, §11` · `DOC 14` W6

### What it is for

`DOC 06 §0` separates two operations that look adjacent: a **web lookup** answers one question, a
**research mission** is structured, multi-question, ends on coverage and persists claims. *No toda
consulta web merece una misión.*

The deployed `web_research` is **neither**: it is a bounded same-domain crawl from a seed URL, and it
takes a URL. A mission takes an objective. Both exist now, along with `web_search` and `web_open` as
`DOC 06 §17` requires; nothing was replaced.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/research.py` | The engine: mission contract, deterministic planner, acquisition contract, cross-validation, coverage, freshness, five tables |
| `job_types._research_mission` | The fourth registered job type. Resolves its own workbook and every coordinate — never from the caller |
| `start_research_mission` | The 35th tool. Returns a job handle, mints no evidence |
| `phpp_graph_store._seed_concept_bindings` | **The half F4 was missing** — see below |

### The one phase this machine can verify least, and what that turned out to be good for

There is no `BRAVE_SEARCH_API_KEY` here, so `web_search.configured_provider()` returns `None`. The
gold missions of `DOC 06 §18` are machine B's to measure.

It also made two of the document's own requirements testable **for real** rather than with a double:

  * `DOC 06 §10` wants *un resultado útil y explícitamente incompleto*, so a mission that cannot read
    a source reports a coverage gap with a reason;
  * but a mission that cannot search **at all** must refuse to start, because an empty report wearing
    a mission's shape tells the user the mission ran. `test_a_mission_refuses_to_run_with_no_search_provider`
    asserts that against this machine's actual configuration, and says so, so a machine with a key
    should skip it rather than silently invert it.

### Workbook-first is a refusal (`DOC 06 §3`)

The document writes out the anti-pattern in full — *user says "better window" → search best windows
globally*. So a supplier or product mission with **no workbook anchor is refused**, and an anchor
needs a **coordinate that came from F4's binding table**, not from the caller: a caller-supplied
address is a caller's claim about the file.

Where an anchor's target *number* came from is carried rather than flattened:
`value_source: "workbook" | "caller"`. That is this repository's own doctrine — a limit from
`toolkit._PH_CRITERIA` is published as `limit_source: "body_e_constant"` and an answer may never flatten
it. A mission constraint is a query and never evidence, but a caller who typed 0.58 for 0.85 gets
plausible wrong suppliers, and the report has to be able to say which it was. Nothing resolves the
number from a compiled graph yet, so every value today is `caller`.

### The half F4 was missing, found by building on it

F4 built `workbook_bindings` and `seed_from_named_ranges`, and **nothing in production called the
second one**. Every concept's Brain A facet was therefore empty on a real file, which makes a
supplier mission impossible to plan — `DOC 06 §3` refuses one with no anchor. So an import now seeds
the bindings, keyed on the storage key so two byte-identical uploads share one set exactly as they
share one graph artifact. It cannot fail an import: a workbook whose concepts do not bind has fewer
answerable questions, and a workbook that would not import because a binding table refused a row is
a customer who cannot use the product.

This also nearly shipped untested — breaking the seeding on purpose left every other F6 test green.
That is how `test_an_import_seeds_the_concept_bindings_a_mission_needs` came to exist.

### `DOC 06 §9`'s six states are three axes

`SUPPORTED_BY_ONE_SOURCE` / `CORROBORATED` / `CONTRADICTED` answer *do the sources agree*; `STALE`
answers *is it still current*; `PRIMARY_SOURCE_AVAILABLE` / `SECONDARY_ONLY` answer *what kind of
source said it*. A claim can be all three at once and one field has to drop two, so `Validation`
carries the axes and `states()` returns the document's own names.

It also carries the **counts**, because `agreement` picks `CONTRADICTED` whenever anything disputes
the claim and that throws the corroboration away. The real case is a manufacturer and its datasheet
agreeing while a forum disputes them, and *corroborated by two, disputed by one* is strictly more
than either name alone. Corroboration counts **content hashes**, so the same datasheet behind a
mirror is one source — the same rule `temporal.independent_sources` uses.

### Coverage ends the mission

Per question: `met` / `partial` / `missing` — the document's `[✓] [?] [✗]` — with a **mandatory
reason** for anything not met, because a gap the user cannot read is a gap nobody can act on.
`complete` only when every *required* question is met; anything else is `partial`, which is terminal
and **not** a failure.

A question declares whether it is answered by a **source** or by a **claim**. `DOC 06 §10`'s own
checklist has *product discovered* beside *property extracted*, and those are not the same kind of
answer. It is also what makes a mission useful before claim extraction exists: discovery questions
close, and specification questions report *sources found, no value extracted — extraction is
EXTRACT_CLAIMS and needs a model*.

### The catalogue moved, deliberately

F0's frozen baseline went red and named exactly one addition. Re-frozen; the diff is four lines —
the fingerprint, the cost class, `34 → 35`, and one schema digest. Six further guards fired on the
same change and each wanted the tool wired somewhere it was not yet: a golden payload, an executor
a test calls, the schema/executor/registry triple, the pinned catalogue order, the presentation
card, and F1's job-type representability. All six were satisfied rather than narrowed. **F0's entry
above still says 34 tools; that is what F0 measured and it stays.**

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The engine and its wiring | `pytest -q tests/test_research.py` | **52 passed** |
| The tool contract | `pytest -q tests/test_tool_specs_web.py` | **10 passed** |
| Catalogue baseline, re-frozen | `pytest -q tests/test_f0_baseline.py` | **7 passed**, 35 tools |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 548 passed, 0 failed, 35 skipped, 283 deselected in 207.7 s** — 6 493 before, and 52+2+1 = 55 |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Thirteen new guards were each broken on purpose. Eleven went red first time; **two passed while
broken**, and both were real findings — one test was reading F5's refusal instead of F6's, and the
binding seeding had no test at all. Both are fixed and both now fail for their own reason.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F6-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F6 adds five tables, a job type and a tool | ☑ |
| F6-2 | Start one mission of each kind with the key configured: `POST /jobs` name `research_mission` | **the gold missions of `DOC 06 §18`** — supplier, regulation, product, technical — with its nine metrics, of which `primary_source_rate` and `contradiction_recall` are the ones no double can produce | ☐ |
| F6-3 | Compile a real PHPP, then read `workbook_bindings` | **how many of the 15 concepts a real file binds** through the new seeding path. This subsumes F4-2's mechanism; the number is still only knowable there | ☐ |

### What remains in F6

- **No claim extraction.** `DOC 06 §8` wants subject/predicate/value/unit/date/quote from a source,
  and `DOC 02 §11`–`§12` want research and project documents to become episodes with claims. That is
  `EXTRACT_CLAIMS`, it needs a model, and `DOC 05 §2` names `ClaimExtractor` as one of the nine LM
  modules. The contract, the closed predicate set and the whole path into Brain C are built and
  tested; the worker fills none of it, and coverage says so per question rather than pretending.
- **Sequential, not parallel.** `DOC 06 §11` permits parallel workers when the questions are
  independent, nothing competes for the workbook or the recalculation semaphore, the budget allows
  it **and the provider's limits allow it**. The last one is the condition this machine cannot
  measure, and a rate limit discovered by tripping it in production is a mission that dies halfway
  with half its budget spent.
- **Four of `DOC 06 §17`'s five tools are not built**: `get_research_mission` (the existing
  `read_result` and `GET /jobs/{id}` already read a mission's output), `search_research_findings`,
  `refresh_claim` and `compare_sources`. Each would be a second way to do something that has one,
  or needs the claims that do not exist yet.
- **Recursive deep research is untouched** (`DOC 06 §12`, phase Q5). It needs depth, branch, page,
  token and deadline budgets that only a running mission can be tuned against.
- **Brain D's research heuristics** (`DOC 06 §16`) are Q6 and F8.
- **Source classification is eight domains and a conservative default.** Anything unrecognised is
  `secondary_article`, the class that cannot satisfy a `requires_primary_source` question. Guessing
  upwards would let a blog satisfy the question that exists to demand a datasheet — so the list
  grows by review, and `classify_source(declared=…)` is how a caller that genuinely knows says so.
- **`DOC 06 §7`'s snapshot is the episode's hash, not a stored body.** A mission keeps the URL, the
  retrieval time, the content hash and the quote; it does not keep a copy of the page. Re-auditing a
  changed page therefore proves *that* it changed, not what it said. Storing bodies is a licence and
  a disk question (`DOC 12 §13`) and neither is answered.

---

## F7 — Memory consolidation

**Status:** complete in A · **branch:** `feature/cognitive-f7-memory-consolidation` (stacked on F6)
**Design corpus:** `DOC 09` complete · `DOC 01 §21–22` · `DOC 04 §10` · `DOC 14` W7

### What it is for

`DOC 09 §0`: **types of memory, not a memory**, each with an explicit owner. The failure
that prevents is in the document's own preamble — *evitar instalar cuatro memorias
solapadas*. Four stores that each accept anything is how one project fact ends up in
three places with three answers, and how a client's name reaches a global scope because
whichever store took it had no rule against it.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/memory_policy.py` | The router: 5 types, 5 owners, 9 write classes, 7 salience criteria, the security filter of `§15`, the GC policy of `§14` |
| `app/cognition/consolidation.py` | Sleep-time: 6 triggers, 6 outcomes, four deterministic passes, two tables |
| `app/cognition/assembler.py` | The context budgets `§9` demands, anchored on a measurement |
| `tests/memory_bakeoff.py` | `§10`'s nine cases against the native baseline — M2 of `§17` |
| `temporal.ingest_episode`, `turn_tasks.close_turn` | The two callers |

### It is a router because every branch refuses something

- **`TRANSIENT` maps to no memory type at all**, so nothing can store it by forgetting
  the rule (`§6`).
- A class whose owner is **unbuilt raises and names the phase**. `EXPERIENCE` and
  `SKILL_CANDIDATE` belong to Brain D, which is F8: those candidates are real work with
  nowhere to go, and discarding them quietly would make that phase look smaller than it
  is. This repository has twice paid for a half that was built and then closed.
- **No salience, no write** (`§7`) — *no guardar cada frase*.
- **No provenance, no write** (`§13`) — a memory nobody can attribute cannot be revoked
  when its project is deleted.

### Sleep-time, and not a resident process

The plan's hard rule: a phase adding a resident component needs F15 first, because the
VPS is at roughly 6.6 of 7.8 GiB with the development stack up. A nightly daemon is a
resident component, so consolidation is **on-demand work in the jobs runner** that
already exists.

And not a job per turn. `write_amplification` is one of `§11`'s ten metrics, and
enqueuing on every close is that metric going the wrong way for nothing — at that point
nothing has changed enough to consolidate. A closing turn does one upsert on a counter
and submits only when a window of `§5` has opened. `JOB_CONSOLIDATE_MEMORY` is
deliberately **not** in `job_types.REGISTRY`, on the `agent_turn` precedent: nothing a
user asks for by name, so `POST /jobs` cannot start one.

### The passes, and the one that accused itself

Four, all deterministic SQL: duplicate open facts **merged**, same-origin facts
**linked**, and a closed window with no explanation or an unresolved contradiction
reported as **needs_review** — never repaired by guessing a successor.

The merge closes the duplicate, and the first version left no relation behind, so the
next pass in the same run reported the row the merge had just created. `DOC 09 §8`
forbids a change that does not say what happened, and my own merge was creating them.
The fix needed no new vocabulary: `duplicates` is already in F5's `RELATION_TYPES`.

`DOC 09 §4`'s cross-event structure is the link, and it is **shared provenance rather
than an inferred topic**: two facts share an origin when they share an episode, which is
a fact about where they came from. A topical grouping is `DOC 02 §2.2`'s learned layer
and needs curation first.

There is no `updated` outcome. That is the cheapest possible way to keep `§8`'s rule.

### Where the budget numbers come from, and why not the context window

`docs/cognitive-contracts.md §15` recorded *context assembly budgets — no numbers exist
anywhere* as an open design item. The obvious derivation is a fraction of the context
window, and this module was written that way first. It cannot be:
`token_meter.resolve_context_window` returns **None** on this deployment and says why —
no model id in this tree has a window recorded, *writing a plausible 128000 here would
be precisely the unmeasured-number-as-fact failure CLAUDE.md documents*, and **a caller
that gets None must show unknown, never substitute a default**. Four per cent of an
invented 128k is an invented 5,100.

So the anchor is the one memory cost this system has measured: the answer path pins five
blocks at `memory.BLOCK_CAP`, which is **1,000 tokens** of memory in every prompt today.
`memories` keeps exactly that, `temporal` the same again, `working` half, `experience` a
fifth — smallest because `DOC 04 §10` caps Brain D at one to three tips. A declared
window is a **cap only**, so a small model is scaled down and a generous one never
inflates the budget past what was measured.

### Three wiring mismatches my own tests found

**The counter was written where the trigger is not read.** `_note_episode` passed the
episode's project through, so counts landed on `(owner, project)` and
`turn_tasks._maybe_consolidate` read `(owner, "")`. Nothing was lost and nothing would
ever have fired — the quietest possible failure. Counted at the owner level now, because
that is the row the trigger reads and a run with no project sweeps every project anyway.

**An owner-level run swept nothing.** The passes took `project_id or ""` into an equality
test, so a run with no project filtered on the empty string, touched none of the owner's
project facts, and reported a clean pass. `None` now means *every project this owner
has*; `runs()` had the same defect and it made a per-project run look like it had never
happened.

**Submitting a real job from a unit test segfaults.** The runner picks it up on a worker
thread and `conversations.update_job_progress` runs on a SQLite connection the test
fixtures close underneath it. `tests/test_jobs_runner.py` has a `runner` fixture for
exactly that; these tests are about the *decision* to schedule, so the queue is recorded
rather than driven. Worth knowing before the next phase submits one.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The router | `pytest -q tests/test_memory_policy.py` | **22 passed** |
| Consolidation | `pytest -q tests/test_consolidation.py` | **31 passed** |
| The assembler | `pytest -q tests/test_assembler.py` | **14 passed** |
| The bake-off map | `pytest -q tests/test_memory_bakeoff.py` | **7 passed** — 6 COVERED, 2 PARTIAL, 1 NONE |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 622 passed, 0 failed, 35 skipped, 283 deselected in 212.1 s** — 6 548 before, and 22+31+14+7 = 74 |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Thirteen new guards broken on purpose, all thirteen red for their own reason. **My own
pinned coverage claim was wrong again** — I wrote 5 COVERED and the map held 6, the same
shape F0's equivalent assertion caught twice. Corrected to the measured number.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F7-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F7 adds two tables and a job | ☑ |
| F7-2 | Leave the stack up for a working day, then `consolidation.runs(owner=…)` | **`write_amplification` and `retrieval_latency` on real traffic** (`DOC 09 §11`), and the memory cost of a pass on a host with ~1.2 GiB of headroom. The episode threshold of 10 and the idle window of 20 minutes are the smallest defensible numbers rather than measured ones; this is the measurement that sets them | ☐ |

### What remains in F7

- **M3 and M4 of `DOC 09 §17` are deliberately not done.** Mem0, LightMem and StructMem
  are not in the lock file, and a test asserts they are not. `§16` says *benchmark
  primero* and `§12` says the choice must show `quality gain > operational complexity +
  memory cost` **on the platform's own corpus** — three libraries installed for a lab that cannot
  run here would make the cost real and the measurement fictional. The native baseline is
  benchmarked, which is M2.
- **No extraction.** `§2`'s pattern is *raw interaction → salience extraction →
  structured candidate memory*, and turning a conversation into candidates is a model's
  judgement. The two paths that build candidates today are both deterministic and both
  already route. Summarization and experience extraction are the two passes of `§3`'s
  nightly list that did not run, and every run record says so.
- **The assembler is not on the answer path.** `brain.py` still pins the memory blocks
  itself. Folding that in changes the prompt, and the only gate that can tell a better
  context from a worse one is the live agent evaluation — real money, a licensed
  workbook, machine B. Same rule F3's solver runs under.
- **Two of the nine bake-off cases are PARTIAL and one is NONE**, each naming a phase:
  multi-event chaining needs a traversal nothing performs (F11), staleness on the read
  path needs the evidence lane F6 left open, and a learned recovery strategy is Brain D
  (F8).
- **Garbage collection is a policy, not a collector.** `GC_POLICY` says what may happen
  to each of `§14`'s five kinds and refuses to default to `expire`; nothing sweeps yet.
  Writing the sweeper before the retention numbers exist would be the blind TTL the
  document forbids.

---

## F8 — Brain D, experience and skills

**Status:** complete in A · **branch:** `feature/cognitive-f8-brain-d-experience` (stacked on F7)
**Design corpus:** `DOC 04` complete · `DOC 13 §9` · `DOC 15 §11` · `DOC 16 §11` · `DOC 14` W8

### What it is for

`DOC 04 §0` adds the fourth domain `DOC 01` did not have: Brain A is how this workbook
calculates, Brain B what the domain requires, Brain C what we know about the project and
when — and Brain D is **how Platform learns to solve tasks better**. *Experiencia operativa,
no hechos de negocio.*

### The gate that decides the shape of everything else

`DOC 04 §19`'s first safety gate: **an experience cannot satisfy a factual Evidence
Contract.** `DOC 13 §9` and `DOC 15 §11` say it from the other side — procedural
guidance, not factual evidence, no citable lane.

That is held **structurally**, not by discipline. An `Experience` has no `value`, no
`unit`, no `evidence_refs` and no `lane`; `Retrieved` carries no ref; a test asserts
those fields are absent from the dataclass, because a field is a future temptation. And
it settles conflict 18 the same way: `DOC 04 §7` gives `skills` an
`evidence_requirements` column while `§19` forbids an experience satisfying one, so the
column is `SkillStep.produces` — **what a step's execution must yield, never a lane the
skill may claim to have filled.**

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/experience.py` | The store: 5 experience classes, 6 lifecycle states, 11 error classes, 4 tables, promotion, retrieval |
| `app/cognition/extractor.py` | `DOC 04 §5`'s Trajectory Intelligence Extractor — offline, read-only, injects nothing |
| `task_graph.turns` | The owner-level read the extractor needed; `for_conversation` answers a different question |
| `memory_policy.UNOWNED_TYPES` | Now empty: F7's refusal retired by the phase it named |

### The extractor needs no model, and that is the point

`DOC 04 §3`'s eighth exclusion is *una reflexión de un LLM no validada*, and the
strongest form of that rule is having no model to reflect with. It is possible because
`DOC 04 §6`'s worked example is already in the task graph:

> called `web_search` before `inspect_thermal_bridges` → the tool layer refused →
> therefore inspect the workbook's junction groups first

F1 records one row per tool call with its outcome and, for a failure,
`detail=str(event.get("code"))` — the evidence error code. **A failed operation followed
by a successful one is the attribution.** `test_the_worked_example_of_the_document_extracts_itself`
reproduces that example from a real trajectory.

It also makes the learnings content-free by construction: they name tools and error
codes, never numbers. A retry of the *same* tool is not a recovery (the loop owns
retries, and *try again* is advice nobody needs), and a dead end produces nothing
because the trajectory contains no strategy to record.

### Recovery only, and the other four say what they would need

`DOC 14` W8's initial activation is *sólo recovery skills en tareas de bajo riesgo*, so
`NOT_EXTRACTED` names the other four of `DOC 04 §2` with what each is missing: a strategy
tip needs to know the turn was *good*, which is the evaluation; an optimization tip needs
a cost comparison against an alternative nobody ran; a safety constraint needs the
pattern repeated across turns; a research heuristic needs missions to compare.

### The two open design items this closes

**`trigger_signature`** is a sorted, namespaced, hashed tuple of facts the platform
already emits, with the readable half kept beside the digest so a retrieval can be
debugged without reversing a hash. It carries no content, because a signature travels
into logs and spans.

**`quality_score` is `None` until an evaluation exists.** `DOC 04 §8` promotes on
*improves / neutral / regresses* against a held-out benchmark, so a score invented from a
success ratio would stand in for the measurement that decides. It is the mean delta a
benchmark produced, written only by `promote`.

**And the ranking weights are closed by not having any.** `DOC 04 §9` lists eight
dimensions and no weights; eight unmeasured numbers would decide every retrieval while
looking like arithmetic. The two the document is emphatic about **filter** — the error
signature (`§14` exists to *buscar experiencia por fallo real*) and tool availability (a
tip needing an absent tool cannot be followed) — the rest rank by how many facets
matched, and recency breaks the tie.

### It rides F7's job, so Brain D adds no worker

`DOC 04 §5` wants an offline background job and `§13` says the curator keeps it there.
F7's consolidation job is already scheduled by six windows, so there is no second worker
and no resident process. A failing extractor cannot cost the Brain C passes, and the run
record says so instead of looking clean.

### Two things the break-on-purpose round found in my own code

**`RETRIEVABLE` was decorative.** The query wrote `status = 'approved'` as a literal, so
widening the constant changed nothing and narrowing the query would have left it lying.
A constant that does not drive the behaviour it describes is worse than no constant.

**The cap test could not fail.** It approved two tips and asserted `len(hits) <= 3`,
which holds whatever the cap does. Rewritten with five, and the precondition is counted
in the store — because the first correction wrote `== 5 - 2`, and `5 - 2` is 3, so the
cap satisfied its own precondition. The same defect, one line later.

### And one thing it found in F5

**F5 built the bitemporal store and left benchmark family E declared empty.** F8 moved it
to COVERED: all five cases, including the future-information leakage trap that
`test_the_bitemporal_truth_table` pins. Family G moved from NONE to PARTIAL and family K
(security) gained skill poisoning as far as a store can cover it. A map is only as
honest as the phase that last edited it, which is the argument for pinning the inventory
rather than describing it — **and it has now caught its own author three times.**

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The store and its six gates | `pytest -q tests/test_experience.py` | **27 passed** |
| The extractor and D3 retrieval | `pytest -q tests/test_extractor.py` | **20 passed** |
| Benchmark inventory, re-pinned | `pytest -q tests/test_benchmark_families.py` | **7 passed** — 4 COVERED, 6 PARTIAL, 1 NONE |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 670 passed, 0 failed, 35 skipped, 283 deselected in 203.3 s** — 6 622 before, and 27+20+1 = 48 |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Sixteen new guards broken on purpose, all sixteen red for their own reason after the two
weak ones above were rewritten.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F8-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F8 adds four tables | ☑ |
| F8-2 | Run real turns, then `extractor.extract(owner=…)` and `experience.repeat_failure_rate(sig)` | **whether the extractor finds anything on real trajectories.** Every learning here comes from a trajectory this machine wrote by hand; the question that matters is whether real turns contain recoverable failures at all, and `DOC 04 §15`'s `repeat_failure_rate` is the number a platform *that learns* should reduce | ☐ |

### What remains in F8

- **Nothing is injected.** `DOC 04 §18`'s D4 (shadow injection) and D5 (active bounded
  skills) both need the live agent evaluation to gate them, which is real money, a
  licensed workbook and machine B. `retrieve` exists and is exercised by D3's benchmark,
  which is the order the document itself prescribes: benchmark retrieval before
  injecting anything.
- **No skill is approved, and none can be here.** `register_skill` lands every skill as
  a candidate and promotion needs a replay harness — which is F12's optimisation lab.
  The one benchmark case that decides whether any of this was worth building, *skill
  improves trajectory*, is the case that needs it.
- **Four of the five experience classes are not extracted**, each with its reason in
  `NOT_EXTRACTED` rather than silently missing.
- **`AgentProfile` is not built** (`DOC 04 §13`). Agents consume skills, and the agents
  are F9.
- **The `experience` context budget has no consumer.** F7's assembler reserves the
  smallest share for it and `brain.py` still assembles its own context, so the budget is
  a reservation rather than a spend.
- **Attribution confidence is 0.7 and that is a stated guess.** Adjacency in one turn is
  strong evidence that the second tool was the recovery, not proof — the model may have
  reached for it for an unrelated reason. Written as a number rather than as certainty,
  and `DOC 04 §8` makes a benchmark decide either way.

---

## F9 — Specialist agents

**Status:** complete in A · **branch:** `feature/cognitive-f9-specialist-agents` (stacked on F8)
**Design corpus:** `DOC 15 §3` · `DOC 01 §23, §24` · `DOC 03 §6` · `DOC 04 §13` · `DOC 14` W9

### What it is for

Six specialists, and the point of the phase is that `DOC 01 §23`'s per-agent
prohibitions become **arithmetic rather than instructions**.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/agents.py` | Six profiles, the operator subset per agent, typed messages, the lane check, the verifier inventory |
| `turn_tasks.record_operation` | Every recorded operation now carries its agent |
| `otel.SUMMARY_ATTRIBUTES` | `agent` — a name from a closed set of six, so a label rather than a payload |

### The prohibitions are derived, not declared

`AgentProfile.may_claim` is **the lanes its own operators mint**, computed rather than
written:

| Agent | May claim | Therefore |
|---|---|---|
| Workbook Intelligence | `file_graph` | cannot define a Body E norm (`§23.2`) |
| Standards | `corpus`, `reference_data`, `derived` | cannot invent a workbook value (`§23.4`) |
| Design | `exact_recalc` | cannot publish a surrogate as exact (`§23.3`) — the only three operators minting it pay LibreOffice |
| Research | `web` | and it is the only agent that reaches the network |
| Knowledge Curator | nothing yet | its operators mint no lane: F6 left that open, and Brain D's mint none by design |
| Synthesis | nothing, and **zero operators** | `DOC 15 §3`'s *no hace retrieval ad hoc que el Task Graph no registre*, as a type |

`supplied_doc` is the one lane no agent can claim, because it has no minter in
production at all — which the plan already records.

### There is no router, and that is the open item closing

`DOC 03 §6`: *un agent puede ser el ejecutor especializado de un subconjunto de
operadores.* `docs/cognitive-contracts.md §15` recorded those subsets as never
enumerated, and enumerating them is most of this module — because once they exist, **the
agent is a function of the operator**, and `CognitiveTask` has carried the operator since
F1. `agent_for` is a lookup. Nothing to classify, nothing to get wrong at runtime.

`DOC 14` W9's *no crear una "persona" por cada tool* falls out of the same fact: six
agents over 34 operators and 35 tools, and a test pins the ratio.

### Two absences that are decisions

**The Evidence Verifier is not an agent.** `DOC 01 §23.7` calls it *principalmente
determinista* and warns it should not be *simplemente otro LLM opinando sobre la
respuesta*. It is trust plane and it is already built: `VERIFIER_CHECKS` maps its eight
checks onto the code that performs each, and **two of the eight say plainly that no
single module owns them yet** — freshness is only enforced inside a research mission's
coverage, and a Brain C read does not check it.

**The orchestrator is not an agent either** (`DOC 01 §23.1`): it owns intent, the
planner, the task graph, the contracts, delegation, the gap evaluation, the stop
condition and synthesis. An agent is what it delegates to.

### Typed messages reuse the task states

`AgentReport` is `DOC 01 §24`'s shape, and `status` is one of F1's nine task states
rather than a parallel vocabulary: a report is the outcome of a task, and two enums for
one thing drift. A grounded report with no findings is refused, and so is an
`insufficient` one that names nothing missing — naming the gap is the whole difference
between insufficient and failed.

### What the break-on-purpose round found

**`validate()` could not see a profile disagreeing with the routing.** Moving an
operator to `synthesis` in `_OWNER` left `agent_for` routing there while `may_claim`
said synthesis claimed nothing, because that profile declares `operators=()` as a
literal — `DOC 15 §3`'s sentence as a type, not a derivation. Two answers to one
question, and the coverage check could not catch it: every operator was still assigned
exactly once. `validate()` now requires the profile and the mapping to agree.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The agent plane | `pytest -q tests/test_agents.py` | **36 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 706 passed, 0 failed, 35 skipped, 283 deselected in 201.7 s** — 6 670 before, and the +36 is exactly `test_agents.py` |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Twelve new guards broken on purpose, all twelve red for their own reason — and one of
them found the `validate()` hole above rather than merely confirming a rule.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F9-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks | ☑ |
| F9-2 | Real turns with tracing on, then group the `task.execute` spans by `agent` | **`DOC 14` W9's actual gate**: `DOC 08 §11`'s seven trajectory metrics per agent, against the single-loop baseline. The routing is computable here; the comparison needs turns that cost money | ☐ |

### What remains in F9

- **Nothing runs an agent.** The gate is a live comparison against the single-loop
  baseline, so six executors built here would be six untested execution paths. The
  contracts, the routing and the refusals are the part that can be verified without
  spending anything — the same order F3 used for the solver and F8 for retrieval.
- **`check_report` has no caller.** It is the enforcement half of the lane rule and
  nothing produces an `AgentReport` yet, because nothing delegates. It is exercised by
  its tests and named here rather than quietly present.
- **The Knowledge Curator can claim nothing**, which is correct today and will change:
  its four temporal operators need the evidence lane F6 left open, and Brain D's three
  mint none by design.
- **Per-agent resource budgets are not set.** `DOC 01 §23` gives each agent a budget and
  the platform has one deadline shared by the whole turn (`PLATFORM_BRAIN_*`). Splitting it
  six ways is a scheduling change whose effect only a live run can show.
- **`prompt_sections` name sections, they do not add any.** `DOC 04 §19`'s fourth gate
  is that nothing modifies runtime prompts automatically, and writing agent prompt text
  here would be a second prompt registry beside `prompts.py`.

---

## F10 — Long-horizon supervision

**Status:** complete in A · **branch:** `feature/cognitive-f10-long-horizon-supervision` (stacked on F9)
**Design corpus:** `DOC 11` complete · `DOC 15 §15` · `DOC 14` W10

### The entry cost was paid in PR #130, not here

`DOC 11 §4` requires intervention only at **cooperative checkpoints**, to avoid race
conditions. The deployed runner already had that shape: `jobs_runner.checkpoint()`
persists progress and stops a worker at a safe boundary, and `cancellation_requested()`
*"reads cancellation intent from SQLite, not from an in-process flag"*.

So a directive is the same shape as a cancellation — a queued row a worker reads at its
next checkpoint — and it crosses a process and survives a restart for the same reason.
Nothing here polls a thread, holds a lock or interrupts an operation. This is the plan's
**deviation 3**, and it held.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/supervisor.py` | 7 interventions, 5 checkpoint triggers, 4 deterministic rules, the observation and heartbeat shapes, two tables |
| `research.run` | A checkpoint per question — `DOC 11 §5`'s own worked example |

### `DOC 11 §14`'s five prohibitions are five absent fields

The supervisor may not change owner or scope, relax the evidence policy, skip plan mode,
publish a claim, or run a write without the worker's gate. A `Directive` carries an
intervention name from a closed set of seven, a reason, branch labels to stop pursuing
and obligation names. There is no `owner`, no `scope`, no `lane`, no `tool` and no
`value` — **nothing has to remember to check.**

**`NARROW_SCOPE` is not about tenant scope**, and the collision of words is worth saying
out loud: `DOC 11 §3` has the intervention and `§14` forbids touching owner/scope. A
branch label reading like an owner, a project id, a lane or an approval is refused, with
that sentence as the message.

### Rules before a model, and one rule that makes them safe

`DOC 11 §10`'s four, in order. `DOC 11 §6` adds the one that decides whether supervision
is safe at all: *nunca sustituir el exact evaluator con supervisor guess.* Every rule
either stops work or asks for work; **none returns a result, and the type has nowhere to
put one.**

| Rule | Intervention | Why not something stronger |
|---|---|---|
| identical expensive call | `NARROW_SCOPE` | the loop refuses an identical call *inside a turn*; across a long job's branches it cannot see it, because each branch looks new |
| budget low | `ADD_CHECK` — synthesise now | not `ABORT`: the work done so far is worth reporting, which is `DOC 06 §10`'s *útil y explícitamente incompleto* |
| contradiction found | `ADD_CHECK` — resolve or record | never picking a side; `DOC 02 §9` keeps both and names the cause |
| no primary source | `REDIRECT` naming what to **stop** | finding is the worker's job |

A repeated expensive call outranks a low budget, because stopping the repeat is what
saves the budget.

### The seven interventions, honestly mapped

The plan recorded three of the seven as having **no channel at all** — `REDIRECT`,
`NARROW_SCOPE`, `ADD_CHECK`. They have one now, and it is the one that already survived
a restart. `PAUSE`, `ABORT` and `REQUEST_HUMAN` stop the worker by raising
`SteeringRefused`, which is deliberately **not** `jobs_runner.JobCancelled`: `DOC 11 §13`
measures `abort correctness`, and that needs *the owner asked* apart from *the supervisor
decided*. `REQUEST_HUMAN` persists and stops; the approval route `DOC 11 §11` wants is
not built, and `INTERVENTION_STATE` says so.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The supervisor | `pytest -q tests/test_supervisor.py` | **34 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 740 passed, 0 failed, 35 skipped, 283 deselected in 213.6 s** — 6 706 before, and the +34 is exactly the new module |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Eleven new guards broken on purpose, all eleven red for their own reason.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F10-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F10 adds two tables | ☑ |
| F10-2 | Run the same mission or design search three ways — unsupervised, rule-supervised, and with a shadow LLM supervisor once one exists | **`DOC 11 §13`'s three arms** and its seven metrics: success, exact evaluations consumed, wall time, abort correctness, **bad redirect rate**, token cost, user interventions. `supervisor.interventions(job_id)` is the record the comparison reads; the arms need runs that cost money | ☐ |

### What remains in F10

- **No LLM supervisor.** `DOC 11 §9` wants a small, fast model where the rules are not
  enough and `§15`'s P3 calls it a **shadow** first. Its gate is the three-arm
  comparison, so it belongs to the machine that can run the arms.
- **`design_search.py` is not wired.** `DOC 11 §6` uses it as the second worked example
  and it already has a 1,200-second ceiling, so it is the right next caller — but it is
  736 lines of deployed optimisation code whose behaviour change only an exact
  recalculation can verify, and this machine has no workbook to recalculate. The
  research mission was wired first because `DOC 11 §5` uses *it* as the example and
  because its failure mode is a wasted fetch rather than a wrong KPI.
- **`REQUEST_HUMAN` stops but nobody is asked.** `DOC 11 §11` wants the user able to
  approve continuing or change the objective, which is a route and a UI.
- **The time-based checkpoint is not driven.** `CHECKPOINT_SECONDS` is declared and the
  research worker checkpoints per question instead, which is more natural for it. A
  worker whose unit of work is long needs the clock; `design_search` is that worker.
- **`DOC 11 §7`'s live-insight boundary is honoured by omission.** *No activar una nueva
  global skill a mitad de un customer run* — nothing here writes to Brain D, and F8's
  extractor runs offline in the consolidation job, so the boundary holds without a
  check.

---

## F11 — Multimodal event memory

**Status:** complete in A · **branch:** `feature/cognitive-f11-multimodal-event-memory` (stacked on F10)
**Design corpus:** `DOC 12` complete · `DOC 01 §17, §29` · `DOC 14` W11

### What it is for

`DOC 12 §0`: instead of retrieving isolated fragments, align several modalities **around
an entity, an event or a decision**. `§8` confirms this specialises `DOC 01 §29`'s
evidence bundles rather than contradicting them.

`§7` is the argument for a schema. A fragment retriever makes the model reconstruct which
pieces belong together, which happened first, **which document was current** and which
image accompanies the decision. A guess about the third is how an answer cites a
superseded datasheet — and all four are known at ingestion.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/event_memory.py` | `Event` (10 fields), `EvidenceItem` (9), `Bundle`, the router, three tables |
| `research.run` | A finished mission becomes a `RESEARCH_FINDING` event — `DOC 12 §4`'s sixth use case |

**It is `event_memory.py`, not `events.py`.** `app/events.py` is the NDJSON streaming
contract, and two modules named `events` in one tree is a readability hazard — see the
mistake below for how that was discovered.

### Three of the four rules are absences

| Rule | How it is held |
|---|---|
| the workbook modality is a **reference** (`§3`) | a `workbook` item carries F4's binding and is refused if it carries extracted text: that would be a copy of a number which only means something behind `verified_baseline` |
| **no binaries** here (`§12`) | `EvidenceItem` has `locator` and `content_hash` and **no field a binary could go in** |
| a bundle **cannot launder a licence** (`§13`) | `Bundle.licence` is a *derived property* — the most restrictive of its items — so there is nothing to set |
| a visual reading is **candidate derived content** (`§10`) | `derived=True` cannot coexist with `modality="workbook"`, nor with `confidence >= 1.0` |

An external page of unknown licence defaults to `internal`, not `public`: `§13` is about
not surfacing what a licence forbids, and the permissive default is the one that gets
that wrong.

### The modality inventory is measured, not aspirational

`MODALITY_SUPPORT` is checked against the deployed `file_processing.py`: text is
extracted from PDF, DOCX, CSV and TXT; an image is **measured** — width, height,
format — and never read, so there is no OCR and `extracted_text` stays empty; audio and
video are not supported at all. `DOC 12 §15`'s MM3 (course and video) and MM4 (VLM) are
therefore not built, and each modality says what it would need.

### A limitation the pipeline made visible

**A mission that only searched bundles nothing.** A provider snippet carries no content
hash, and `§3` keeps a hash because it says *which bytes* the locator pointed at.
Hashing the snippet would claim to identify a page by its summary — the confusion
`DOC 06 §6` refuses. So `from_research_mission` skips hashless findings and returns
`None` rather than aligning locators nothing can re-audit.

### The mistake, and what it cost

**I overwrote `tests/test_events.py` with `cat >`.** That file already existed with **78
tests** for `app/events.py`'s streaming contract, and it is not a file I created. The
full suite went from 6 740 to 6 698 — *down* 42 while I had added 36 — and the drop is
what surfaced it. Restored from `HEAD`, verified back at 78, and my own tests moved to
`tests/test_event_memory.py`; the module was renamed to match, which removed the name
collision that caused it.

`CLAUDE.md` says *never `git reset`, `git checkout .` or `git stash` files you did not
create*. Overwriting one with a heredoc is the same failure by a different route, and the
lesson is narrower and more useful: **check whether a path exists before writing a new
file to it.** Reconciling the suite count every phase is what caught it; a phase that
only asserted its own module's count would have shipped with 78 tests deleted.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| Event memory | `pytest -q tests/test_event_memory.py` | **36 passed** |
| The module I overwrote | `pytest -q tests/test_events.py` | **78 passed** — restored and intact |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 776 passed, 0 failed, 35 skipped, 283 deselected in 199.5 s** — 6 740 before, and the +36 is exactly the new module |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Twelve new guards broken on purpose. Eleven went red first time; one passed while broken
because it asserted through the swallowing wrapper rather than through the pipeline, and
could not tell *skipped correctly* from *raised and was caught*. Rewritten and proved.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F11-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F11 adds three tables | ☑ |
| F11-2 | Write `DOC 12 §14`'s gold questions — text+table, transcript+slide, document+workbook binding, temporal event order, correct attribution — and measure | **`event_recall@k`, `evidence_item_recall`, `cross_modal_alignment`, `provenance_accuracy`, `token_cost`.** Three of the five need a modality this machine cannot parse, and the fifth needs real turns | ☐ |

### What remains in F11

- **MM3 and MM4 are not built.** `DOC 12 §11`'s video structure — chapters, frames,
  transcript, OCR, time ranges — needs a pipeline that does not exist, and `§10`'s VLM
  extraction needs a vision model. The *contract* for a derived item exists and refuses
  the two things `§10` forbids, so when a VLM lands it has somewhere legal to put its
  output.
- **No embeddings.** `STORAGE` names the vector store and nothing here writes one, so
  `bundles_for` filters rather than ranks. `event_recall@k` needs ranking, which needs
  the gold set above to tune against.
- **The router has one caller and it is a test.** `route()` encodes `§9`'s rule and
  nothing on the answer path asks it yet: wiring it means changing what a turn
  retrieves, which only the live evaluation can judge. Same rule as F7's assembler.
- **Only one anchor is produced.** `RESEARCH_FINDING`, from a mission. The other seven of
  `§6` need producers: a `PROJECT_DECISION` could come from F5's memory-block history,
  a `DESIGN_CHANGE` from an applied lever, a `CERTIFICATION_REVIEW` from `cert_review.py`.
  Each is a small wiring and none is guessed at here.
- **`related_events` is a column nothing fills.** Linking events to each other is
  `DOC 12`'s multi-event reasoning, which is the bake-off case F7 recorded as PARTIAL and
  assigned to this phase — and it needs a traversal, not a column.

---

## F12 — The Cognitive Optimization Lab

**Status:** complete in A · **branch:** `feature/cognitive-f12-optimisation-lab` (stacked on F11)
**Design corpus:** `DOC 05` complete · `DOC 17 §4, §5` · `DOC 14` W12

### The finding that shaped the phase

`DOC 05 §2` names nine LM components that should have explicit contracts. Measured
against the deployed tree, **seven of the nine are deterministic today**: F3's planner
and solver, F5's contradiction classifier, F6's question plan, F8's extractor, and the
keyword intent classifier that has been in `brain.py` all along. One is a model already
(the answer round). One does not exist (`ClaimExtractor`).

That is not a gap — it is why the lab can exist. `DOC 05 §5` forbids optimising and
evaluating on the same conversations, and a deterministic component **is** a reproducible
baseline: the left-hand side every comparison here needs. So the nine contracts were read
**off the implementations** rather than invented, which is what closed the open design
item. Each names its implementation as data (`implemented_by`), so a claim pointing at a
function nobody wrote goes red.

### What was built

| Artefact | Notes |
|---|---|
| `app/cognition/optimization.py` | Nine module contracts, three tiers, twelve dataset families, three replay modes, the Pareto vector, eight regression gates, two tables |
| `bundle_now()` | The identity of what production is running — read live, not from F0's frozen snapshot |

### Three open design items closed, two of them by refusing to invent a number

**The nine module contracts** — read off the implementations, above.

**The Pareto selection rule**, closed by having **no weights**: `dominates` requires at
least as good on all ten objectives and better on at least one. Ten unmeasured weights
would decide every promotion while looking like arithmetic — the same refusal F8 made
about its eight ranking dimensions. **Tie-breaking between two front members is still
open** and deliberately not invented: it is a judgement about what the product values.

### The gate, and why an average cannot pass it

`DOC 05 §10`'s eight blocking regressions are mapped onto the gates that enforce them,
and **two admit they have no owner**: nothing owns the set of cases that *should* require
an exact recalculation, and no gate fails on a cost regression — the numbers are recorded,
not enforced.

`verdict` refuses in four ways, in order: a fired regression gate whatever the aggregate
says; a **slice** that got worse, which is the same rule applied to data rather than to a
flag; no held-out evaluation; and a candidate that trades rather than dominates.

### Promotion needs a person

`advance` cannot reach `canary` or `promoted` — that arrow in `DOC 05 §11`'s diagram is
human approval. `approve` takes a name, because an unattributed promotion is the
autonomous one the document exists to prevent. And the verdict is **re-read at approval**
rather than trusted from the evaluation: a gate that runs once is the gate a candidate
walks past.

Rollback is changing a bundle id (`§11`), so bundles are rows with a walkable parent
chain, a bundle whose parent is not on record is refused, and a bundle holds **digests
and never text** — the prompts stay in `prompts.py`, and a bundle carrying one would be a
second prompt registry.

`DOC 05 §4`'s example shows one `model:` field. This records **three**, because the
deployed loop routes between `PLATFORM_LLM_MODEL`, `_FAST` and `_REASONING`, and a candidate
evaluated on the fast model is not a candidate evaluated on the reasoning one.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The lab | `pytest -q tests/test_optimization.py` | **46 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 822 passed, 0 failed, 35 skipped, 283 deselected in 212.0 s** — 6 776 before, and the +46 is exactly the new module |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Twelve new guards broken on purpose, all twelve red for their own reason.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F12-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F12 adds two tables | ☑ |
| F12-2 | `DOC 05 §17`'s O3: install DSPy and GEPA in a lab environment, take target A (query rewrite) through the pipeline | **the first candidate bundle with a real measurement**, on the twelve dataset families split 60/20/20. Every number in an experiment row here came from a hand-written case; O3 is where the pipeline earns the claim | ☐ |

### What remains in F12

- **DSPy and GEPA are not installed**, and a test asserts it. `DOC 05 §19` cites them as
  sources; installing an optimiser before the datasets and evaluators exist would make
  the dependency real and the measurement fictional. Same rule F7 applied to Mem0.
- **No optimiser runs.** O1 (version the configs) and O2 (datasets and evaluators) are
  what this phase is; O3 is the spike, O4 is planner optimisation shadow-first, O5 is a
  cadence. The whole pipeline of `§11` exists as states and a gate with nothing walking
  through it yet.
- **The datasets are families, not data.** Twelve names and a reproducible split
  function; the cases themselves are the gold sets F0 mapped and the agent gold set,
  which live where they already lived.
- **Shadow evaluation (`§12`) is not wired.** F3's shadow already compares a planned
  trajectory against an executed one and records it; pointing that at a *candidate
  bundle* rather than at the current one is the small remaining step, and it needs a
  candidate to exist.
- **`reflective_feedback` has no consumer.** It is `DOC 05 §7`'s shape — what failed and
  what to change, never `reward = 0` — and the thing that would read it is the optimiser
  that is not installed.
- **The cost gate records and does not enforce.** `REGRESSION_GATES` says so rather than
  implying otherwise, and turning it into a gate needs a budget number that only real
  traffic can set.

---

## F13 — The Meta Agent Graph

**Status:** complete in A · **branch:** `feature/cognitive-f13-meta-agent-graph` (stacked on F12)
**Design corpus:** `DOC 10` complete · `DOC 13 §3` · `DOC 16 §14` · `DOC 17 §15` · `DOC 14` W13

### What it is for

`DOC 10 §0`: model the architecture of cognition as a graph **separated from every
knowledge graph**, so a failure can be attributed to a component instead of answered by
optimising a global prompt. With this phase all five graphs of `DOC 13 §3` exist, and
the rule holds across them: **never infer one edge type from another.**

### It is derived, not authored

Eight node types, eight registries that already exist and are already tested:

| Node | From |
|---|---|
| Agent | `cognition.agents.AGENTS` (F9) |
| Tool | `tool_schemas.TOOLS` |
| PromptPolicy | `prompts.SECTIONS` |
| Router | the three real routers, named |
| Workflow | `job_types.known()` |
| EvidenceContract | `cognition.planner.CONTRACTS` (F3) |
| Skill | the `skills` table (F8) |
| Evaluator | `tests/benchmark_families.py` (F0) |

87 nodes and 49 edges today. An authored architecture graph is a second description of
the system, and a second description drifts on the next commit — this one cannot be
stale while the suite is green.

### Five of the six invariants hold

`DOC 10 §12`'s six are the gate. The one that does not hold is *every optimizer target
has a rollback version*: no bundle is on record because nothing has been optimised yet,
which F12's O3 changes. The detail says so rather than reading as a defect.

Two of the six are **already arithmetic** because earlier phases made them so: no agent
can emit `exact_recalc` without the tool (F9 derives `may_claim` from the operators),
and no Brain D skill can bypass the solver guard (F8's `compile_to_steps` refuses a
non-operator). The lint catches the case where one arrives another way.

### The lint was wrong twice before it was right

Its first version hardcoded the plan gate's classes as `{"recalc", "compile"}` and
flagged two tools:

- **`sweep_changes`**, whose class is `sweep` — my set was simply incomplete;
- **`search_design`**, which is `cheap` *because it is asynchronous*: it returns a job
  handle and the job does the writing behind its own gate.

`brain.writes_workbook`'s docstring turns out to record that exact incident — the tool
was once priced `sweep` to borrow a payload cap, which silently added it to the write
set, and plan mode then refused the *retrieval* of a finished search. So the lint now
reads that predicate rather than keeping a copy, and excludes asynchronous operators.
**A lint carrying its own copy of a rule checks its author's opinion, not the rule.**

### Attribution runs in the document's order

`DOC 10 §5`'s seven categories, and the order is the whole point: the earliest stage
that went wrong is the answer, because fixing a later symptom of an earlier cause is the
*"arreglar con prompts un bug de código"* the document exists to prevent.

A turn that retrieved nothing **because the planner never required a corpus obligation**
is a planner failure, and tuning the retrieval prompt would make it worse. The
attribution is deterministic: every signal is a counter or a name the platform already
publishes, which is `DOC 05 §1`'s list.

### Something the graph surfaced

**Zero `POLICY` edges.** F9's `AgentProfile.prompt_sections` names intent labels —
`file_mode`, `evidence`, `answer` — and the real prompt sections are named
`arx:two-brains`, `arx:no-invented-numbers` and so on. So that field is currently
*descriptive rather than referential*: it says which kind of context an agent would
carry, not which section. Not a defect and not fixed here — F9 shipped no claim that
they were section names — but it is why no agent has a `POLICY` edge, and it is what a
derived graph is for.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The meta graph | `pytest -q tests/test_meta_graph.py` | **41 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 863 passed, 0 failed, 35 skipped, 283 deselected in 204.1 s** — 6 822 before, and the +41 is exactly the new module |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

Twelve new guards broken on purpose, all twelve red for their own reason.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F13-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F13 adds four tables | ☑ |
| F13-2 | Take a real failed turn, run `attribute()` on it, and compare against what a person diagnoses | **`DOC 14` W13's gate: that it localises the failure better than a flat diagnosis.** The attribution is deterministic and testable here on hand-built trajectories; whether it is *right* about real ones is the measurement, and a disagreement is as informative as an agreement | ☐ |

### What remains in F13

- **TPGO5 is not built.** `DOC 10 §8`'s pipeline is *TPGO localises the target → GEPA
  optimises the text → Platform benchmarks decide*, and the middle step needs the optimiser
  F12 deliberately did not install.
- **`textual_gradient` produces the envelope, not the suggestion.** `DOC 10 §4`'s
  example has a `suggested_change` field, and generating one is a model's judgement.
  What is built is the check that it points at an optimisable node and names nothing
  frozen — the proposal's guard rather than the proposal.
- **The evaluator-to-agent mapping is named, not inferred.** A benchmark family lists
  test modules, and *which agent a module exercises* is a judgement about what the
  family measures rather than something a filename says. Ten of the eleven families are
  mapped; `J` (causal) is not. **F14 ran and did not close this, and the reason it gave
  is better than this one:** no agent exercises family J, because no profile may claim
  `causal_analysis` and `DOC 07 §11` offers no tool until a cohort exists. It closes
  when a causal tool is wired to an agent, not when F14 lands.
- **`optimization_attempts` has no writer but a test.** It is `DOC 10 §6`'s
  meta-learning record and the thing that would fill it is the optimiser. Kept separate
  from Brain D on purpose (`§9`), and a test asserts nothing retrieves it into a turn.
- **Snapshots are taken on demand.** `DOC 10 §7` wants one per cognitive release;
  nothing takes one automatically, because *what counts as a release* is a decision and
  a snapshot per commit would be a table nobody reads.

---

## F14 — Causal decision intelligence

**Status:** complete in A · **branch:** `feature/cognitive-f14-causal-intelligence` (stacked on F13)
**Design corpus:** `DOC 07` complete · `DOC 13 §8`, `§3` · `DOC 16 §2` family J, `§13` · `DOC 17 §7` · `DOC 14` W14

### The distinction that is the whole phase

```
DEPENDENCY            A appears in the computation of B inside the workbook
MODEL COUNTERFACTUAL  change A in this workbook, recalculate, B moves from X to Y
WORLD CAUSAL CLAIM    intervening on A affects Y, under identified assumptions
```

`DOC 07 §0`: only the third belongs to a causal layer. `§12`: **never use the PHPP
formula DAG as causal proof.** `§16`: this adds *una nueva analytical lane, no un quinto
brain.*

### What was built, and what was refused

`DOC 07 §15` lists five pieces. **C1 and C3 are built; C2, C4 and C5 are not, and each
absence is the document's own instruction rather than a shortfall.**

| | Built? | Why |
|---|---|---|
| C1 vocabulary distinction | ✅ | It guards an answer the platform gives **today**: `trace_impact` walks the formula DAG, and a sentence saying one cell *causes* another is `§12`'s violation in prose |
| C3 model registry | ✅ | `DOC 07 §3`'s ten declarations, `§5`'s pipeline, `§9`'s mandatory refutation, `§10`'s review, `§13`'s six governance requirements |
| C2 DoWhy sandbox | ❌ | No estimator without data. **DoWhy is not installed** — the rule F7 applied to Mem0 and F12 to DSPy: a dependency added before the data exists makes the cost real and the measurement fictional |
| C4 the four read-only tools | ❌ | `§11`: *no ofrecer tools si no existe dataset/model registry compatible.* The registry now exists; the cohort does not |
| C5 decision intelligence | ❌ | `§15`: *only after longitudinal data exists* |

The platform has no multi-project cohort, no measured airtightness across projects, no
certification outcomes and no rework record. That is why `DOC 14` puts this wave last,
and it is why most of this phase is refusals.

### C1: a wording helper and a bounded render contract

`cognition.causal.check_wording` returns the causal verbs a statement uses that its claim
class does not license; `assert_wording` refuses when a caller invokes it. It is not wired
into a universal assistant-answer publisher. The golden test applies it to the actual
`trace_impact` render, so the workbook dependency tool's tested output cannot regress to
causal wording unnoticed. That is a CI contract for this deterministic render, not a
runtime filter for free-form model prose. Before such prose can make workbook dependency
claims, publication needs a claim-class-aware check.

`DOC 13 §8`'s permitted Brain A wording — *depends on · contributes to · propagates to ·
model effect · measured what-if · computational path* — remains asserted **disjoint**
from the refused list, because a guard that refused *depends on* would forbid the only
wording Brain A is allowed to use.

The dangerous class is the **second, not the first**. A model counterfactual really did
recalculate and the number really did move, so it is the one whose author is most tempted
to write *causes*. `DOC 07 §7`: a user may see both readings *pero nunca con el mismo
wording de exactitud*.

### C3: the refusals, and what each one prevents

| Refused | Because |
|---|---|
| no confounders | a model with no declared confounders is one whose author did not think about them. An empty list must be written as `('none_identified',)`, so a reviewer disagrees in the open rather than by omission |
| no refuters | the model can never reach `refuted`, which `§9` makes the only state an estimate publishes from |
| `modelled → refuted` | a skipped refutation. `register` also **ignores the state the caller asked for** and always stores `modelled`: the caller is the party with the motive |
| `refuted` with no verdict | a result shown with no falsification behind it |
| a review by nobody | `§10` requires a domain expert, and an unattributed review is none |
| publishing with a governance gap | `§13`'s six are prerequisites, not features (`§2`) |

`publishable` is four conditions — refuted · robust · reviewed · no governance gap — and
**`not_robust` is shown rather than hidden** (`§9`: *no esconder el análisis; mostrar que
el efecto no es estable*). So *publishable* and *visible* are different questions: the
model stays in the registry with its verdict on it, and only the evidence ref is refused.

`publish` passes through **two doors** on purpose. The model's state is a claim about the
process; the ref's fields are a claim about the result — and a process that reached
`refuted` can still be asked to mint a ref with the refutation summary left blank.

### The eighth lane cost eight edits, which is the ruling

`causal_analysis` joins `DOC 15 §10`'s set, completing it. Minting a lane is an authority
decision, and `tests/test_evidence_lanes.py` had already ruled that it must be expensive:

`evidence.Lane` · `otel.LANE_BRAIN` · `web/src/lib/types.ts` · `web/src/lib/lanes.ts` ·
`SourceBadge`'s `LANE_META` · a `globals.css` class · the pinned vocabulary in
`tests/test_evidence_lanes.py` · a re-frozen `tests/baseline_f0.json`.

Its brain is **`analytic`**, a new value — not one of the four authorities (`§16`) and not
the `other` a user-supplied document gets, because a trace reading `other` for both could
not tell an estimate from an upload. Its badge reads **"estimate"**: the label is the
thing a reader must not misread as a measurement.

`EvidenceRef` gained six fields (`model_id`, `data_version`, `estimand`,
`confidence_interval`, `assumptions_ref`, `refutation_summary`) and the kind `estimate`.
The `ref_id` seed extension is **conditional on `kind == "estimate"`** so that no ref id
minted before F14 moves — the same discipline `page` and the document quote already used.

### Two lanes now belong to no agent

`supplied_doc` and `causal_analysis`. For the first that is a gap the plan records; for
the second it is `§11` being obeyed. `tests/test_agents.py` pins the set, and its name
was corrected in passing: it said *three lanes* while asserting one.

### A test that could not fail, caught by the break-on-purpose round

`test_the_detector_reads_words_and_not_substrings` used `causeway` and `because` as
substring traps. Neither contains any member of the refused list — *causeway* holds
*cause*, not *causes* or *causal* — so replacing the anchored pattern with a plain `in`
left the test green. It now uses `makeshift` (contains *makes*) and `results included`
(contains *results in*), both sentences a Passive House answer could legitimately write.
**This is the fifth phase in which a guard was written that could not fail**, and the only
reason it was found is that the round is run every time.

### Benchmark family J moved NONE → PARTIAL, not to COVERED

The negatives — *dependency is not causality* — and refutation **as a process** are
covered. Synthetic ground truth, intervention and confounding need the cohort, and
`DOC 16 §13` is the reason not to fake them: *never validate the causal engine just
because it produces plausible numbers.* `DOC 07 §14`'s seven evaluations are recorded and
**none can run**, which is why the family reports no metric rather than an invented one.

No family is empty any more. The module docstring of `tests/benchmark_families.py` was
also corrected: it still said *three COVERED, five PARTIAL, three empty* long after the
gate had been pinned at four / six / one.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The causal layer | `pytest -q tests/test_causal.py` | **63 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 926 passed, 0 failed, 35 skipped, 283 deselected in 209.2 s** — 6 863 before, and the +63 is exactly the new module |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |
| Frontend type check | `cd web && npx tsc --noEmit` | **261 errors at `HEAD`, 261 with F14** — measured by restoring the three touched files to `HEAD`, counting, and restoring them. The change adds none. The 261 are the partial `web/node_modules` install recorded in F0 (120 are `Cannot find module`; the rest are prop-type cascades from those). `src/lib/types.ts` and `src/lib/lanes.ts` report nothing at all |
| Frontend gate, **in CI** | the `frontend` job of `.github/workflows/ci.yml` | **pass in 2 m 40 s on `efadb4d`.** That job is `npm ci` → `npx tsc --noEmit` → `npx eslint .` → `npx next build` → `npx vitest run`, on Linux with a clean install. So the lane's four frontend faces are verified by a gate that ran, not only by the Python parity test — and the 261 errors above are confirmed to be this machine's install rather than the change |
| Live database | `sqlite_master` on `data/arx.sqlite3` | **`causal_models` and `causal_hypotheses` are absent** — the phase created no table and wrote no row in production. Every cognition table that is present is at 0 rows |

Twenty-two mutations broken on purpose, all twenty-two red for their own reason — and the
one that came back green is the defect described above.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F14-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green with the licensed workbooks. F14 adds two tables | ☑ |
| F14-2 | `cd web && npx playwright test` — with both servers up and a compiled workbook | the lane rendering in a real browser. **Not `npm ci` and not `vitest`: CI's `frontend` job already ran those and passed** (see the table above), which is why this row is Playwright alone. `web/src/components/SourceBadge.tsx` has a new `LANE_META` entry and no `.test.tsx` covers the badge's rendering, so nothing has yet drawn the chip. Low priority — no minter can produce a causal ref for it to draw | ☐ |
| F14-3 | Nothing, until there is a cohort | **`DOC 07 §14`'s seven evaluations and `DOC 16 §2` family J's four data cases cannot be run by either machine.** This row is not a machine B task: it is the phase's honest boundary, and it closes when the platform has longitudinal multi-project data. Ticking it needs data, not a command | ☐ |

### What remains in F14

- **The causal data mart has no schema, and that is deliberate.** `DOC 07 §2` makes
  privacy and contractual scope prerequisites, and a grain invented now would be a schema
  for data nobody has. What F14 did instead was make the absence **structural**: a model
  with governance gaps is not publishable, so the data mart's arrival is gated rather than
  assumed.
- **`causal_ref` has no production caller**, and `publish` is its only one. This is the
  *wire-or-delete* rule being deliberately suspended for one reason, written down here so
  nobody has to guess: `DOC 07 §11` forbids offering a tool without a compatible dataset,
  and the four tools are the only things that would call it. `tests/test_causal.py`
  asserts none of the four is dispatchable, so wiring one reddens a gate and forces the
  cohort question to be answered rather than skipped.
- **`CitationChip` has no shape for an estimate.** The chip has exactly three — the
  Brain B passage span and two Brain A variants — and a guard refuses a fourth. A causal
  ref would therefore render as a **workbook chip**, which is the confusion `§7` forbids.
  It is unreachable today because nothing mints one into an answer; whoever wires C4 must
  decide the chip's shape in the same change, and will have to re-argue that guard's
  ruling to do it.
- **No estimator exists.** `estimator` is a declared string, not a computation. `DOC 07 §5`
  identifies and estimates; F14 records which estimator a model *claims*, and refuses to
  publish a number nobody computed.
- **Hypotheses are recorded and nothing reads them.** `HYPOTHESIZED_CAUSE_OF` edges are
  the semantic layer's vocabulary from `§8`; no retrieval path surfaces them, because a
  hypothesis surfaced beside cited evidence would be read as evidence.

---

## Between phases — the guard that stopped guarding

**Status:** complete in A · **branch:** `fix/closed-phases-guard-and-unwired-operators` (off F14)
**Not a phase.** A measured finding from F14's close, fixed on its own branch to keep one
pull request per phase.

### What was wrong

F4 added `CLOSED_PHASES` to `ai-svc/tests/test_concepts.py` so that a phase could not
ship while still naming itself as future work in an operator's `owner_phase`. It was
written as a hand-maintained tuple with the recorded intention *to extend it as each
phase lands*.

**It was never extended.** It sat at `("F0", "F1", "F2", "F3", "F4")` while F5 through
F14 shipped, so for ten phases the guard could not fire — and behind it nine operators
went on naming F6 and F8 as the phase that owed them a tool, six phases after both
closed. `operators.py`'s own docstring carried the matching false claim: that the
seventeen unimplemented operators *name capabilities that do not exist yet, and each one
says which phase owns it*. Neither half was true.

### The decision: do not wire the tools

`DOC 04 §9` names a tool `retrieve_experience`; `DOC 02 §8` names
`search_temporal_context` and `trace_fact_history`. None of the three is offered, and
that is now a recorded decision rather than an omission, because **all three would be
tools the production path cannot feed** — `DOC 07 §11`'s rule, which F14 applied to the
causal tools an hour earlier for the same reason.

| Blocked | The measurement |
|---|---|
| `RETRIEVE_RECOVERY`, `RETRIEVE_STRATEGY`, `RETRIEVE_OPTIMIZATION_TIP` | **Brain D is write-only in production.** `consolidation` calls `extractor.extract` on a closing durable turn, so candidates are written. `record_evaluation`, `verdict` and `promote` are implemented, tested and called by **nothing in `app/`** — so `RETRIEVABLE = {"approved"}` matches no row and `experience.retrieve` can never return one. Promotion is `DOC 04 §8`'s replay benchmark = F12's O3, deferred row F12-2 |
| `RETRIEVE_PROJECT_CONTEXT`, `RETRIEVE_TEMPORAL_FACT`, `TRACE_FACT_HISTORY`, `FIND_CONTRADICTIONS` | **The evidence lane is an open authority decision.** F5's store is reachable by a person (`GET /memory/{scope}/{label}/history`) and by no answer: a fact whose episode is a conversation has no lane, and F14 measured that minting one costs eight faces and a re-frozen baseline. No phase in the plan owns the decision |
| `EXTRACT_CLAIMS`, `CROSS_VALIDATE_CLAIM` | `DOC 05 §2`'s `ClaimExtractor` is the one module of the nine F12 recorded as having **no implementation at all**. `save_web_knowledge` prepares a save intent for human confirmation, which is consent rather than extraction |

So `owner_phase` is cleared on all nine — no phase owes them — and
`cognition.operators.BLOCKED` carries the measured blocker instead.

### What changed structurally

- **The closed-phase list is derived, not retyped.** `closed_phases()` reads every
  `## F<N> — ` section from this file. Writing a handoff entry is what closes a phase,
  and it is the one step nobody forgets; a tuple in a test file is written by whoever
  remembers. A meta-guard asserts the derived list still covers F14, so a heading
  format change cannot silently shrink the guard again.
- **Every unimplemented operator is classified exactly once**, across three classes:
  `implemented_by` (something other than a tool runs it — the seven pure operators and
  `SEMANTIC_GRAPH_PATH`, named as data so a path to a function nobody wrote goes red),
  `BLOCKED`, or an `owner_phase` naming a phase that has not shipped. Measured:
  **17 = 8 + 9 + 0**. A tenth arrival fails until somebody says which it is.
- **`closed_phases()` lives in `tests/phases.py`**, imported by both suites that need
  it. Writing it twice would be the defect it exists to fix.
- **A blocker has to point at something that exists.** Backticked tokens in a `BLOCKED`
  reason are resolved against the operator registry, the dispatchable tool set, `app.*`
  attributes and the repository's own paths. The first version of that assertion
  checked for the word *"exists"* and failed on a reason that named what exists in
  different words — a test of wording is not a test of substance.
- **The plan refusal names the blocker, not the phase.** `logical_form.validate` read
  `operator.owner_phase or 'a later phase'`, so clearing the phase would have made
  every one of the nine refuse with *it belongs to a later phase* — vaguer than before
  and untrue. It carries the `BLOCKED` reason whole now. `test_logical_form.py` has
  been through two rounds of exactly this: it once spelled `"F5"` by hand, F5
  reassigned the operators to F6, and the fix was to read the registry instead of
  writing the answer down. Same fix, one level further out.
- **The promotion guard matches the RECEIVER, not the name.** `temporal.promote` is a
  different function on a different store, so a guard keyed on the bare word `promote`
  would fire on legitimate Brain C work. The first version filtered `temporal.py` out
  by filename, and a measurement killed it: nothing in `app/` calls any of the three
  names today, so the filter filtered nothing — the `RETRIEVABLE` defect F8 recorded,
  reappearing inside a test.

### A third instance of the same rot, found by checking my own documentation

While verifying that no other document still claimed these tools existed, the **span
table** in `docs/cognitive-contracts.md §14b` turned out to carry three rows reading
*declared, unemitted until F6 / F8 / F9* — with all three phases shipped. A reader
planning work off that table would have believed all three were coming. Measured: none
of `research.mission`, `experience.retrieve`, `agent.invoke` has an emitter, and the
reasons differ.

| Span | What is actually true |
|---|---|
| `research.mission` | F6 shipped the mission engine and did not instrument it, so the name is a claim no code makes |
| `experience.retrieve` | Nothing calls `experience.retrieve` at all, so there is nothing to instrument — the write-only store above, one level down |
| `agent.invoke` | **Superseded, not pending.** F9 answered it differently: there is no agent invocation to wrap, because the agent is a *lookup on the operator* and rides `task.execute` as the `agent` attribute — the same shape as `answer.synthesize` |

`tests/test_otel.py` now refuses a span row that defers to a phase with a section in
`docs/HANDOFF.md`, and pins the measured unemitted set.

**And that detector was wrong on its first run**, which is the part worth keeping: it
scanned for `otel.record(otel.<NAME>, …)` and reported `retrieval.search` unemitted,
while `rag.py` emits it through `otel.span(otel.RETRIEVAL, …)` — the context-manager
form. **There are two emitters and the test knew about one.** It disagreed with
something already measured and the disagreement was the bug, which is the outcome to
hope for; the temptation was to edit the expected set instead.

### The second finding, recorded and not fixed

**F7's context assembler has no caller.** `cognition/assembler.py` implements
`DOC 09 §9`'s budgets and nothing in `app/` imports it. Together with the write-only
store above, that is the whole shape: **two mechanisms could carry Brain C and Brain D
into an answer — a tool and the assembler — and neither is wired.** Wiring context
injection changes every answer the platform gives, so it is a phase, not a correction.
Both measurements are pinned by `ast`-parsed guards, deliberately not by text search:
`operators.BLOCKED` *names* `record_evaluation` and `promote` in its own prose and lives
in `app/`, so a grep would have matched the explanation of the absence and reported the
absence closed.

### The half of it that closed, later

The assembler's missing caller is closed by `cognition/context_shadow.py` — see the
entry *Context assembly, measured before it is injected* below. The **finding is not**:
Brain C and Brain D still reach no answer, both `operators.BLOCKED` entries still hold,
and F7's deferred row is still open. A shadow measures the gap.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The concept suite | `pytest -q tests/test_concepts.py` | **52 passed** — 46 before, +6 |
| The trace suite | `pytest -q tests/test_otel.py` | **27 passed** — 25 before, +2 |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 934 passed, 0 failed, 35 skipped, 283 deselected in 206.0 s** — 6 926 at F14, and the +8 is exactly the new guards (6 in `test_concepts.py`, 2 in `test_otel.py`) |
| Break-on-purpose | 10 mutations, one per guard | all 10 red for their own reason |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

**Two full-suite runs were discarded before the one reported here**, because the
break-on-purpose harness mutated `ai-svc/app/` while they were running — twice. The
worker reloads on save, so a concurrent run measures a tree that no longer exists. The
rule is already in *Rules that outlive any single phase* below, and the way to break it
is to background a suite and then start something else; the discipline is to finish
every edit first and run the suite once, last.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| G-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green. `closed_phases()` reads `docs/HANDOFF.md` from the repository root, which the gate mounts (`context: ..`, `working_dir: /repo/ai-svc`) and which `test_engine_routes_flag.py` and `test_infra_deploy_guards.py` already do | ☑ |

### What remains — and what this deliberately does not do

- It does **not** wire a tool. That decision is recorded above with the measurement
  behind it, and it reverses the moment somebody wires promotion — which is what the
  pinned guard exists to announce.
- It does **not** take the Brain C lane decision. That is an authority decision and the
  programme's rule is not to invent one.
- It does **not** wire the assembler.

---

## F15 — Scale-out

**Status:** complete in A · **branch:** `feature/cognitive-f15-scale-out` (stacked on the guard fix)
**Design corpus:** `DOC 01 §32`, `§33`, `§34` · `DOC 15 §16`, `§17` · `DOC 14` W15

### The gate, and how it fails

`DOC 14` W15 is one sentence: *el cognitive roadmap no debe romper por infraestructura.*
It does not fail as a crash. It fails when a phase adds a resident process because
nobody wrote down that the budget was already spent.

### The measurement that makes the phase worth having

**Not one of the fourteen phases added a resident process.** No compose file in this
repository defines a Phoenix, an OTEL collector, a Neo4j or a separate vector server,
and the five services a plain `up -d` starts are the five that started before F0.

Four phases had the option and all four declined it, mostly saying so in the code:

| Phase | The resident thing it did not build | Where it says so |
|---|---|---|
| F2 | an OTEL collector | `PLATFORM_OTEL_EXPORTER` defaults to `none`; `otlp` is deliberately absent from the exporter list because it needs a package the image does not carry |
| F5 | a graph server | `DOC 02 §13` T1 requires the first phase to run without one; the T5 benchmark that would justify it is still open |
| F7 | a consolidation daemon | a durable job submitted **only when a trigger has fired** — a job per closing turn would be `write_amplification` going the wrong way |
| F12 | Phoenix, DSPy, GEPA | none installed, asserted by a test |

Each was right and none was recorded anywhere a later phase would look.
`ai-svc/tests/deployment_map.py` is that record.

### Why the registry is in `tests/` and not in `app/`

It is a table of architectural claims that gates read and runtime does not — which is
exactly `tests/benchmark_families.py`, and that precedent decided it. Putting it under
`app/cognition/` would have added a module with no production caller to a repository
that has been bitten three times by precisely that.

### A cap is not a budget, and my first guard got it backwards

I asserted the production caps oversubscribe the host. **They do not**: they sum to
7 680 MiB against 7 987, fitting with about 300 MiB to spare. The real shape is two
facts, and both defeat cap arithmetic:

- production and the dev stack **share this machine**, and their bounded services
  together (6 144 always-on + 3 072 dev) ask for more than the host has. They coexist
  because a cap bounds a worst case nobody reaches;
- **four of the five always-on production services declare no cap at all** — Caddy, both
  oauth2-proxies and the frontend — deliberately, so the OOM killer chooses the backend
  rather than the only listener on 443. A sum that omits four services is not a budget.

So the resident figure in the registry is the **measured ~4.0 GiB peak** from
`docs/deployment.md`, not the 6 GiB cap. Taking the cap would overstate the resident set
by 2 GiB and answer *no room* to a component that fits.

### The boundary, as data, with nothing split

`DOC 01 §33` fixes the order: *primero separaría boundaries y workers; después se asignan
recursos.* So `MODULE_SERVICE` assigns all 26 cognition modules to one of `DOC 15 §17`'s
eight services and a gate makes the map total. Seven processes on a host that cannot run
them would be infrastructure built for a machine nobody has, measured by nobody.

**And the map proves `DOC 01 §32`'s central claim structurally.** The claim is
`cognitive concurrency ≠ workbook execution concurrency`, which only buys anything if
the cognitive layer contains nothing that writes a workbook. Measured: **zero** cognition
modules are on `workbook_workers` or `libreoffice_pool`. Those two services are empty on
purpose, and a module landing there is a gate failure.

### The twenty-first inter-document conflict

`DOC 15 §17` draws eight boxes; `DOC 14` W15 lists six. Same picture — W15 folds the work
queue into the orchestrator and the LibreOffice pool into the workbook workers, and names
an observability service `§17` draws but omits. `DOC 00 §2` puts `DOC 15` above `DOC 14`,
so the eight are canonical. Resolved the way F0.A resolved the first twenty.

### Persistence (`DOC 01 §34`)

- **Intermediate stage: already true, by convention.** Eleven cognition stores share one
  shape — module-level `_conn`, `init_db()`, `close()`. That is the abstraction `§34`
  asks for, arrived at by copying. It is load-bearing in a way nobody wrote down:
  `conftest.py` closes stores by that shape, so a twelfth inventing its own would pin a
  deleted `tmp_path` for the rest of the session. Now asserted.
- **Scale stage: prepared and deliberately inert.** `data/schema.sql` is DDL-complete,
  `ai-svc/migrations/versions/001_initial_schema.py` exists and says it activates it,
  and neither `alembic` nor `psycopg` ships — so `PLATFORM_DATABASE_URL` refuses with a
  sentence rather than half-migrating.
- **`schema.sql` said *no migrations* and there is one**, dated 2026-08-07. It went stale
  the moment the migration landed and nothing noticed. Corrected and guarded.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The scale-out suite | `pytest -q tests/test_deployment.py` | **29 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **6 963 passed, 0 failed, 35 skipped, 283 deselected in 216.3 s** — 6 934 before, and the +29 is exactly `tests/test_deployment.py` |
| Break-on-purpose | 14 mutations, one per guard | all 14 red for their own reason |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| F15-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green | ☑ |
| F15-2 | `docker stats` with one compiled session, and `free -h`, on the deployed host | **the measured numbers this registry is built on.** ~4.0 GiB peak and ~3.9 GiB per session come from `docs/deployment.md`, which machine A cannot re-measure. Every headroom answer depends on them, so a resize or a dependency change invalidates the registry until this is re-run | ☐ |

### A method gap the round exposed

One mutation was caught and then **failed to restore**: `footprint_mib=4096` →
`6144` is the same byte length, and a restore inside the same second gives the same
mtime, so CPython reused the stale `.pyc` and the restored file read as still broken.
The trap was already recorded from F5 with `os.utime(path, None)` as the fix — **that
is half of it.** The bytecode has to be deleted, not merely invalidated by touch, and
the harness does both now.

### What remains in F15

- **Nothing is split, and that is the phase's decision rather than its shortfall.** The
  seven-service separation is a boundary map; turning it into processes needs a machine
  that fits them and measurements from it.
- **`DOC 15 §16`'s six stores are not separated either.** Relational, blob, vector,
  graph, Platform graph and observability are four SQLite files, a filesystem and an
  in-process index today. The document says *no es requisito migrar todo a la vez*, and
  nothing here has measured a reason to start.
- **`DOC 01 §35`'s knowledge snapshot manifest is not built.** It belongs with the corpus
  rather than with the topology, and the corpus already carries the cost this repository
  records: the tracked index is ~50 MB of history per rebuild.
- **The four uncapped always-on services stay uncapped.** That is deliberate — the
  backend's cap exists to make it the OOM victim — but it means the host has no total
  bound, and the first resident newcomer is the moment that has to be revisited.

---

## J0 — The decision contract, and the gate that says it changed nothing

**Status:** complete in A · **branch:** `feature/cognitive-j0-decision-contract` (stacked on F15)
**Design corpus:** `DOC 18 §3`, `§5`, `§6`, `§8`, `§9`, `§10`, `§11`, `§13`, `§14`, `§20`

### The gate is two halves and both are measured

`DOC 18 §13` J0: *la aplicación funciona sin TypeSafe y sin modificar respuestas
actuales.*

- **Without TypeSafe** — the SDK is not installed, a test asserts the import fails, and
  there is **no `jev_adapter.py`**. `DOC 18 §13` puts Jev at J1; an empty adapter would
  be the half-feature this repository has been bitten by three times. Same rule as F7
  with Mem0, F12 with DSPy, F14 with DoWhy.
- **Without changing answers** — nothing in `app/` imports the package (pinned by an
  `ast`-parsed guard), and `RuleDecisionModel` is not a stub but the routing logic the
  platform already runs, with equivalence checked over the **whole input space**.

### RuleDecisionModel is the current behaviour, not an imitation

| Decision | The rule it calls | How the equivalence is checked |
|---|---|---|
| `turn.route` | `cognition.planner.route` | 16 combinations of `has_workbook` × a spanning set of signals, including the two orderings that matter — optimisation outranking compliance, research outranking it too |
| `turn.intent_signals` | `brain.classify_turn_intent` | six signals compared against the classifier on the same question |
| `operator.choice` | `cognition.solver.choose` | the option list is **derived** from the implemented operator algebra, so a new operator cannot silently widen what a model may choose |
| `evidence.retrieval_route` | `cognition.event_memory.route` | all four inputs, exhaustively |

### Nothing may act, and that is the configuration

Every `auto_action_threshold` is **1.01** — above any confidence — so
`acting_policies()` is empty. `DOC 18 §9`'s table says of itself that it is
*orientativo, no es configuración final*, and `§11` wants ≥1 000 labelled
microdecisions; `docs/cognitive-contracts.md §15` records that nobody has decided who
labels them. A number below 1.0 would be a guess that silently authorises things.

Fourth time this programme has closed an open item by refusing to invent a number, after
F7's context budgets, F8's eight ranking weights and F12's ten objective weights.

### Two prohibitions built as absences

- `DecisionAnswer` has **no lane, refs, unit, coordinate or source** — `DOC 18 §8.5`, a
  decision never creates a factual evidence reference. Asserted from both sides: the
  type has nowhere to put one, and no `*_ref` minter in `evidence.py` takes a decision.
- `DecisionPolicy` has **no owner, scope, lane, grants or bypass** — `DOC 18 §3`, System
  0 always wins. A policy narrows a choice the caller already had. `owner_scope` is not
  a counter-example: it is a label the policy author writes for logging and
  benchmarking, never a scope the decision acquires.

Same construction as F8's `Experience` and F10's `Directive`.

### Calibration refuses a deterministic model, by name

A rule computes its answer; it does not predict it. Its confidence is 1.0, and a Brier
score over a column of 1.0s produces a number that looks like calibration and measures
nothing — worse, it would make the rules look better calibrated than the model they
exist to be compared against at J2. `calibration.report` raises `NotCalibratable`.

`selective_accuracy` is `None` when nothing cleared the threshold, never 1.0 over an
empty set — which is the true state of this repository today.

### Two things I got wrong, corrected by reading the functions

1. **`evidence.retrieval_route`'s options were invented.** I wrote `visual_retrieval`,
   `structured_lookup` and `workbook_binding`; `event_memory.route` returns
   `text_retrieval`, `event_bundle` and `event_history`. Now read off the function by
   exhausting its inputs, so an unreachable option and a forbidden outcome both fail.
2. **`operator.choice` returned the strategy and threw the solver's answer away** — a
   rule that calls the real code and then ignores it, which is worse than not calling
   it. It returns the operator now.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The decision suite | `pytest -q tests/test_decision_models.py` | **58 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **7 022 passed, 0 failed, 35 skipped, 283 deselected in 216.7 s** — 6 963 at F15, and the +59 is exactly the new module |
| Break-on-purpose | 14 mutations, one per guard | all 14 red for their own reason |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| J0-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green | ☑ |
| J0-2 | Nothing, until somebody labels a benchmark slice | **`DOC 18 §11` wants ≥1 000 labelled microdecisions and nobody has decided who labels them** (`docs/cognitive-contracts.md §15`). Until then every threshold stays at 1.01 and no decision may act. This row closes with data and a decision about who produces it, not with a command | ☐ |

### A test that could not tell two guards apart

`test_a_model_may_narrow_a_choice_and_never_widen_it` asked a question carrying the
policy's own options and had the model answer outside them — which
`question.validate_value` refuses **before** the policy is consulted. Disabling the
policy check left it green, and the break-on-purpose round said so.

They are two different lines and only one case can reach the second: a question whose
options are **wider than the policy's**. That is the real shape of `DOC 18 §7.3` — a
shortlist narrows a list, and what must be impossible is widening it. Split in two, and
each half now goes red for its own mutation.

Sixth phase in which a guard that could not fail was caught by running the round.

### One guard widened prospectively

`closed_phases()` matched `## F<N> — ` only. J0 is the first phase that is not an `F`,
so from here on the guard would have stopped catching a registry entry that names a
shipped phase — the same hole as the tuple freezing at F4, one letter narrower. The
pattern is `[FJ]\d+` now, and it was widened because the programme moved, not because
anything had already broken.

### What remains in J0

- **No call site, deliberately.** `DOC 18 §12` makes shadow mode J1's job, and a call
  site that changes no answer is dead weight until there is a second model to compare
  against. The guard that pins the absence says in its own message what to replace it
  with when J1 lands.
- **`LLMDecisionModel` takes an injected callable and has no default.** The provider
  client lives inside `brain.py`; importing it here would couple the decision contract
  to the answer path and invite a cycle, and `DOC 18 §5` keeps the vendor inside the
  adapter for the same reason. Tested with a double, exactly as F6 tested the web tools
  with no Brave key.
- **`ScoreQuestion` has no policy.** The type exists because `DOC 18 §5` names it; no
  decision in this repository is a score today, and inventing one to populate the type
  would be the opposite of the rest of this phase.
- **The state projector is a convention, not a component.** `DOC 18 §14` is still an
  open design item: `base.evaluate` checks a policy's required and forbidden features
  against the mapping the caller passes, which is the *check* a projector would need —
  but the projection itself is still the caller's to build.

---

## J1 — The provider, behind a flag, changing nothing

**Status:** complete in A · **branch:** `feature/cognitive-j1-jev-shadow` (stacked on J0)
**Design corpus:** `DOC 18 §5`, `§8`, `§9`, `§11`, `§12`, `§13`, `§15`, `§16`, `§20`
**Provider documentation:** `https://docs.typesafe.ai` — read for this phase, and the SDK installed and inspected rather than trusted

### What "prepared" had to mean

The instruction for this phase was that **adding the API key must be sufficient**. That
ruled out the comfortable version — an adapter behind a commented dependency — because
a package that is not in the image makes the key do nothing, and "prepared" would then
mean prepared except for the part that matters.

So `typesafe-sdk>=0.7.1,<1.0` is a **real requirement**, regenerated into
`requirements.lock.txt` (the image and CI install from the lock, so an unlocked
requirement is one the deployment does not have). The lock moved by exactly two lines:
`typesafe-sdk==0.7.1` and `tenacity==9.1.4`. It also wants `httpx2`, which this
repository already carried, so the second HTTP stack was paid for before this phase.

What keeps production unchanged is **`PLATFORM_JEV_ENABLED`, false by default**. With the
package present and the key set, the platform still behaves exactly as it did.

To turn it on, on machine B:

```bash
echo 'TYPESAFE_API_KEY=…' >> ai-svc/.env      # the SDK reads this itself
echo 'PLATFORM_JEV_ENABLED=true' >> ai-svc/.env    # nothing runs until this is true
```

`PLATFORM_JEV_MODEL` defaults to `jev-1.13.0`, `PLATFORM_JEV_TIMEOUT_S` to 5.0 and
`PLATFORM_JEV_SHADOW_SAMPLE` to 1.0.

### I read the SDK, not only the documentation, and they disagreed twice

Both disagreements would have surfaced **only with a key in place**, which is the
argument for installing the package on machine A even though it cannot be called here.

1. **`SystemOneResponse.request_id` raises** `TypeSafeError` when the response carried
   none, rather than returning `None`. Nothing in the adapter reads it — the id on a
   `DecisionAnswer` is minted locally — and the trap is pinned by a test.
2. **I got one wrong myself, and the first test run caught it.** I wrote in the
   adapter's docstring that the usage page's `result.choices[…]` accessors *do not
   exist on 0.7.1*, because the API reference lists only `model`, `usage` and
   `answers`. They do exist: they are properties, typed views filtered from `answers`,
   and a field listing does not show them. Corrected in both places, with the reason
   the adapter still reads `answers` — it asks one question whose kind it already
   knows, so the discriminated `type` is one lookup rather than a guess.

### The pin is verified, not trusted

`typesafe_sdk` ships `DEFAULT_MODEL = "jev-latest"`, so the provider's default is
exactly what `DOC 18 §11` forbids in a benchmark — and the provider's own documentation
gives the same warning. The adapter refuses both aliases in its constructor, sends the
pinned id, and then **checks the `model` the response reports**, because the response is
the only thing that knows which version actually served the request. A pin that is
asked for and not checked is a comment.

### A Noul has no confidence, and the number is theirs

`NoulAnswer` carries `noul` — a probability — and **no confidence field at all**, which
`ChoiceAnswer` and `ScoreAnswer` both have. `DecisionAnswer` requires one. Rather than
invent it, the adapter uses **TypeSafe's own published formula**, `(n·p_max − 1)/(n − 1)`,
whose three-option case their documentation prints as `(3·p_max − 1)/2`. At n = 2 with
`p_max = max(noul, 1 − noul)` that is `|2·noul − 1|`, and a noul of 0.5 correctly yields
zero confidence. Six values are pinned by a parametrised test.

### Shadow measures agreement, and refuses to call it accuracy

`shadow.py` runs the provider beside the rule after the turn is persisted, records the
comparison and returns nothing. Three gates before anything is spent, each a different
question: is the feature on, is the provider reachable, did sampling select this turn.
Sampling is **deterministic on the turn id**, because a random draw would make two runs
over the same traffic disagree about which turns were measured — a property
`DOC 18 §11`'s benchmark cannot have.

**Agreement is not accuracy**, and the column is named `agreed` for that reason. The
rule it agrees with is `planner.route`, a keyword classifier `DOC 05 §8` names as an
optimisation target *because it is expected to be wrong sometimes*. Where the two
disagree the row says so and nothing says who was right. `SliceReport` has no
`accuracy` field and a test asserts its absence.

The rule is computed **first and unconditionally**, so a provider failure costs
nothing: by the time the provider is asked, the value that would have been used already
exists. `agreed` is `None` on failure — unknown is not disagreement.

### The host, and why it is the one F3 already built

`cognition.turn_tasks.record_shadow` runs after the turn is persisted, is wrapped by
`@_safe`, and is handed exactly the state J1 needs. A second shadow host would be a
second thing to keep off the answer path. `_shadow_decisions` is annotated `-> None`,
assigns nothing from `shadow_turn`, and a test asserts both — a recorder whose result
can be read is one commit away from being read.

J0's guard said *nothing imports the decision contract*; its own failure message said
what to replace it with, and this phase did: **exactly one importer**, the turn
recorder.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The adapter and shadow | `pytest -q tests/test_jev_adapter.py` | **27 passed** |
| The live probe, offline | `pytest -q tests/test_jev_live_harness.py` | **14 passed** — every check in the probe, with no key and no network |
| The live probe itself | `pytest -q tests/test_jev_live.py` | **3 skipped**, which is the correct result without a key |
| The contract | `pytest -q tests/test_decision_models.py` | **61 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **7 073 passed, 0 failed, 38 skipped, 283 deselected in 211.5 s** — 7 022 at J0, and the +54 reconciles exactly: 27 in `test_jev_adapter.py`, 14 in `test_jev_live_harness.py`, **3 skipped** in `test_jev_live.py` (the correct result without a key), +2 in `test_decision_models.py` where J0's two guards became three, and **+8 in `test_settings.py`**, which is parametrised over every declared variable and covered the four new `PLATFORM_JEV_*` ones without being touched |
| Break-on-purpose | 20 mutations, one per guard | all 20 red for their own reason — after the round found one guard that was not one, and one mutation of mine too weak to prove anything |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |

**In the original machine-A verification, no provider call was made and no money was spent.** The responses in the tests are
the SDK's own `ChoiceAnswer`, `NoulAnswer` and `SystemOneResponse` objects handed to the
adapter through an injected client: what is doubled is the network and nothing else. A
hand-written stand-in would have agreed with whatever the adapter expected — which is
precisely how it confirmed my wrong claim would have gone unnoticed.

### J1-2 — live result on the review host (2026-09-24)

The live probe passed **3 tests** using the provider key only in the process environment;
it was not written to `ai-svc/.env`. The pinned model was `jev-1.13.0`. On the eight
`turn.route` boundary states it recorded **agreement 0.75**, **0 unavailable**, mean
confidence **0.69375**, p95 latency **735.882 ms**, and **2 disagreements**. All eight
answers await human correctness labels; this closes J1-2, not J1-3. The run's local
`ai-svc/jev_live_run.json` report is gitignored.

### J1-2 is a command now, and J0-2 turned out to be smaller than it read

The row used to say *set the key, take real turns, then read `slice_report`* — three
vague steps and a judgement about how many turns is enough. It is one command:

```bash
cd ai-svc && PLATFORM_JEV_LIVE=1 .venv/Scripts/python.exe -m pytest -q \
    tests/test_jev_live.py -m "" -s
```

`TYPESAFE_API_KEY` is the **only** prerequisite — not even `PLATFORM_JEV_ENABLED`, because
the probe constructs the adapter directly rather than switching shadowing on for real
traffic first. It asks eight states chosen as the boundary cases of `planner.route`'s
ordered tests (a sample of easy questions would report a flattering agreement), prints
the slice report and writes `ai-svc/jev_live_run.json`. Ten provider calls total: eight
boundary route decisions, one pinned-model check and one Boolean/Noul check.

`tests/test_jev_live_harness.py` exercises every check in it offline, with no key and
no network — the rule `CLAUDE.md` records for the agent evaluation: *a run without a
key must verify the harness rather than silently pass.* It also asserts the probe's
eight states reach **every** route the rule can return, so a probe that stopped
measuring one would say so.

**And J0-2, reviewed against the provider's own documentation rather than assumed.**
`DOC 18 §11`'s ≥1 000 labelled microdecisions reads as a wall. It is the bar for the
*official* benchmark and for `§24`'s active control — not for J2's exploratory gate.
Three things the provider's own pages say:

- their method is *"test thresholds by plotting confidence against accuracy on your
  data"*, and their worked cookbook chose a 0.9 cutoff from **60** labelled filings,
  where ≥0.9 was right 90 % of the time and below it 40 %;
- **`DOC 18 §13` J2's gate needs no labels at all** — *end-to-end success no baja y
  coste/latencia mejoran materialmente* is an outcome comparison. J2 is not blocked
  by this row, and my earlier statement that it was is corrected here;
- disagreements are useful for triage, but they are not a correctness sample: both
  answerers can agree and still be wrong. `shadow.label_candidates()` samples all
  answered rows, including agreements, and `shadow.disagreements()` stays separate.

So the loop is implemented: `shadow.label_candidates()` exports a random sample of
answered rows, `shadow.label()` writes ground truth with its author's name, and
`shadow.outcomes()` turns only labels into `calibration.Outcome`s. The production store
has no labels yet. `SliceReport.awaiting_label` counts unlabelled answered rows; it is
not a claim that every row must be reviewed.

### The provider's documented ceilings are checked before a request

255 options per Choice and 10 levels per Score. Not theoretical: `operator.choice`
**derives** its option list from the operator algebra — 17 today — so the repository
can grow into the first of them without anybody editing a list, and the failure would
otherwise be a 422 on a live call.

### A mutation of mine that proved nothing, which is a different mistake

One of the twenty came back green: I removed the *supplier research* probe state and
the coverage test stayed passing. That was **not** a weak test — it asserts set
equality over the routes the eight states reach, which is the right claim. Three of
the states reach `research`, so removing one uncovered nothing. The mutation that
proves the test removes the **only** witness of `cross_source`, and it goes red.

Worth separating from the other failure this round found: a guard that cannot fail is
a defect in the test; a mutation that cannot fail is a defect in the round.

### A branch this phase made unreachable in the same commit that wrote it

`available()` has three refusals — the flag, the package, the key — and the test could
only reach two, because **J1 is the phase that installs the SDK**. Breaking the package
branch on purpose left the test green, which is the signal that a line is guarded by
nothing. `sys.modules["typesafe_sdk"] = None` exercises it as it would be on a
deployment that predates this lock, without uninstalling anything.

Seventh phase in which the round found a guard that could not fail, and it has not once
been the same kind of mistake twice.

### Verification status — open items marked `☐`

| # | Command | Must produce | Done |
|---|---|---|---|
| J1-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green, after one new table (`decision_shadow`) and one new dependency | ☑ |
| J1-2 | `cd ai-svc && PLATFORM_JEV_LIVE=1 .venv/Scripts/python.exe -m pytest -q tests/test_jev_live.py -m "" -s` | **measured on the review host 2026-09-24:** 3 passed; model `jev-1.13.0`, n=8, agreement 0.75, unavailable 0, mean confidence 0.69375, p95 735.882 ms, 2 disagreements. Ten provider calls total. J1-3's human labels remain open | ☑ |
| J1-3 | gather an answered shadow population for one pinned model/policy cohort; use `shadow.label_candidates("turn.route", model_version="jev-1.13.0", policy_version=…)`, label a random sample with `shadow.label(row_id, correct_value=…, by=…)`, then inspect `shadow.outcomes("turn.route", model_version="jev-1.13.0", policy_version=…)` with `calibration.report(…, auto_threshold=…)` | exploratory calibration for one slice. Agreements are included; disagreements alone are biased. This does not complete J0-2's ≥1,000-label official benchmark/active-control requirement | ☐ |

### What remains in J1

- **Batching is not used.** `system_one` takes a mapping of named questions and
  `DOC 18 §15` wants that; the adapter asks one at a time because `BaseDecisionModel`
  does, and changing `evaluate`'s shape is a change to the contract every other adapter
  implements. J1's gate is that nothing changes, so it waits.
- **Only one decision is shadowed.** `DOC 18 §13` J1 lists intent, primary agent,
  complexity and `needs_web`; `turn.route` is the one with a policy, a rule and a
  caller today. `turn.intent_signals` has a policy and a rule but no shadow host that
  holds the question text, and *complexity* has neither.
- **`ScoreQuestion` reaches the provider untested against a real score.** The
  translation builds a `Score` with `criteria=["level 0", …]`, which is a placeholder
  rubric: `DOC 18 §5`'s Score takes ordered descriptions and no decision in this
  repository is a score yet, so there is nothing to describe.
- **The retry policy is the SDK's default.** `RetryPolicy(max_retries=2, …)` is not
  configured here. `DOC 18 §20`'s chain is about what happens when the provider gives
  up, not about how hard it tries, and a retry budget tuned before a single real call
  would be a guess.
- **Nothing reads `Usage`.** The provider returns `input_tokens` and `output_tokens`;
  `DOC 18 §21` wants cost per *completed task*, never per call, so wiring it to the
  existing cost meter needs the task boundary rather than the call.

---

## J2 — Low-risk routing, and the door a threshold walks through

**Status:** complete in A · **branch:** `feature/cognitive-j2-low-risk-routing` (stacked on J1)
**Design corpus:** `DOC 18 §7.2`, `§7.3`, `§7.4`, `§9`, `§10`, `§11`, `§12`, `§13`, `§24`

### Why this phase is a gate and not four switches

`DOC 18 §13` J2 is *routing de bajo riesgo*, and the obvious reading is: turn on agent
routing, model tier, tool shortlist and source priority. That cannot be done honestly.
J2's own gate is **end-to-end success no baja y coste/latencia mejoran materialmente** —
a comparison over real traffic. At J2 implementation time no such measurement existed:
J1-2 had not run because the key was on machine B. The live probe has since run (see
the dated result at the top), but its eight unlabelled fixtures are not a traffic cohort.

So J2 builds the **door**: the three remaining low-risk policies with the rules they
already had, and the thing that decides whether a threshold may stop being 1.01. The
door matters more than what walks through it. A threshold is the number that decides how
much of a workflow runs without a person, and one lowered on a hunch is the most
expensive mistake this layer can make.

### The three policies, and one shape decision each

| Decision | Rule | The decision about its shape |
|---|---|---|
| `agent.route` | `agents.agent_for(operator)` | A lookup, not a heuristic — F9 derived `may_claim` from the lanes an operator mints, so a model picking differently can choose a worse executor but never widen what it may claim. Six live tools map to no operator, and the rule **refuses** rather than naming the nearest specialist: a false `agent` on a span is worse than none |
| `model.tier` | `tier_for_round` | **Two tiers, not `§7.2`'s five.** The ladder is the vocabulary; what `brain.py` can route to is the loop model and `PLATFORM_LLM_MODEL_REASONING` for the written answer. Declaring five would be J0's invented-options mistake again. Priced **medium** risk, not low: `§7.2` says *Jev clasifica; System 0 aplica la política*, and a tier chosen too low on the answering round is a worse deliverable that retrying does not undo |
| `tool.shortlist` | `tool_is_a_candidate` | **Boolean, asked once per tool.** A shortlist is a subset and `ChoiceQuestion` returns one option, so modelling it as a choice would have made the decision the wrong shape — the provider's own fan-out pattern is the right one. `§7.3`'s deterministic capability filter runs **first**; the semantic shortlist narrows what survives |

The fourth of `§13`'s list, research source priority, is not here: it is keyed on
`trust_tier`, which `DOC 06 §5` makes a **source class and never a score**, so there is
no threshold for a model to clear. It is recorded under what remains.

### The promotion gate

`promotion.evaluate_promotion` answers one question — may this slice's threshold be
lowered — and every refusal cites where it comes from:

| Refusal | `DOC 18` |
|---|---|
| too few shadowed decisions **for this slice** | `§12`: *no promover por una media global* |
| too few labelled outcomes | `§11`, made bounded by J1's disagreement queue — the message names it |
| an alias instead of a pinned version | `§11`, and the provider's own warning |
| selective accuracy below the floor **the caller states** | `§24` criterion 4 requires a floor and prints no number, so this repository invents none |
| any decision that would have acted and was wrong | the same fact an operator actually feels |
| nothing reached the threshold at all | `§10`: the metric is accuracy **where confidence clears it**, and over an empty set that is *unmeasured*, not *high* |
| `never_autonomous` | `§9`: global knowledge promotion is never autonomous by the provider alone |
| **v2:** the exact 95 % upper bound on the error among answers at the threshold exceeds the caller's `max_error_rate` (no default) | `§10` and `§24` criterion 4 read as what the sample **certifies**: no error in 65 bounds the rate at 4.5 %, not 0 %, and a 2 % limit needs 149 all-correct answers — see [cognitive-contracts.md](cognitive-contracts.md), J2 v2 |
| **v2:** the outcomes judged overlap the `selection_ids` that chose the threshold, or the selection is unstated (no default; an empty set is the recorded claim *fixed a priori*), or — read from the store, where the gate removes the selection from what it judges — a selection that was chosen rather than drawn | the 2026-09-29 review: a threshold chosen and graded on one sample reports its own fit. `bounds.split_outcomes` + `bounds.select_threshold` (Learn-then-Test) choose on a keyed calibration half; a hand-picked exclusion could otherwise remove exactly the wrong answers |

It reports **all** of them at once — a verdict that stops at the first failure makes
promotion whack-a-mole, and the whole list is what shows whether the gap is a morning's
labelling or a different model.

`promote` **recomputes** the verdict rather than trusting the caller's, which is F12's
lesson stated again: a gate that runs once is the gate a candidate walks past. It needs
a person's name. It writes a new policy *version*, so rollback is selecting the previous
one — one change, `§24` criterion 12 — and `rollback` needs no verdict at all, because
refusing more is always safe. That asymmetry is why one is a one-liner and the other is
a gate.

### Two absences, both asserted

- **Nothing is promoted.** All seven decisions still refuse to act.
- **Nothing reads `active_threshold`.** Wiring it into `decide_action` would make a
  promotion change behaviour the moment it is written, and J2's gate is the end-to-end
  comparison that has to happen first. The guard's message says what to replace it with
  once that comparison has been run.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The promotion gate | `pytest -q tests/test_promotion.py` | **17 passed** |
| The three routing decisions | `pytest -q tests/test_j2_routing.py` | **14 passed** |
| The decision suites together | `pytest -q tests/test_decision_models.py tests/test_jev_adapter.py tests/test_jev_live_harness.py tests/test_promotion.py` | **119 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **7 109 passed, 0 failed, 38 skipped, 283 deselected in 213.8 s** — 7 073 at J1, and the +36 reconciles exactly: 17 in `test_promotion.py`, 14 in `test_j2_routing.py`, 5 in `test_handoff_counts.py` |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |
| Break-on-purpose | 13 mutations, one per guard | all 13 red for their own reason — **after two of mine had to be rewritten**, one because it only added a comment and one because it collided with a test that was already red |
| The handoff's own arithmetic | `pytest -q tests/test_handoff_counts.py` | **5 passed** — see below |

### The document's own arithmetic is derived now, because it was wrong twice

Writing this phase's entry meant updating two numbers the runbook states about itself
— *the ledger has N rows* and *M of them are the same command*. Both had been typed by
hand three times and **both had been wrong**: the gate count said seventeen, then
eighteen, then nineteen, while the table held eighteen, nineteen and twenty. Off by one
in each direction, in a sentence whose whole purpose is to stop somebody running the
container gate twenty times.

`tests/test_handoff_counts.py` derives all of it: the row count, the gate count, the
enumerated list in Step 1 (a second place the same fact can be wrong independently),
the per-phase counts in the index, and that the ledger and the phase entries hold the
**same set** of rows — because machine B ticks each row in both places, and a row
present in one is a row that gets ticked once and stays open.

It caught one on its first run. **F0's deferred table was invisible to it**, because
F0 wrote `### Deferred to machine B` before the convention settled on
`### DEFERRED to machine B — pending`. Four rows, complete and correct, under a heading
nothing could find. Normalised.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| J2-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green, after one new table (`decision_promotions`) | ☑ |
| J2-2 | run real shadow traffic, label a random sample including agreements, then `evaluate_promotion("agent.route", proposed_threshold=…, floor=…, model_version="jev-1.13.0", max_unavailable_rate=…, max_error_rate=…, selection_ids=…)` against that exact cohort — v2: the threshold chosen by `jev_promotion select` on a calibration half, judged on the rest | **either a refusal with named gaps or a candidate verdict.** The verdict needs 30 labels overall, 30 labelled answers above the candidate threshold, 100 successful observations, and a caller-stated unavailable-rate limit. Then run `DOC 18 §13`'s end-to-end success/cost/latency comparison with and without the candidate on the same population. **Nothing may be wired to `active_threshold` before that comparison; 1,000 labels remain required for official benchmark/active control** | ☐ |

### What remains in J2

- **Research source priority is not a policy**, and that is a finding rather than an
  omission. `DOC 18 §13` lists it among J2's four, but `DOC 06 §5` makes `trust_tier` a
  **source class and never a score** — two sources of one class have no preference, so
  there is no threshold for a model to clear. Making it one would mean inventing a
  ranking `DOC 06` deliberately refused.
- **`active_threshold` has no reader**, deliberately, and the guard says so.
- **The floor has no default.** `evaluate_promotion(floor=…)` is required. `DOC 18 §24`
  asks for selective accuracy above a floor and prints no number; a default here would
  be this repository inventing the most consequential number in the decision layer.
- **`MIN_LABELLED = 30` and `MIN_SHADOWED = 100`** are exploratory floors on the exact
  decision/model/policy cohort, not quality targets. At least 30 labels must also clear
  the proposed threshold; one high-confidence answer cannot carry the selective metric.
  The provider's worked example used 60 labelled items. The ≥1,000 official benchmark
  and active-control gate remains separate and open. **Since v2 these floors are
  necessary, not sufficient:** 30 all-correct labels bound the error only at 9.5 %, so
  the caller's `max_error_rate` — checked on the exact upper bound, on outcomes that did
  not choose the threshold — is what actually decides how many labels a promotion costs.
- **A promoted threshold is per decision, never per model.** Promoting `agent.route`
  says nothing about `model.tier`, which is `§12`'s rule applied at the other end.

---

## Context assembly, measured before it is injected

**Status:** complete in A · **branch:** `fix/context-assembler-shadow` (off J2)
**Not a phase.** The half of the *Between phases* finding that closes without changing
an answer.

### What was closeable, and what was not

That finding was three things, and only two of them were blocked:

| | |
|---|---|
| Brain C and D have no **tool** | blocked. `DOC 07 §11`'s rule applies, and Brain D's store is write-only because nothing promotes an experience |
| The assembler is not **injected** | blocked. It changes every answer the platform gives, which is a phase with a measurement in front of it |
| The assembler had **no caller at all** | **not blocked by anything.** So nobody could say what it would inject, at what cost, or whether F7's four budgets bind |

The third is closed. `cognition/context_shadow.py` runs after `close_turn` has
persisted the turn, gathers the four sources of `DOC 09 §9`, calls `assemble`, writes a
row and returns nothing. The third shadow in this repository after F3's plan and J1's
decision, for the reason both exist: the comparison is what you need **before** you are
allowed to change behaviour.

### What it makes answerable

| Question | Answered with "unknown" until now |
|---|---|
| How much context would be injected, per source | against the 1 000 tokens F7 anchored on, and whether any source **drops** at that size — `DOC 09 §9`'s *no concatenar todo lo encontrado* has never been run against real content |
| Does Brain C have anything to say on a real turn | the first evidence either way since F5 built it |
| How empty is Brain D | **two numbers**: written against retrievable. A single count cannot show the gap; the pair shows that the first grows and the second stays at zero |

The diagnostic is the point as much as the mechanism: every source reports **why** it
was silent, because an empty source and an unreachable one are the same number and
different facts. On an empty platform it reads
`experience=0 (0 retrievable of 1 written — nothing in app/ promotes an experience)`.

### The guard from the finding fired, and evolved rather than being deleted

`test_nothing_in_production_assembles_a_context_budget` read *nothing in `app/` imports
the assembler*, and went red when this gave it one. Its own message asked two
questions and both have answers, which are now the test:

- **wired into the prompt path?** No — into a shadow. **F7's deferred row is not
  tickable**, and ticking it because an importer appeared is exactly the misreading
  the guard exists to prevent;
- **do the `operators.BLOCKED` entries need re-reading?** Re-read, and they hold.

Two more guards fired, both F15's and both correctly: a new cognition module needs a
service on the boundary map, and a new store needs the twelfth entry in `conftest.py`'s
isolation tuple — *that is not bookkeeping, it is the whole isolation*, as its own
message says.

### And the arithmetic guard caught its own hidden vocabulary, twice

`tests/test_handoff_counts.py` was written one entry ago to derive the numbers this
document states about itself. Adding a non-phase entry with the id prefix `CS` broke it
in **two different places, for the same reason**:

- the row-id pattern was `[FJG]` — the three prefixes that existed the day it was
  written — so `CS-1` was not miscounted, it was **invisible**;
- the entry scan matched section titles of the form `F<n> — ` or `Between phases`, so
  this entry's table was invisible too.

Both are now vocabulary-free: any `<PREFIX>-<n>` is a row, and any `##` section with a
deferred table has one. **A guard with a hidden vocabulary is worse than a miscount** —
a wrong number is visible and an unrecognised row is not, and every check in the file
skipped it without saying so.

### Verified on machine A

| Gate | Command | Measured |
|---|---|---|
| The context shadow | `pytest -q tests/test_context_shadow.py` | **11 passed** |
| Fast suite | `cd ai-svc && .venv/bin/python -m pytest -q` | **7 121 passed, 0 failed, 38 skipped, 283 deselected in 208.9 s** — 7 109 at J2, and the +12 is 11 in the new module plus one parametrised case for the new component in the deployment registry |
| Doc gate | `ai-svc/.venv/bin/python ai-svc/scripts/check_doc_references.py` | OK |
| Break-on-purpose | 8 mutations, one per guard | all 8 red for their own reason |

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| CS-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green, after one new table (`context_shadow`) | ☑ |
| CS-2 | take a working day of real turns, then `cognition.context_shadow.rollup()` | **the numbers F7's budgets have never been measured against**: mean tokens per turn, offered and dropped per source, how many turns dropped anything, and which sources were silent across the whole population. A source that never drops is one whose budget is arbitrary; a source silent across real traffic is either unreachable or not worth its budget, and those need different fixes | ☐ |

### What remains

- **The injection is still a phase**, and this does not shorten it — it gives it the
  measurement it was missing.
- **Brain D is still write-only.** The shadow counts the gap; F12's O3 closes it.
- **Brain C's lane is still undecided.** Unchanged by any of this.
- **`GATHER_LIMIT = 40` is a number this fix states.** It is deliberately above the
  budgets so a source *can* be seen dropping; if a real population never approaches it,
  it is the wrong instrument rather than a passing result.

---

## J3 — Retrieval, research, memory, and the projector `§24` asks for

**Status:** complete in A · **branch:** `feature/cognitive-j3-retrieval-research-memory` (stacked on the doc branch)
**Design corpus:** `DOC 18 §7.5`, `§7.8`, `§7.9`, `§7.10`, `§7.13`, `§14`, `§19`, `§24`

### The correction that made this phase possible

The previous section of this file said J3 was not started because *it would route
toward two brains that reach no answer*. That was wrong, and it is worth writing down
rather than quietly fixing: `§7.9` and `§7.10` are **ingestion-side** triage — which
relation two facts have, which trajectories are worth reflecting on — while #150's
finding is about what **leaves** Brain C and Brain D. They do not meet. The reasoning
had been done from the section numbers rather than from the sections.

### What J3 declares, and why each one is a description rather than a proposal

J3's gate is *mejora verificable en Retrieval, Research, Temporal y Memory* — four
benchmark families, all needing the key and real traffic. So five decisions are
declared and none is switched on. What separates that from a table of names is that
**each describes a rule this platform already runs**: a policy whose deterministic
fallback does not exist fails open on the day the provider does.

| Decision | The rule | The shape decision |
|---|---|---|
| `retrieval.passage_support` (`§7.5`) | the grounding gate's comparison, per passage | **Boolean**: variant C filters a list the reranker already ordered. The **score kind is required** — the gate was inert for a year comparing an RRF artefact against a cosine threshold, where rank-1 is exactly 0.5 however irrelevant. Unknown kind ⇒ not support |
| `research.deep_read` (`§7.8`) | `research.PRIMARY_CLASSES` + `research.is_stale` | Reversible, so low risk: `DOC 06 §10` ends a mission on coverage, not on a URL count. Freshness is **computed, never asked** (`§8.1`) |
| `temporal.contradiction_cause` (`§7.9`) | `temporal.contradiction_cause`, split out of `_classify` here | **Four booleans.** Splitting the judgement from the two rows made *only what is relevant* expressible: there is nowhere in this state to put a value, a subject or an owner. Four causes and not five — `TEMPORAL_UPDATE` is the conflation `DOC 02 §9` warns against |
| `experience.deep_reflection` (`§7.10`) | the recovery pattern `extractor.recoveries` reads | Checked **against the extractor** over the four trajectory shapes it distinguishes, so the triage cannot drift from what it gates |
| `context.keep_class` (`§7.13`) | the assembler's budget outcome | Three classes, and **the rule reaches two**. Nothing here can say `irrelevant`; that gap is the measurable value of the decision |

### The two things this phase actually changed

**System 0's never-drop list is structural.** `§7.13` keeps cited EvidenceRefs, pending
contract requirements, active plan constraints, security/owner context and tool outputs
a derivation needs out of the droppable space. Rather than trusting a model to return
`must_keep`, **`must_keep` is not an option**: `projection.NEVER_DROP` partitions those
items out before the question exists. A model that can return it is a model that can
also fail to, and the failure drops the evidence ref the answer cites.

**The state projector**, which closes `§24` criterion 10 and the `docs/cognitive-contracts.md §15`
open item of the same name. Until J3 the check was a **blacklist keyed on names**; `§14`
asks for *construye sólo la información relevante*, which is a whitelist. Each state is
now projected to its policy's `required_features`, and every rule is run on both the
full state and the projection and must answer the same — the property that keeps a
whitelist honest rather than hopeful. The surviving values are then scanned for `§19`'s
secrets and PII with `cognition.experience.content_refusals` (the detectors that
already exist), and a hit **refuses** rather than redacting: a silent redaction changes
the decision and reports success.

### Verified on machine A

| Gate | Measured |
|---|---|
| fast suite | **7 198 passed**, 40 skipped, 283 deselected |
| `tests/test_projection.py` | 41 passed, 2 skipped |
| `tests/test_j3_fabric.py` | 35 passed |
| break-on-purpose | **19 mutations, 19 red**, each for its own reason |
| doc gate | OK |
| secret scan | clean |

### Four things the build found

- **Four benchmark slices from J0 and J2 were filed under the wrong family.** `DOC 18
  §11` names its nine — Intent, Agent routing, Tool routing, Retrieval, Evidence,
  Research, Memory, Supervisor, Risk — and the letters had been handed out in the order
  the policies were written: `agent.route` sat under Retrieval, `tool.shortlist` under
  Research, `operator.choice` under Agent routing, `evidence.retrieval_route` under Tool
  routing. Nothing was wrong in a way any test could see, because a slice name is a
  string until somebody groups a benchmark by it — and grouping by it is the whole of
  `§12`'s *no promover por una media global*. `BENCHMARK_FAMILIES` is data now and the
  check is derived. Two decisions have **no** family in `§11` — `model.tier` and
  `temporal.contradiction_cause` — and carry an `unmapped.` prefix rather than borrowing
  a letter that measures something else. The evidence that the new mapping is right is
  not an assertion: the three families left unused are Evidence, Supervisor and Risk,
  which are exactly J4, J5 and `§7.12`.

- **A Unix timestamp reads as a phone number.** The first projector stringified every
  value, so `retrieved_at=1_000_000_000.0` matched the PII detector's nine-to-fourteen
  digits and refused `research.deep_read` outright — while eleven other policies passed,
  which reads like a policy bug. `content_refusals` is a detector for **prose**; a float
  is not prose, and the scan now walks strings only.
- **A source-text detector survived its mutation.** The first test that the shadow
  persists the *projected* hash read `inspect.getsource` and required the word
  `projection_hash` — and stayed green when the raw hash was put back, because the
  function's import line still contained the word. Ninth of this species. It asserts on
  the stored row now.
- **A wiring guard that passed on a dead function.** The test that the triage reaches
  production parsed `app/` for the decision id and survived **deleting the call**,
  because the id is a literal inside `_shadow_triage` whether or not anything invokes
  it. There is a behavioural guard beside it now.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| J3-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green. **J3 adds no table**, so this is the plain gate | ☑ |
| J3-2 | with the key: `DOC 18 §7.5`'s variants A/B/C against `data/knowledge/retrieval_hits.json`, **per question** | A is already measured (recall@6 0.8073, MRR 0.6446, n=109). B and C need the key **and** a call site in `rag.search` that J3 did not build. The gate is `§7.5`'s own rule: a recall loss is not bought with cost | ☐ |
| J3-3 | a population of real turns with `PLATFORM_JEV_ENABLED=1`, then `decision_models.shadow.slice_report(...)` per J3 slice | agreement, confidence distribution and latency for `S1-G.trajectory` at least — it is the one decision with a call site. The other three need one each before they can produce a row | ☐ |

### What remains in J3

- **Four of the five have no call site.** Only `experience.deep_reflection` is shadowed,
  in `extractor._shadow_triage`, because the extractor is offline (`DOC 04 §5`) and
  costs an answer nothing. The other four sit in paths an answer runs through —
  retrieval, a mission, `assert_fact`, the assembler — and each needs its own wiring,
  which is cheap to write and impossible to judge until J1-2 has produced one number.
- **`irrelevant` is unreachable by the rule**, deliberately, and the guard says so. It
  is a judgement about meaning rather than size and it is exactly what `§7.13` adds.
- **The projection size is measured, not capped.** The fixture sweep's maximum is 198
  characters. `§19` wants a ceiling on workbook payloads, but neither request contract
  declares a maximum from which to derive one, so an invented cap would be a guess.
  `BaseDecisionModel.evaluate` now records the actual projected character count per
  decision in `DecisionBatch.usage`; a 100,000-character declared input verifies that
  the runtime measurement follows what the model receives. That telemetry does not
  reject an oversized input.
- **13.4 % of the corpus would refuse the passage filter, and 92 % of that is wrong.**
  Measured here, on machine A, over `data/knowledge/chunks.jsonl`: 805 of 5 998 chunks
  trip the projector's PII scan — **19 for a real email, 47 for both, and 737 for
  nothing at all**. `content_refusals`' phone detector matches any nine-to-fourteen
  digit run, and `3.91566265060241` or the tabular id `019967601576382273` is exactly
  that. It is the Unix-timestamp false positive at corpus scale. **Nothing refuses
  anything today** — J3 wired no call site into `rag.search`, which is row J3-2 — so
  this is a number for the phase that does, rather than a defect in this one. Without
  it that phase would ship a privacy guard that appears to work while filtering out an
  eighth of the corpus. The detector is deliberately **not** loosened here: `_PHONE`
  belongs to `cognition.experience`, and a bare high-precision float escapes
  `_QUANTITY`, so it is currently what keeps a PHPP value out of Brain D — relaxing it
  is F8's decision with F8's tests. `tests/test_projection.py` pins the species as a
  unit and carries the command to re-measure.
- **`UNTRUSTED_FEATURES` now reaches the provider prompt.** The three current external
  text features are `passage_text`, `source_title` and `evidence_label`. `JevDecisionModel`
  appends an explicit untrusted-data instruction to the question; a test inspects the
  exact question and unchanged state passed to `system_one`. This is framing, not a
  security boundary: `§8.4` leaves enforcement to System 0.
- **The blacklist was not removed.** `_check_projection` still runs first, on the raw
  state, and still fails loudly. The two do different jobs: the blacklist names the
  caller's mistake, the whitelist contains it. A test relies on that ordering.

---

## J4 — The semantic evidence layer, and the floor nothing counted

**Status:** complete in A · **branch:** `feature/cognitive-j4-semantic-evidence` (stacked on J3)
**Design corpus:** `DOC 18 §7.6`, `§7.7`, `§13`; `DOC 16 §4`; `DOC 01 §23.7`

### The pipeline `§7.7` draws, and the two steps that were missing

```
answer → claim segmentation → ref resolution (System 0)
       → value consistency (System 0) → semantic support (System 1)
       → policy: pass | repair | escalate
```

`_CitationScrub` **is** the ref resolution and `_value_mismatches` **is** the value
consistency — `§7.7` says this *amplía … sin sustituirlos* and it is right. What did
not exist was the segmentation and the policy. `cognition/claims.py` is both, and it
is System 0 end to end: no provider, no key, runs here.

### What segmenting found

`_value_mismatches` compares a figure against the ref **beside it**. Its own
docstring says the quiet part out loud: *zero here does NOT establish that uncited
prose or arithmetic is correct.*

So an answer that states a KPI and cites nothing **passes the citation checks this
platform has** — the scrub finds no bracket to reject, the reconciler finds no pair to
compare, and the turn reports clean. J4's `fabricated_exact_number` proxy catches
recognized-unit claims and a narrow set of bare exact-value assertions; its coverage
has not yet been measured on real traffic.
`unsupported_claim_rate` has been a metric name in `tests/benchmark_families.py`
since F0 with nothing behind it.

It is a counter in `usage` now, on every turn, beside the two that were already
there. `tests/test_brain.py` drives a real turn with one grounded KPI and one bare
exact value stated from nowhere, and asserts that the **old** counters see nothing
wrong — which is the point of the test. J4 computes its verdict after the text event
has been emitted; it reports a metric and does not withhold or replace the answer.

### What a claim is, and why the definition is not invented

From the product's own invariant — *numbers come from tools, never from prose*:

| Kind | What it is | Who may judge it |
|---|---|---|
| `quantitative` | a recognized-unit figure, or a narrow direct unitless assertion such as “La demanda es 23” | **code only** (`DOC 18 §7.6`, `§8.1`) |
| `unclassified_numeric` | an ordinal or other figure outside that bounded rule | shown in the uncited-figure upper bound; never sent to the semantic provider |
| `attributed` | cites a ref and contains no figure | the semantic verifier, and this is its whole population |
| `prose` | neither | nobody |

The denominator is the metric. A rate over every sentence would **fall whenever an
answer grew chattier**, so it is over quantitative claims only. The unitless rule is
deliberately narrow to keep list counts such as *There are 3 options* out of the
denominator; other bare assertions may remain false negatives and appear only in the
uncited-figure upper bound. The rate is a proxy, not proof of the entire critical floor.

### `§7.6`'s rule, as three locks rather than a sentence

*Nunca intercambiar ambos papeles.* The Ledger answers **may this claim cite this
evidence structurally**; the verifier answers **does it support it**.

1. `verify` decides its verdict **before** any relation exists.
2. `apply_relation` can only **raise** a verdict, never lower one — a confident
   `supports` on an answer with a fabricated citation leaves it refused. Without
   this, a semantic opinion could publish, which is `DOC 18 §3`'s System 0 bypass in
   the one place the platform cannot afford it.
3. A quantitative claim is never offered to the decision at all, and that exclusion
   is in the loop rather than in `forbidden_features` — a policy cannot express
   *this claim contains a number*.

### Verified on machine A

| Gate | Measured |
|---|---|
| fast suite | **7 230 passed**, 40 skipped, 283 deselected |
| `tests/test_claims.py` | 24 passed |
| `tests/test_projection.py` | 44 passed, 2 skipped — J3's, and two of them now cover J4's policy |
| `tests/test_backend_doc.py` | 3 passed |
| break-on-purpose | **19 mutations, 19 red** |
| doc gate | OK |
| secret scan | clean |

### Four things the build found

- **A guard that could not fail, arriving by accident.** J3's projector tests are
  parametrised over `POLICIES`, so adding J4's policy widened them by two cases
  automatically — and both passed **vacuously**, because the fixture supplied none
  of the new features: the projection was `{}`, `set({}) <= set(required)` held,
  and the rule answered the same nothing twice. It was visible only because the
  suite total rose by 31 when the new tests accounted for 29. Reconciling the
  count found it; nothing else would have. There is a guard on the fixture now.
- **`docs/backend.md` had drifted again, and in two places at once.** `cognition/`
  read **25** in the module-map sentence and **26** in the table against **28** on
  disk; the enumerated list was missing `context_shadow.py` from #155. The prose
  already admitted three earlier drifts. `tests/test_backend_doc.py` derives all of
  it now, including the **list**, because a count and a list are two copies of one
  fact that rot independently.
- **A detector that matched the wrong line is louder than one that matches none.**
  The list guard's first version took the first line mentioning `cognition/` and got
  the module-map *sentence*, which names no files — so it reported all 28 as
  missing, which reads like a catastrophe and is a bug in the test.
- **Two of my own tests passed for the wrong reason, again.** The rate test used a
  single-sentence fixture, so *quantitative claims* and *all sentences* were the same
  denominator and the mutation survived. And the consolidation test called
  `_verify_claims` directly, so deleting the call from the pass changed nothing —
  the **third** wiring guard in this programme to pass on a function nothing invokes.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| J4-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green. **J4 adds no table** | ☑ |
| J4-2 | a working day of real turns, then `cognition.claims.verify_recent(owner)` — or read `unsupported_claims` off the stored `usage` | first live measurement of the **covered subset** of `DOC 16 §4`'s `fabricated_exact_number` floor. Needs only traffic, no key, like CS-2. Zero is not proof that all numeric assertions are grounded: the classifier is bounded and telemetry-only | ☐ |
| J4-3 | with the key, after J1-2: `decision_models.shadow.slice_report("evidence.semantic_support")` | agreement against the rule on the `S1-E.support` slice, and the **false-block rate** J4's gate names — *sin introducir falsos bloqueos inaceptables*. A `contradicts` the rule would have passed is the expensive case and it is the one to count | ☐ |

### What remains in J4

- **The semantic step runs after the answer, not inside it, and that is a departure
  from the diagram.** `§7.7` places it before release; the only place holding the
  answer and its ledger at that moment is inside `brain.stream_reply`, a ~1 700-line
  async generator on the path a reader is waiting on. `messages.ledger_json` holds
  both afterwards, so `claims.verify_recent` runs in the consolidation window
  instead. **Inline verification is an open decision, and it should stay open until
  J4-3 has priced it** — an inline provider call is latency on every answer.
- **Segmentation over-segments on abbreviations**, and that is the safe direction:
  `e.g.` yields two `prose` fragments and the quantitative count is unchanged.
  Under-segmentation would be dangerous — a figure and a citation from two different
  sentences would look like a pair. Pinned in a test so the trade stays visible.
- **`uncited_figures` is reported beside the rate as an upper bound**, because
  ordinals are figures. If a real population shows it far above
  `unsupported_claims`, the unit vocabulary is too narrow, not the metric.
- **The contradiction gate cannot fire yet.** Nothing returns `contradicts`: the
  deterministic fallback returns `supports` or `unrelated`, so `apply_relation`'s
  `escalate` branch is exercised only by tests until the provider answers. That is
  the honest state of a gate whose input does not exist.
- **`unsupported_claim_rate` is not wired to any refusal.** It runs after the text
  event, records its result in `done.usage`, and does not block. Blocking on it would
  change what the platform publishes, and J4's gate is the measurement that has to
  come first.

---

## J5 — Long-horizon supervision, and the section no phase owned

**Status:** complete in A · **branch:** `feature/cognitive-j5-supervision-risk` (stacked on J4)
**Design corpus:** `DOC 18 §7.11`, `§7.12`, `§9`, `§13`; `DOC 11 §2`, `§3`, `§10`, `§13`, `§14`

### What J5 adds that the other J phases did not: a second axis

Every policy until now was gated on **confidence** — how sure is the answerer.
`§7.11` gates on confidence *and* on what the action would do:

```
clear + low-risk  → automatic supervisor action
uncertain         → System 2 supervisor
high-risk         → System 2 / human checkpoint
```

**The risk caps, and `DecisionPolicy.risk_class` cannot express it.** That field
prices a whole decision; here the price is **per option** — `CONTINUE` costs nothing
and `ABORT` ends work the owner asked for, inside the same choice. So
`INTERVENTION_RISK` prices each of `DOC 11 §3`'s seven and `supervisor.band` is three
lines, risk first. A high-risk intervention at confidence 0.999 is still a human
checkpoint, because `§7.11`'s prohibition is about what the action **does**.

### The three that stop a worker are not options, and that is derived

`§7.11`'s last line: *nunca permitir que System 1 mate o modifique trabajo
irreversible fuera de las políticas de System 0.* `steerable()` reads
`Directive.stops_the_worker` rather than holding a list, so `PAUSE`, `ABORT` and
`REQUEST_HUMAN` are absent **and an eighth intervention would classify itself**.

The four that remain are exactly what `DOC 11 §10`'s rules produce, checked from both
sides: a policy offering an option its fallback can never return is J0's
invented-options mistake, and one whose rule reaches options the policy forbids is
the same mistake backwards.

### `DOC 18 §7.12` belongs to no phase, which is why it is here

J1 takes `§7.1`; J2 `§7.2`–`§7.4`; J3 `§7.5`, `§7.8`–`§7.10`, `§7.13`; J4
`§7.6`–`§7.7`; J5 `§7.11`. **`§7.12` appears in no row of `§13`'s phase table**, and
`S1-I Risk` was the last benchmark family with no policy. An orphaned section is not
one that does not matter; it is one nobody comes back to.

```
Jev semantic risk ≠ authorization
```

`cognition/risk.py` classifies a call into one of five, read off tables that already
existed — `brain.writes_workbook`, `brain.WEB_TOOLS`, `tool_schemas.cost_class`. A
semantic estimate may only **raise** a class; lowering one would turn an estimate
into a permission. The module offers **no function that authorises anything**:
`confirmation_required` raises on purpose, because ownership, `fs_policy`, plan mode,
the schemas and the write allowlists answer that and a second opinion next door is
how a caller consults the wrong one.

**One of the five is unreachable and is kept anyway.** Nothing can be classified as
`publish_global_knowledge` because no tool promotes a fact to `approved_global`.
`unreachable_classes()` reports it, so the day a promotion tool exists it cannot
arrive looking like a read.

### Verified on machine A

| Gate | Measured |
|---|---|
| fast suite | **7 272 passed**, 40 skipped, 283 deselected |
| `tests/test_j5_supervision.py` | 38 passed |
| break-on-purpose | **10 mutations, 10 red** |
| doc gate | OK |
| secret scan | clean |

### Two things worth carrying forward

- **The first shadow that is not off a path entirely.** J1's runs after the turn is
  persisted, J3's and J4's are offline. J5's runs at a worker's checkpoint, because
  that is where `§7.11` puts it — so it spends a long job's wall time rather than a
  reader's. Three facts make that affordable and they are in the code: `DOC 11 §2`'s
  observation was already a projection (seven items, no transcript, written before
  `§14` asked for one), a checkpoint is offered every 120 s against a 1 200 s
  design-search budget, and the flag is off by default. **`brain.py` remains the one
  importer to refuse**, and a test says so.
- **The third deliberately-unreachable option in this layer**, after J3's
  `irrelevant` and J4's `contradicts`. They share a purpose: the gap between what the
  rule can say and what the policy allows **is** the measurable value of the
  decision, and trimming the vocabulary to what works today would hide it.

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| J5-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green. **No new table** — F10's supervisor tables already exist | ☑ |
| J5-2 | `DOC 11 §13`'s three arms over real `ResearchMission` and `DesignSearch` jobs, with Jev as the third | task success, cost and wall time per arm, and **`bad redirect rate` under the floor** — which is `DOC 18 §13` J5's gate. Needs the key and jobs long enough to checkpoint | ☐ |
| J5-3 | With the key: `slice_report("tool.risk_class")` on `S1-I.tool_risk` | the narrow question worth asking — **does a semantic estimate ever raise a class correctly?** It can only raise, so the only value it can add is catching a call the tables under-price. If it never does, `§7.12` costs more than it returns, and that is a result | ☐ |

### What remains in J5

- **`§7.12` has no gate in `DOC 18 §13`**, because it has no phase there. J5-3 is a
  gate this repository wrote for it, and it is deliberately a question rather than a
  threshold: nobody has measured whether a semantic risk estimate adds anything over
  the tables.
- **The risk gate has no caller.** `classify` is pure and correct and nothing in
  `app/` asks it, because asking it would mean putting it in front of tool dispatch —
  which is `brain.py`, the one place this layer refuses to enter. Wiring it belongs
  to whoever decides that dispatch should carry a risk annotation, and that is a
  decision about the tool surface rather than about the decision fabric.
- **`supervisor.band` has no caller either**, for the same reason `active_threshold`
  had none at J2: reading it would let a band change behaviour before the comparison
  that justifies it exists. It is the door, built and closed.
- **The supervision shadow spends a worker's wall time**, which is not free even if
  it is not a reader's. If J5-2 shows the checkpoint cost is material against a real
  job, the answer is a wider `CHECKPOINT_SECONDS` for the shadow than for the rules —
  not a cheaper model, because `§11`'s benchmark pins the version.

---

## J6 — The decision policy bundle, and the two words that would have inverted it

**Status:** complete in A · **branch:** `feature/cognitive-j6-policy-bundle` (stacked on J5)
**Design corpus:** `DOC 18 §18`, `§10`, `§13`, `§19`, `§21`; `DOC 05 §3`, `§5`, `§6`, `§10`, `§11`

**This is the last phase of the plan.** F0–F15 and J0–J6 are written.

### What J6 is, given that its gate cannot run here

`DOC 18 §13` J6's gate is *todo bundle pasa held-out + regression + **calibration***.
Calibration needs a confidence distribution; a confidence distribution needs the
provider to have answered. So J6 builds the artefact and the gate and optimises
nothing — the same shape as J2's promotion door, and for the same reason: the door is
what decides how much runs without a person.

F12 already built the lab, so **J6 builds no second one**. It reuses
`optimization.Bundle` (identity, lineage, digests-not-text), its store, its
`diff_bundles` and its `dominates` — which J6 made take the objective vector as a
**parameter**, because `§18`'s seven are not `DOC 05 §6`'s ten and merging them would
let a prompt bundle and a policy bundle be compared on metrics neither has.

### The two words

**`calibration ↑`.** Every calibration metric `§10` lists — Brier, ECE, NLL — is better
when **lower**. An optimiser reading the arrow literally and feeding it ECE would
promote the **worst-calibrated** bundle while reporting an improvement. That is the
most expensive kind of wrong: it looks like progress, and the thing it degrades is
the platform's ability to know when it might be wrong — which is exactly what decides
how much of the workflow runs without a person. `ece` is on the minimise side and a
test goes red if it moves.

**`coverage`.** `DOC 05 §6` means `research_coverage`: how much of a mission's
question set was answered. `§18` means `coverage @ threshold` from `§10`: what share
of decisions clear the auto threshold. Same word, two measurements, both optimised in
the same repository.

Every one of the seven objectives resolves to something that already exists —
`CalibrationReport.ece`, `.coverage`, `.false_auto_actions`,
`DecisionAnswer.latency_ms`, the escalation band, the benchmark's task success — and a
test resolves them **as attributes**. A vector whose metrics nobody can produce is one
that gets filled with zeros on the first run.

### Where `§18` and the rest of the document disagree, and how it was resolved

| Component | Tier | Why |
|---|---|---|
| `state_projector` | optimisable, **one direction** | `§18` invites GEPA to optimise it; `§19` makes it the privacy boundary. So it may **narrow** — less state is cheaper, faster and lower-risk — and never widen, because widening sends a provider something a policy did not declare. An optimiser has every incentive to widen: more state usually scores better. `narrows_only` names the decision ids that would |
| `thresholds` | never automatic | `§18` lists it as optimisable and J2's promotion gate exists because a threshold decides how much runs without a person. Both hold: **GEPA may propose one; only `promotion.promote` may set one** |
| `fallback` | engineering only | `§20`'s chain is what happens when the provider is down. Optimising it against a benchmark where the provider is up would tune the one path whose purpose is never being exercised in the measurement |

### The gate, and the refusal F12 does not have

`trial_verdict` checks the **widened projector** first, because it is the only one
that is a disclosure rather than a quality loss; then regression and slice gates,
held-out provenance, paired calibration evidence, and Pareto dominance over the full
seven-objective vector. Calibration reports must name the exact baseline and
candidate bundle ids and the same immutable held-out cohort. The three calibration
objectives (`ece`, `coverage`, `false_auto_action`) are derived from those reports;
caller-supplied deltas for them are refused. Missing aggregate objective deltas are
not silently treated as zero, and a missing per-slice evaluation refuses the trial
instead of making the no-worse-slice check pass vacuously.

That last one is J6's contribution, and it is asserted **from the other side**:
`optimization.verdict` passes a candidate with no calibration at all, because
`DOC 05` never had a confidence to calibrate. A bundle that raises task success while
getting worse-calibrated has bought throughput by automating decisions it should have
escalated. The typed evidence gate now compares the reports' actual ECE, threshold
coverage and false-auto counts instead of trusting a non-null placeholder.

### Verified on machine A

| Gate | Measured |
|---|---|
| fast suite | **7 301 passed**, 40 skipped, 283 deselected |
| `tests/test_j6_bundles.py` | 29 passed |
| break-on-purpose | **10 mutations, 10 red** |
| doc gate | OK |
| secret scan | clean |

### DEFERRED to machine B — pending

| # | Command | Must produce | Done |
|---|---|---|---|
| J6-1 | `docker compose -f infra/gate.compose.yml run --rm --build gate` | green. **No new table** — the bundle goes in F12's `cognitive_bundles` | ☑ |
| J6-2 | on the deployed configuration: `optimization.save_bundle(decision_models.policy_bundle_now())` | **the baseline every later trial diffs against.** Cheap and needs no key — but it must run *there*, because the bundle hashes the deployed `JEV_MODEL`, `PLATFORM_JEV_ENABLED` and the policies as configured. A baseline recorded on machine A describes a configuration nobody runs | ☐ |
| J6-3 | after J1-2 and enough labelled rows: one `BundleTrial` against that baseline, through `trial_verdict` | **a pass or a refusal naming the failed gate**; calibration reports must match both bundle ids and the same held-out cohort | ☐ |

### What remains in J6

- **Nothing has been optimised, and no optimiser is wired.** `§18` names DSPy and
  GEPA; neither is a dependency of this repository and adding one before there is a
  measurement to optimise against would be a library in search of a problem. What
  exists is the **contract** an optimiser has to satisfy: the nine components, what it
  may touch, the vector, and the evidence checks required for a pass.
- **`score_rubric` digests an empty mapping**, because no policy is a score question.
  That is a real value and not a missing one: it says *no rubric exists*, and the
  bundle that finally has one diffs against it.
- **`batching_strategy` records the absence of batching.** `§15` wants decisions
  batched over a shared state and J1 recorded not doing it, because batching changes
  the shape of `evaluate`, which every adapter implements. The digest is
  `one_question_per_call`, so the bundle that batches is a visible diff rather than a
  silent improvement.
- **`policy_bundle_now` is not called by anything in `app/`.** Same shape as
  `active_threshold` at J2 and `supervisor.band` at J5: recording a baseline is a
  deployment action, and it belongs on the machine whose configuration it describes.

---

## Deferred verification ledger

Every verification row from every phase, in one place. A checked box records a measured result;
an empty box remains open.

**Read *The machine B runbook* above before working from this table.** Twenty-five of these rows are
the same `docker compose … gate` command and one run discharges all of them; the runbook says which,
and separates the rows that are measurements from the two that are decisions nobody has taken. This
table is the per-phase bookkeeping — the runbook is the instruction.

| # | Phase | What | Done |
|---|---|---|---|
| F0-1 | F0 | Canonical gate with the licensed workbooks, zero `slow` skips | ☑ |
| F0-2 | F0 | Live agent evaluation, scored per dimension | ☐ |
| F0-3 | F0 | Recalculation probe: 2026-09-25, Windows 26.2.5.2 vs image 25.2.3.2, eight matching KPI values on the reference workbook (heating demand `80.9877408`) | ☑ |
| F0-4 | F0 | Playwright end-to-end | ☐ |
| F1-1 | F1 | Canonical gate with the licensed workbooks, after the new table | ☑ |
| F2-1 | F2 | Canonical gate, after instrumenting the loop and retrieval | ☑ |
| F2-2 | F2 | A real traced turn on the host: span `turn_id` matches `turn_events` | ☐ |
| F3-1 | F3 | Canonical gate with the licensed workbooks | ☑ |
| F3-2 | F3 | Shadow comparisons from real turns: Wave 3's contract-completion gate | ☐ |
| F4-1 | F4 | Canonical gate with the licensed workbooks, after three new tables | ☑ |
| F4-2 | F4 | Concept binding coverage on a real PHPP workbook | ☐ |
| F5-1 | F5 | Canonical gate with the licensed workbooks, after five new tables | ☑ |
| F5-2 | F5 | Block history on a real turn, and Brain C's memory/latency cost on the host | ☐ |
| F6-1 | F6 | Canonical gate with the licensed workbooks, after five tables, a job type and a tool | ☑ |
| F6-2 | F6 | The four gold missions of `DOC 06 §18` with a search key, and their nine metrics | ☐ |
| F6-3 | F6 | Concept binding coverage on a real PHPP through the new seeding path (subsumes F4-2) | ☐ |
| F7-1 | F7 | Canonical gate with the licensed workbooks, after two tables and a job | ☑ |
| F7-2 | F7 | `write_amplification` and pass cost on a working day of real traffic — the measurement that sets the episode threshold | ☐ |
| F8-1 | F8 | Canonical gate with the licensed workbooks, after four tables | ☑ |
| F8-2 | F8 | Whether the extractor finds anything on real trajectories, and `repeat_failure_rate` | ☐ |
| F9-1 | F9 | Canonical gate with the licensed workbooks | ☑ |
| F9-2 | F9 | Trajectory metrics per agent on real turns — `DOC 14` W9's actual gate | ☐ |
| F10-1 | F10 | Canonical gate with the licensed workbooks, after two tables | ☑ |
| F10-2 | F10 | `DOC 11 §13`'s three supervision arms and their seven metrics | ☐ |
| F11-1 | F11 | Canonical gate with the licensed workbooks, after three tables | ☑ |
| F11-2 | F11 | `DOC 12 §14`'s gold questions and its five metrics | ☐ |
| F12-1 | F12 | Canonical gate with the licensed workbooks, after two tables | ☑ |
| F12-2 | F12 | `DOC 05 §17`'s O3: DSPy/GEPA on target A, the first measured candidate | ☐ |
| F13-1 | F13 | Canonical gate with the licensed workbooks, after four tables | ☑ |
| F13-2 | F13 | `attribute()` against a person's diagnosis on real failed turns — W13's gate | ☐ |
| F14-1 | F14 | Canonical gate with the licensed workbooks, after two tables | ☑ |
| F14-2 | F14 | Playwright with both servers and a compiled workbook. **The `npm ci` half is already done** — CI's `frontend` job passed on `efadb4d` — so this row is the browser, not the toolchain | ☐ |
| F14-3 | F14 | `DOC 07 §14`'s seven evaluations and family J's four data cases. **Needs a cohort, not a command** — neither machine can run this today | ☐ |
| G-1 | between phases | Canonical gate, after the closed-phase guard began reading `docs/HANDOFF.md` | ☑ |
| F15-1 | F15 | Canonical gate | ☑ |
| F15-2 | F15 | `docker stats` and `free -h` on the host with one compiled session — **the numbers the whole registry is built on** | ☐ |
| J0-1 | J0 | Canonical gate | ☑ |
| J0-2 | J0 | `DOC 18 §11`'s ≥1 000 labelled microdecisions — **for the OFFICIAL benchmark and for active control, not for a first threshold.** Reviewed against the provider's own documentation: see `docs/cognitive-contracts.md §15`. The practical version is J1-3 | ☐ |
| J1-1 | J1 | Canonical gate, after one table and one dependency | ☑ |
| J1-2 | J1 | **repeat on 2026-09-27, exact review SHA `56ad069`:** 3 passed, ten provider calls; pinned model `jev-1.13.0`; n=8, agreement 0.75, unavailable 0, mean confidence 0.72, p95 372.754 ms; two disagreements await human labels. The key was process-only as `TYPESAFE_API_KEY`; no secret persisted. J1-3 remains open | ☑ |
| J1-3 | J1 | Label a random answered sample, including agreements, then calibrate one pinned model/policy slice. **Exploratory only; J0-2's 1,000-label official benchmark/active-control set remains open** | ☐ |
| J2-1 | J2 | Canonical gate, after one table | ☑ |
| J2-2 | J2 | An exact-cohort exploratory verdict, then J2's end-to-end comparison. **1,000 labels for active control; nothing may read `active_threshold` before comparison** | ☐ |
| CS-1 | context shadow | Canonical gate, after one table | ☑ |
| CS-2 | context shadow | `rollup()` over a working day — **the first measurement of F7's budgets against real content** | ☐ |
| J3-1 | J3 | Canonical gate. **No new table** — J3 adds none | ☑ |
| J3-2 | J3 | `DOC 18 §7.5`'s three retrieval variants against the **frozen per-question vector**, not an aggregate. A is already measured (recall@6 0.8073); B and C need the key **and** a call site in `rag.search`, which J3 did not build. `§7.5`'s rule is the gate: *no se acepta una reducción de recall sólo porque sea más barata* | ☐ |
| J3-3 | J3 | The other three families of J3's gate — Research, Temporal, Memory — on real traffic with the shadow on. The trajectory triage already has its call site (`extractor._shadow_triage`); the other three need one each | ☐ |
| J4-1 | J4 | Canonical gate. **No new table** | ☑ |
| J4-2 | J4 | `unsupported_claim_rate` over a working day of real turns — `cognition.claims.verify_recent(owner)`, or read `unsupported_claims` off the stored `usage`. **Needs only traffic, no key**, like CS-2. It is the first live measurement of the classifier's covered subset; zero does not prove the full `DOC 16 §4` floor | ☐ |
| J4-3 | J4 | With the key: the `S1-E.support` slice — agreement between the rule and the provider, and the **false-block rate** J4's gate names (*sin introducir falsos bloqueos inaceptables*). Needs J1-2 first | ☐ |
| J5-1 | J5 | Canonical gate. **No new table** — F10's supervisor tables already exist | ☑ |
| J5-2 | J5 | `DOC 11 §13`'s three arms over real `ResearchMission` and `DesignSearch` jobs, with Jev as the third: worker-only, rule-supervised, model-supervised. Task success, cost and wall time, and **`bad redirect rate` under the floor** — which is J5's gate. Needs the key and long jobs | ☐ |
| J5-3 | J5 | With the key: the `S1-I.tool_risk` slice. The question is narrow and worth asking — **does a semantic estimate ever raise a class correctly?** It can only raise (`risk.raise_to`), so the only value it can add is catching a call the tables under-price, and if it never does, `§7.12` costs more than it returns | ☐ |
| J6-1 | J6 | Canonical gate. **No new table** — the bundle goes in F12's `cognitive_bundles` | ☑ |
| J6-2 | J6 | On the deployed configuration: `optimization.save_bundle(decision_models.policy_bundle_now())` — **the baseline every later trial diffs against.** Cheap and needs no key, but it must run *there*: the bundle hashes the deployed `JEV_MODEL`, `PLATFORM_JEV_ENABLED` and the policies as configured, so a baseline recorded on machine A would describe a configuration nobody runs | ☐ |
| J6-3 | J6 | After J1-2 and enough labelled rows: one `BundleTrial` against the J6-2 baseline, through `trial_verdict` — **a pass or a refusal naming the failed evidence gate**, and both are results. Calibration reports must match both bundle ids and the same held-out cohort | ☐ |

When machine B ticks a row, it ticks it **here and in the phase entry**, and says in the commit
message what the measured result was. A tick with no number is not evidence.

---

## Rules that outlive any single phase

- **Branch, never commit to `dev` or `main`.** `feature/*` or `fix/*` → pull request into `dev`.
  After the integrated `dev` SHA passes the licensed-workbook gate, open a short-lived
  `release/*` PR into `main` for human review. Its merge creates the production SHA;
  deployment runs CI on that exact SHA before building images or changing the VPS.
  The `main` merge remains a human checkpoint.
- **Never force-push.** The history carries client data.
- `gh auth switch --user alvarovaqueroserantes` before any push. The active account reverts on its own to one
  without access, and the failure reads as `Repository not found` — which looks like a missing
  repository and is a credential.
- **`.mcp.json` must stay as it is on `dev`.** A local edit pointing at an absolute path on one
  machine breaks the other one's startup.
- **Several sessions share one working tree.** Say which files you are touching. Never `git reset`,
  `git checkout .` or `git stash` files you did not create. Run the full gate in a clean
  `git worktree`, not in the shared tree.
- **Never edit `ai-svc/app/` while a test or a live probe is running** — the worker reloads on save
  and wipes in-process state mid-run.
- **Export `PLATFORM_DB_PATH` before running anything by hand.** Test isolation is enforced by
  `ai-svc/conftest.py` and `guard_production_db`. Since 2026-09-23 the guard also refuses a
  **hand-run interpreter** (`python -c`, a pipe, a REPL) — but still not a plain `python script.py`,
  which is the server's own shape.
- **Single-writer resources.** The vector store and LibreOffice are both single-writer. Stop the
  backend before the retrieval evaluation, and never run the live agent evaluation beside the
  container gate.
- **Update the living documentation in the same change as the code.** When a document and the code
  disagree, the code wins and the document is wrong.
