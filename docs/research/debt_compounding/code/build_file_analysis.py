#!/usr/bin/env python3
"""Build the matched file-level analysis panel from extraction outputs.

Inputs: file_rows.jsonl, diff_rows.jsonl, edge_rows.jsonl, raw/*.check.out.
Output: filelevel_panel.jsonl — one row per canonical file per repo, with
wave0/wave1 violation state, churn, module assignment and neighbor features.
Also writes function-level complexity rows for the gross/net decomposition.
"""
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
CX_RE = re.compile(r"function '([^']+)' cognitive complexity (\d+)")


def safe_name(slug):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", slug)


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    for ln in open(path):
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            pass
    return out


def load_violations():
    """viol[slug][wave][path] = {rule:count}; funcs[slug][wave][(path,func)] = complexity"""
    viol, funcs = defaultdict(lambda: defaultdict(dict)), defaultdict(lambda: defaultdict(dict))
    rawdir = os.path.join(HERE, "raw")
    for fn in os.listdir(rawdir):
        if not fn.endswith(".check.out"):
            continue
        base = fn[:-len(".check.out")]
        m = re.match(r"(.+)_w([01])$", base)
        if not m:
            continue
        safeslug, wave = m.group(1), int(m.group(2))
        try:
            doc = json.load(open(os.path.join(rawdir, fn)))
        except Exception:
            continue
        per = defaultdict(Counter)
        cx = {}
        for v in doc.get("violations", []):
            f = v.get("file", "")
            per[f][v["rule"]] += 1
            if v["rule"] == "FUNC.COGNITIVE_COMPLEXITY":
                mm = CX_RE.search(v.get("message", ""))
                if mm:
                    cx[(f, mm.group(1))] = int(mm.group(2))
        viol[safeslug][wave] = {f: dict(c) for f, c in per.items()}
        funcs[safeslug][wave] = cx
    return viol, funcs


def module_of(path, depth=2):
    parts = path.split("/")
    if len(parts) <= depth:
        return parts[0] if len(parts) > 1 else "(root)"
    return "/".join(parts[:depth])


def main():
    files = load_jsonl(os.path.join(HERE, "file_rows.jsonl"))
    diffs = load_jsonl(os.path.join(HERE, "diff_rows.jsonl"))
    edges = load_jsonl(os.path.join(HERE, "edge_rows.jsonl"))
    viol, funcs = load_violations()
    by_slug_files = defaultdict(lambda: defaultdict(dict))
    for r in files:
        by_slug_files[r["slug"]][r["wave"]][r["path"]] = r
    diff_by = defaultdict(dict)
    renames = defaultdict(dict)
    for d in diffs:
        key = d["path"]
        diff_by[(d["slug"], key)] = d
        if d["status"] == "R" and d.get("old_path"):
            renames[d["slug"]][d["old_path"]] = d["path"]
    edge_rows = {}
    for e in edges:
        edge_rows[(e["slug"], e["wave"])] = e
    out_rows = []
    func_rows = []
    for slug, waves in sorted(by_slug_files.items()):
        safe = safe_name(slug)
        if 0 not in waves or 1 not in waves:
            continue
        f0, f1 = waves[0], waves[1]
        v0 = viol.get(safe, {}).get(0, {})
        v1 = viol.get(safe, {}).get(1, {})
        inv_rename = {new: old for old, new in renames[slug].items()}
        churn = {}
        for p, d in diff_by.items():
            if p[0] == slug:
                churn[p[1]] = (d["added"], d["deleted"], d["status"])
        # module debt at wave0: violations per KLOC by module (complexity only and all-rule)
        modloc = Counter()
        modcx = Counter()
        modsatd = Counter()
        for p, rec in f0.items():
            m = module_of(p)
            modloc[m] += rec["loc"]
            modcx[m] += v0.get(p, {}).get("FUNC.COGNITIVE_COMPLEXITY", 0)
            modsatd[m] += rec.get("satd", 0)
        # neighbors at wave0
        adj = defaultdict(set)
        er = edge_rows.get((slug, 0))
        if er:
            for a, b in er["edges"]:
                adj[a].add(b)
                adj[b].add(a)
        all_paths = set(f0) | set(f1)
        for p1 in sorted(all_paths):
            p0 = inv_rename.get(p1, p1)
            in0, in1 = p0 in f0, p1 in f1
            r0 = f0.get(p0, {})
            r1 = f1.get(p1, {})
            vv0 = v0.get(p0, {})
            vv1 = v1.get(p1, {})
            ch = churn.get(p1, (0, 0, ""))
            if not in1 and p0 in churn:
                ch = churn.get(p0, ch)
            status = "M"
            if in0 and not in1:
                status = "D"
            elif not in0 and in1:
                status = "A"
            elif p0 != p1:
                status = "R"
            nb = adj.get(p0 if in0 else p1, set())
            nb_viol = sum(1 for n in nb if v0.get(n, {}).get("FUNC.COGNITIVE_COMPLEXITY", 0) > 0)
            rec = {
                "slug": slug, "path": p1 if in1 else p0, "path0": p0, "status": status,
                "in_w0": in0, "in_w1": in1,
                "loc0": r0.get("loc", 0), "loc1": r1.get("loc", 0),
                "satd0": r0.get("satd", 0), "satd1": r1.get("satd", 0),
                "cx0": vv0.get("FUNC.COGNITIVE_COMPLEXITY", 0), "cx1": vv1.get("FUNC.COGNITIVE_COMPLEXITY", 0),
                "sf8_0": vv0.get("SF.8", 0), "sf8_1": vv1.get("SF.8", 0),
                "chain0": vv0.get("Lakos.ChainLength", 0), "chain1": vv1.get("Lakos.ChainLength", 0),
                "god0": vv0.get("Lakos.GodHeader", 0), "god1": vv1.get("Lakos.GodHeader", 0),
                "churn_add": ch[0], "churn_del": ch[1],
                "module": module_of(p1 if in1 else p0),
                "mod_loc0": modloc[module_of(p1 if in1 else p0)],
                "mod_cx_per_kloc0": 1000 * modcx[module_of(p1 if in1 else p0)] / max(modloc[module_of(p1 if in1 else p0)], 1),
                "mod_satd_per_kloc0": 1000 * modsatd[module_of(p1 if in1 else p0)] / max(modloc[module_of(p1 if in1 else p0)], 1),
                "n_neighbors0": len(nb), "n_violated_neighbors0": nb_viol,
            }
            out_rows.append(rec)
        # function-level complexity rows, canonicalized to wave1 paths
        cf0raw = funcs.get(safe, {}).get(0, {})
        cf1 = funcs.get(safe, {}).get(1, {})
        cf0 = {}
        for (fp, fn), cx in cf0raw.items():
            cf0[(renames[slug].get(fp, fp), fn)] = cx
        keys = set(cf0) | set(cf1)
        for (fp, fn) in sorted(keys):
            func_rows.append({"slug": slug, "file": fp, "func": fn,
                              "cx0": cf0.get((fp, fn), 0), "cx1": cf1.get((fp, fn), 0),
                              "in0": (fp, fn) in cf0, "in1": (fp, fn) in cf1})
    with open(os.path.join(HERE, "filelevel_panel.jsonl"), "w") as f:
        for r in out_rows:
            f.write(json.dumps(r) + "\n")
    with open(os.path.join(HERE, "funclevel_cx.jsonl"), "w") as f:
        for r in func_rows:
            f.write(json.dumps(r) + "\n")
    print(f"file rows: {len(out_rows)}, func rows: {len(func_rows)}, repos: {len(by_slug_files)}")


if __name__ == "__main__":
    main()
