# Does architectural debt compound within repositories? File- and module-level evidence

**Date:** 2026-12-12 · **Companion to:** [debt_compounding.md](debt_compounding.md) (repo-level study)
**Data:** analysis outputs frozen in `debt_compounding/filelevel/`, scripts in `debt_compounding/code/`; raw panels (85–170 MB) regenerate via the reproduction commands below.

## Design

Same 180-repository stratified sample and the same two baseline snapshots (~10 weeks apart) as the repo-level
study, but the unit of analysis is the **file**. Per snapshot, per file: LOC, SATD count, violations by rule
(from the pinned archcheck check output), function-level cognitive-complexity violations (function name +
value), and the parsed internal include graph (validated against archcheck: file counts match the authored
scope exactly in 360/360 comparison rows; edge-count ratio to archcheck median 1.00, p10–p90 0.996–1.086).
Per interval: git numstat/name-status with rename detection, so every file carries its churn volume.

Outcome quality check that anchors everything else: among files with zero churn between snapshots,
complexity and SF.8 violation counts are **identical** in 100% of cases — the measurement is internally
consistent, so any change in modified files is real change, not instrument noise.

Coverage after the completed retry: **177 of 180 repos**, 207,983 file rows and 25,304 tracked
function-violation rows. Three repositories still exceeded the fetch window (`cmssw`, `rondb`, `percona`);
this remains size-selected missingness. `SteamTracking_GameTracking-Deadlock` is excluded from the
continuous-complexity analyses because its wave1 tree is dominated by generated schema headers.

## 2026-12-13 update: continuous complexity measurement and provenance

The original file-level analysis used archcheck's binary violation output (cognitive complexity ≥40).
That design has two known weaknesses: files just below threshold are treated as equally “clean” as files
with no complexity mass, and function renames can masquerade as resolution plus emergence. A follow-up
measurement pass therefore scored **every function continuously** with the production token-level
complexity implementation (`experiments/debt_compounding/cx_dump`) on exact file versions from
wave0/wave1/wave2. Validation against the raw thresholded archcheck output was exact:
**26,960/26,960 reported violations matched by file, line, function, and score; zero missing and zero
mismatches** across 492 repo-wave combinations.

This update changes several interpretations, but does not erase the central result.

### Threshold exposure is real; a residual degradation effect remains

Baseline-clean files show a steep near-threshold gradient. Any new ≥40 function by baseline maximum
function score was: 0.09% for max 0, 0.25% for 1–9, 1.18% for 10–24, and **5.46% for 25–39**. Of the
291 existing functions that crossed the threshold, 64% started in the 25–39 band. Thus the binary
dirty/clean contrast is mechanically inflated by exposure.

After replacing binary exposure with continuous measurements and controlling the number of non-high
baseline functions, LOC, churn, header/source status, and module debt, the wave0→wave1 residual is still
positive:

| outcome | adjusted estimate | 95% CI |
|---|---:|---:|
| existing exact-match functions crossing ≥40 | IRR **2.76** | 1.88–4.05 |
| newly added functions already ≥40 | IRR **5.83** | 3.07–11.04 |
| positive complexity growth on exact matches | IRR **2.79** | 2.26–3.45 |

Rename/matching artefacts do not explain this residual: 86.1% of positive complexity growth is on exact
or exact-fingerprint matches, and 85.6% of existing-function crossings are exact matches. Exact-only
estimates are slightly stronger than all-match estimates. A concrete boundary case also shows why the
continuous view matters: git's `check_connected` genuinely moved from cx 39 to 40 after a small
refactoring — a real metric increase, but not a meaningfully different kind of file overnight.

The wave1→wave2 replication is deliberately not hidden: newly added high-complexity functions replicate
strongly (logistic OR 5.94, 95% CI 2.19–16.08), but existing-function crossings do **not** replicate
after exposure controls (OR 0.54, 95% CI 0.28–1.03). The first-interval association is therefore real in
that window, but it is not a universal constant across time. The most stable component is debt in newly
written functions/files, not inevitable threshold crossing of every existing function.

### The neighbor paradox is a header-selection artifact

Continuous outcomes initially sharpened the inverse neighbor association. The composition audit then
resolved it: clean files with dirty include-neighbors are overwhelmingly headers/interface files —
**95.2%** `.h/.hh/.hpp/.hxx/.inl` versus 38.0% among other clean files; 36% contain zero measurable
functions. Restricting to non-headers erases the contrast almost exactly (mean new-high count 0.0164
versus 0.0163; ≥5 growth 8.7% versus 9.3%). With the previously missing header control included, dirty
neighbor share is small and non-significant. The correct interpretation remains the original negative
result — no include-edge contagion — but the inverse sign is now explained as selection of stable
interface headers rather than protection.

### Most endpoint-high new files are born dirty

For every newly added file that had max cx ≥40 at wave1, the first version of that file inside the
wave0→wave1 interval was extracted and scored. Coverage was 563/568 files. A manual purity overlay is
essential: 243/563 rows were obvious embedded upstream/generated/test-scope contamination missed by the
path/license filters (mostly binutils, STM32 HAL, mbedTLS, FatFs, Microsoft `d3dx12.h`, Lua core). All of
those were born high and are excluded from the substantive estimate.

In the conservative project-authored subset (n=320), **86.9% were already high in their first version**;
only 13.1% grew from below threshold to endpoint-high inside the window. The share remains **83.8%**
among files whose addition commit is at least 30 days before the endpoint. Two manually inspected cases
show the contrast: Apex `src/ast_man.c` began as two stub functions (cx sum 0) and grew to max cx 102 in
34 days; Apex `src/ast_markdown.c` already contained the full renderer at birth (max cx 88).

Combined with the module-level result, this shifts the mechanism: dirty modules do not merely accelerate
slow decay after a file exists; they are associated with new files **arriving already complex**. That is
consistent with copying local templates/practices at file birth. The exact population transition matrix
still requires measuring first versions of a probability sample of endpoint-clean files, so this should
not be overread as a complete causal account.

## Q5 (priority): is old debt paid down, or is density diluted by growth?

**Answer: diluted. At the 10-week horizon debt is essentially never paid down; density declines are
predominantly a denominator effect.**

Pooled complexity violations across the corpus:

| flow | count | share |
|---|---:|---|
| wave0 violations (stock) | 23,184 | 100% |
| persisted to wave1 | 22,235 | 95.9% |
| resolved, total | 949 | 4.1% |
| — resolved **in place** (file survives) | 495 | **2.1%** |
| — removed because the whole file was deleted | 454 | 2.0% |
| new violations emerged | 2,120 | — |
| — of them **in newly added files** | 1,471 | **69.4%** |

Net count change per repo: **105 up / 28 down / 43 flat.** Yet 71 of 176 repos show *density* decline.
Of those 71, in **48 the violation count did not fall at all** — the density improvement is pure dilution
(median dilution share of the decline across repos = 1.0). Authored LOC grew 4.2% over the same interval.

SATD shows the same structure: only 2.0% of the wave0 stock is resolved inside existing files (772 items)
while 752 new items appear in existing files and 1,330 arrive with new files.

Interpretation for the repo-level result: the flat/declining net densities found there are **not**
evidence of remediation-driven equilibrium. Almost nothing is remediated; the numerator barely moves and
mostly grows. Density is a growth-dilution artifact, which means repo-level "no net compounding" must not
be read as "projects pay down debt" — the correct reading is closer to "debt is nearly immutable once
present, and new debt arrives mostly with new code."

## Q1: do high-debt files attract more new violations at comparable churn?

**Answer: yes, strongly, and it replicates within repositories.**

Among files present in both waves with ≥5 changed lines (n=24,136):

- violation emergence rate in files with baseline complexity violations: **13.5%**
- in clean files: **0.9%** (≈15× raw ratio)
- within-repo contrast (mean emergence, files with vs without baseline violations): **63 positive / 17 negative /
  14 tie, sign-test p = 2.3·10⁻⁷**
- pooled quasi-Poisson controlling churn, file size and header/source: IRR **2.47** per unit of
  log(baseline violations + 1), SE-clustered by repo.

Caveats: part of the effect is exposure — a file with many complex functions has more near-threshold
candidates — but that *is* the compounding mechanism the question asks about. Function renames inflate
gross emergence slightly and symmetrically with resolution. The within-repo replication means this is not
a cross-project selection artifact.

## Q4: do files added to dirty modules degrade faster than files added to clean modules?

**Answer: yes in pooled and continuous models, but the within-repository replication is weak and should
not be overstated.**

Among 6,132 files added during the interval (modules = depth-2 directories, module debt measured at wave0,
modules with <500 wave0 LOC excluded as nonexistent-at-baseline):

- pooled logistic: OR **5.6** per violation/KLOC of module baseline debt;
- within-repo mean contrast: 12 positive / 7 negative / 6 tie, sign-test p = 0.36 — not significant;
- in the continuous wave1 measurement, any max-cx ≥40 in a new file gives OR **4.16** per module-debt unit,
  with size/function/header controls.

So the module-level association is real as a pooled predictive pattern and is reinforced by continuous
measurement, but the data do not justify the stronger claim that every repository internally shows the same
contrast. The born-dirty evidence above makes the mechanistic direction clearer even though the exact causal
decomposition remains open.

## Q2: does degradation spread to neighbors through the include graph?

**Answer: no. The edge-level contagion hypothesis is refuted for complexity; if anything the sign is
inverse. Degradation is module-level, not edge-level.**

Among files clean at wave0 with churn ≥5 and at least one graph neighbor (n=20,056):

- emergence rate with ≥1 violated neighbor: **0.26%**
- with all-clean neighbors: **1.01%**
- within-repo: **5 positive / 54 negative / 48 tie, p = 1.9·10⁻¹¹** — robustly *inverse*;
- in the same logistic model the *module* debt coefficient stays positive and significant (β = 1.5, SE 0.2).

Reading: direct include-neighbors of dirty files that stayed clean are a selected population dominated by
stable interface headers, not ordinary implementation files; complexity growth does not travel along include
edges. The right granularity for "neighborhood" is the module/co-change area, not the dependency edge. This
is a genuine negative result and it disciplines the interpretation of Q4: what matters is the module's debt
mass, not graph adjacency.

## Q3: does violation emergence slow after substantial remediation?

**Answer: cannot be estimated — because remediation itself is almost nonexistent. That absence is the
finding.**

The completed wave2 substudy (third snapshot ≈ +8 weeks after wave1, 169 repos in the recurrence join)
still does not provide a usable treatment group:

- module-level: only a handful of repositories contain even weakly remediated modules; the within-repo
  contrast is 6 positive / 5 negative / 2 tie (p = 1.0). Mean subsequent growth is higher in remediated
  modules descriptively (0.67 vs 0.29 complexity events/KLOC), but with so little treatment variation this
  is not a defensible causal contrast;
- file-level recurrence: of 81 files with in-place resolution, **12 recur** by wave2 and 69 stay clean;
  control emergence in always-clean files is 145/164,409 (~0.09%). Recurrence after remediation is therefore
  much more common than first emergence in always-clean files, but the absolute treatment count is small.

Given that only 2.1% of violations are resolved in place (Q5), any "post-refactoring rate" estimand remains
data-starved by construction at this horizon. The updated evidence no longer supports the earlier small-sample
statement that remediation almost never recurs; it suggests instead that rare remediation is fragile in a
minority of cases, while remaining too rare for a stable rate estimate.

## Synthesis across the five questions

1. Debt is a strong **within-file** predictor: raw binary emergence is ~15× higher in dirty files, and
   continuous exposure-corrected models still show a roughly 2–3× residual for exact-match degradation —
   the micro-mechanism behind the repo-level association.
2. Debt is **module-associated at birth**: new files in dirty modules ship violations several times more
   often, and most endpoint-high new files were already high in their first version — debt shapes where
   new debt appears, although the within-repo module contrast is not uniformly significant.
3. Debt does **not** spread along include edges — the graph-contagion version of compounding is wrong for
   complexity.
4. Debt is nearly **immutable**: ~96% of violations persist over 10 weeks; net density decline is a
   dilution artifact of codebase growth.
5. The honest reformulation of "compounding" at file level: debt does not accelerate its own removal or
   decay — it persists, it reproduces into new files in its neighborhood, and it concentrates new
   violations in already-dirty files. Density metrics systematically **understate** this because the
   denominator grows.

## Limitations

- 10 very large repos missing (size-selected); within-repo designs are weighted toward mid-size projects.
- Original binary flow accounting matched functions by name. The continuous follow-up shows this is not
  the main explanation: exact-match-only degradation effects remain, though loose matches are labelled
  and should still be excluded for precision.
- Original emergence/resolution endpoints are threshold-based (>40). The continuous update supersedes
  the binary interpretation for complexity; other rule types remain threshold/count based.
- The 10-week horizon is short for remediation behavior; wave2 coverage is partial (50/180 repos at analysis
  time) and the Q3 estimand is power-limited regardless.
- Module definition is directory depth-2; results were not yet stress-tested across alternative module
  definitions.

## Reproduction

```bash
cd experiments/debt_compounding
python3 extract_filepanel.py --workers 5      # per-file rows, edges, diff (resumable)
python3 scan_wave2.py --workers 3              # optional third snapshot for Q3
python3 build_file_analysis.py                # matched file panel + function rows
python3 analyze_filelevel.py                  # Q1/Q2/Q4/Q5 -> analysis/filelevel_results.json
python3 analyze_wave2.py                      # Q3 -> analysis/q3_results.json, q3_recurrence.json

# Continuous-complexity follow-up (2026-12-13):
c++ -std=c++20 -O2 -Iinclude experiments/debt_compounding/cx_dump.cpp \
  src/scan/local_complexity_metrics.cpp src/scan/function_body_scan.cpp \
  src/scan/duplication/token_normalizer.cpp -o experiments/debt_compounding/cx_dump
python3 extract_cxpanel.py --workers 3        # continuous per-function panel, resumable
python3 analyze_cxpanel.py                    # exposure-corrected continuous analysis
python3 analyze_cx_wave2.py                   # wave1->wave2 replication cohort
python3 extract_born_dirty.py --workers 3     # first versions of endpoint-high added files
python3 analyze_born_dirty.py                 # born-dirty/grown-dirty decomposition
```

Frozen summary outputs for the continuous update are in
`debt_compounding/filelevel/cxpanel_results.json`, `cx_exposure_corrected_fits.json`,
`cx_wave2_corrected_fits.json`, `cx_neighbor_header_controlled.json`, and
`born_dirty_results.json`; the corresponding scripts are in `debt_compounding/code/`.
