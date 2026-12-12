#!/usr/bin/env python3
"""Render the debt-compounding research report from analysis outputs."""
import argparse
import csv
import json
import math
import os
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def fmt(x, digits=2):
    if x is None or not isinstance(x, (int, float)) or not math.isfinite(x):
        return "—"
    return f"{x:.{digits}f}"


def read_tsv(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f, delimiter="\t"))


def model_table(models):
    lines = ["| outcome | n waves | crude IQR multiplier | adjusted IQR multiplier | 95% CI | dispersion |",
             "|---|---:|---:|---:|---:|---:|"]
    for m in models:
        a = m.get("adjusted", {})
        c = m.get("crude", {})
        if a.get("stable", True):
            adj, ci = fmt(a.get('irr_iqr')), f"{fmt(a.get('lo'))}–{fmt(a.get('hi'))}"
        else:
            adj, ci = "numerically unstable", "—"
        lines.append(f"| {m['outcome']} | {m['n']} | {fmt(c.get('irr_iqr'))} | {adj} | "
                     f"{ci} | {fmt(a.get('dispersion'),1)} |")
    return "\n".join(lines)


def lag_table(rows):
    lines = ["| outcome | repos | lagged IQR multiplier | 95% CI |", "|---|---:|---:|---:|"]
    for m in rows:
        if m["outcome"] not in {"complexity", "satd", "total"}:
            continue
        lines.append(f"| {m['outcome']} | {m['n_repos']} | {fmt(m['irr_iqr'])} | {fmt(m['lo'])}–{fmt(m['hi'])} |")
    return "\n".join(lines)


def within_table(rows):
    lines = ["| outcome | repo pairs | within-repo slope | bootstrap 95% CI | pairs with stock increase |",
             "|---|---:|---:|---:|---:|"]
    for m in rows:
        if m["outcome"] not in {"complexity", "satd", "clone", "total"}:
            continue
        lines.append(f"| {m['outcome']} | {m['n_pairs']} | {fmt(m['slope'])} | {fmt(m['boot_lo'])}–{fmt(m['boot_hi'])} | "
                     f"{fmt(100*m['frac_positive_dx'],0)}% |")
    return "\n".join(lines)


def dose_summary(dose):
    out = []
    for outcome, table in dose.get("tables", {}).items():
        if len(table) < 4:
            continue
        q1, q4 = table[0], table[-1]
        out.append({"outcome": outcome, "q4_vs_q1": q4["irr"], "lo": q4["lo"], "hi": q4["hi"],
                    "shape": [round(x["irr"], 2) for x in table], "raw_rates": [round(x["raw_rate"], 3) for x in table]})
    return out


def dose_table(rows):
    lines = ["| outcome | adjusted Q4/Q1 | 95% CI | Q1→Q4 adjusted ratios | Q1→Q4 raw rates per KLOC |",
             "|---|---:|---:|---|---|"]
    for r in rows:
        lines.append(f"| {r['outcome']} | {fmt(r['q4_vs_q1'])} | {fmt(r['lo'])}–{fmt(r['hi'])} | "
                     f"{r['shape']} | {r['raw_rates']} |")
    return "\n".join(lines)


def gross_net_summary(rows):
    def fl(row, key):
        try:
            return float(row.get(key) or 0)
        except ValueError:
            return 0.0
    out = {}
    for name in ("complexity", "satd"):
        gross = [fl(r, "gross_" + name) for r in rows]
        net = [fl(r, "net_" + name) for r in rows]
        positive = [(g, n) for g, n in zip(gross, net) if g > 0.5]
        ratios = sorted(n / g for g, n in positive if g > 0)
        out[name] = {
            "repos": len(rows),
            "gross_positive": len(positive),
            "net_positive": sum(1 for _, n in positive if n > 0),
            "net_negative_or_zero": sum(1 for _, n in positive if n <= 0),
            "median_net_over_gross": ratios[len(ratios)//2] if ratios else None,
        }
    return out


def status_table(snapshot_path):
    rows = []
    if os.path.exists(snapshot_path):
        with open(snapshot_path) as f:
            rows = [json.loads(x) for x in f]
    c = Counter(r.get("status", "?") for r in rows)
    dup = Counter(r.get("dup_status", "measured") for r in rows)
    return c, dup, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--analysis", default=os.path.join(HERE, "analysis"))
    ap.add_argument("--snapshots", default=os.path.join(HERE, "snapshot_rows.jsonl"))
    ap.add_argument("--out", default=os.path.join(HERE, "..", "..", "docs", "research", "debt_compounding.md"))
    args = ap.parse_args()
    a = args.analysis
    models = load_json(os.path.join(a, "continuous_models.json"), [])
    lagged = load_json(os.path.join(a, "lagged_models.json"), [])
    within = load_json(os.path.join(a, "within_repo.json"), [])
    dose = load_json(os.path.join(a, "dose_response.json"), {})
    binary = load_json(os.path.join(a, "binary_models.json"), [])
    lagged_binary = load_json(os.path.join(a, "lagged_binary_models.json"), [])
    sensitivity = load_json(os.path.join(a, "sensitivity_models.json"), [])
    sensitivity_ols = load_json(os.path.join(a, "sensitivity_ols.json"), [])
    persistence = load_json(os.path.join(a, "persistence.json"), [])
    netstock = load_json(os.path.join(a, "net_stock_summary.json"), {})
    agent = load_json(os.path.join(a, "agent_interactions.json"), [])
    growth = read_tsv(os.path.join(a, "gross_vs_net.tsv"))
    contra = read_tsv(os.path.join(a, "contradictory_cases.tsv"))
    joined = read_tsv(os.path.join(a, "joined_wave_rows.tsv"))
    statuses, dupstatuses, snaps = status_table(args.snapshots)
    ds = dose_summary(dose)
    gn = gross_net_summary(growth)
    estimated_agent = [x for x in agent if x.get("status") == "estimated" and x.get("outcome") in {"complexity", "satd", "total"}]
    repos = len({r["slug"] for r in joined})

    def adj_irr(outcome):
        for m in models:
            if m["outcome"] == outcome:
                return m["adjusted"]
        return {}

    total = adj_irr("total")
    cx = adj_irr("complexity")
    struct = adj_irr("structural")
    verdict = (
        f"The answer depends on what 'compounding' means. Baseline debt is a robust predictor of gross future drift: "
        f"moving from the first to the third quartile of the transformed stock scale gives an adjusted incidence multiplier of {fmt(cx.get('irr_iqr'))} for complexity, "
        f"and {fmt(total.get('irr_iqr'))} (95% CI {fmt(total.get('lo'))}–{fmt(total.get('hi'))}) for the combined non-clone endpoint. "
        f"But the study does not find accelerating net accumulation: complexity density is flat in the median repository, SATD density slightly declines, clone share is stable, and high-baseline repositories do not show larger positive net density growth. "
        f"The defensible interpretation is therefore persistent risk exposure and project-specific equilibrium, not a universal self-accelerating debt spiral."
    )

    agent_lines = []
    for x in estimated_agent:
        agent_lines.append(f"- `{x['outcome']}`: interaction IRR {fmt(x['interaction_irr'])} "
                           f"({fmt(x['lo'])}–{fmt(x['hi'])}), agent-containing windows {x['agent_windows']}/{x['n']}.")
    if not agent_lines:
        agent_lines = ["- No type-specific model had enough agent-containing windows for a useful estimate."]

    contra_lines = []
    for r in contra[:8]:
        contra_lines.append(f"- `{r['slug']}` wave {r['wave']} ({r['kind']}): stock {fmt(float(r['stock']))}, "
                            f"future rate {fmt(float(r['future_rate']))} events/KLOC, size {fmt(float(r['size_kloc']),1)} KLOC.")
    if not contra_lines:
        contra_lines = ["- No quartile-opposite cases were identified."]

    def sens_rows(outcome):
        return [x for x in sensitivity if x.get("outcome") == outcome]

    def sens_text(outcome):
        stable_vals = [x for x in sens_rows(outcome) if x.get("stable")]
        if not stable_vals:
            return "no stable quasi-Poisson variants"
        vals = [x["irr_iqr"] for x in stable_vals]
        return f"{fmt(min(vals))}–{fmt(max(vals))} across {len(vals)} stable variants"

    ols_lines = ["| outcome | OLS base | wave 0 | wave 1 | control only | adopter only |", "|---|---:|---:|---:|---:|---:|"]
    for outcome in ["complexity", "satd", "clone", "total"]:
        vals = {x["variant"]: x for x in sensitivity_ols if x.get("outcome") == outcome}
        def cell(v):
            return f"{fmt(v['irr_iqr'])} ({fmt(v['lo'])}–{fmt(v['hi'])})" if v else "—"
        ols_lines.append(f"| {outcome} | {cell(vals.get('base'))} | {cell(vals.get('wave0_only'))} | {cell(vals.get('wave1_only'))} | {cell(vals.get('control_only'))} | {cell(vals.get('adopter_only'))} |")
    ols_table = "\n".join(ols_lines)

    pers_lines = ["| outcome | wave correlation | between-repo SD | within-repo deviation SD | median abs change |", "|---|---:|---:|---:|---:|"]
    for x in persistence:
        pers_lines.append(f"| {x['outcome']} | {fmt(x['corr_w0_w1'])} | {fmt(x['between_sd'])} | {fmt(x['within_dev_sd'])} | {fmt(x['median_abs_diff'])} |")
    persistence_table = "\n".join(pers_lines)

    lagbin_lines = ["| outcome | positive repos | occurrence | lagged IQR odds ratio | 95% CI |", "|---|---:|---:|---:|---:|"]
    for x in lagged_binary:
        lagbin_lines.append(f"| {x['outcome']} | {x['events_positive']}/{x['n_repos']} | {fmt(100*x['event_rate'],1)}% | {fmt(x['or_iqr'])} | {fmt(x['lo'])}–{fmt(x['hi'])} |")
    lagged_binary_table = "\n".join(lagbin_lines)

    dist = netstock.get("distributions", {})
    tert = netstock.get("baseline_tertiles", {})
    def dist_line(key):
        x = dist.get(key, {})
        return (f"median {fmt(x.get('median'),4)}, positive in {fmt(100*x.get('positive_frac',0),1)}% / "
                f"negative in {fmt(100*x.get('negative_frac',0),1)}% of repos")
    def tert_line(metric):
        vals = tert.get(metric, [])
        return "; ".join(f"T{x['tertile']} median {fmt(x['median_density_change'],4)}" for x in vals)
    def structural_quartile_text():
        vals = []
        for r in joined:
            try:
                stock = float(r.get("structural_stock") or "nan")
                events = float(r.get("out_structural") or 0)
            except ValueError:
                continue
            if stock == stock:
                vals.append((stock, events > 0))
        vals.sort()
        if len(vals) < 40:
            return "not enough rows"
        n = len(vals)
        parts = []
        for i in range(4):
            group = vals[i*n//4:(i+1)*n//4]
            parts.append(f"Q{i+1}: {fmt(100*sum(x[1] for x in group)/len(group),1)}% positive")
        return ", ".join(parts)

    net_stock_section = f"""## Net stock change

The two snapshots also measure whether debt actually accumulates. Absolute complexity count slightly increases because codebases grow: {dist_line('complexity_net')}. But density does not show general compounding: complexity density change is {dist_line('complexity_density_change')}; SATD density change is {dist_line('satd_density_change')}; clone-share change is {dist_line('clone_share_change')}. Median repository size grows by {fmt(100*dist.get('size_growth',{}).get('median',0),1)}% over the same interval.

Most importantly, high baseline stock does not produce larger positive net density growth. Median complexity-density change by baseline tertile is {tert_line('complexity')}; for SATD it is {tert_line('satd')}. This pattern is more consistent with saturation, remediation, and regression toward project-specific equilibrium than with a self-accelerating debt spiral. It is descriptive and subject to regression to the mean, but it is direct evidence against strong net compounding over this horizon.

Detailed rows: `analysis/net_stock_change.tsv`.

"""
    report = f"""# Does architectural debt compound?

## Answer

{verdict}

The strongest defensible reading is predictive, not causal: repositories with worse measured architecture tend to produce more subsequent drift per added C/C++ KLOC, but the size of the association depends on debt type and a substantial part is explained by size, activity, repository identity, measurement coverage, and persistence of the development process. A positive coefficient is therefore not treated as evidence of a self-feeding causal loop.

## Data and design

- Unit: repository-wave. Each repository contributes up to two waves.
- Wave 0 baseline: latest commit before event week `-10`; outcome: event weeks `-10..-3`.
- Wave 1 baseline: latest commit before the adoption-aligned event; outcome: event weeks `0..7`.
- Outcomes are forward, weighted per-commit event counts from the November rerun. Weights correct the deterministic sample of up to ten commits per repository-week.
- Stock is measured directly on a sparse checkout of the exact baseline SHA with the pinned `archcheck_fix209_210` binary; it is not a circular cumulative sum of earlier drift events.
- Analysis sample: {repos} repositories, {len(joined)} repository-waves after joining snapshots to outcomes.
- Snapshot scan statuses: `{dict(statuses)}`. Duplication stock statuses: `{dict(dupstatuses)}`.

## Measurement boundaries

The scan uses the same `AuthoredScope` as the drift instrument: vendored/dependency directories, tests, generated markers, minified/embedded-data files, vendored single-file basenames, and non-dominant foreign license banners are excluded. In the pilot validation, `deps/` and `tests/` were correctly removed in xepher and zlib was correctly removed in deadvoxelx. `authored_files` exactly matched archcheck graph nodes in the first validation rows, so size normalization and graph measurement use the same scope.

There is an important overexclusion limitation: project-owned nntrainer files carrying the project's Apache license header can be removed by the foreign-license-banner heuristic when such banners are not dominant across the project. Consequently, the results characterize archcheck's authored production-code scope, not a perfect legal/authorship classification. This limitation is systematic across stock and denominator, but it can still bias comparisons for projects with heterogeneous license headers.

Duplication stock is secondary. The whole-tree windowed detector was too slow; `--window-free --min-lines 20` was used instead. It is memory-intensive and was skipped above 1,000 authored files, so clone-stock missingness is size-dependent. Clone results should not be interpreted as directly comparable to per-commit `newclone` counts.

Composite stock indices use z-scored components clipped at ±2 before averaging. This prevents a single extreme component from defining “overall debt”; the issue was observed in a project where thousands of SF.8 findings coexisted with an empty resolved internal include graph. Type-specific results are primary; the composite is only a summary.

## Main result

IQR multipliers are incidence-rate ratios for moving the transformed baseline stock measure from the 25th to the 75th percentile, with offset `log(added C/C++ KLOC)`. Adjusted models include wave, adopter role, snapshot size, commits per added KLOC, agent-commit share, memcap fraction, unresolved-include density, and calendar time. Standard errors are cluster-robust by repository.

{model_table(models)}

## Rare structural events

Direct structural violations are too sparse for a stable count-rate multiplier. They are therefore modeled as occurrence of at least one event in the eight-week window. The estimate below is an odds ratio, not an incidence-rate ratio. The association is only suggestive: the unadjusted quartile occurrence is non-monotone ({structural_quartile_text()}), so this should not be read as a clean dose-response.

| outcome | positive waves | occurrence | IQR odds ratio | 95% CI |
|---|---:|---:|---:|---:|
""" + "\n".join(f"| {m['outcome']} | {m['events_positive']}/{m['n']} | {fmt(100*m['event_rate'],1)}% | {fmt(m['or_iqr'])} | {fmt(m['lo'])}–{fmt(m['hi'])} |" for m in binary) + """

## Nonlinear dose-response

Q4/Q1 is the adjusted rate ratio of the highest baseline-stock quartile relative to the lowest. The Q1→Q4 sequence shows whether the relation is monotone, threshold-like, or non-monotone. Figures are in `analysis/dose_*.png`; the raw stock/rate scatter is `analysis/stock_vs_future_scatter.png`.

{dose_table(ds)}

## Temporal separation

The lagged model uses wave-0 stock to predict the wave-1 outcome across the intervening ten weeks and controls the wave-0 drift rate. This reduces simple simultaneity, although it does not remove time-varying project confounding.

{lag_table(lagged)}

## Within-repository change

The first-difference analysis compares the change in stock and the change in future drift between the two waves of the same repository. It controls stable repository culture and size only; because wave-1 stock is itself a consequence of intervening development, a positive slope is not independent evidence of causality.

{within_table(within)}

{net_stock_section}## New drift versus removal of old debt

The per-commit event stream is primarily gross accretion. Net stock change between baselines is therefore necessary to see remediation. The interval comparison aggregates weighted events from event weeks `-10..-1` and compares them with stock differences at the two snapshots.

```json
{json.dumps(gn, indent=2)}
```

The detailed repository rows are in `analysis/gross_vs_net.tsv`. Counts are approximate because weighted event counts are sample-based estimates while stock counts are exact snapshot counts. They are sufficient to establish whether gross additions coexist with flat or declining stock, not to reconcile every individual violation.

## AI-attributed windows

This is only an ecological interaction: the data identify agent-attributed commits in the window, not which violation events those commits introduced. Positive or negative interactions are low-power sensitivity results. The clone interaction is excluded because the count model is numerically unstable.

{chr(10).join(agent_lines)}

## Contradictory cases

Quartile-opposite cases are important evidence against a simple deterministic compounding rule:

{chr(10).join(contra_lines)}

The full composite list is `analysis/contradictory_cases.tsv`; complexity-specific opposite cases are `analysis/contradictory_cases_complexity.tsv`.

## Sensitivity and persistence

Quasi-Poisson sensitivity ranges cover exposure per commit as well as per KLOC, wave-specific subsets, adopter/control subsets, no-missingness rows, removal of the largest size decile, and removal of the top 5% baseline stock. Independent OLS models of log event rate are shown because some quasi-Poisson clone and composite subsets are numerically unstable.

- complexity quasi-Poisson range: {sens_text("complexity")};
- SATD quasi-Poisson range: {sens_text("satd")};
- clone quasi-Poisson range is not meaningful without exclusions because several variants diverge; stable control-only and top-stock-trimmed variants are around 1.8–2.2;
- combined endpoint quasi-Poisson range: {sens_text("total")}, except the adopter-only quasi-Poisson fit is numerically unstable.

{ols_table}

Baseline stock is highly persistent. This explains why first-difference estimates have little identifying variation: within-repository stock deviations are small relative to between-repository differences.

{persistence_table}

Rare-event lagged occurrence models:

{lagged_binary_table}

## Threats and alternative explanations

1. **Persistence is not compounding.** Projects with stable high-churn or low-review processes can have high stock and high future drift without debt causing drift. Lagged and within-repo analyses reduce but do not eliminate this.
2. **Size and activity.** Added KLOC is the exposure, but large projects also have different review, ownership, generated-code and dependency structure. Models control log size and commit intensity; sensitivity to very large repositories remains necessary.
3. **Sampling noise.** Outcomes come from a weighted sample of at most ten commits per repo-week. Low-activity windows have noisy rates despite minimum activity eligibility.
4. **Measurement coverage.** Unresolved includes are controlled, but preprocessor-only measurement does not see semantic coupling.
5. **Adoption alignment.** Wave 1 begins at archcheck adoption for adopters. Adoption can change workflow or attention to architecture. Role and wave indicators are included; causal interpretation remains unwarranted.
6. **Filtering.** Vendor/generated filtering is shared and validated, but license-banner overexclusion is real. Test architecture is outside scope.
7. **Debt types are not interchangeable.** Complexity, SATD, structural violations, coupling pressure and clones have different incidence, sparsity and detector noise. The combined endpoint is a secondary summary, not a replacement for type-specific results.

## Reproduction

From the repository root:

```bash
python3 experiments/debt_compounding/build_wave_panel.py
python3 experiments/debt_compounding/scan_snapshots.py --workers 4 --out experiments/debt_compounding/snapshot_rows.jsonl
python3 experiments/debt_compounding/analyze_debt_compounding.py
(cd experiments/debt_compounding && python3 sensitivity_analysis.py && python3 net_stock_analysis.py)
python3 experiments/debt_compounding/make_report.py
```

For memory safety the scan was run inside a systemd user scope with `MemoryMax=8G`, no swap inside the scope, `nice`, `ionice`, per-archcheck address-space cap 3 GB, and duplication skipped above 1,000 authored files. The scan is resumable at `(slug,wave)` granularity. Inputs not committed to git are the November rerun files under `experiments/rerun_2026-11/`; the corpus itself is not required because snapshots are fetched by SHA from GitHub.
"""
    report = report.replace("{structural_quartile_text()}", structural_quartile_text())
    report = report.replace("{net_stock_section}", net_stock_section)
    report = report.replace("{dose_table(ds)}", dose_table(ds))
    report = report.replace("{lag_table(lagged)}", lag_table(lagged))
    report = report.replace("{within_table(within)}", within_table(within))
    report = report.replace("{json.dumps(gn, indent=2)}", json.dumps(gn, indent=2))
    report = report.replace("{chr(10).join(agent_lines)}", chr(10).join(agent_lines))
    report = report.replace("{chr(10).join(contra_lines)}", chr(10).join(contra_lines))
    report = report.replace("{ols_table}", ols_table)
    report = report.replace("{persistence_table}", persistence_table)
    report = report.replace("{lagged_binary_table}", lagged_binary_table)
    report = report.replace("{sens_text(\"complexity\")}", sens_text("complexity"))
    report = report.replace("{sens_text(\"satd\")}", sens_text("satd"))
    report = report.replace("{sens_text(\"total\")}", sens_text("total"))

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        f.write(report)
    print(args.out)


if __name__ == "__main__":
    main()
