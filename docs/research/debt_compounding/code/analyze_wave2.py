#!/usr/bin/env python3
"""Q3 analysis: does violation emergence slow after substantial remediation?

Design: within-repo, module level. Modules with substantial in-place complexity
remediation during wave0->wave1 (violation count drop + churn, file survives)
vs stable modules. Outcome: new violating functions emerging in the same module
during wave1->wave2 (from wave2 scan), normalized and contrasted within repo.

Also file-level durability: files remediated in-place vs files that stayed dirty —
violation state at wave2.
"""
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_filelevel as af
import build_file_analysis as bfa

CX_RE = re.compile(r"function '([^']+)' cognitive complexity (\d+)")


def load_wave2_violations():
    funcs = defaultdict(dict)
    rawdir = os.path.join(HERE, "raw_wave2")
    if not os.path.isdir(rawdir):
        return funcs
    for fn in os.listdir(rawdir):
        if not fn.endswith(".check.out"):
            continue
        safe = fn[:-len("_w2.check.out")]
        try:
            doc = json.load(open(os.path.join(rawdir, fn)))
        except Exception:
            continue
        cx = {}
        for v in doc.get("violations", []):
            if v["rule"] == "FUNC.COGNITIVE_COMPLEXITY":
                mm = CX_RE.search(v.get("message", ""))
                if mm:
                    cx[(v.get("file", ""), mm.group(1))] = int(mm.group(2))
        funcs[safe] = cx
    return funcs


def main():
    files = af.load("filelevel_panel.jsonl")
    funcs = af.load("funclevel_cx.jsonl")
    w2funcs = load_wave2_violations()
    w2files = {}
    if os.path.exists(os.path.join(HERE, "file_rows_wave2.jsonl")):
        for ln in open(os.path.join(HERE, "file_rows_wave2.jsonl")):
            d = json.loads(ln)
            w2files[(d["slug"], d["path"])] = d
    diffs2 = defaultdict(dict)
    if os.path.exists(os.path.join(HERE, "diff_rows_wave2.jsonl")):
        for ln in open(os.path.join(HERE, "diff_rows_wave2.jsonl")):
            d = json.loads(ln)
            diffs2[d["slug"]][d["path"]] = d
    # module remediation in wave0->wave1 per repo
    by_repo = defaultdict(list)
    for r in files:
        by_repo[r["slug"]].append(r)
    results = []
    func_by = defaultdict(list)
    for r in funcs:
        func_by[r["slug"]].append(r)
    for slug, rr in sorted(by_repo.items()):
        safe = bfa.safe_name(slug)
        if safe not in w2funcs:
            continue
        cx2 = w2funcs[safe]
        mods = defaultdict(lambda: {"cx0": 0, "cx1": 0, "loc0": 0, "churn": 0, "files": set()})
        for r in rr:
            m = r["module"]
            if r["in_w0"]:
                mods[m]["cx0"] += r["cx0"]
                mods[m]["loc0"] += r["loc0"]
            if r["in_w1"]:
                mods[m]["cx1"] += r["cx1"]
            mods[m]["churn"] += r["churn_add"] + r["churn_del"]
            mods[m]["files"].add(r["path"])
        # wave1->wave2 emergence per module
        em2 = Counter()
        for (fp, fn), cx in cx2.items():
            # emerged at wave2 = violating now, not violating at wave1
            m = bfa.module_of(fp)
            em2[m] += 1  # placeholder; matched below
        # proper matching: violation at wave2 minus violations present at wave1
        cf1 = {}
        for r in func_by[slug]:
            if r["in1"]:
                cf1[(r["file"], r["func"])] = r["cx1"]
        emerged2 = Counter()
        for (fp, fn), cx in cx2.items():
            if (fp, fn) not in cf1:
                emerged2[bfa.module_of(fp)] += 1
        churn2 = Counter()
        for p, d in diffs2.get(slug, {}).items():
            churn2[bfa.module_of(p)] += d["added"] + d["deleted"]
        for m, st in mods.items():
            if st["loc0"] < 500:
                continue
            drop = st["cx0"] - st["cx1"]
            results.append({
                "slug": slug, "module": m, "cx0": st["cx0"], "cx1": st["cx1"], "drop": drop,
                "loc0": st["loc0"], "churn01": st["churn"],
                "emerged12": emerged2.get(m, 0), "churn12": churn2.get(m, 0),
                "remediated": drop >= 3 and st["cx0"] >= 4,
                "stable": abs(drop) <= 1 and st["cx0"] >= 4,
            })
    with open(os.path.join(HERE, "analysis", "wave2_module_rows.jsonl"), "w") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")
    rem = [r for r in results if r["remediated"]]
    stb = [r for r in results if r["stable"]]
    print(f"modules: {len(results)}, remediated {len(rem)}, stable {len(stb)}")
    def rate(rows):
        e = sum(r["emerged12"] for r in rows)
        c = sum(max(r["churn12"], 1) for r in rows)
        return e, c
    if rem and stb:
        e1, c1 = rate(rem)
        e0, c0 = rate(stb)
        print(f"remediated: {e1} emerged / {c1} churn lines = {1000*e1/max(c1,1):.2f}/Kline")
        print(f"stable:     {e0} emerged / {c0} churn lines = {1000*e0/max(c0,1):.2f}/Kline")
    # within-repo contrast
    def val(x):
        return x["emerged12"] / max(x["churn12"], 50)
    contrast = af.within_repo_contrast(results, lambda x: x["remediated"], lambda x: x["stable"], val, min_n=1)
    print("within-repo contrast:", {k: v for k, v in contrast.items() if k != "deltas"})
    # File-level recurrence: files with in-place resolution in wave0->wave1.
    # Does the violation stay gone at wave2, or does complexity creep back?
    recur = {"repos": 0, "remediated_files": 0, "recurred": 0, "still_clean": 0,
             "control_emergence": 0, "control_files": 0, "details": []}
    by_repo2 = defaultdict(list)
    for r in funcs:
        by_repo2[r["slug"]].append(r)
    for slug, fr in sorted(by_repo2.items()):
        safe = bfa.safe_name(slug)
        if safe not in w2funcs:
            continue
        cx2 = w2funcs[safe]
        fl = [x for x in files if x["slug"] == slug]
        survives = {x["path"] for x in fl if x["in_w1"]}
        # per-file resolution in place: violating funcs at wave0 gone at wave1, file survives
        perfile0 = Counter()
        perfile1 = Counter()
        for r in fr:
            if r["in0"]:
                perfile0[r["file"]] += 1
            if r["in1"]:
                perfile1[r["file"]] += 1
        remediated, control = [], []
        for fp, n0 in perfile0.items():
            if fp in survives and n0 > 0 and perfile1.get(fp, 0) == 0:
                remediated.append(fp)
        for x in fl:
            if x["in_w1"] and x["cx0"] == 0 and x["cx1"] == 0:
                control.append(x["path"])
        rec = still = cemerg = 0
        for fp in remediated:
            viol2 = any(f == fp for (f, _fn) in cx2)
            if viol2:
                rec += 1
            else:
                still += 1
        cemerg = sum(1 for fp in control if any(f == fp for (f, _fn) in cx2))
        recur["repos"] += 1
        recur["remediated_files"] += len(remediated)
        recur["recurred"] += rec
        recur["still_clean"] += still
        recur["control_files"] += len(control)
        recur["control_emergence"] += cemerg
        recur["details"].append({"slug": slug, "remediated": len(remediated), "recurred": rec, "still_clean": still,
                                 "control": len(control), "control_emergence": cemerg})
    print("file-level recurrence:", {k: v for k, v in recur.items() if k != "details"})
    with open(os.path.join(HERE, "analysis", "q3_recurrence.json"), "w") as f:
        json.dump(recur, f, indent=1)
    with open(os.path.join(HERE, "analysis", "q3_results.json"), "w") as f:
        json.dump({"n_modules": len(results), "contrast": {k: v for k, v in contrast.items() if k != "deltas"},
                   "deltas": contrast["deltas"],
                   "remediated_rate": 1000 * rate(rem)[0] / max(rate(rem)[1], 1) if rem else None,
                   "stable_rate": 1000 * rate(stb)[0] / max(rate(stb)[1], 1) if stb else None}, f, indent=1)


if __name__ == "__main__":
    main()
