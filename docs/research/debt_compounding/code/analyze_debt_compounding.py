#!/usr/bin/env python3
"""Analyze whether measured architectural-debt stock predicts subsequent drift."""
import argparse
import csv
import json
import math
import os
from collections import defaultdict

import numpy as np

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
RERUN = os.path.join(os.path.dirname(os.path.dirname(HERE)), "experiments", "rerun_2026-11")


def fnum(x, default=np.nan):
    try:
        if x in (None, ""):
            return default
        return float(x)
    except (TypeError, ValueError):
        return default


def safe_log(x):
    return math.log(max(float(x), 1e-9))


def zscore(values):
    arr = np.asarray(values, dtype=float)
    good = np.isfinite(arr)
    out = np.full_like(arr, np.nan, dtype=float)
    if good.sum() >= 2:
        sd = arr[good].std()
        if sd > 0:
            out[good] = (arr[good] - arr[good].mean()) / sd
    return out


def mean_finite(rows):
    vals = [x for x in rows if np.isfinite(x)]
    return float(np.mean(vals)) if vals else np.nan


def percentile_ci(values, alpha=0.05):
    vals = np.asarray([x for x in values if np.isfinite(x)], dtype=float)
    if len(vals) == 0:
        return np.nan, np.nan
    return tuple(np.percentile(vals, [100 * alpha / 2, 100 * (1 - alpha / 2)]))


def ols_fit(X, y, clusters=None):
    X = np.asarray(X, float)
    y = np.asarray(y, float)
    xtwx_inv = np.linalg.pinv(X.T @ X)
    beta = xtwx_inv @ X.T @ y
    resid = y - X @ beta
    if clusters is None:
        s2 = float(resid @ resid) / max(len(y) - X.shape[1], 1)
        cov = xtwx_inv * s2
    else:
        clusters = np.asarray(clusters)
        meat = np.zeros((X.shape[1], X.shape[1]))
        for c in sorted(set(clusters)):
            idx = clusters == c
            sc = X[idx].T @ resid[idx]
            meat += np.outer(sc, sc)
        cov = xtwx_inv @ meat @ xtwx_inv
        ncl = len(set(clusters))
        if len(y) > X.shape[1] and ncl > 1:
            cov *= (ncl / (ncl - 1)) * ((len(y) - 1) / max(len(y) - X.shape[1], 1))
    se = np.sqrt(np.maximum(np.diag(cov), 0))
    return beta, se, resid


def poisson_fit(X, y, offset, clusters, max_iter=60):
    X = np.asarray(X, float)
    y = np.asarray(y, float)
    offset = np.asarray(offset, float)
    beta = np.zeros(X.shape[1])
    for _ in range(max_iter):
        linear = X @ beta
        mu = np.exp(np.clip(linear + offset, -30, 30))
        z = linear + (y - mu) / np.maximum(mu, 1e-12)
        xtwx = X.T @ (X * mu[:, None])
        rhs = X.T @ (mu * z)
        try:
            new_beta = np.linalg.solve(xtwx, rhs)
        except np.linalg.LinAlgError:
            new_beta = np.linalg.pinv(xtwx) @ rhs
        if np.max(np.abs(new_beta - beta)) < 1e-7:
            beta = new_beta
            break
        beta = new_beta
    mu = np.exp(np.clip(X @ beta + offset, -30, 30))
    xtwx = X.T @ (X * mu[:, None])
    bread = np.linalg.pinv(xtwx)
    clusters = np.asarray(clusters)
    meat = np.zeros_like(bread)
    for c in sorted(set(clusters)):
        idx = clusters == c
        score = X[idx].T @ (y[idx] - mu[idx])
        meat += np.outer(score, score)
    cov = bread @ meat @ bread
    ncl = len(set(clusters))
    if len(y) > X.shape[1] and ncl > 1:
        cov *= (ncl / (ncl - 1)) * ((len(y) - 1) / max(len(y) - X.shape[1], 1))
    se = np.sqrt(np.maximum(np.diag(cov), 0))
    pearson = float(np.sum(((y - mu) ** 2) / np.maximum(mu, 1e-12)) / max(len(y) - X.shape[1], 1))
    return beta, se, pearson, mu


def load_snapshot_rows(path):
    rows = {}
    if not os.path.exists(path):
        return rows
    with open(path) as f:
        for line in f:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = (row.get("slug"), int(row.get("wave", -1)))
            rows[key] = row
    return rows


def stock_features(row):
    loc = max(fnum(row.get("authored_loc")), 1.0)
    files = max(fnum(row.get("authored_files")), 1.0)
    kloc = loc / 1000.0
    graph_nodes = max(fnum(row.get("graph_nodes")), 1.0)
    edge_density = fnum(row.get("graph_edges")) / graph_nodes if np.isfinite(fnum(row.get("graph_edges"))) else np.nan
    clone_lines = fnum(row.get("dup_clone_lines"))
    clone_share = clone_lines / loc if np.isfinite(clone_lines) else np.nan
    return {
        "size_kloc": kloc,
        "cx_stock": fnum(row.get("stock_FUNC.COGNITIVE_COMPLEXITY")) / kloc,
        "satd_stock": fnum(row.get("satd_count")) / kloc,
        "include_stock": (fnum(row.get("stock_SF.7"), 0) + fnum(row.get("stock_SF.8"), 0)) / kloc,
        "unresolved_stock": fnum(row.get("stock_UNRESOLVED_LOCAL_INCLUDE")) / kloc,
        "chain_stock": fnum(row.get("stock_Lakos.ChainLength")) / files * 1000.0,
        "god_stock": fnum(row.get("stock_Lakos.GodHeader")) / files * 1000.0,
        "cycle_stock": fnum(row.get("stock_SF.9")) / files * 1000.0,
        "edge_density": edge_density,
        "clone_share": clone_share,
        "clone_pairs_stock": fnum(row.get("dup_pairs")) / kloc if np.isfinite(fnum(row.get("dup_pairs"))) else np.nan,
    }


def outcome_counts(panel):
    structural = fnum(panel["n_new_god_headers"]) + fnum(panel["n_grown_cycles"])
    cross_area = fnum(panel["n_new_cross_area"])
    api = fnum(panel["n_bool_field"]) + fnum(panel["n_flag_arg"])
    return {
        "complexity": fnum(panel["n_complexity"]),
        "clone": fnum(panel["n_newclone"]),
        "satd": fnum(panel["n_satd"]),
        "structural": structural,
        "cross_area": cross_area,
        "api": api,
        "edges": fnum(panel["n_added_edges"]),
        # The combined endpoint excludes clones and API-shape advisories. Clone events are
        # numerous and measured by a different detector path; bool/flag signals are local
        # API-design findings rather than architectural debt in the sense studied here.
        "total": fnum(panel["n_complexity"]) + fnum(panel["n_satd"]) + structural,
    }


def build_rows(wave_panel_path, snapshot_path):
    snap = load_snapshot_rows(snapshot_path)
    rows = []
    with open(wave_panel_path) as f:
        for panel in csv.DictReader(f, delimiter="\t"):
            key = (panel["slug"], int(panel["wave"]))
            s = snap.get(key)
            if not s:
                continue
            primary_ok = fnum(s.get("authored_loc")) > 0 and np.isfinite(fnum(s.get("graph_edges")))
            if not primary_ok:
                continue
            row = dict(panel)
            row.update({f"snap_{k}": v for k, v in s.items() if isinstance(v, (int, float, str))})
            row.update(stock_features(s))
            row.update({f"out_{k}": v for k, v in outcome_counts(panel).items()})
            row["exposure_kloc"] = max(fnum(panel["kloc"]), 1e-9)
            row["commits_w"] = fnum(panel["commits"])
            row["agent_share"] = fnum(panel["agent_commits"]) / max(row["commits_w"], 1.0)
            row["wave_i"] = int(panel["wave"])
            row["adopter"] = 1 if panel["role"] == "adopter" else 0
            row["memcap_frac"] = fnum(panel.get("memcap_frac"))
            row["missing_frac"] = fnum(panel.get("missing_frac"))
            row["baseline_year"] = (int(panel["baseline_ts"]) - 1704067200) / 31557600.0
            rows.append(row)
    add_scores(rows)
    return rows


def add_scores(rows):
    # Composite indices use clipped z-components. Without clipping, one extreme component
    # (for example thousands of SF.8 findings in a project with no resolved internal edges)
    # can dominate an allegedly type-balanced debt score.
    chain_z = np.clip(zscore([np.log1p(r["chain_stock"]) for r in rows]), -2, 2)
    god_z = np.clip(zscore([np.log1p(r["god_stock"]) for r in rows]), -2, 2)
    cycle_z = np.clip(zscore([np.log1p(r["cycle_stock"]) for r in rows]), -2, 2)
    edge_z = np.clip(zscore([np.log1p(r["edge_density"]) for r in rows]), -2, 2)
    for i, r in enumerate(rows):
        r["structural_stock"] = mean_finite([chain_z[i], god_z[i], cycle_z[i], edge_z[i]])
    cx_z = np.clip(zscore([np.log1p(r["cx_stock"]) for r in rows]), -2, 2)
    inc_z = np.clip(zscore([np.log1p(r["include_stock"]) for r in rows]), -2, 2)
    satd_z = np.clip(zscore([np.log1p(r["satd_stock"]) for r in rows]), -2, 2)
    struct_z = np.clip(zscore([r["structural_stock"] for r in rows]), -2, 2)
    clone_z = np.clip(zscore([np.log1p(r["clone_share"]) if np.isfinite(r["clone_share"]) else np.nan for r in rows]), -2, 2)
    for i, r in enumerate(rows):
        r["overall_stock_no_clone"] = mean_finite([cx_z[i], inc_z[i], satd_z[i], struct_z[i]])
        r["overall_stock"] = mean_finite([cx_z[i], inc_z[i], satd_z[i], struct_z[i], clone_z[i]])


def stock_for_outcome(row, outcome):
    return {
        "complexity": row["cx_stock"],
        "satd": row["satd_stock"],
        "clone": row["clone_share"],
        "structural": row["structural_stock"],
        "cross_area": row["edge_density"],
        "api": row["overall_stock_no_clone"],
        "edges": row["edge_density"],
        "total": row["overall_stock_no_clone"],
    }[outcome]


def transform_stock(x):
    return np.log1p(x) if np.isfinite(x) else np.nan


def design_matrix(rows, xvals, controlled=True):
    x = zscore(xvals)
    X = []
    for i, r in enumerate(rows):
        vals = [1.0, x[i], float(r["wave_i"])]
        if controlled:
            vals += [
                float(r["adopter"]),
                math.log1p(r["size_kloc"]),
                math.log1p(r["commits_w"] / max(r["exposure_kloc"], 1e-9)),
                r["agent_share"],
                r["memcap_frac"],
                math.log1p(r["unresolved_stock"]),
                r["baseline_year"],
            ]
        X.append(vals)
    return np.asarray(X), x


def analysis_subset(rows, outcome):
    out = []
    for r in rows:
        stock = stock_for_outcome(r, outcome)
        if np.isfinite(stock) and r["exposure_kloc"] > 0 and np.isfinite(r[f"out_{outcome}"]):
            rr = dict(r)
            rr["x_stock"] = stock
            # Type-specific stock densities are non-negative and heavily skewed, so use
            # log1p. Composite structural/overall scores are already z-scored contrasts;
            # applying log1p to them would discard negative values and distort order.
            rr["x_transformed"] = stock if outcome in {"structural", "api", "total"} else transform_stock(stock)
            rr["y_count"] = r[f"out_{outcome}"]
            rr["rate"] = rr["y_count"] / rr["exposure_kloc"]
            out.append(rr)
    return out


def continuous_model(rows, outcome):
    rows = analysis_subset(rows, outcome)
    if len(rows) < 30:
        return None
    xvals = [r["x_transformed"] for r in rows]
    y = np.asarray([r["y_count"] for r in rows])
    offset = np.asarray([math.log(r["exposure_kloc"]) for r in rows])
    clusters = [r["slug"] for r in rows]
    result = {"outcome": outcome, "n": len(rows), "repos": len(set(clusters))}
    for label, controlled in (("crude", False), ("adjusted", True)):
        X, xz = design_matrix(rows, xvals, controlled)
        beta, se, disp, mu = poisson_fit(X, y, offset, clusters)
        good = np.isfinite(xz)
        q25, q75 = np.percentile(np.asarray(xz)[good], [25, 75])
        try:
            irr = math.exp(beta[1] * (q75 - q25))
            lo = math.exp((beta[1] - 1.96 * se[1]) * (q75 - q25))
            hi = math.exp((beta[1] + 1.96 * se[1]) * (q75 - q25))
        except OverflowError:
            irr = lo = hi = None
        stable = bool(np.isfinite(beta[1]) and np.isfinite(se[1]) and se[1] > 1e-8
                      and abs(beta[1]) < 5 and disp < 1e5 and irr is not None)
        result[label] = {"beta": beta[1], "se": se[1], "irr_iqr": irr, "lo": lo, "hi": hi,
                         "dispersion": disp, "stable": stable}
    return result


def agent_interaction_model(rows, outcome):
    """Ecological interaction check: does the stock slope differ in windows with any agent-attributed commits?

    This is not commit-level attribution of violations. It is included only as a low-power
    sensitivity check because the outcome table has event counts but not AI-attributed event counts.
    """
    rows = analysis_subset(rows, outcome)
    rows = [r for r in rows if r["commits_w"] > 0]
    n_agent = sum(1 for r in rows if r["agent_share"] > 0)
    if len(rows) < 40 or n_agent < 12:
        return {"outcome": outcome, "n": len(rows), "agent_windows": n_agent, "status": "underpowered"}
    xvals = [r["x_transformed"] for r in rows]
    xz = zscore(xvals)
    X = []
    for i, r in enumerate(rows):
        agent = 1.0 if r["agent_share"] > 0 else 0.0
        X.append([1.0, xz[i], agent, xz[i] * agent, float(r["wave_i"]), float(r["adopter"]),
                  math.log1p(r["size_kloc"]), math.log1p(r["commits_w"] / max(r["exposure_kloc"], 1e-9)),
                  r["memcap_frac"], math.log1p(r["unresolved_stock"]), r["baseline_year"]])
    y = np.asarray([r["y_count"] for r in rows])
    off = np.asarray([math.log(r["exposure_kloc"]) for r in rows])
    beta, se, disp, _ = poisson_fit(np.asarray(X), y, off, [r["slug"] for r in rows])
    stable = bool(np.isfinite(se[3]) and se[3] < 2 and disp < 1e5)
    return {"outcome": outcome, "n": len(rows), "agent_windows": n_agent, "interaction_beta": float(beta[3]),
            "interaction_se": float(se[3]), "interaction_irr": float(math.exp(beta[3])),
            "lo": float(math.exp(beta[3] - 1.96 * se[3])), "hi": float(math.exp(beta[3] + 1.96 * se[3])),
            "dispersion": disp, "status": "estimated" if stable else "numerically_unstable"}


def quantile_model(rows, outcome, bins=4):
    rows = analysis_subset(rows, outcome)
    if len(rows) < 40:
        return [], []
    x = np.asarray([r["x_transformed"] for r in rows])
    finite = np.isfinite(x)
    qs = np.unique(np.percentile(x[finite], np.linspace(0, 100, bins + 1)))
    if len(qs) < 3:
        return [], []
    assignments = np.searchsorted(qs[1:-1], x, side="right")
    y = np.asarray([r["y_count"] for r in rows])
    off = np.asarray([math.log(r["exposure_kloc"]) for r in rows])
    X = []
    for i, r in enumerate(rows):
        vals = [1.0]
        vals += [1.0 if assignments[i] == b else 0.0 for b in range(1, len(qs) - 1)]
        vals += [float(r["wave_i"]), float(r["adopter"]), math.log1p(r["size_kloc"]),
                 math.log1p(r["commits_w"] / max(r["exposure_kloc"], 1e-9)), r["agent_share"],
                 r["memcap_frac"], math.log1p(r["unresolved_stock"]), r["baseline_year"]]
        X.append(vals)
    beta, se, disp, _ = poisson_fit(np.asarray(X), y, off, [r["slug"] for r in rows])
    table = []
    for b in range(len(qs) - 1):
        idx = assignments == b
        raw_rate = y[idx].sum() / max(sum(r["exposure_kloc"] for j, r in enumerate(rows) if assignments[j] == b), 1e-9)
        coef = beta[1 + (b - 1)] if b else 0.0
        secoef = se[1 + (b - 1)] if b else 0.0
        table.append({
            "bin": b + 1, "n": int(idx.sum()), "x_mid": float((qs[b] + qs[b + 1]) / 2),
            "raw_rate": float(raw_rate), "irr": math.exp(coef),
            "lo": math.exp(coef - 1.96 * secoef), "hi": math.exp(coef + 1.96 * secoef),
        })
    return table, qs.tolist()


def logistic_fit(X, y, clusters, max_iter=80):
    X=np.asarray(X,float); y=np.asarray(y,float)
    beta=np.zeros(X.shape[1])
    for _ in range(max_iter):
        p=1/(1+np.exp(-np.clip(X@beta,-30,30)))
        w=np.maximum(p*(1-p),1e-9)
        xtwx=X.T@(X*w[:,None])
        score=X.T@(y-p)
        step=np.linalg.pinv(xtwx)@score
        beta+=step
        if np.max(np.abs(step))<1e-7: break
    p=1/(1+np.exp(-np.clip(X@beta,-30,30)))
    w=np.maximum(p*(1-p),1e-9)
    bread=np.linalg.pinv(X.T@(X*w[:,None]))
    clusters=np.asarray(clusters); meat=np.zeros_like(bread)
    for c in sorted(set(clusters)):
        idx=clusters==c; sc=X[idx].T@(y[idx]-p[idx]); meat+=np.outer(sc,sc)
    cov=bread@meat@bread
    ncl=len(set(clusters))
    if len(y)>X.shape[1] and ncl>1: cov*=(ncl/(ncl-1))*((len(y)-1)/max(len(y)-X.shape[1],1))
    return beta,np.sqrt(np.maximum(np.diag(cov),0))


def binary_model(rows,outcome):
    rows=analysis_subset(rows,outcome)
    if len(rows)<40: return None
    y=np.asarray([1.0 if r["y_count"]>0 else 0.0 for r in rows])
    if y.mean() in (0.0,1.0): return None
    xz=zscore([r["x_transformed"] for r in rows])
    X=[]
    for i,r in enumerate(rows):
        X.append([1.0,xz[i],float(r["wave_i"]),float(r["adopter"]),math.log1p(r["size_kloc"]),
                  math.log1p(r["commits_w"]/max(r["exposure_kloc"],1e-9)),r["agent_share"],r["memcap_frac"],
                  math.log1p(r["unresolved_stock"]),r["baseline_year"]])
    beta,se=logistic_fit(np.asarray(X),y,[r["slug"] for r in rows])
    q25,q75=np.percentile(xz[np.isfinite(xz)],[25,75]); scale=q75-q25
    return {"outcome":outcome,"n":len(rows),"events_positive":int(y.sum()),"event_rate":float(y.mean()),
            "or_iqr":float(math.exp(beta[1]*scale)),"lo":float(math.exp((beta[1]-1.96*se[1])*scale)),
            "hi":float(math.exp((beta[1]+1.96*se[1])*scale)),"beta":float(beta[1]),"se":float(se[1])}


def lagged_model(rows, outcome):
    """Wave-0 stock predicts the later wave-1 outcome, controlling wave-0 drift.

    This weakens simple simultaneity: the predictor window ends ten weeks before the
    wave-1 outcome begins. It remains observational because project process and size can
    change over the same interval.
    """
    byrepo = defaultdict(dict)
    for r in analysis_subset(rows, outcome):
        byrepo[r["slug"]][r["wave_i"]] = r
    use = []
    for slug, rr in byrepo.items():
        if 0 in rr and 1 in rr:
            a, b = rr[0], rr[1]
            rec = dict(b)
            rec["x_stock"] = a["x_stock"]
            rec["x_transformed"] = a["x_transformed"]
            rec["prior_rate"] = (a["y_count"] + 0.5) / a["exposure_kloc"]
            rec["prior_size_kloc"] = a["size_kloc"]
            use.append(rec)
    if len(use) < 25:
        return None
    xz = zscore([r["x_transformed"] for r in use])
    X = []
    for i, r in enumerate(use):
        X.append([1.0, xz[i], math.log1p(r["prior_rate"]), float(r["adopter"]),
                  math.log1p(r["size_kloc"]), math.log1p(r["commits_w"] / max(r["exposure_kloc"], 1e-9)),
                  r["agent_share"], r["memcap_frac"], r["baseline_year"]])
    y = np.asarray([r["y_count"] for r in use])
    off = np.asarray([math.log(r["exposure_kloc"]) for r in use])
    beta, se, disp, _ = poisson_fit(np.asarray(X), y, off, [r["slug"] for r in use])
    q25, q75 = np.percentile(xz[np.isfinite(xz)], [25, 75])
    scale = q75 - q25
    return {"outcome": outcome, "n_repos": len(use), "beta": float(beta[1]), "se": float(se[1]),
            "irr_iqr": float(math.exp(beta[1] * scale)), "lo": float(math.exp((beta[1] - 1.96 * se[1]) * scale)),
            "hi": float(math.exp((beta[1] + 1.96 * se[1]) * scale)), "dispersion": disp}



def lagged_binary_model(rows,outcome):
    byrepo=defaultdict(dict)
    for r in analysis_subset(rows,outcome): byrepo[r["slug"]][r["wave_i"]]=r
    use=[]
    for slug,rr in byrepo.items():
        if 0 in rr and 1 in rr:
            a,b=rr[0],rr[1]; rec=dict(b); rec["x_transformed"]=a["x_transformed"]
            rec["prior_rate"]=(a["y_count"]+0.5)/a["exposure_kloc"]; use.append(rec)
    if len(use)<40: return None
    y=np.asarray([1.0 if r["y_count"]>0 else 0.0 for r in use])
    if y.mean() in (0.0,1.0): return None
    xz=zscore([r["x_transformed"] for r in use])
    X=[]
    for i,r in enumerate(use):
        X.append([1.0,xz[i],math.log1p(r["prior_rate"]),float(r["adopter"]),math.log1p(r["size_kloc"]),
                  math.log1p(r["commits_w"]/max(r["exposure_kloc"],1e-9)),r["agent_share"],r["memcap_frac"],
                  math.log1p(r["unresolved_stock"]),r["baseline_year"]])
    beta,se=logistic_fit(np.asarray(X),y,[r["slug"] for r in use])
    q25,q75=np.percentile(xz[np.isfinite(xz)],[25,75]); scale=q75-q25
    return {"outcome":outcome,"n_repos":len(use),"events_positive":int(y.sum()),"event_rate":float(y.mean()),
            "or_iqr":float(math.exp(beta[1]*scale)),"lo":float(math.exp((beta[1]-1.96*se[1])*scale)),
            "hi":float(math.exp((beta[1]+1.96*se[1])*scale)),"beta":float(beta[1]),"se":float(se[1])}

def within_repo(rows, outcome, boot=1200, seed=20261212):
    byrepo = defaultdict(list)
    for r in analysis_subset(rows, outcome):
        byrepo[r["slug"]].append(r)
    pairs = []
    for slug, rr in byrepo.items():
        if len(rr) != 2:
            continue
        rr.sort(key=lambda x: x["wave_i"])
        a, b = rr
        dy = math.log((b["y_count"] + 0.5) / b["exposure_kloc"]) - math.log((a["y_count"] + 0.5) / a["exposure_kloc"])
        dx = b["x_transformed"] - a["x_transformed"]
        dsize = math.log1p(b["size_kloc"]) - math.log1p(a["size_kloc"])
        dact = math.log1p(b["commits_w"] / b["exposure_kloc"]) - math.log1p(a["commits_w"] / a["exposure_kloc"])
        pairs.append((dx, dy, dsize, dact))
    if len(pairs) < 20:
        return None
    X = np.asarray([[p[0], p[2], p[3]] for p in pairs])
    y = np.asarray([p[1] for p in pairs])
    beta, se, _ = ols_fit(np.column_stack([np.ones(len(y)), X]), y)
    rng = np.random.default_rng(seed)
    boots = []
    n = len(y)
    for _ in range(boot):
        idx = rng.integers(0, n, n)
        try:
            bb, _, _ = ols_fit(np.column_stack([np.ones(n), X[idx]]), y[idx])
            boots.append(bb[1])
        except np.linalg.LinAlgError:
            pass
    lo, hi = percentile_ci(boots)
    return {"outcome": outcome, "n_pairs": len(pairs), "slope": float(beta[1]), "boot_lo": lo, "boot_hi": hi,
            "mean_abs_dx": float(np.mean(np.abs(X[:, 0]))), "frac_positive_dx": float(np.mean(X[:, 0] > 0))}



def persistence_summary(rows):
    out=[]
    for outcome in ["complexity","satd","clone","structural","total"]:
        rr=analysis_subset(rows,outcome)
        by=defaultdict(dict)
        for r in rr: by[r["slug"]][r["wave_i"]]=r["x_transformed"]
        pairs=[(d[0],d[1]) for d in by.values() if 0 in d and 1 in d]
        if len(pairs)<10: continue
        a=np.asarray([p[0] for p in pairs]); b=np.asarray([p[1] for p in pairs])
        means=(a+b)/2; dev=a-means; diffs=b-a
        corr=float(np.corrcoef(a,b)[0,1]) if a.std()>0 and b.std()>0 else np.nan
        out.append({"outcome":outcome,"pairs":len(pairs),"between_sd":float(means.std()),
                    "within_dev_sd":float(dev.std()),"median_abs_diff":float(np.median(np.abs(diffs))),
                    "corr_w0_w1":corr})
    return out

def interbaseline_growth(rows):
    panel_path = os.path.join(RERUN, "estimates", "panel.tsv")
    use = {r["slug"] for r in rows}
    agg = defaultdict(lambda: defaultdict(float))
    with open(panel_path) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            slug = r["repo"].rsplit("/", 1)[-1]
            if slug not in use:
                continue
            k = int(r["k"])
            if -10 <= k <= -1:
                for name, col in (("complexity", "n_complexity_w"), ("clone", "n_newclone_w"), ("satd", "n_satd_w")):
                    agg[slug][name] += fnum(r[col], 0)
                agg[slug]["structural"] += fnum(r["n_new_cross_area_w"], 0) + fnum(r["n_new_god_headers_w"], 0) + fnum(r["n_grown_cycles_w"], 0)
                agg[slug]["kloc"] += fnum(r["kloc_w"], 0)
    byrepo = defaultdict(dict)
    for r in rows:
        byrepo[r["slug"]][r["wave_i"]] = r
    out = []
    for slug, rr in byrepo.items():
        if 0 not in rr or 1 not in rr:
            continue
        rec = {"slug": slug, "gross_complexity": agg[slug]["complexity"], "gross_clone": agg[slug]["clone"],
               "gross_satd": agg[slug]["satd"], "gross_structural": agg[slug]["structural"],
               "interval_kloc": agg[slug]["kloc"]}
        a, b = rr[0], rr[1]
        rec["net_complexity"] = (b["cx_stock"] * b["size_kloc"]) - (a["cx_stock"] * a["size_kloc"])
        rec["net_satd"] = (b["satd_stock"] * b["size_kloc"]) - (a["satd_stock"] * a["size_kloc"])
        rec["net_clone_lines"] = np.nan
        if np.isfinite(a["clone_share"]) and np.isfinite(b["clone_share"]):
            rec["net_clone_lines"] = b["clone_share"] * b["size_kloc"] * 1000 - a["clone_share"] * a["size_kloc"] * 1000
        out.append(rec)
    return out


def write_tsv(path, rows):
    if not rows:
        return
    keys = list(rows[0].keys())
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, keys, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def plot_quantiles(all_q, outdir):
    for outcome, table in all_q.items():
        if not table:
            continue
        x = [r["bin"] for r in table]
        irr = [r["irr"] for r in table]
        lo = [r["lo"] for r in table]
        hi = [r["hi"] for r in table]
        plt.figure(figsize=(6, 4))
        plt.errorbar(x, irr, yerr=[np.array(irr) - np.array(lo), np.array(hi) - np.array(irr)], marker="o", capsize=3)
        plt.axhline(1.0, color="gray", linewidth=1)
        plt.yscale("log")
        plt.xlabel("baseline stock quartile")
        plt.ylabel("adjusted future drift rate ratio")
        plt.title(f"{outcome}: dose-response")
        plt.tight_layout()
        plt.savefig(os.path.join(outdir, f"dose_{outcome}.png"), dpi=160)
        plt.close()


def plot_scatter(rows, outdir):
    specs = [("complexity", "cx_stock"), ("satd", "satd_stock"), ("clone", "clone_share"), ("structural", "structural_stock")]
    fig, axes = plt.subplots(2, 2, figsize=(11, 8))
    for ax, (outcome, stock_key) in zip(axes.flat, specs):
        xs, ys, colors = [], [], []
        for r in analysis_subset(rows, outcome):
            xs.append(r["x_stock"])
            ys.append(r["rate"])
            colors.append("#c23b22" if r["wave_i"] else "#1f77b4")
        if not xs:
            continue
        if outcome == "structural":
            xplot = np.asarray(xs)
            xlabel = "baseline structural stock score (z)"
        else:
            xplot = np.log1p(xs)
            xlabel = "log1p baseline stock density"
        ax.scatter(xplot, np.log1p(ys), c=colors, s=16, alpha=0.55, linewidths=0)
        ax.set_xlabel(xlabel)
        ax.set_ylabel("log1p future events / added KLOC")
        ax.set_title(outcome)
    axes.flat[0].legend(handles=[
        plt.Line2D([], [], marker="o", color="w", markerfacecolor="#1f77b4", label="wave 0"),
        plt.Line2D([], [], marker="o", color="w", markerfacecolor="#c23b22", label="wave 1")], loc="best")
    fig.tight_layout()
    fig.savefig(os.path.join(outdir, "stock_vs_future_scatter.png"), dpi=170)
    plt.close(fig)


def contradiction_cases(rows, outcome="total", n=30):
    rr = analysis_subset(rows, outcome)
    if not rr:
        return []
    xs = np.asarray([r["x_transformed"] for r in rr])
    ys = np.asarray([math.log1p(r["rate"]) for r in rr])
    x_hi = xs >= np.nanpercentile(xs, 75)
    x_lo = xs <= np.nanpercentile(xs, 25)
    y_hi = ys >= np.nanpercentile(ys, 75)
    y_lo = ys <= np.nanpercentile(ys, 25)
    out = []
    for r, xh, xl, yh, yl in zip(rr, x_hi, x_lo, y_hi, y_lo):
        kind = "high_stock_low_drift" if xh and yl else "low_stock_high_drift" if xl and yh else ""
        if kind:
            out.append({"kind": kind, "slug": r["slug"], "wave": r["wave_i"], "role": r["role"],
                        "stock": r["x_stock"], "future_rate": r["rate"], "events": r["y_count"],
                        "kloc": r["exposure_kloc"], "size_kloc": r["size_kloc"], "commits": r["commits_w"]})
    out.sort(key=lambda r: (r["kind"], -r["future_rate"] if r["kind"] == "low_stock_high_drift" else r["future_rate"]))
    return out[:n]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wave-panel", default=os.path.join(HERE, "wave_panel.tsv"))
    ap.add_argument("--snapshots", default=os.path.join(HERE, "snapshot_rows.jsonl"))
    ap.add_argument("--outdir", default=os.path.join(HERE, "analysis"))
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)
    rows = build_rows(args.wave_panel, args.snapshots)
    print(f"joined_rows={len(rows)} repos={len({r['slug'] for r in rows})}")
    flat = []
    for r in rows:
        rec = {k: r.get(k) for k in ["slug", "role", "wave", "size_kloc", "cx_stock", "satd_stock", "include_stock",
                                     "chain_stock", "god_stock", "cycle_stock", "edge_density", "clone_share",
                                     "structural_stock", "overall_stock_no_clone", "exposure_kloc", "commits_w",
                                     "out_complexity", "out_clone", "out_satd", "out_structural", "out_cross_area", "out_total",
                                     "memcap_frac", "agent_share", "snap_status"]}
        flat.append(rec)
    write_tsv(os.path.join(args.outdir, "joined_wave_rows.tsv"), flat)

    outcomes = ["complexity", "structural", "cross_area", "satd", "clone", "total"]
    models = []
    all_q = {}
    q_edges = {}
    count_outcomes = ["complexity", "satd", "clone", "total"]
    for outcome in count_outcomes:
        m = continuous_model(rows, outcome)
        if m:
            models.append(m)
        table, edges = quantile_model(rows, outcome)
        all_q[outcome] = table
        q_edges[outcome] = edges
    with open(os.path.join(args.outdir, "continuous_models.json"), "w") as f:
        json.dump(models, f, indent=2)
    with open(os.path.join(args.outdir, "dose_response.json"), "w") as f:
        json.dump({"tables": all_q, "edges": q_edges}, f, indent=2)

    binary = []
    for outcome in ["structural", "cross_area"]:
        bm = binary_model(rows, outcome)
        if bm:
            binary.append(bm)
    with open(os.path.join(args.outdir, "binary_models.json"), "w") as f:
        json.dump(binary, f, indent=2)

    within = []
    lagged = []
    for outcome in outcomes:
        m = within_repo(rows, outcome)
        if m:
            within.append(m)
        lm = lagged_model(rows, outcome)
        if lm:
            lagged.append(lm)
    with open(os.path.join(args.outdir, "lagged_models.json"), "w") as f:
        json.dump(lagged, f, indent=2)
    lagged_binary=[]
    for outcome in ["structural","cross_area"]:
        bm=lagged_binary_model(rows,outcome)
        if bm: lagged_binary.append(bm)
    with open(os.path.join(args.outdir, "lagged_binary_models.json"),"w") as f:
        json.dump(lagged_binary,f,indent=2)
    with open(os.path.join(args.outdir, "within_repo.json"), "w") as f:
        json.dump(within, f, indent=2)

    persistence = persistence_summary(rows)
    with open(os.path.join(args.outdir, "persistence.json"), "w") as f:
        json.dump(persistence, f, indent=2)

    agent = [agent_interaction_model(rows, outcome) for outcome in outcomes]
    with open(os.path.join(args.outdir, "agent_interactions.json"), "w") as f:
        json.dump(agent, f, indent=2)

    growth = interbaseline_growth(rows)
    write_tsv(os.path.join(args.outdir, "gross_vs_net.tsv"), growth)
    contra = contradiction_cases(rows)
    write_tsv(os.path.join(args.outdir, "contradictory_cases.tsv"), contra)
    contra_cx = contradiction_cases(rows, outcome="complexity")
    write_tsv(os.path.join(args.outdir, "contradictory_cases_complexity.tsv"), contra_cx)
    plot_quantiles(all_q, args.outdir)
    plot_scatter(rows, args.outdir)

    summary = {"joined_rows": len(rows), "joined_repos": len({r["slug"] for r in rows}),
               "continuous_models": models, "within_repo": within,
               "gross_net_n": len(growth), "contradictory_n": len(contra)}
    with open(os.path.join(args.outdir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=2)[:5000])


if __name__ == "__main__":
    main()
