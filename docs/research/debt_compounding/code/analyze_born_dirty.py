#!/usr/bin/env python3
"""Analyze first-version versus endpoint complexity for newly added endpoint-high files."""
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
IN_ROWS = os.path.join(HERE, "born_dirty_rows.jsonl")
OUT = os.path.join(HERE, "analysis", "born_dirty_results.json")
OUT_ROWS = os.path.join(HERE, "analysis", "born_dirty_rows_scored.jsonl")


def impurity_reason(slug, path):
    p = path.lower()
    base = p.rsplit("/", 1)[-1]
    if "sdcc/support/sdbinutils/" in p:
        return "embedded_binutils_sdbinutils"
    if "engine/dlib/src/mbedtls/" in p:
        return "embedded_mbedtls"
    if re.search(r"stm32[a-z0-9]*xx_hal", base):
        return "embedded_stm32_hal"
    if "cpukit/libfs/src/fatfs/" in p:
        return "embedded_fatfs"
    if base == "d3dx12.h":
        return "imported_microsoft_d3dx12"
    if slug == "OgguaX_Tickernel" and re.match(r"lua/src/l[a-z0-9_]*\.c$", p):
        return "embedded_lua_core"
    parts = p.split("/")
    if any(x in {"test", "tests", "testing", "unittest", "unittests", "testlib", "testutils"} for x in parts):
        return "test_tree"
    if any(re.search(r"[a-z0-9]tests?$", x) and x not in {"latest", "contest"} for x in parts):
        return "test_tree_camel_suffix"
    return ""


def load_rows():
    rows = []
    for ln in open(IN_ROWS):
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if r.get("status") != "ok" or "birth_cx_max" not in r:
            continue
        r["impurity"] = impurity_reason(r["slug"], r["path"])
        r["pure"] = not r["impurity"]
        rows.append(r)
    return rows


def summarize(rows):
    if not rows:
        return {}
    born = [r["born_high"] for r in rows]
    return {
        "n": len(rows),
        "born_high": int(sum(born)),
        "born_high_share": float(np.mean(born)),
        "grown_dirty": int(len(rows) - sum(born)),
        "birth_cx_max_median": float(np.median([r["birth_cx_max"] for r in rows])),
        "birth_cx_max_q90": float(np.quantile([r["birth_cx_max"] for r in rows], 0.9)),
        "endpoint_cx_max_median": float(np.median([r["endpoint_cx_max"] for r in rows])),
        "age_days_median": float(np.median([r["age_days_at_wave1"] for r in rows])),
    }


def by_age(rows):
    out = []
    for lo, hi in [(0, 7), (7, 14), (14, 30), (30, 999)]:
        z = [r for r in rows if lo <= r["age_days_at_wave1"] < hi]
        if z:
            out.append({"band": f"{lo}-{hi if hi < 999 else 'inf'}", **summarize(z)})
    return out


def repo_shares(rows):
    out = []
    by = defaultdict(list)
    for r in rows:
        by[r["slug"]].append(r)
    for slug, z in by.items():
        out.append({"slug": slug, "n": len(z), "born_share": float(np.mean([r["born_high"] for r in z])),
                    "median_age": float(np.median([r["age_days_at_wave1"] for r in z]))})
    return sorted(out, key=lambda x: -x["n"])


def main():
    rows = load_rows()
    pure = [r for r in rows if r["pure"]]
    suspect = [r for r in rows if not r["pure"]]
    status_counts = Counter()
    for ln in open(IN_ROWS):
        try:
            status_counts[json.loads(ln).get("status")] += 1
        except json.JSONDecodeError:
            pass
    result = {
        "coverage": {"row_statuses": dict(status_counts), "scored": len(rows), "pure": len(pure),
                     "suspect_excluded": len(suspect)},
        "raw_all_scored": summarize(rows),
        "pure_subset": summarize(pure),
        "suspect_subset": summarize(suspect),
        "impurity_counts": dict(Counter(r["impurity"] for r in suspect)),
        "pure_by_age": by_age(pure),
        "raw_by_age": by_age(rows),
        "pure_birth_bands": {
            band: {"n": len(z), "born_high_share": float(np.mean([r["born_high"] for r in z])) if z else None}
            for band, z in {
                "birth_0_9": [r for r in pure if r["birth_cx_max"] < 10],
                "birth_10_24": [r for r in pure if 10 <= r["birth_cx_max"] < 25],
                "birth_25_39": [r for r in pure if 25 <= r["birth_cx_max"] < 40],
                "birth_40plus": [r for r in pure if r["birth_cx_max"] >= 40],
            }.items()
        },
        "pure_repo_shares_top": repo_shares(pure)[:30],
        "pure_examples": {
            "grown_dirty": [
                {k: r[k] for k in ["slug", "path", "birth_cx_max", "endpoint_cx_max", "birth_cx_sum", "endpoint_cx_sum", "age_days_at_wave1"]}
                for r in sorted([r for r in pure if not r["born_high"]], key=lambda x: -x["endpoint_cx_max"])[:12]
            ],
            "born_high": [
                {k: r[k] for k in ["slug", "path", "birth_cx_max", "endpoint_cx_max", "birth_cx_sum", "endpoint_cx_sum", "age_days_at_wave1"]}
                for r in sorted([r for r in pure if r["born_high"]], key=lambda x: -x["endpoint_cx_max"])[:12]
            ],
        },
    }
    # Simple exposure-time check: born share should not be only files added in the last days.
    for min_age in [1, 7, 14, 30]:
        z = [r for r in pure if r["age_days_at_wave1"] >= min_age]
        result[f"pure_age_at_least_{min_age}d"] = summarize(z)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(result, f, indent=1)
    with open(OUT_ROWS, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(result, indent=1)[:12000])


if __name__ == "__main__":
    main()
