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

Coverage: 170 of 180 repos (10 very large repos — mamedev, cmssw, percona, PaddlePaddle, mongodb, git, qmk,
rondb, ice, lede — exceeded the fetch timeout; they are size-selected missingness, documented here).
166k file rows, 21.8k tracked violating functions.

## Q5 (priority): is old debt paid down, or is density diluted by growth?

**Answer: diluted. At the 10-week horizon debt is essentially never paid down; density declines are
predominantly a denominator effect.**

Pooled complexity violations across the corpus:

| flow | count | share |
|---|---:|---|
| wave0 violations (stock) | 19,754 | 100% |
| persisted to wave1 | 19,002 | 96.2% |
| resolved, total | 752 | 3.8% |
| — resolved **in place** (file survives) | 389 | **2.0%** |
| — removed because the whole file was deleted | 363 | 1.8% |
| new violations emerged | 2,010 | — |
| — of them **in newly added files** | 1,418 | **70.5%** |

Net count change per repo: **102 up / 25 down / 42 flat.** Yet 66 of 169 repos show *density* decline.
Of those 66, in **46 the violation count did not fall at all** — the density improvement is pure dilution
(median dilution share of the decline across repos = 1.0). Authored LOC grew 5.5% over the same interval.

SATD shows the same structure: only 2.1% of the wave0 stock is resolved inside existing files (503 items)
while 485 new items appear in existing files and 1,188 arrive with new files.

Interpretation for the repo-level result: the flat/declining net densities found there are **not**
evidence of remediation-driven equilibrium. Almost nothing is remediated; the numerator barely moves and
mostly grows. Density is a growth-dilution artifact, which means repo-level "no net compounding" must not
be read as "projects pay down debt" — the correct reading is closer to "debt is nearly immutable once
present, and new debt arrives mostly with new code."

## Q1: do high-debt files attract more new violations at comparable churn?

**Answer: yes, strongly, and it replicates within repositories.**

Among files present in both waves with ≥5 changed lines (n=19,954):

- violation emergence rate in files with baseline complexity violations: **14.4%**
- in clean files: **1.0%** (≈14× raw ratio)
- within-repo contrast (mean emergence, files with vs without baseline violations): **58 positive / 17 negative /
  14 tie, sign-test p = 2·10⁻⁶**
- pooled quasi-Poisson controlling churn, file size and header/source: IRR **2.42** per unit of
  log(baseline violations + 1), SE-clustered by repo.

Caveats: part of the effect is exposure — a file with many complex functions has more near-threshold
candidates — but that *is* the compounding mechanism the question asks about. Function renames inflate
gross emergence slightly and symmetrically with resolution. The within-repo replication means this is not
a cross-project selection artifact.

## Q4: do files added to dirty modules degrade faster than files added to clean modules?

**Answer: yes — confirmed within-repository.**

Among 5,448 files added during the interval (modules = depth-2 directories, module debt measured at wave0,
modules with <500 wave0 LOC excluded as nonexistent-at-baseline):

- pooled logistic: OR **5.1** per violation/KLOC of module baseline debt;
- **with repository fixed effects**: coefficient 1.55, z = 2.6, OR **4.7** — the effect is inside repos,
  not a between-repo composition artifact.

So a new file born into a dirty module is several times more likely to ship with a complexity violation
than a comparable new file born into a clean module of the same project.

## Q2: does degradation spread to neighbors through the include graph?

**Answer: no. The edge-level contagion hypothesis is refuted for complexity; if anything the sign is
inverse. Degradation is module-level, not edge-level.**

Among files clean at wave0 with churn ≥5 and at least one graph neighbor (n=16,390):

- emergence rate with ≥1 violated neighbor: **0.26%**
- with all-clean neighbors: **1.01%**
- within-repo: **5 positive / 49 negative / 48 tie, p = 4·10⁻¹⁰** — robustly *inverse*;
- in the same logistic model the *module* debt coefficient stays positive and significant (β = 1.5, SE 0.2).

Reading: direct include-neighbors of dirty files that stayed clean are a selected population of stable
interfaces/utilities; complexity growth does not travel along include edges. The right granularity for
"neighborhood" is the module/co-change area, not the dependency edge. This is a genuine negative result
and it discipline the interpretation of Q4: what matters is the module's debt mass, not graph adjacency.

## Q3: does violation emergence slow after substantial remediation?

**Answer: cannot be estimated — because remediation itself is almost nonexistent. That absence is the
finding.**

The wave2 substudy (third snapshot ≈ +8 weeks after wave1, randomized-order subsample, ~40 repos at the
time of writing) finds:

- module-level: only **4 modules** in the subsample meet even a weak remediation definition
  (complexity-count drop ≥3 with baseline ≥4) — the treatment barely exists;
- file-level durability: of 21 files with in-place resolution, 20 stay clean at wave2 and 1 recurs;
  control emergence in always-clean files is ~0.1% (55/48,791) — the numbers are far too small for a rate comparison.

Given that only 2% of violations are ever resolved in place (Q5), any "post-refactoring rate" estimand is
data-starved by construction at this horizon. The honest conclusion: the question presupposes a flow of
remediation events that does not exist in these projects. What little evidence exists does not contradict
durability (most rare remediation sticks for 8 weeks), but no rate estimate is defensible.

## Synthesis across the five questions

1. Debt is a strong **within-file** predictor: dirty files attract new violations at ~14× the rate of
   clean ones at comparable churn — the micro-mechanism behind the repo-level association.
2. Debt is **module-contagious at birth**: new files in dirty modules ship violations several times more
   often — debt shapes where new debt appears.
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
- Function matching is by name: renames count as resolve+emerge pairs (symmetric inflation of gross flows;
  net unaffected).
- Complexity violations are threshold-based (>40): growth below threshold is invisible.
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
```
