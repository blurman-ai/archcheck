#!/usr/bin/env python3
"""File/module-level analyses for the debt-compounding within-repo study.

Q1: do high-debt files attract more new violations at comparable churn?
Q2: does degradation spread to dependency-graph neighbors?
Q4: do files added to dirty modules degrade faster than files added to clean modules?
Q5: is old debt actually paid down, or is density diluted by codebase growth?

Style: within-repo contrasts meta-analyzed across repos (sign/flipping resistant),
plus pooled cluster-robust regressions reusing the repo-level machinery.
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


def load(path):
    return [json.loads(ln) for ln in open(os.path.join(HERE, path))]


def q5_decomposition(files, funcs):
    """Fate of wave0 complexity violations and origin of wave1 violations."""
    repos = sorted({r["slug"] for r in files})
    out = []
    for slug in repos:
        fr = [r for r in funcs if r["slug"] == slug]
        fl = [r for r in files if r["slug"] == slug]
        f_by_path0 = {r["path0"]: r for r in fl if r["in_w0"]}
        for r in fl:  # canonical wave1 path should also resolve for renamed files
            if r["in_w0"] and r["path"] not in f_by_path0:
                f_by_path0[r["path"]] = r
        persisted = sum(1 for r in fr if r["in0"] and r["in1"])
        resolved = [r for r in fr if r["in0"] and not r["in1"]]
        emerged = [r for r in fr if not r["in0"] and r["in1"]]
        # resolved split: file deleted entirely vs remediated in place
        res_file_deleted = sum(1 for r in resolved if r["file"] not in f_by_path0 or not f_by_path0.get(r["file"], {}).get("in_w1"))
        res_in_place = len(resolved) - res_file_deleted
        emerged_in_new = sum(1 for r in emerged if r["file"] in {x["path"] for x in fl if x["status"] == "A"})
        loc0 = sum(r["loc0"] for r in fl if r["in_w0"])
        loc1 = sum(r["loc1"] for r in fl if r["in_w1"])
        cx0 = sum(1 for r in fr if r["in0"])
        cx1 = sum(1 for r in fr if r["in1"])
        satd0 = sum(r["satd0"] for r in fl if r["in_w0"])
        satd1 = sum(r["satd1"] for r in fl if r["in_w1"])
        # SATD file-count decomposition: resolution/emergence in matched files,
        # plus violations arriving with added files / leaving with deleted files
        satd_resolved = satd_emerged_existing = 0
        for r in fl:
            if r["in_w0"] and r["in_w1"]:
                if r["satd1"] < r["satd0"]:
                    satd_resolved += r["satd0"] - r["satd1"]
                elif r["satd1"] > r["satd0"]:
                    satd_emerged_existing += r["satd1"] - r["satd0"]
        satd_new_files = sum(r["satd1"] for r in fl if r["status"] == "A")
        satd_deleted_files = sum(r["satd0"] for r in fl if r["status"] == "D")
        # density decomposition for complexity violations per KLOC
        d0 = 1000 * cx0 / max(loc0, 1)
        d1 = 1000 * cx1 / max(loc1, 1)
        count_effect = 1000 * (cx1 - cx0) / max(loc1, 1)
        dilution_effect = 1000 * cx0 / max(loc0, 1) - 1000 * cx0 / max(loc1, 1)
        out.append({
            "slug": slug, "cx0": cx0, "cx1": cx1, "loc0": loc0, "loc1": loc1,
            "persisted": persisted, "resolved": len(resolved),
            "resolved_in_place": res_in_place, "resolved_file_deleted": res_file_deleted,
            "emerged": len(emerged), "emerged_in_new_files": emerged_in_new,
            "d0": d0, "d1": d1, "ddensity": d1 - d0,
            "count_effect": count_effect, "dilution_effect": dilution_effect,
            "satd0": satd0, "satd1": satd1,
            "satd_resolved": satd_resolved, "satd_emerged_existing": satd_emerged_existing,
            "satd_new_files": satd_new_files, "satd_deleted_files": satd_deleted_files,
        })
    return out


def sign_test(pos, neg):
    from math import comb
    n = pos + neg
    if n == 0:
        return 1.0
    k = min(pos, neg)
    return min(1.0, 2 * sum(comb(n, i) for i in range(0, k + 1)) / 2**n)


def within_repo_contrast(rows, key_hi, key_lo, val_fn, min_n=5):
    """Per repo: mean of val_fn in high vs low group; sign-test across repos."""
    by_repo = defaultdict(list)
    for r in rows:
        by_repo[r["slug"]].append(r)
    pos = neg = tie = 0
    deltas = []
    used = 0
    for slug, rr in by_repo.items():
        hi = [val_fn(x) for x in rr if key_hi(x)]
        lo = [val_fn(x) for x in rr if key_lo(x)]
        if len(hi) < min_n or len(lo) < min_n:
            continue
        used += 1
        d = float(np.mean(hi) - np.mean(lo))
        deltas.append((slug, float(np.mean(hi)), float(np.mean(lo)), d, len(hi), len(lo)))
        if d > 0:
            pos += 1
        elif d < 0:
            neg += 1
        else:
            tie += 1
    return {"repos_used": used, "pos": pos, "neg": neg, "tie": tie, "p_sign": sign_test(pos, neg),
            "median_delta": float(np.median([x[3] for x in deltas])) if deltas else None,
            "deltas": deltas}


def q1_file_level(files, funcs):
    """Modified files: does baseline file debt predict emergence of new violations?"""
    # emergence count per file (gross, function-level)
    em = Counter()
    for r in funcs:
        if not r["in0"] and r["in1"]:
            em[(r["slug"], r["file"])] += 1
    rows = []
    for r in files:
        if r["status"] in ("M", "R") and r["in_w0"] and r["in_w1"] and (r["churn_add"] + r["churn_del"]) >= 5:
            rows.append({**r, "emerged": em.get((r["slug"], r["path"]), 0),
                         "cxden0": 1000 * r["cx0"] / max(r["loc0"], 1)})
    # within-repo: top quartile cx density vs zero-debt files, emergence rate
    def hi(x):
        return x["cx0"] > 0
    def lo(x):
        return x["cx0"] == 0
    contrast = within_repo_contrast(rows, hi, lo, lambda x: x["emerged"], min_n=8)
    # pooled quasi-Poisson: emerged ~ cx density + churn + loc, clustered by repo
    use = rows
    X, y, off, cl = [], [], [], []
    for r in use:
        X.append([1, math.log1p(r["cx0"]), math.log1p(r["churn_add"] + r["churn_del"]), math.log(r["loc0"] + 1),
                  1 if r["path"].lower().endswith((".h", ".hh", ".hpp", ".hxx")) else 0])
        y.append(r["emerged"])
        off.append(0.0)
        cl.append(r["slug"])
    fit = base.poisson_fit(np.asarray(X), np.asarray(y, float), np.asarray(off), cl)
    return {"n_files": len(rows), "contrast": {k: v for k, v in contrast.items() if k != "deltas"},
            "deltas": contrast["deltas"],
            "poisson_beta_cx": float(fit[0][1]), "poisson_se": float(fit[1][1]),
            "irr_per_unit_logcx": float(math.exp(fit[0][1])),
            "emergence_rate_hi": float(np.mean([x["emerged"] for x in rows if x["cx0"] > 0])),
            "emergence_rate_lo": float(np.mean([x["emerged"] for x in rows if x["cx0"] == 0])),
            "n_hi": sum(1 for x in rows if x["cx0"] > 0), "n_lo": sum(1 for x in rows if x["cx0"] == 0)}


def q4_new_files(files):
    rows = [r for r in files if r["status"] == "A" and r["in_w1"] and r["loc1"] >= 10 and r.get("mod_loc0", 0) >= 500]
    if not rows:
        return {}
    # module debt terciles within each repo
    by_repo = defaultdict(list)
    for r in rows:
        by_repo[r["slug"]].append(r)
    for slug, rr in by_repo.items():
        vals = sorted(x["mod_cx_per_kloc0"] for x in rr)
        if not vals:
            continue
        t1 = vals[len(vals) // 3]
        t2 = vals[2 * len(vals) // 3]
        for x in rr:
            x["mod_terc"] = 1 if x["mod_cx_per_kloc0"] <= t1 else 3 if x["mod_cx_per_kloc0"] > t2 else 2
    def hi(x):
        return x.get("mod_terc") == 3
    def lo(x):
        return x.get("mod_terc") == 1
    contrast = within_repo_contrast(rows, hi, lo, lambda x: 1 if x["cx1"] > 0 else 0, min_n=4)
    # pooled logistic: any cx violation ~ module debt + loc + header
    X, y, cl = [], [], []
    for r in rows:
        X.append([1, r["mod_cx_per_kloc0"], math.log(r["loc1"] + 1),
                  1 if r["path"].lower().endswith((".h", ".hh", ".hpp", ".hxx")) else 0])
        y.append(1 if r["cx1"] > 0 else 0)
        cl.append(r["slug"])
    beta, se = base.logistic_fit(np.asarray(X), np.asarray(y, float), cl)
    return {"n_added": len(rows), "viol_rate": float(np.mean(y)),
            "contrast": {k: v for k, v in contrast.items() if k != "deltas"}, "deltas": contrast["deltas"],
            "beta_moddebt": float(beta[1]), "se_moddebt": float(se[1]),
            "or_per_viol_per_kloc": float(math.exp(beta[1]))}


def q2_contagion(files, funcs):
    em = Counter()
    for r in funcs:
        if not r["in0"] and r["in1"]:
            em[(r["slug"], r["file"])] += 1
    rows = []
    for r in files:
        if (r["status"] in ("M", "R") and r["in_w0"] and r["in_w1"] and r["cx0"] == 0
                and (r["churn_add"] + r["churn_del"]) >= 5 and r["n_neighbors0"] > 0):
            rows.append({**r, "emerged": em.get((r["slug"], r["path"]), 0)})
    def hi(x):
        return x["n_violated_neighbors0"] > 0
    def lo(x):
        return x["n_violated_neighbors0"] == 0
    contrast = within_repo_contrast(rows, hi, lo, lambda x: 1 if x["emerged"] > 0 else 0, min_n=6)
    X, y, cl = [], [], []
    for r in rows:
        X.append([1, r["n_violated_neighbors0"] / max(r["n_neighbors0"], 1), math.log1p(r["n_neighbors0"]),
                  math.log1p(r["churn_add"] + r["churn_del"]), math.log(r["loc0"] + 1), r["mod_cx_per_kloc0"]])
        y.append(1 if r["emerged"] > 0 else 0)
        cl.append(r["slug"])
    beta, se = base.logistic_fit(np.asarray(X), np.asarray(y, float), cl)
    return {"n_files": len(rows), "emergence": float(np.mean(y)),
            "contrast": {k: v for k, v in contrast.items() if k != "deltas"}, "deltas": contrast["deltas"],
            "beta_neighbor_share": float(beta[1]), "se_neighbor_share": float(se[1]),
            "beta_module": float(beta[5]), "se_module": float(se[5]),
            "rate_with_dirty_neighbor": float(np.mean([1 if x["emerged"] else 0 for x in rows if x["n_violated_neighbors0"] > 0])) if any(x["n_violated_neighbors0"] > 0 for x in rows) else None,
            "rate_clean_neighbor": float(np.mean([1 if x["emerged"] else 0 for x in rows if x["n_violated_neighbors0"] == 0]))}


def main():
    files = load("filelevel_panel.jsonl")
    funcs = load("funclevel_cx.jsonl")
    print(f"loaded {len(files)} file rows, {len(funcs)} func rows", file=sys.stderr)
    results = {}
    results["q5"] = q5_decomposition(files, funcs)
    results["q1"] = q1_file_level(files, funcs)
    results["q4"] = q4_new_files(files)
    results["q2"] = q2_contagion(files, funcs)
    with open(os.path.join(HERE, "analysis", "filelevel_results.json"), "w") as f:
        json.dump(results, f, indent=1)
    # console summary
    q5 = results["q5"]
    tot = {k: sum(r[k] for r in q5) for k in ["cx0", "cx1", "persisted", "resolved", "resolved_in_place",
                                              "resolved_file_deleted", "emerged", "emerged_in_new_files"]}
    print("Q5 pooled:", json.dumps(tot))
    print("  resolution share of wave0:", round(tot["resolved"] / max(tot["cx0"], 1), 3),
          " in-place share:", round(tot["resolved_in_place"] / max(tot["resolved"], 1), 3))
    dd = [r for r in q5 if r["ddensity"] < 0]
    print("  repos with density decline:", len(dd), "of", len(q5),
          " median dilution share of decline:",
          round(float(np.median([r["dilution_effect"] / max(-r["ddensity"], 1e-9) for r in dd])), 3) if dd else "-")
    ts = {k: sum(r[k] for r in q5) for k in ["satd0", "satd1", "satd_resolved", "satd_emerged_existing", "satd_new_files", "satd_deleted_files"]}
    print("Q5 satd pooled:", json.dumps(ts))
    for q in ["q1", "q4", "q2"]:
        print(q.upper(), json.dumps({k: v for k, v in results[q].items() if k != "deltas"})[:600])


if __name__ == "__main__":
    main()
