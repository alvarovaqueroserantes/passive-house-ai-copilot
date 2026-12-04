# LibreOffice vs Excel on the reference workbook

**Measured 2026-09-08** (W4.3) in the gate container, LibreOffice 25.2.3.2, on
`PHPP_EN_V10.6_Variants_AKTUELL.xlsx`. Regenerate with:

```bash
docker compose -f infra/gate.compose.yml run --rm gate sh -c 'python scripts/classify_recalc_diffs.py --out /repo/ai-svc/phpp-graph/build'
```

## Why this file exists

The platform's headline promise is that a KPI comes from LibreOffice
recalculating the customer's own formulas. How far the two engines agree is
therefore a number the product depends on, and until this ran the documentation
carried the PUBLIC benchmark figure — 96.7-98.9 % — measured by someone else on
someone else's spreadsheets.

## The number

**382,464** cells are non-empty in one file or the other. **381,892** agree
within the platform's own tolerance: **99.8504 %**.

That is not the useful number. Of the 572 that differ, **438 are the same value
in a different shape**: LibreOffice's save drops the date number format, so
python-calamine reads a `datetime` on one side and the raw Excel serial on the
other. Each of those is confirmed by converting the date to its serial and
comparing, never by assuming — a date the two engines genuinely disagreed about
would be a much worse finding than a number, and must not be excused by shape.

**Subtracting the round-trip leaves 116 cells where the engines differ:
99.9697 % agreement.** Of those, 83 are cascade — a cell that disagrees because
a cell it reads disagrees — leaving **33 root causes**.

| Root cause | Roots | What it is |
|---|---:|---|
| `TREND` / `LINEST` | 20 | LibreOffice leaves the cell empty where Excel cached `0.0`. The regression functions are the known unsupported boundary; `formula_eval` does not implement them either (W4.8). |
| `Variants!E1030:E1032` | 3 | Excel's cache was STALE. `=IF(INDEX(F1030:DA1030,$E$9+1)="","",...)` is blank in the cache and resolves under recalculation, which cascades into `HP!AM4`, `HP!AK63`, `HP!AL8` and `Components!LS110`/`LW110`. LibreOffice is right and the saved file was out of date. |
| `Boiler!AW35:AW36` | 3 | `=OR(VALUE(LEFT($AR$21,2))=10,...,)` — note the trailing comma before the close. Excel cached nothing; LibreOffice returns `FALSE`. A parser difference on a malformed formula. |
| `U-values!DX75:DX76` | 2 | `=1/(1/DM25-DK10-DK11)` where the denominator is ~0. Excel cached `1.44e17`; LibreOffice leaves it empty. |
| `Ground!P218` | 1 | See below. |
| four singletons | 4 | `Cooling units!AL125` (`MATCH(...,-1)` descending), `HP Ground!I245`, `Overview!E80`, `Verification!A53` (`CHAR(160)` lost to U+FFFD in the round-trip). |

## `Ground!P218` — the one that is not explained

`=SUM(Areas!AU16,Areas!AU18,Areas!AU24,Areas!AU25)` recalculates to **1.48**
while, **in the same output file**, its four addends read `0.0`, `13.7105`,
`2.96` and `0.49` — a sum of **17.1605**, which is exactly what Excel cached.
The cell is inconsistent with its own formula in the file LibreOffice wrote.

Checked and ruled out: shared or array formula (the formula text is identical in
both files), merged range (none covers it), defined name (none references it),
and formula-group threading (it persists with threading off). `1.48` is exactly
half of `Areas!AU24`; that is recorded as an observation, not as a cause.

**It reaches six of the seven KPIs** in the forward cone (37,820 nodes), so it
is not a corner of the workbook nobody reads. On this workbook **all seven KPI
cells still reproduce**, under both threading settings — which is what
`verified_baseline` checks, and it passes. The exposure is that the same defect
on a different workbook state could move a KPI; the platform would then refuse
to report rather than report a wrong number, which is the designed behaviour and
not a reason to leave this unwatched.

## What the profile keys are worth (W4.4)

Four criteria keys and one threading key were added to the throwaway LibreOffice
profile in one commit. Attributing the improvement to the group would have been
the plausible story rather than the measured one, so each group was run on its
own via `PLATFORM_PHPP_CALC_PROFILE`:

| Profile | Keys | Cells differing | Engine-only |
|---|---|---:|---:|
| `minimal` | recalc modes only (the old behaviour) | 572 | 132 |
| `criteria` | + wildcards, no regex, whole cell, case-insensitive | 572 | 132 |
| `threading` | + `UseThreadedCalculationForFormulaGroups=false` | 556 | 116 |
| `full` | all of them | 556 | 116 |

**Threading is the whole of it.** Turning it off returns exactly sixteen cells —
`Areas!AU:AX35:38`, which come back empty from `=IF(Z35<>0,AC35*Z35,"")` while
`Z35` is 9.81 — and introduces nothing.

It is also not slower. Wall clock for one full recalculation, two runs per
profile in the same container:

| Profile | Threading | Run 1 | Run 2 |
|---|---|---:|---:|
| `minimal` | LibreOffice default (on) | 19.0 s | 18.9 s |
| `criteria` | LibreOffice default (on) | 18.7 s | 18.9 s |
| `threading` | off | 14.6 s | 14.3 s |
| `full` | off | 14.5 s | 14.4 s |

**On 20 vCPU, which production does not have.** The plan asked for this on
production's 4 vCPU under `PLATFORM_RECALC_MAX_CONCURRENCY=2`, and that machine was
not available to this measurement; it is stated rather than quietly generalised.
The direction is unlikely to reverse — fewer cores gives formula-group threading
less to win with, not more — but the magnitude on 4 vCPU is an open number.

**The four criteria keys fixed nothing measurable**, and `criteria` is
byte-identical to `minimal`. They stay because they pin an answer that is
currently right by luck: LibreOffice's defaults for wildcards, regular
expressions, whole-cell matching and case sensitivity decide what a criteria
string MEANS, PHPP's Areas and Components sheets are built on 2,023 `SUMIF` /
`COUNTIF` / `SUMPRODUCT` cells, and the day a base image changes a default is
the day a customer's KPI changes with it.

## What this says about the verification sample

The plan asked whether `build_verification_sample`'s two-cells-per-function
sample needs extra strata for SUMPRODUCT, criteria functions or TEXT. Measured:
**it needs none of them, because it catches nothing at all.** The 113-cell
sample intersects the 116 engine disagreements in **zero** cells. Adding strata
to a sampling rule with a 0 % hit rate is tuning the wrong thing.

It is also not what guards production. `verified_baseline` compares the
requested KPI coordinates on the recalculated copy against the workbook's own
cached values; `build_verification_sample` and `verify` are reachable only from
`phpp/api.py`, the parked sub-app W4.14 is scheduled to delete. The decision is
therefore to let W4.14 take them, and to keep THIS file as the baseline a
LibreOffice version bump is diffed against.

## Reading the generated tables below

The run also writes `recalc_diff_rows.jsonl` beside the report: every one of the
556 rows with its formula, family, compared types and root/cascade attribution.
**That file is deliberately NOT committed.** It is a 556-formula extract of a
licensed PHPP workbook, and the workbooks themselves are kept out of git and out
of the published image for exactly that reason; a summary is a measurement, a
bulk formula dump is closer to redistribution. The per-cell examples the
generator appends are trimmed here for the same reason — the root-cause table
above carries the handful of formulas needed to act.

To diff a LibreOffice version bump at cell level, regenerate on both versions
locally and diff the two JSONL files. The committed numbers are what tells you
whether that is worth doing: an aggregate cannot see a swap, so a run that comes
back at 556 with a different SET of cells is a regression this file will not
catch on its own.

---

- Workbook: `PHPP_EN_V10.6_Variants_AKTUELL.xlsx`
- LibreOffice: `LibreOffice 25.2.3.2 520(Build:2)`
- Cells compared (non-empty in either file): **382,464**
- Agree within the platform's own tolerance: **381,908** (**99.8546 %**)
- Disagree: **556**
- Elapsed: 25.2 s

## What the residual actually is

A disagreement is not automatically a computation disagreement. A cell
Excel cached as `2005-05-02` and LibreOffice wrote as `38474.0` is the
same instant with a lost number format, confirmed by converting the date
to its serial rather than by assuming.

| Why the two differ | Cells |
|---|---:|
| `date_serial` | 438 |
| `value` | 111 |
| `(numeric)` | 4 |
| `whitespace` | 2 |
| `encoding` | 1 |

Subtracting the file round-trip (`date_serial`, `whitespace`) leaves
**116** cells where the engines themselves differ — **99.9697 %** agreement.

| Kind | Cells | | Family | Cells |
|---|---:|---|---|---:|
| `vanished` | 70 | | `logical` | 75 |
| `appeared` | 39 | | `(operators only)` | 18 |
| `numeric` | 4 | | `aggregate` | 18 |
| `type_or_text` | 3 | | `lookup` | 4 |
|  |  | | `trig` | 1 |

### Root causes, once the cascades are removed

A cell that disagrees BECAUSE a cell it reads disagrees is not an
independent finding. Counting the cone makes a handful of causes read
as breadth.

- `cascade`: 83
- `root`: 33

| Root cell | Kind | Cached | Recalculated | Formula |
|---|---|---|---|---|
| `Cooling units!AQ224` | `vanished` | `0.0` | `None` | `=IF(AQ210>AQ217,TREND(AQ220:AQ221,AQ216:AQ217,AQ210),MAX($AP$5,IF(ISNUMBER($X$63),AQ221*AQ223/(AQ223*$X$63+(1-$X$63)),AQ221*AQ223)))` |
| `Cooling units!AS224` | `vanished` | `0.0` | `None` | `=IF(AS210>AS217,TREND(AS220:AS221,AS216:AS217,AS210),MAX($AP$5,IF(ISNUMBER($X$63),AS221*AS223/(AS223*$X$63+(1-$X$63)),AS221*AS223)))` |
| `Cooling units!AM224` | `vanished` | `0.0` | `None` | `=IF(AM210>AM217,TREND(AM220:AM221,AM216:AM217,AM210),MAX($AP$5,IF(ISNUMBER($X$63),AM221*AM223/(AM223*$X$63+(1-$X$63)),AM221*AM223)))` |
| `HP!N220` | `vanished` | `0.0` | `None` | `=INDEX(LINEST(N217:N218,N207:N208,TRUE,FALSE),1)` |
| `Verification!A53` | `type_or_text` | `                      ◄ EnerPHit components   ` | `                      ◄ EnerPHit components  �` | `=IF(SUBTOTAL(102,AA59)<>0,"To temp.-zone X, Y, Z ◄  ","")&"                      ◄ EnerPHit components  "&CHAR(160)` |
| `Cooling units!AL125` | `appeared` | `None` | `-1.0` | `=IF(AL122>$J$44,1,MIN(COUNT($J$44:$J$49)-1,MATCH(AL122,$J$44:$J$49,-1)))` |
| `Cooling units!AG224` | `vanished` | `0.0` | `None` | `=IF(AG210>AG217,TREND(AG220:AG221,AG216:AG217,AG210),MAX($AP$5,IF(ISNUMBER($X$63),AG221*AG223/(AG223*$X$63+(1-$X$63)),AG221*AG223)))` |
| `Variants!E1032` | `appeared` | `None` | `01ud-Zhongshan Wonderful Co. LTD - IEU-51` | `=IF(INDEX(F1032:DA1032,$E$9+1)="","",INDEX(F1032:DA1032,$E$9+1))` |
| `Cooling units!AL224` | `vanished` | `0.0` | `None` | `=IF(AL210>AL217,TREND(AL220:AL221,AL216:AL217,AL210),MAX($AP$5,IF(ISNUMBER($X$63),AL221*AL223/(AL223*$X$63+(1-$X$63)),AL221*AL223)))` |
| `U-values!DX76` | `vanished` | `1.4411518807585587e+17` | `None` | `=IF(AND(ISNUMBER(DM46),DM46>0),1/(1/DM46-DK31-DK32),0)` |
| `Variants!E1031` | `appeared` | `None` | `1.0` | `=IF(INDEX(F1031:DA1031,$E$9+1)="","",INDEX(F1031:DA1031,$E$9+1))` |
| `Cooling units!AK224` | `vanished` | `0.0` | `None` | `=IF(AK210>AK217,TREND(AK220:AK221,AK216:AK217,AK210),MAX($AP$5,IF(ISNUMBER($X$63),AK221*AK223/(AK223*$X$63+(1-$X$63)),AK221*AK223)))` |
| `Boiler!AW35` | `appeared` | `None` | `False` | `=OR(VALUE(LEFT($AR$21,2))=10,VALUE(LEFT($AR$21,2))=12,VALUE(LEFT($AR$21,2))=20,)` |
| `Cooling units!AH224` | `vanished` | `0.0` | `None` | `=IF(AH210>AH217,TREND(AH220:AH221,AH216:AH217,AH210),MAX($AP$5,IF(ISNUMBER($X$63),AH221*AH223/(AH223*$X$63+(1-$X$63)),AH221*AH223)))` |
| `Cooling units!AN224` | `vanished` | `0.0` | `None` | `=IF(AN210>AN217,TREND(AN220:AN221,AN216:AN217,AN210),MAX($AP$5,IF(ISNUMBER($X$63),AN221*AN223/(AN223*$X$63+(1-$X$63)),AN221*AN223)))` |
| `U-values!DX75` | `vanished` | `1.4411518807585587e+17` | `None` | `=1/(1/DM25-DK10-DK11)` |
| `Cooling units!AF224` | `vanished` | `0.0` | `None` | `=IF(AF210>AF217,TREND(AF220:AF221,AF216:AF217,AF210),MAX($AP$5,IF(ISNUMBER($X$63),AF221*AF223/(AF223*$X$63+(1-$X$63)),AF221*AF223)))` |
| `Overview!E80` | `vanished` | `26.367866673842514` | `None` | `=IFERROR(IF(Cooling!Q29-Cooling!Q23<Cooling!Q23>"",Cooling!Q29-Cooling!Q23,""),"")` |
| `Cooling units!AI224` | `vanished` | `0.0` | `None` | `=IF(AI210>AI217,TREND(AI220:AI221,AI216:AI217,AI210),MAX($AP$5,IF(ISNUMBER($X$63),AI221*AI223/(AI223*$X$63+(1-$X$63)),AI221*AI223)))` |
| `HP!N266` | `vanished` | `0.0` | `None` | `=INDEX(LINEST(N263:N264,N258:N259,TRUE,FALSE),2)` |
| `Cooling units!AJ224` | `vanished` | `0.0` | `None` | `=IF(AJ210>AJ217,TREND(AJ220:AJ221,AJ216:AJ217,AJ210),MAX($AP$5,IF(ISNUMBER($X$63),AJ221*AJ223/(AJ223*$X$63+(1-$X$63)),AJ221*AJ223)))` |
| `Cooling units!AV224` | `vanished` | `0.0` | `None` | `=IF(AV210>AV217,TREND(AV220:AV221,AV216:AV217,AV210),MAX($AP$5,IF(ISNUMBER($X$63),AV221*AV223/(AV223*$X$63+(1-$X$63)),AV221*AV223)))` |
| `Cooling units!AP224` | `vanished` | `0.0` | `None` | `=IF(AP210>AP217,TREND(AP220:AP221,AP216:AP217,AP210),MAX($AP$5,IF(ISNUMBER($X$63),AP221*AP223/(AP223*$X$63+(1-$X$63)),AP221*AP223)))` |
| `Cooling units!AO224` | `vanished` | `0.0` | `None` | `=IF(AO210>AO217,TREND(AO220:AO221,AO216:AO217,AO210),MAX($AP$5,IF(ISNUMBER($X$63),AO221*AO223/(AO223*$X$63+(1-$X$63)),AO221*AO223)))` |
| `Boiler!AW36` | `appeared` | `None` | `False` | `=OR(VALUE(LEFT($AR$21,2))=11,VALUE(LEFT($AR$21,2))=13,VALUE(LEFT($AR$21,2))=21,)` |
| `Ground!P218` | `numeric` | `17.160527791808324` | `1.48` | `=SUM(Areas!AU16,Areas!AU18,Areas!AU24,Areas!AU25)` |
| `HP Ground!I245` | `vanished` | `0.06614250494420307` | `None` | `=(1/(8*PI()*H23))*(I222+LN(H16/H17)+LN(H16/H19)+I213*LN(H16^4/(H16^4-H19^4/16))-(H17^2/H19^2*(1-I213*(H19^474)/(H16^4-H19^4/16)^2))/((1+I222)/(1-I222)+H17^2/H19^2*(1+I213*H19^4*H16^4/(H16^4-H19^4/16)^` |
| `HP!N265` | `vanished` | `0.0` | `None` | `=INDEX(LINEST(N263:N264,N258:N259,TRUE,FALSE),1)` |
| `Variants!E1030` | `appeared` | `None` | `x` | `=IF(INDEX(F1030:DA1030,$E$9+1)="","",INDEX(F1030:DA1030,$E$9+1))` |
| `HP!N221` | `vanished` | `0.0` | `None` | `=INDEX(LINEST(N217:N218,N207:N208,TRUE,FALSE),2)` |
| `Cooling units!AT224` | `vanished` | `0.0` | `None` | `=IF(AT210>AT217,TREND(AT220:AT221,AT216:AT217,AT210),MAX($AP$5,IF(ISNUMBER($X$63),AT221*AT223/(AT223*$X$63+(1-$X$63)),AT221*AT223)))` |
| `Cooling units!AU224` | `vanished` | `0.0` | `None` | `=IF(AU210>AU217,TREND(AU220:AU221,AU216:AU217,AU210),MAX($AP$5,IF(ISNUMBER($X$63),AU221*AU223/(AU223*$X$63+(1-$X$63)),AU221*AU223)))` |
| `Boiler!AW34` | `appeared` | `None` | `False` | `=OR(VALUE(LEFT($AR$21,2))=30,VALUE(LEFT($AR$21,2))=31,VALUE(LEFT($AR$21,2))=32,)` |

## By kind of disagreement

| Kind | Cells |
|---|---:|
| `type_or_text` | 443 |
| `vanished` | 70 |
| `appeared` | 39 |
| `numeric` | 4 |

## By function family

| Family | Disagree | Formula cells in workbook | Rate |
|---|---:|---:|---:|
| `(operators only)` | 452 | 50,093 | 0.902 % |
| `logical` | 75 | 195,250 | 0.038 % |
| `aggregate` | 18 | 6,945 | 0.259 % |
| `(no formula)` | 6 | 0 | n/a |
| `lookup` | 4 | 14,448 | 0.028 % |
| `trig` | 1 | 22,260 | 0.004 % |

## By comparator

| | Cells |
|---|---:|
| without comparator | 495 |
| with comparator | 61 |

Where the comparison lives -- `criteria` means inside a criteria string
(`SUMIF(A:A,">10")`), which carries no comparison operator in its syntax.

| Where | Cells |
|---|---:|
| `none` | 495 |
| `operator` | 61 |

## Numeric disagreements, by size

- n = 4, median relative error 0.456846450491554, max 0.9137555663814438
- over 1e-6: 4 - over 1e-3: 4 - over 1e-1: 3

## Functions appearing in a disagreeing cell

| Function | Cells |
|---|---:|
| `IF` | 60 |
| `ISNUMBER` | 21 |
| `AND` | 19 |
| `SUM` | 17 |
| `MAX` | 16 |
| `TREND` | 16 |
| `LEFT` | 15 |
| `IFERROR` | 13 |
| `OR` | 12 |
| `VLOOKUP` | 10 |
| `INDEX` | 7 |
| `LINEST` | 4 |
| `VALUE` | 3 |
| `MIN` | 2 |
| `SUBTOTAL` | 1 |
| `CHAR` | 1 |
| `MATCH` | 1 |
| `COUNT` | 1 |
| `HLOOKUP` | 1 |
| `LN` | 1 |
| `PI` | 1 |
