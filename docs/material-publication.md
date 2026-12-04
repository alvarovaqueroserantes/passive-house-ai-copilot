# Material publication contract

`app/material_claims.py` is a pure validator/renderer at the final answer boundary.
`app/claim_binding.py` binds executor evidence to authorized workbook bytes and
scenario identity. Neither module is a semantic truth classifier or a certification
engine. Existing tool execution, numerical engines and evidence sources remain the
authority for their respective outputs.

## Model proposals versus server claims

The default final-answer proposal is JSON with `platform_result: 1`, bounded `items`,
optional `analysis` and `questions`. An item selects an existing `claim_id`, proposes
allowlisted arithmetic over existing claim IDs, or quotes a scalar input exactly
from the current user message. Model-provided replacement values, units, subjects,
authorities and scenarios are rejected. The renderer supplies those fields from
the evidence snapshot; it does not trust a number because a citation exists.

Claims distinguish cached workbook values, recalculated workbook values, derived
values, structured reference records, attributed source quotations and supplied
inputs. A web page, manufacturer quotation or licensed corpus passage does not
become a normative criterion merely by being retrieved. Input quotations remain
visibly supplied inputs, never measurements. Arithmetic uses finite Decimal values
with explicit input order, compatible identities and units, and zero-denominator
checks; a successful arithmetic check does not establish physical applicability.

The model receives the available descriptors through tool/ledger context. There is
no extra model verification pass. Untyped material prose is withheld; identifiable
cited facts may be recovered through the canonical renderer as a partial result.
Uncited invented arithmetic is not replaced with an unrelated evidence dump.
Qualitative analysis and follow-up questions remain explicitly unverified. A
numeric-token guard bounds that channel but is not proof of arbitrary prose meaning.

Plan-review output is an explicit, limited exception: proposed actions and numerical
targets remain visible under a server-controlled **unverified proposed plan** notice,
never as measured outcomes or validated claims. Existing cited-contradiction checks
still apply. This preserves the human approval workflow; a fully typed task/plan
completion contract is separate work, not claimed by material-answer validation.

## Identity and historical evidence

Request grounding resolves owner-authorized files before computing actual SHA-256
hashes of their bytes. The dispatch boundary rechecks hashes before and after
execution. Missing identity or a changed file cannot receive a validated workbook
claim. This is mutation detection, not a transactional filesystem snapshot.

Bindings include owner, project, file, workbook hash, scenario, calculation identity,
calculation version and producing tool where applicable. Bound ref IDs include the
snapshot, and input edges/payload pointers are remapped together. An unknown scenario
is not guessed to be baseline. Carry is filtered against current request identities;
old unbound workbook refs cannot acquire material authority from a new request.

A stored answer describes a historical snapshot. Reading it verifies the stored
publication/text/evidence agreement, not that the user's current workbook still has
those values. New-turn carry and historical display are separate decisions.

## One result across wire, storage, replay and export

The existing `done` event gains optional `publication`:

```text
version: 1
status: validated | partial | blocked | unverified
rendered_text: canonical answer
claims: typed material claims
unresolved: [{code, index?}]
limitations: [text]
content_hash: SHA-256 of the canonical publication body
```

`validated` concerns the material contract, not the entire real-world assertion or
certification. Any unverified interpretation makes the overall result partial.
`blocked` means no publishable requested material result was established.

`messages.publication_json` is nullable and added idempotently. The message text,
ledger and publication are inserted together. Old rows are never backfilled as
validated. Corrupted new publication records withhold their body and are excluded
from reconstructed carry instead of silently becoming legacy answers.

The HTTP boundary holds final text until its `done` publication agrees, and replaces
an inconsistent producer result with a blocked notice. The browser performs bounded
shape/text/ref consistency checks; it does not claim to cryptographically verify
server hashes. Live UI, replay and answer export consume the same canonical text and
show material-check scope, provenance and limitations. A legacy answer remains
explicitly unverified.

No new event type, endpoint, service, dependency or model call is introduced. The
additive database column is backward-readable by the previous release. Removing the
code does not delete historical data. Production promotion and rollback remain human
checkpoints; passing isolated contract tests is not full live acceptance.
