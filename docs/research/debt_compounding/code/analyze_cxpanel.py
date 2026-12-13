#!/usr/bin/env python3
"""Continuous-complexity analyses for the debt-compounding panel.

Uses cxpanel_func_rows.jsonl produced by extract_cxpanel.py. The central contrast
is thresholded violation emergence versus continuous complexity movement after
controlling file exposure (functions, LOC, churn).
"""
import json
import math
import os
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_debt_compounding as base
import analyze_filelevel as af

THRESH = 40
# tuple indexes in the compact function representation
NAME, FPARAM, ARITY, START, END, CX, MLOC = range(7)


def load_jsonl(path):
    full = os.path.join(HERE, path)
    if not os.path.exists(full):
        return []
    out = []
    for ln in open(full):
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            pass
    return out


def short_name(name):
    pos = name.rfind("::")
    return name[pos + 2:] if pos != -1 else name


def load_cxpanel():
    funcs = defaultdict(list)
    high = Counter()
    path = os.path.join(HERE, "cxpanel_func_rows.jsonl")
    for ln in open(path):
        try:
            d = json.loads(ln)
        except json.JSONDecodeError:
            continue
        key = (d["slug"], d["wave"], d["path"])
        row = (sys.intern(d["function"]), sys.intern(d["param_fingerprint"]), int(d["param_arity"]),
               int(d["start_line"]), int(d["end_line"]), int(d["cx"]), int(d["meaningful_loc"]))
        funcs[key].append(row)
        if row[CX] >= THRESH:
            high[key] += 1
    files = {}
    for ln in open(os.path.join(HERE, "cxpanel_file_rows.jsonl")):
        try:
            d = json.loads(ln)
        except json.JSONDecodeError:
            continue
        key = (d["slug"], d["wave"], d["path"])
        d["n_ge40"] = high.get(key, 0)
        files[key] = d
    return funcs, files


def indexes(rows):
    exact_fp = defaultdict(list)
    exact_na = defaultdict(list)
    by_name = defaultdict(list)
    by_short = defaultdict(list)
    by_sig = defaultdict(list)
    for i, f in enumerate(rows):
        exact_fp[(f[NAME], f[ARITY], f[FPARAM])].append(i)
        exact_na[(f[NAME], f[ARITY])].append(i)
        by_name[f[NAME]].append(i)
        by_short[(short_name(f[NAME]), f[ARITY])].append(i)
        by_sig[(f[ARITY], f[FPARAM])].append(i)
    return exact_fp, exact_na, by_name, by_short, by_sig


def nearest(rows, candidates, fn):
    if not candidates:
        return None
    return min(candidates, key=lambda i: abs(rows[i][START] - fn[START]))


def find_match(new_fn, olds, news, ix_old, news_exact_na, old_names, news_names):
    """Python port of the drift matcher; returns (old_index, type, low_confidence)."""
    exact_fp, exact_na, by_name, by_short, by_sig = ix_old
    key_fp = (new_fn[NAME], new_fn[ARITY], new_fn[FPARAM])
    key_na = (new_fn[NAME], new_fn[ARITY])
    if exact_fp.get(key_fp):
        cand = exact_fp[key_fp]
        return nearest(olds, cand, new_fn), "exact_fp", len(cand) > 1
    if exact_na.get(key_na):
        cand = exact_na[key_na]
        return nearest(olds, cand, new_fn), "exact", len(cand) > 1
    if by_name.get(new_fn[NAME]):
        return nearest(olds, by_name[new_fn[NAME]], new_fn), "arity_changed", False
    short = short_name(new_fn[NAME])
    rescoped = []
    for i in by_short.get((short, new_fn[ARITY]), []):
        old = olds[i]
        if (old[NAME], old[ARITY]) not in news_exact_na:
            rescoped.append(i)
    if rescoped:
        return nearest(olds, rescoped, new_fn), "rescoped", len(rescoped) > 1
    if new_fn[ARITY] > 0:
        sig = (new_fn[ARITY], new_fn[FPARAM])
        candidates = [i for i in by_sig.get(sig, []) if olds[i][NAME] not in news_names]
        renamed_to = sum(1 for n in news if (n[ARITY], n[FPARAM]) == sig and n[NAME] not in old_names)
        if len(candidates) == 1 and renamed_to == 1:
            return candidates[0], "renamed", False
    return None, "new", False


def aggregate_pair(olds, news):
    ix_old = indexes(olds) if olds else None
    news_exact_na = {(n[NAME], n[ARITY]) for n in news}
    old_names = {o[NAME] for o in olds}
    news_names = {n[NAME] for n in news}
    res = Counter()
    events = []
    match_types = Counter()
    used_old = set()
    for ni, n in enumerate(news):
        oi = None
        mtype = "new"
        low = False
        if olds:
            oi, mtype, low = find_match(n, olds, news, ix_old, news_exact_na, old_names, news_names)
        match_types[mtype] += 1
        if oi is None:
            res["added_functions"] += 1
            res["added_cx"] += n[CX]
            if n[CX] >= THRESH:
                res["added_high"] += 1
                events.append({"origin": "added_high", "new_cx": n[CX], "old_cx": 0,
                               "delta": n[CX], "function": n[NAME], "start_line": n[START],
                               "match_type": mtype})
            continue
        used_old.add(oi)
        o = olds[oi]
        delta = n[CX] - o[CX]
        res["matched"] += 1
        res["net_delta"] += delta
        exactish = mtype in ("exact_fp", "exact")
        if delta > 0:
            res["positive_delta"] += delta
            if exactish:
                res["positive_delta_exact"] += delta
        elif delta < 0:
            res["negative_delta"] += -delta
            if exactish:
                res["negative_delta_exact"] += -delta
        if o[CX] < THRESH <= n[CX]:
            res["crossed_existing"] += 1
            if exactish:
                res["crossed_existing_exact"] += 1
            events.append({"origin": "crossed_existing", "new_cx": n[CX], "old_cx": o[CX],
                           "delta": delta, "function": n[NAME], "start_line": n[START],
                           "match_type": mtype, "low_confidence": bool(low)})
        if o[CX] >= THRESH and n[CX] < THRESH:
            res["dropped_existing"] += 1
    for oi, o in enumerate(olds):
        if oi not in used_old:
            res["removed_functions"] += 1
            res["removed_cx"] += o[CX]
            if o[CX] >= THRESH:
                res["removed_high_naive"] += 1
    res["gross_positive"] = res["positive_delta"] + res["added_cx"]
    res["gross_negative"] = res["negative_delta"] + res["removed_cx"]
    res["new_high_total"] = res["crossed_existing"] + res["added_high"]
    return res, events, match_types


def logistic_or_none(X, y, clusters):
    try:
        beta, se = base.logistic_fit(np.asarray(X, float), np.asarray(y, float), clusters)
        return beta, se
    except Exception:
        return None, None


def poisson_or_none(X, y, clusters):
    try:
        beta, se, pearson, _mu = base.poisson_fit(np.asarray(X, float), np.asarray(y, float),
                                                  np.zeros(len(y)), clusters)
        return beta, se, pearson
    except Exception:
        return None, None, None


def sign_test(pos, neg):
    return af.sign_test(pos, neg)


def exposure_regressions(rows, outcome_count, outcome_binary, label):
    X, yc, yb, cl = [], [], [], []
    for r in rows:
        X.append([1, 1 if r["cx0"] > 0 else 0, math.log1p(r["n_functions0"]), math.log(r["loc0"] + 1),
                  math.log1p(r["churn"]), 1 if r["path"].lower().endswith((".h", ".hh", ".hpp", ".hxx")) else 0,
                  r.get("mod_cx_per_kloc0", 0)])
        yc.append(r[outcome_count])
        yb.append(1 if r[outcome_binary] else 0)
        cl.append(r["slug"])
    beta_l, se_l = logistic_or_none(X, yb, cl)
    beta_p, se_p, pearson = poisson_or_none(X, yc, cl)
    out = {"n": len(rows), "binary_mean": float(np.mean(yb)) if yb else None,
           "count_mean": float(np.mean(yc)) if yc else None}
    if beta_l is not None:
        out["logit"] = {"beta_dirty": float(beta_l[1]), "se": float(se_l[1]), "or": float(math.exp(beta_l[1])),
                        "beta_functions": float(beta_l[2]), "beta_churn": float(beta_l[4])}
    if beta_p is not None:
        out["poisson"] = {"beta_dirty": float(beta_p[1]), "se": float(se_p[1]), "irr": float(math.exp(beta_p[1])),
                          "pearson": float(pearson) if pearson is not None else None}
    return {label: out}


def match_pairs(rows):
    by_repo = defaultdict(list)
    for r in rows:
        by_repo[r["slug"]].append(r)
    pairs = []
    unmatched = 0
    for slug, rr in by_repo.items():
        clean = [x for x in rr if x["cx0"] == 0]
        for d in [x for x in rr if x["cx0"] > 0]:
            def dist(c):
                return (abs(math.log1p(c["n_functions0"]) - math.log1p(d["n_functions0"])) / 0.35 +
                        abs(math.log(c["loc0"] + 1) - math.log(d["loc0"] + 1)) / 0.35 +
                        abs(math.log1p(c["churn"]) - math.log1p(d["churn"])) / 0.70)
            if not clean:
                unmatched += 1
                continue
            c = min(clean, key=dist)
            if (abs(math.log1p(c["n_functions0"]) - math.log1p(d["n_functions0"])) <= 0.35 and
                    abs(math.log(c["loc0"] + 1) - math.log(d["loc0"] + 1)) <= 0.35 and
                    abs(math.log1p(c["churn"]) - math.log1p(d["churn"])) <= 0.70):
                pairs.append((d, c))
            else:
                unmatched += 1
    return pairs, unmatched


def pair_summary(pairs, key):
    if not pairs:
        return {}
    dh = [d[key] for d, _ in pairs]
    cl = [c[key] for _, c in pairs]
    diffs = [a - b for a, b in zip(dh, cl)]
    return {"pairs": len(pairs), "dirty_mean": float(np.mean(dh)), "clean_mean": float(np.mean(cl)),
            "mean_diff": float(np.mean(diffs)), "median_diff": float(np.median(diffs)),
            "pos": sum(x > 0 for x in diffs), "neg": sum(x < 0 for x in diffs), "zero": sum(x == 0 for x in diffs),
            "p_sign": sign_test(sum(x > 0 for x in diffs), sum(x < 0 for x in diffs))}


def main():
    print("loading cxpanel", file=sys.stderr)
    funcs, cxfiles = load_cxpanel()
    files = load_jsonl("filelevel_panel.jsonl")
    print(f"loaded {len(funcs)} file-wave function groups, {len(files)} panel files", file=sys.stderr)

    pair_rows = []
    events = []
    match_totals = Counter()
    missing = Counter()
    for r in files:
        if not (r["status"] in ("M", "R") and r["in_w0"] and r["in_w1"] and r["churn_add"] + r["churn_del"] >= 5):
            continue
        key0 = (r["slug"], 0, r["path0"])
        key1 = (r["slug"], 1, r["path"])
        if key0 not in cxfiles or key1 not in cxfiles:
            missing["q1_missing_wave"] += 1
            continue
        olds = funcs.get(key0, [])
        news = funcs.get(key1, [])
        agg, ev, mt = aggregate_pair(olds, news)
        match_totals.update(mt)
        s0 = cxfiles[key0]
        s1 = cxfiles[key1]
        row = {**r, **{f"{k}0": s0[k] for k in ["n_functions", "cx_sum", "cx_max", "meaningful_loc_sum", "n_ge40"]},
               **{f"{k}1": s1[k] for k in ["n_functions", "cx_sum", "cx_max", "meaningful_loc_sum", "n_ge40"]},
               **agg}
        for k in ["matched", "net_delta", "positive_delta", "negative_delta", "added_functions", "added_cx",
                  "added_high", "crossed_existing", "dropped_existing", "removed_functions", "removed_cx",
                  "removed_high_naive", "gross_positive", "gross_negative", "new_high_total",
                  "positive_delta_exact", "negative_delta_exact", "crossed_existing_exact"]:
            row[k] = agg.get(k, 0)
        row["churn"] = r["churn_add"] + r["churn_del"]
        row["n_functions0"] = s0["n_functions"]
        row["n_functions1"] = s1["n_functions"]
        row["cx_sum0"] = s0["cx_sum"]
        row["cx_sum1"] = s1["cx_sum"]
        row["cx_max0"] = s0["cx_max"]
        row["cx_max1"] = s1["cx_max"]
        row["positive_delta_ge5"] = row["positive_delta"] >= 5
        row["any_new_high"] = row["new_high_total"] > 0
        pair_rows.append(row)
        for e in ev:
            events.append({"slug": r["slug"], "path": r["path"], "dirty_file": r["cx0"] > 0,
                           "loc0": r["loc0"], "churn": row["churn"], **e})

    print(f"file pairs: {len(pair_rows)}, missing {dict(missing)}", file=sys.stderr)
    out = {"coverage": {"q1_panel_rows": sum(1 for r in files if r["status"] in ("M", "R") and r["in_w0"] and r["in_w1"] and r["churn_add"] + r["churn_del"] >= 5),
                         "q1_cx_pairs": len(pair_rows), "missing": dict(missing),
                         "match_types": dict(match_totals)}}

    dirty = [r for r in pair_rows if r["cx0"] > 0]
    clean = [r for r in pair_rows if r["cx0"] == 0]
    desc = {}
    for name, rows in [("dirty", dirty), ("clean", clean)]:
        desc[name] = {"n": len(rows),
                      "naive_emergence_mean": None,
                      "new_high_mean": float(np.mean([r["new_high_total"] for r in rows])) if rows else None,
                      "any_new_high": float(np.mean([r["any_new_high"] for r in rows])) if rows else None,
                      "positive_delta_mean": float(np.mean([r["positive_delta"] for r in rows])) if rows else None,
                      "positive_delta_ge5": float(np.mean([r["positive_delta_ge5"] for r in rows])) if rows else None,
                      "net_delta_mean": float(np.mean([r["net_delta"] for r in rows])) if rows else None,
                      "median_functions0": float(np.median([r["n_functions0"] for r in rows])) if rows else None,
                      "median_loc0": float(np.median([r["loc0"] for r in rows])) if rows else None,
                      "median_churn": float(np.median([r["churn"] for r in rows])) if rows else None}
    out["continuous_by_baseline"] = desc

    pairs, unmatched = match_pairs(pair_rows)
    out["exposure_matching"] = {"pairs": len(pairs), "unmatched_dirty": unmatched,
                                "new_high_total": pair_summary(pairs, "new_high_total"),
                                "positive_delta": pair_summary(pairs, "positive_delta"),
                                "positive_delta_ge5": pair_summary(pairs, "positive_delta_ge5"),
                                "net_delta": pair_summary(pairs, "net_delta")}
    out["exposure_regression_crossing"] = exposure_regressions(pair_rows, "new_high_total", "any_new_high", "new_high")
    out["exposure_regression_growth"] = exposure_regressions(pair_rows, "positive_delta", "positive_delta_ge5", "positive_delta")

    gradient = []
    for lo, hi in [(0, 0), (1, 9), (10, 24), (25, 39)]:
        z = [r for r in clean if lo <= r["cx_max0"] <= hi]
        if z:
            gradient.append({"band": f"{lo}-{hi}", "n": len(z),
                             "any_new_high": float(np.mean([r["any_new_high"] for r in z])),
                             "new_high_mean": float(np.mean([r["new_high_total"] for r in z])),
                             "positive_delta_mean": float(np.mean([r["positive_delta"] for r in z])),
                             "positive_delta_ge5": float(np.mean([r["positive_delta_ge5"] for r in z]))})
    out["clean_file_maxcx_gradient"] = gradient

    evc = Counter()
    score_bins = Counter()
    for e in events:
        evc[e["origin"]] += 1
        if e["origin"] == "crossed_existing":
            c = e["old_cx"]
            band = "0-9" if c < 10 else "10-24" if c < 25 else "25-39" if c < 40 else "40+"
            score_bins[band] += 1
    out["crossing_decomposition"] = {"events": dict(evc), "crossed_existing_old_score_bins": dict(score_bins),
                                     "total_events": len(events)}

    # Added files: continuous severity at wave1 by baseline module debt.
    added_rows = []
    for r in files:
        if not (r["status"] == "A" and r["in_w1"] and r["loc1"] >= 10):
            continue
        key1 = (r["slug"], 1, r["path"])
        if key1 not in cxfiles:
            continue
        s = cxfiles[key1]
        added_rows.append({**r, "n_functions1": s["n_functions"], "cx_sum1": s["cx_sum"], "cx_max1": s["cx_max"],
                           "n_ge40_1": s["n_ge40"], "meaningful_loc_sum1": s["meaningful_loc_sum"]})
    if added_rows:
        X, y, y2, cl = [], [], [], []
        for r in added_rows:
            X.append([1, r.get("mod_cx_per_kloc0", 0), math.log1p(r["n_functions1"]), math.log(r["loc1"] + 1),
                      1 if r["path"].lower().endswith((".h", ".hh", ".hpp", ".hxx")) else 0])
            y.append(1 if r["n_ge40_1"] > 0 else 0)
            y2.append(1 if r["cx_max1"] >= 25 else 0)
            cl.append(r["slug"])
        beta, se = logistic_or_none(X, y, cl)
        beta25, se25 = logistic_or_none(X, y2, cl)
        out["added_files"] = {"n": len(added_rows), "any_ge40": float(np.mean(y)), "any_ge25": float(np.mean(y2)),
                              "cx_sum_mean": float(np.mean([r["cx_sum1"] for r in added_rows])),
                              "cx_max_median": float(np.median([r["cx_max1"] for r in added_rows]))}
        if beta is not None:
            out["added_files"]["logit_ge40"] = {"beta_moddebt": float(beta[1]), "se": float(se[1]),
                                                "or": float(math.exp(beta[1]))}
        if beta25 is not None:
            out["added_files"]["logit_ge25"] = {"beta_moddebt": float(beta25[1]), "se": float(se25[1]),
                                                "or": float(math.exp(beta25[1]))}

    # Neighbor paradox with continuous outcomes.
    neigh_rows = [r for r in pair_rows if r["cx0"] == 0 and r["n_neighbors0"] > 0]
    if neigh_rows:
        X, y, yd, cl = [], [], [], []
        for r in neigh_rows:
            X.append([1, r["n_violated_neighbors0"] / max(r["n_neighbors0"], 1), math.log1p(r["n_neighbors0"]),
                      math.log1p(r["n_functions0"]), math.log(r["loc0"] + 1), math.log1p(r["churn"]),
                      1 if r["path"].lower().endswith((".h", ".hh", ".hpp", ".hxx", ".inl")) else 0,
                      r.get("mod_cx_per_kloc0", 0)])
            y.append(1 if r["any_new_high"] else 0)
            yd.append(1 if r["positive_delta_ge5"] else 0)
            cl.append(r["slug"])
        beta, se = logistic_or_none(X, y, cl)
        betad, sed = logistic_or_none(X, yd, cl)
        out["clean_neighbors_continuous"] = {"n": len(neigh_rows),
            "rate_dirty_neighbor": float(np.mean([r["any_new_high"] for r in neigh_rows if r["n_violated_neighbors0"] > 0])),
            "rate_clean_neighborhood": float(np.mean([r["any_new_high"] for r in neigh_rows if r["n_violated_neighbors0"] == 0])),
            "growth5_dirty_neighbor": float(np.mean([r["positive_delta_ge5"] for r in neigh_rows if r["n_violated_neighbors0"] > 0])),
            "growth5_clean_neighborhood": float(np.mean([r["positive_delta_ge5"] for r in neigh_rows if r["n_violated_neighbors0"] == 0]))}
        if beta is not None:
            out["clean_neighbors_continuous"]["logit_crossing"] = {"beta_neighbor_share": float(beta[1]), "se": float(se[1])}
        if betad is not None:
            out["clean_neighbors_continuous"]["logit_growth5"] = {"beta_neighbor_share": float(betad[1]), "se": float(sed[1])}

    os.makedirs(os.path.join(HERE, "analysis"), exist_ok=True)
    with open(os.path.join(HERE, "analysis", "cxpanel_filepair_rows.jsonl"), "w") as f:
        keep = ["slug", "path", "path0", "status", "cx0", "loc0", "churn", "n_functions0", "n_functions1",
                "cx_sum0", "cx_sum1", "cx_max0", "cx_max1", "new_high_total", "crossed_existing", "added_high",
                "positive_delta", "negative_delta", "net_delta", "gross_positive", "gross_negative",
                "positive_delta_exact", "negative_delta_exact", "crossed_existing_exact",
                "positive_delta_ge5", "any_new_high", "n_neighbors0", "n_violated_neighbors0", "mod_cx_per_kloc0"]
        for r in pair_rows:
            f.write(json.dumps({k: r.get(k) for k in keep}, ensure_ascii=False) + "\n")
    with open(os.path.join(HERE, "analysis", "cxpanel_crossing_events.jsonl"), "w") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    with open(os.path.join(HERE, "analysis", "cxpanel_results.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1)[:12000])


if __name__ == "__main__":
    main()
