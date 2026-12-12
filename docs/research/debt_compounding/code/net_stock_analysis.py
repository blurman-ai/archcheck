#!/usr/bin/env python3
"""Descriptive net stock change between the two baseline snapshots."""
import csv
import json
import math
import os
import statistics

import analyze_debt_compounding as base

HERE = os.path.dirname(os.path.abspath(__file__))


def quantiles(vals):
    vals = sorted(vals)
    return {
        "p25": vals[len(vals)//4], "median": vals[len(vals)//2], "p75": vals[3*len(vals)//4],
        "positive_frac": sum(v > 0 for v in vals) / len(vals), "negative_frac": sum(v < 0 for v in vals) / len(vals),
    }


def main():
    rows = base.build_rows(os.path.join(HERE, "wave_panel.tsv"), os.path.join(HERE, "snapshot_rows.jsonl"))
    byrepo = {}
    for row in rows:
        byrepo.setdefault(row["slug"], {})[row["wave_i"]] = row
    out = []
    for slug, pair in sorted(byrepo.items()):
        if 0 not in pair or 1 not in pair:
            continue
        a, b = pair[0], pair[1]
        rec = {"slug": slug, "role": a["role"]}
        for name, key in (("complexity", "cx_stock"), ("satd", "satd_stock")):
            count0 = a[key] * a["size_kloc"]
            count1 = b[key] * b["size_kloc"]
            rec[name + "_count0"] = count0
            rec[name + "_count1"] = count1
            rec[name + "_net"] = count1 - count0
            rec[name + "_density0"] = a[key]
            rec[name + "_density_change"] = b[key] - a[key]
        rec["edge_density_change"] = b["edge_density"] - a["edge_density"]
        rec["clone_share_change"] = (b["clone_share"] - a["clone_share"]
                                     if math.isfinite(a["clone_share"]) and math.isfinite(b["clone_share"]) else "")
        rec["size_growth"] = b["size_kloc"] / a["size_kloc"] - 1 if a["size_kloc"] else ""
        out.append(rec)
    keys = list(out[0])
    with open(os.path.join(HERE, "analysis", "net_stock_change.tsv"), "w", newline="") as f:
        writer = csv.DictWriter(f, keys, delimiter="\t")
        writer.writeheader()
        writer.writerows(out)
    summary = {"repos": len(out), "distributions": {}, "baseline_tertiles": {}}
    for key in ["complexity_net", "satd_net", "complexity_density_change", "satd_density_change",
                "edge_density_change", "clone_share_change", "size_growth"]:
        vals = [float(r[key]) for r in out if r.get(key) not in (None, "")]
        summary["distributions"][key] = quantiles(vals)
    for metric in ["complexity", "satd"]:
        vals = sorted((r[metric + "_density0"], r[metric + "_density_change"]) for r in out)
        n = len(vals)
        groups = [vals[:n//3], vals[n//3:2*n//3], vals[2*n//3:]]
        summary["baseline_tertiles"][metric] = [
            {"tertile": i + 1, "n": len(g), "median_density_change": statistics.median(x[1] for x in g),
             "positive_frac": sum(x[1] > 0 for x in g) / len(g),
             "stock_min": g[0][0], "stock_max": g[-1][0]}
            for i, g in enumerate(groups)
        ]
    with open(os.path.join(HERE, "analysis", "net_stock_summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
