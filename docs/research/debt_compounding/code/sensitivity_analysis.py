#!/usr/bin/env python3
"""Sensitivity variants for the debt-compounding models."""
import copy
import json
import os

import numpy as np

import analyze_debt_compounding as base

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "analysis", "sensitivity_models.json")


def finite_size(row):
    return row.get("size_kloc", 0) == row.get("size_kloc", 0)


def run():
    rows = base.build_rows(os.path.join(HERE, "wave_panel.tsv"), os.path.join(HERE, "snapshot_rows.jsonl"))
    outcomes = ["complexity", "satd", "clone", "total"]
    results = []

    def add(label, outcome, subset, per_commit=False):
        rr = copy.deepcopy(subset)
        if per_commit:
            for r in rr:
                r["exposure_kloc"] = max(r["commits_w"], 1e-9)
        m = base.continuous_model(rr, outcome)
        if m and "adjusted" in m:
            a = m["adjusted"]
            results.append({"variant": label, "outcome": outcome, "n": m["n"], "repos": m["repos"],
                            "irr_iqr": a["irr_iqr"], "lo": a["lo"], "hi": a["hi"],
                            "beta": a["beta"], "se": a["se"], "dispersion": a["dispersion"], "stable": a.get("stable")})

    for outcome in outcomes:
        add("base", outcome, rows)
        add("per_commit_exposure", outcome, rows, per_commit=True)
        add("wave0_only", outcome, [r for r in rows if r["wave_i"] == 0])
        add("wave1_only", outcome, [r for r in rows if r["wave_i"] == 1])
        add("control_only", outcome, [r for r in rows if r["role"] == "control"])
        add("adopter_only", outcome, [r for r in rows if r["role"] == "adopter"])
        add("no_missingness", outcome, [r for r in rows if r["missing_frac"] == 0])
        sizes = sorted(r["size_kloc"] for r in rows if finite_size(r))
        size_cut = sizes[int(0.9 * (len(sizes) - 1))]
        add("drop_size_top10", outcome, [r for r in rows if r["size_kloc"] <= size_cut])
        stocks = sorted(base.stock_for_outcome(r, outcome) for r in rows
                        if base.stock_for_outcome(r, outcome) == base.stock_for_outcome(r, outcome))
        if stocks:
            stock_cut = stocks[int(0.95 * (len(stocks) - 1))]
            add("drop_stock_top5", outcome, [r for r in rows
                                             if not (base.stock_for_outcome(r, outcome) == base.stock_for_outcome(r, outcome))
                                             or base.stock_for_outcome(r, outcome) <= stock_cut])

    ols_results = []

    def add_ols(label, outcome, subset, per_commit=False):
        rr = base.analysis_subset(copy.deepcopy(subset), outcome)
        if len(rr) < 30:
            return
        if per_commit:
            for r in rr:
                r["exposure_kloc"] = max(r["commits_w"], 1e-9)
                r["rate"] = r["y_count"] / r["exposure_kloc"]
        xvals = [r["x_transformed"] for r in rr]
        X, xz = base.design_matrix(rr, xvals, controlled=True)
        y = np.log((np.asarray([r["y_count"] for r in rr]) + 0.5) / np.asarray([r["exposure_kloc"] for r in rr]))
        beta, se, _ = base.ols_fit(X, y, [r["slug"] for r in rr])
        q25, q75 = np.percentile(xz[np.isfinite(xz)], [25, 75])
        scale = q75 - q25
        ols_results.append({"variant": label, "outcome": outcome, "n": len(rr),
                            "irr_iqr": float(np.exp(beta[1] * scale)),
                            "lo": float(np.exp((beta[1] - 1.96 * se[1]) * scale)),
                            "hi": float(np.exp((beta[1] + 1.96 * se[1]) * scale)),
                            "beta": float(beta[1]), "se": float(se[1])})

    for outcome in outcomes:
        add_ols("base", outcome, rows)
        add_ols("per_commit_exposure", outcome, rows, per_commit=True)
        add_ols("wave0_only", outcome, [r for r in rows if r["wave_i"] == 0])
        add_ols("wave1_only", outcome, [r for r in rows if r["wave_i"] == 1])
        add_ols("control_only", outcome, [r for r in rows if r["role"] == "control"])
        add_ols("adopter_only", outcome, [r for r in rows if r["role"] == "adopter"])
        add_ols("drop_size_top10", outcome, [r for r in rows if r["size_kloc"] <= size_cut])
        if stocks:
            add_ols("drop_stock_top5", outcome, [r for r in rows
                                                 if not (base.stock_for_outcome(r, outcome) == base.stock_for_outcome(r, outcome))
                                                 or base.stock_for_outcome(r, outcome) <= stock_cut])
    with open(os.path.join(HERE, "analysis", "sensitivity_ols.json"), "w") as f:
        json.dump(ols_results, f, indent=2)

    with open(OUT, "w") as f:
        json.dump(results, f, indent=2)
    print(OUT)
    for r in results:
        def rr(x): return None if x is None else round(x, 2)
        print(r["variant"], r["outcome"], rr(r["irr_iqr"]), rr(r["lo"]), rr(r["hi"]), "n", r["n"], "stable", r.get("stable"))


if __name__ == "__main__":
    run()
