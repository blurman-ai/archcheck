# Does architectural debt compound?

## Answer

The answer depends on what 'compounding' means. Baseline debt is a robust predictor of gross future drift: moving from the first to the third quartile of the transformed stock scale gives an adjusted incidence multiplier of 1.93 for complexity, and 1.52 (95% CI 1.21–1.91) for the combined non-clone endpoint. But the study does not find accelerating net accumulation: complexity density is flat in the median repository, SATD density slightly declines, clone share is stable, and high-baseline repositories do not show larger positive net density growth. The defensible interpretation is therefore persistent risk exposure and project-specific equilibrium, not a universal self-accelerating debt spiral.

The strongest defensible reading is predictive, not causal: repositories with worse measured architecture tend to produce more subsequent drift per added C/C++ KLOC, but the size of the association depends on debt type and a substantial part is explained by size, activity, repository identity, measurement coverage, and persistence of the development process. A positive coefficient is therefore not treated as evidence of a self-feeding causal loop.

## Data and design

- Unit: repository-wave. Each repository contributes up to two waves.
- Wave 0 baseline: latest commit before event week `-10`; outcome: event weeks `-10..-3`.
- Wave 1 baseline: latest commit before the adoption-aligned event; outcome: event weeks `0..7`.
- Outcomes are forward, weighted per-commit event counts from the November rerun. Weights correct the deterministic sample of up to ten commits per repository-week.
- Stock is measured directly on a sparse checkout of the exact baseline SHA with the pinned `archcheck_fix209_210` binary; it is not a circular cumulative sum of earlier drift events.
- Analysis sample: 180 repositories, 359 repository-waves after joining snapshots to outcomes.
- Snapshot scan statuses: `{'ok': 360}`. Duplication stock statuses: `{'measured': 278, 'skipped_large': 82}`.

## Measurement boundaries

The scan uses the same `AuthoredScope` as the drift instrument: vendored/dependency directories, tests, generated markers, minified/embedded-data files, vendored single-file basenames, and non-dominant foreign license banners are excluded. In the pilot validation, `deps/` and `tests/` were correctly removed in xepher and zlib was correctly removed in deadvoxelx. `authored_files` exactly matched archcheck graph nodes in the first validation rows, so size normalization and graph measurement use the same scope.

There is an important overexclusion limitation: project-owned nntrainer files carrying the project's Apache license header can be removed by the foreign-license-banner heuristic when such banners are not dominant across the project. Consequently, the results characterize archcheck's authored production-code scope, not a perfect legal/authorship classification. This limitation is systematic across stock and denominator, but it can still bias comparisons for projects with heterogeneous license headers.

Duplication stock is secondary. The whole-tree windowed detector was too slow; `--window-free --min-lines 20` was used instead. It is memory-intensive and was skipped above 1,000 authored files, so clone-stock missingness is size-dependent. Clone results should not be interpreted as directly comparable to per-commit `newclone` counts.

Composite stock indices use z-scored components clipped at ±2 before averaging. This prevents a single extreme component from defining “overall debt”; the issue was observed in a project where thousands of SF.8 findings coexisted with an empty resolved internal include graph. Type-specific results are primary; the composite is only a summary.

Post-hoc audit found one clear imported/generated-tree miss: `SteamTracking_GameTracking-Deadlock` wave 1 consists almost entirely of `DumpSource2/schemas` — 9,490 generated schema headers, 823.6 KLOC, zero resolved internal edges. Wave 0 of the same repository legitimately had no C/C++ files and is the single snapshot excluded from the 360-row scan, hence 359 analysis rows. A pointwise sensitivity excluding this repository leaves the primary results unchanged: complexity 1.93 rather than 1.93, SATD 2.11 rather than 2.12, and the combined endpoint 1.51 rather than 1.52. The case nevertheless shows that path/generatedness filtering is incomplete for project-specific schema dumps.

## Main result

IQR multipliers are incidence-rate ratios for moving the transformed baseline stock measure from the 25th to the 75th percentile, with offset `log(added C/C++ KLOC)`. Adjusted models include wave, adopter role, snapshot size, commits per added KLOC, agent-commit share, memcap fraction, unresolved-include density, and calendar time. Standard errors are cluster-robust by repository.

| outcome | n waves | crude IQR multiplier | adjusted IQR multiplier | 95% CI | dispersion |
|---|---:|---:|---:|---:|---:|
| complexity | 359 | 1.93 | 1.93 | 1.63–2.28 | 18.4 |
| satd | 359 | 2.07 | 2.12 | 1.84–2.46 | 28.5 |
| clone | 277 | 3.46 | numerically unstable | — | 4140159512915.3 |
| total | 359 | 1.50 | 1.52 | 1.21–1.91 | 38.9 |

## Rare structural events

Direct structural violations are too sparse for a stable count-rate multiplier. They are therefore modeled as occurrence of at least one event in the eight-week window. The estimate below is an odds ratio, not an incidence-rate ratio. The association is only suggestive: the unadjusted quartile occurrence is non-monotone (Q1: 4.5% positive, Q2: 13.3% positive, Q3: 5.6% positive, Q4: 18.9% positive), so this should not be read as a clean dose-response.

| outcome | positive waves | occurrence | IQR odds ratio | 95% CI |
|---|---:|---:|---:|---:|
| structural | 38/359 | 10.6% | 3.37 | 1.57–7.22 |
| cross_area | 29/359 | 8.1% | 1.35 | 0.68–2.65 |

## Nonlinear dose-response

Q4/Q1 is the adjusted rate ratio of the highest baseline-stock quartile relative to the lowest. The Q1→Q4 sequence shows whether the relation is monotone, threshold-like, or non-monotone.

![Complexity dose-response](debt_compounding/analysis/dose_complexity.png)

![SATD dose-response](debt_compounding/analysis/dose_satd.png)

![Combined-endpoint dose-response](debt_compounding/analysis/dose_total.png)

![Baseline stock versus future drift](debt_compounding/analysis/stock_vs_future_scatter.png)

| outcome | adjusted Q4/Q1 | 95% CI | Q1→Q4 adjusted ratios | Q1→Q4 raw rates per KLOC |
|---|---:|---:|---|---|
| complexity | 3.51 | 2.40–5.15 | [1.0, 1.53, 2.11, 3.51] | [1.057, 1.83, 2.519, 4.162] |
| satd | 8.28 | 2.81–24.39 | [1.0, 1.05, 1.51, 8.28] | [0.233, 0.329, 0.522, 2.716] |
| clone | 7.64 | 4.16–14.02 | [1.0, 2.29, 3.47, 7.64] | [5.984, 10.538, 16.1, 36.153] |
| total | 2.80 | 1.65–4.76 | [1.0, 1.87, 2.43, 2.8] | [1.689, 2.964, 4.094, 4.489] |

## Temporal separation

The lagged model uses wave-0 stock to predict the wave-1 outcome across the intervening ten weeks and controls the wave-0 drift rate. This reduces simple simultaneity, although it does not remove time-varying project confounding.

| outcome | repos | lagged IQR multiplier | 95% CI |
|---|---:|---:|---:|
| complexity | 179 | 1.38 | 0.93–2.04 |
| satd | 179 | 1.10 | 0.85–1.43 |
| total | 179 | 1.11 | 0.92–1.36 |

## Within-repository change

The first-difference analysis compares the change in stock and the change in future drift between the two waves of the same repository. It controls stable repository culture and size only; because wave-1 stock is itself a consequence of intervening development, a positive slope is not independent evidence of causality.

| outcome | repo pairs | within-repo slope | bootstrap 95% CI | pairs with stock increase |
|---|---:|---:|---:|---:|
| complexity | 179 | -1.53 | -4.11–0.07 | 49% |
| satd | 179 | -3.48 | -8.38–1.89 | 27% |
| clone | 138 | 1.94 | -7.36–12.42 | 48% |
| total | 179 | 0.61 | -0.61–1.72 | 45% |

## Net stock change

The two snapshots also measure whether debt actually accumulates. Absolute complexity count slightly increases because codebases grow: median 1.0000, positive in 60.9% / negative in 16.8% of repos. But density does not show general compounding: complexity density change is median 0.0000, positive in 49.2% / negative in 49.2% of repos; SATD density change is median -0.0033, positive in 27.4% / negative in 67.0% of repos; clone-share change is median -0.0001, positive in 47.8% / negative in 50.7% of repos. Median repository size grows by 1.9% over the same interval.

Most importantly, high baseline stock does not produce larger positive net density growth. Median complexity-density change by baseline tertile is T1 median 0.0017; T2 median -0.0005; T3 median -0.0021; for SATD it is T1 median -0.0003; T2 median -0.0045; T3 median -0.0281. This pattern is more consistent with saturation, remediation, and regression toward project-specific equilibrium than with a self-accelerating debt spiral. It is descriptive and subject to regression to the mean, but it is direct evidence against strong net compounding over this horizon.

Detailed rows: `debt_compounding/analysis/net_stock_change.tsv`.

## New drift versus removal of old debt

The per-commit event stream is primarily gross accretion. Net stock change between baselines is therefore necessary to see remediation. The interval comparison aggregates weighted events from event weeks `-10..-1` and compares them with stock differences at the two snapshots.

```json
{
  "complexity": {
    "repos": 179,
    "gross_positive": 172,
    "net_positive": 108,
    "net_negative_or_zero": 64,
    "median_net_over_gross": 0.05405405405405406
  },
  "satd": {
    "repos": 179,
    "gross_positive": 117,
    "net_positive": 56,
    "net_negative_or_zero": 61,
    "median_net_over_gross": 0.0
  }
}
```

The detailed repository rows are in `debt_compounding/analysis/gross_vs_net.tsv`. Counts are approximate because weighted event counts are sample-based estimates while stock counts are exact snapshot counts. They are sufficient to establish whether gross additions coexist with flat or declining stock, not to reconcile every individual violation.

## AI-attributed windows

This is only an ecological interaction: the data identify agent-attributed commits in the window, not which violation events those commits introduced. Positive or negative interactions are low-power sensitivity results. The clone interaction is excluded because the count model is numerically unstable.

- `complexity`: interaction IRR 1.04 (0.77–1.40), agent-containing windows 91/359.
- `satd`: interaction IRR 0.76 (0.54–1.06), agent-containing windows 91/359.
- `total`: interaction IRR 0.89 (0.72–1.10), agent-containing windows 91/359.

## Contradictory cases

Quartile-opposite cases are important evidence against a simple deterministic compounding rule:

- `percona_percona-xtradb-cluster` wave 0 (high_stock_low_drift): stock 0.25, future rate 0.00 events/KLOC, size 4793.9 KLOC.
- `percona_percona-xtradb-cluster` wave 1 (high_stock_low_drift): stock 0.25, future rate 0.00 events/KLOC, size 4932.1 KLOC.
- `blender_cycles` wave 1 (high_stock_low_drift): stock 0.64, future rate 0.50 events/KLOC, size 184.3 KLOC.
- `thesofproject_sof` wave 0 (high_stock_low_drift): stock 0.38, future rate 0.52 events/KLOC, size 390.2 KLOC.
- `FastLED_FastLED` wave 0 (high_stock_low_drift): stock 0.70, future rate 0.55 events/KLOC, size 57.6 KLOC.
- `XRPLF_rippled` wave 0 (high_stock_low_drift): stock 0.26, future rate 0.69 events/KLOC, size 235.0 KLOC.
- `luxonis_depthai-core` wave 1 (high_stock_low_drift): stock 0.38, future rate 0.89 events/KLOC, size 85.8 KLOC.
- `luxonis_depthai-core` wave 0 (high_stock_low_drift): stock 0.40, future rate 0.92 events/KLOC, size 84.3 KLOC.

The full composite list is `debt_compounding/analysis/contradictory_cases.tsv`; complexity-specific opposite cases are `debt_compounding/analysis/contradictory_cases_complexity.tsv`.

## Sensitivity and persistence

Quasi-Poisson sensitivity ranges cover exposure per commit as well as per KLOC, wave-specific subsets, adopter/control subsets, no-missingness rows, removal of the largest size decile, and removal of the top 5% baseline stock. Independent OLS models of log event rate are shown because some quasi-Poisson clone and composite subsets are numerically unstable.

- complexity quasi-Poisson range: 1.75–2.12 across 9 stable variants;
- SATD quasi-Poisson range: 1.76–2.21 across 9 stable variants;
- clone quasi-Poisson range is not meaningful without exclusions because several variants diverge; stable control-only and top-stock-trimmed variants are around 1.8–2.2;
- combined endpoint quasi-Poisson range: 1.29–1.81 across 9 stable variants, except the adopter-only quasi-Poisson fit is numerically unstable.

| outcome | OLS base | wave 0 | wave 1 | control only | adopter only |
|---|---:|---:|---:|---:|---:|
| complexity | 2.36 (1.89–2.96) | 2.14 (1.68–2.74) | 2.59 (1.97–3.40) | 2.60 (1.68–4.03) | 2.10 (1.65–2.66) |
| satd | 1.95 (1.63–2.32) | 1.86 (1.55–2.23) | 2.03 (1.65–2.49) | 1.70 (1.28–2.26) | 1.85 (1.53–2.25) |
| clone | 2.33 (1.76–3.08) | 2.54 (1.84–3.51) | 2.18 (1.61–2.96) | 3.41 (1.99–5.83) | 1.90 (1.53–2.37) |
| total | 1.79 (1.37–2.33) | 1.53 (1.21–1.93) | 2.06 (1.47–2.88) | 1.79 (1.06–3.04) | 1.56 (1.23–1.99) |

Baseline stock is highly persistent. This explains why first-difference estimates have little identifying variation: within-repository stock deviations are small relative to between-repository differences.

| outcome | wave correlation | between-repo SD | within-repo deviation SD | median abs change |
|---|---:|---:|---:|---:|
| complexity | 0.95 | 0.23 | 0.04 | 0.01 |
| satd | 0.98 | 0.38 | 0.03 | 0.01 |
| clone | 0.97 | 0.10 | 0.01 | 0.00 |
| structural | 0.96 | 0.67 | 0.10 | 0.01 |
| total | 0.95 | 0.42 | 0.06 | 0.02 |

Rare-event lagged occurrence models:

| outcome | positive repos | occurrence | lagged IQR odds ratio | 95% CI |
|---|---:|---:|---:|---:|
| structural | 20/179 | 11.2% | 3.98 | 1.22–12.94 |
| cross_area | 13/179 | 7.3% | 1.29 | 0.71–2.36 |

## Threats and alternative explanations

1. **Persistence is not compounding.** Projects with stable high-churn or low-review processes can have high stock and high future drift without debt causing drift. Lagged and within-repo analyses reduce but do not eliminate this.
2. **Size and activity.** Added KLOC is the exposure, but large projects also have different review, ownership, generated-code and dependency structure. Models control log size and commit intensity; sensitivity to very large repositories remains necessary.
3. **Sampling noise.** Outcomes come from a weighted sample of at most ten commits per repo-week. Low-activity windows have noisy rates despite minimum activity eligibility.
4. **Measurement coverage.** Unresolved includes are controlled, but preprocessor-only measurement does not see semantic coupling.
5. **Adoption alignment.** Wave 1 begins at archcheck adoption for adopters. Adoption can change workflow or attention to architecture. Role and wave indicators are included; causal interpretation remains unwarranted.
6. **Filtering.** Vendor/generated filtering is shared and validated, but license-banner overexclusion is real. Test architecture is outside scope.
7. **Debt types are not interchangeable.** Complexity, SATD, structural violations, coupling pressure and clones have different incidence, sparsity and detector noise. The combined endpoint is a secondary summary, not a replacement for type-specific results.

## Reproduction

The copies under `debt_compounding/code/` are frozen reference copies. Their paths are location-dependent, so restore the canonical experiment layout before running them:

```bash
mkdir -p experiments/debt_compounding
cp docs/research/debt_compounding/code/*.py experiments/debt_compounding/
cp docs/research/debt_compounding/sample_repos.tsv experiments/debt_compounding/ 2>/dev/null || true

# Rebuild the wave panel from experiments/rerun_2026-11/, or reuse the archived wave_panel.tsv.
python3 experiments/debt_compounding/build_wave_panel.py

# Optional full rescan; otherwise reuse archived snapshot_rows.jsonl.
systemd-run --user --scope -p MemoryMax=8G -p MemorySwapMax=0 \
  nice -n 10 ionice -c2 -n7 python3 experiments/debt_compounding/scan_snapshots.py \
  --workers 4 --out experiments/debt_compounding/snapshot_rows.jsonl

python3 experiments/debt_compounding/analyze_debt_compounding.py \
  --outdir experiments/debt_compounding/analysis
(cd experiments/debt_compounding && python3 sensitivity_analysis.py && python3 net_stock_analysis.py)
python3 experiments/debt_compounding/make_report.py \
  --analysis experiments/debt_compounding/analysis \
  --snapshots experiments/debt_compounding/snapshot_rows.jsonl \
  --out experiments/debt_compounding/debt_compounding_report.md
```

The scan is resumable at `(slug,wave)` granularity. Inputs not committed to git are the November rerun files under `experiments/rerun_2026-11/`; the corpus itself is not required because snapshots are fetched by SHA from GitHub. The archived input and output tables are `wave_panel.tsv`, `sample_repos.tsv`, `snapshot_rows.jsonl`, and `analysis/joined_wave_rows.tsv` in this directory.
