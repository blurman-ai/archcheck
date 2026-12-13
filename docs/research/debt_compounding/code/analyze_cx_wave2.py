#!/usr/bin/env python3
"""Wave1->wave2 replication of the continuous-complexity file analyses."""
import json
import math
import os
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_cxpanel as cx
import analyze_debt_compounding as base


def load_diff2():
    churn = defaultdict(dict)
    ren = defaultdict(dict)
    for ln in open(os.path.join(HERE, "diff_rows_wave2.jsonl")):
        try:
            d = json.loads(ln)
        except json.JSONDecodeError:
            continue
        churn[d["slug"]][d["path"]] = d["added"] + d["deleted"]
        if d.get("old_path"):
            ren[d["slug"]][d["old_path"]] = d["path"]
    return churn, ren


def fit(rows, outcome_count, outcome_binary, dirty_key, controls):
    X, yc, yb, cl = [], [], [], []
    for r in rows:
        X.append([1, 1 if r[dirty_key] else 0, math.log1p(r["n_functions"]), math.log1p(r["mloc"]),
                  math.log1p(r["churn"]), 1 if r["path"].lower().endswith((".h", ".hh", ".hpp", ".hxx")) else 0,
                  r.get("mod_cx_per_kloc0", 0)])
        yc.append(r[outcome_count])
        yb.append(1 if r[outcome_binary] else 0)
        cl.append(r["slug"])
    out = {"n": len(rows), "count_mean": float(np.mean(yc)) if yc else None,
           "binary_mean": float(np.mean(yb)) if yb else None}
    try:
        beta, se = base.logistic_fit(np.asarray(X, float), np.asarray(yb, float), cl)
        out["logit"] = {"beta_dirty": float(beta[1]), "se": float(se[1]), "or": float(math.exp(beta[1]))}
    except Exception as exc:
        out["logit_error"] = str(exc)[:200]
    try:
        beta, se, pearson, _ = base.poisson_fit(np.asarray(X, float), np.asarray(yc, float), np.zeros(len(yc)), cl)
        out["poisson"] = {"beta_dirty": float(beta[1]), "se": float(se[1]), "irr": float(math.exp(beta[1])),
                          "pearson": float(pearson)}
    except Exception as exc:
        out["poisson_error"] = str(exc)[:200]
    return out


def desc(rows, dirty_key):
    out = {}
    for name, pred in [("dirty", lambda r: r[dirty_key]), ("clean", lambda r: not r[dirty_key])]:
        z = [r for r in rows if pred(r)]
        if not z:
            continue
        out[name] = {"n": len(z), "new_high_mean": float(np.mean([r["new_high_total"] for r in z])),
                     "any_new_high": float(np.mean([r["new_high_total"] > 0 for r in z])),
                     "positive_delta_mean": float(np.mean([r["positive_delta"] for r in z])),
                     "positive_delta_ge5": float(np.mean([r["positive_delta"] >= 5 for r in z])),
                     "net_delta_mean": float(np.mean([r["net_delta"] for r in z])),
                     "median_functions": float(np.median([r.get("n_functions", r.get("n_functions1", 0)) for r in z])),
                     "median_churn": float(np.median([r.get("churn", r.get("churn12", 0)) for r in z]))}
    return out


def main():
    funcs, cxfiles = cx.load_cxpanel()
    churn2, ren2 = load_diff2()
    rows = []
    missing = Counter()
    for ln in open(os.path.join(HERE, "analysis", "cxpanel_filepair_rows.jsonl")):
        r0 = json.loads(ln)
        slug, p1 = r0["slug"], r0["path"]
        p2 = ren2[slug].get(p1, p1)
        key1, key2 = (slug, 1, p1), (slug, 2, p2)
        if key1 not in cxfiles or key2 not in cxfiles:
            missing["no_wave_pair"] += 1
            continue
        ch = churn2[slug].get(p2, churn2[slug].get(p1, 0))
        if ch < 5:
            missing["churn_lt5"] += 1
            continue
        agg, ev, mt = cx.aggregate_pair(funcs.get(key1, []), funcs.get(key2, []))
        s1, s2 = cxfiles[key1], cxfiles[key2]
        rows.append({"slug": slug, "path": p1, "path2": p2, "dirty1": s1["cx_max"] >= 40,
                     "n_functions": s1["n_functions"], "n_high": s1["n_ge40"], "cx_sum": s1["cx_sum"], "cx_max": s1["cx_max"], "mloc": s1["meaningful_loc_sum"], "churn": ch,
                     "mod_cx_per_kloc0": r0.get("mod_cx_per_kloc0", 0),
                     **{k: agg.get(k, 0) for k in ["new_high_total", "crossed_existing", "added_high", "positive_delta",
                                                   "positive_delta_exact", "negative_delta", "net_delta"]}})
    out = {"modified_cohort": {"coverage": {"input": 24136, "used": len(rows), "missing": dict(missing)},
                                "description": desc(rows, "dirty1"),
                                "crossing_fit": fit(rows, "new_high_total", "new_high_total", "dirty1", None),
                                "growth_fit": fit(rows, "positive_delta", "positive_delta", "dirty1", None)}}

    added = []
    missing_added = Counter()
    for ln in open(os.path.join(HERE, "filelevel_panel.jsonl")):
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not (r["status"] == "A" and r["in_w1"] and r["loc1"] >= 10):
            continue
        slug, p1 = r["slug"], r["path"]
        p2 = ren2[slug].get(p1, p1)
        key1, key2 = (slug, 1, p1), (slug, 2, p2)
        if key1 not in cxfiles:
            missing_added["no_wave1"] += 1
            continue
        s1 = cxfiles[key1]
        rec = {"slug": slug, "path": p1, "dirty_at_wave1": s1["cx_max"] >= 40,
               "n_functions1": s1["n_functions"], "cx_sum1": s1["cx_sum"], "cx_max1": s1["cx_max"],
               "n_ge40_1": s1["n_ge40"], "mod_cx_per_kloc0": r.get("mod_cx_per_kloc0", 0),
               "survives2": key2 in cxfiles}
        if key2 in cxfiles:
            ch = churn2[slug].get(p2, churn2[slug].get(p1, 0))
            agg, ev, mt = cx.aggregate_pair(funcs.get(key1, []), funcs.get(key2, []))
            rec.update({"churn12": ch, "cx_max2": cxfiles[key2]["cx_max"], "n_ge40_2": cxfiles[key2]["n_ge40"]})
            rec.update({k: agg.get(k, 0) for k in ["new_high_total", "crossed_existing", "added_high", "positive_delta",
                                                   "positive_delta_exact", "net_delta"]})
        added.append(rec)
    surv = [r for r in added if r.get("survives2") and r.get("churn12", 0) >= 5]
    out["added_files"] = {"n": len(added), "missing": dict(missing_added),
                          "dirty_at_wave1": float(np.mean([r["dirty_at_wave1"] for r in added])) if added else None,
                          "any_ge25_wave1": float(np.mean([r["cx_max1"] >= 25 for r in added])) if added else None,
                          "surviving_churned12": len(surv),
                          "trajectory": desc(surv, "dirty_at_wave1")}
    # Persistence of endpoint-high files on the second interval.
    high = [r for r in added if r["dirty_at_wave1"] and r.get("survives2")]
    if high:
        out["added_files"]["high_persistence"] = {"n": len(high),
            "still_high_wave2": float(np.mean([r["cx_max2"] >= 40 for r in high])),
            "median_net_delta": float(np.median([r.get("net_delta", 0) for r in high]))}
    with open(os.path.join(HERE, "analysis", "cx_wave2_rows.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    with open(os.path.join(HERE, "analysis", "cx_wave2_replication.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1)[:10000])


if __name__ == "__main__":
    main()
