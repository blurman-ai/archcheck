#!/usr/bin/env python3
"""Build the repo-wave outcome panel and an outcome-blind snapshot sample.

Design:
  wave 0: baseline commit is the latest commit before event-10w; outcome k=-10..-3.
  wave 1: baseline commit is the latest commit before the event; outcome k=0..7.

The two outcome windows do not overlap. Counts are the weighted sampled-commit sums
already built in experiments/rerun_2026-11/estimates/panel.tsv.
"""
import argparse
import csv
import hashlib
import os
import random
from collections import defaultdict

WEEK = 7 * 86400
HERE = os.path.dirname(os.path.abspath(__file__))
RUN = os.path.join(os.path.dirname(HERE), "rerun_2026-11")
EST = os.path.join(RUN, "estimates")

COUNT_FIELDS = [
    "n_complexity", "n_bool_field", "n_flag_arg", "n_newclone", "n_satd",
    "n_added_edges", "n_removed_edges", "n_new_cross_area", "n_new_god_headers",
    "n_grown_cycles", "n_test",
]
SKIP_FIELDS = [
    "skip_mem_cap", "skip_blob_missing", "skip_bulk",
    "skip_parentless_or_shallow_boundary", "skip_slow_repo", "skip_timeout",
    "skip_empty_output", "skip_rename_bulk",
]


def fnum(row, name):
    try:
        return float(row.get(name, 0) or 0)
    except ValueError:
        return 0.0


def load_cohorts(path):
    out = {}
    with open(path) as f:
        for row in csv.DictReader(f, delimiter="\t"):
            out[row["repo"]] = {
                "role": row["role"],
                "event_ts": int(row["event_ts"]),
                "owner": row["owner"],
            }
    return out


def load_commits(path, repos):
    commits = defaultdict(list)
    with open(path) as f:
        for row in csv.DictReader(f, delimiter="\t"):
            repo = row["repo"]
            if repo in repos:
                commits[repo].append((int(row["ts"]), row["sha"]))
    for repo in commits:
        commits[repo].sort()
    return commits


def aggregate_panel(rows, ks):
    out = defaultdict(float)
    for row in rows:
        if int(row["k"]) not in ks:
            continue
        out["n_commits_census"] += int(row["n_commits_census"])
        for name in ("commits", "kloc", "agent"):
            out[name] += fnum(row, name + "_w")
        for name in COUNT_FIELDS + SKIP_FIELDS:
            out[name] += fnum(row, name + "_w")
    total = out["commits"] + sum(out[x] for x in SKIP_FIELDS)
    out["memcap_frac"] = out["skip_mem_cap"] / total if total else 0.0
    out["missing_frac"] = sum(out[x] for x in SKIP_FIELDS) / total if total else 0.0
    return out


def choose_baseline(commits, lower_ts, boundary_ts):
    candidates = [(ts, sha) for ts, sha in commits if lower_ts <= ts < boundary_ts]
    if not candidates:
        return "", "", ""
    ts, sha = max(candidates)
    return sha, str(ts), f"{(boundary_ts - ts) / 86400.0:.3f}"


def write_wave_panel(cohorts, commits, panel, out_path):
    fields = [
        "repo", "slug", "role", "owner", "event_ts", "wave",
        "baseline_sha", "baseline_ts", "baseline_age_days",
        "outcome_k_first", "outcome_k_last", "n_commits_census", "commits", "kloc", "agent_commits",
    ]
    fields += COUNT_FIELDS + SKIP_FIELDS + ["memcap_frac", "missing_frac"]
    windows = {
        0: (set(range(-10, -2)), -10, -3),
        1: (set(range(0, 8)), 0, 7),
    }
    rows = []
    for repo in sorted(panel):
        meta = cohorts[repo]
        event_ts = meta["event_ts"]
        for wave, (ks, kfirst, klast) in windows.items():
            if wave == 0:
                lower = event_ts - 12 * WEEK
                boundary = event_ts - 10 * WEEK
            else:
                lower = event_ts - 4 * WEEK
                boundary = event_ts
            sha, ts, age = choose_baseline(commits[repo], lower, boundary)
            agg = aggregate_panel(panel[repo], ks)
            row = {
                "repo": repo,
                "slug": os.path.basename(repo),
                "role": meta["role"],
                "owner": meta["owner"],
                "event_ts": event_ts,
                "wave": wave,
                "baseline_sha": sha,
                "baseline_ts": ts,
                "baseline_age_days": age,
                "outcome_k_first": kfirst,
                "outcome_k_last": klast,
                "n_commits_census": int(agg["n_commits_census"]),
                "commits": agg["commits"],
                "kloc": agg["kloc"],
                "agent_commits": agg["agent"],
                "memcap_frac": agg["memcap_frac"],
                "missing_frac": agg["missing_frac"],
            }
            for name in COUNT_FIELDS + SKIP_FIELDS:
                row[name] = agg[name]
            rows.append(row)
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    return rows


def eligible_pairs(rows):
    by_repo = defaultdict(dict)
    for row in rows:
        by_repo[row["repo"]][int(row["wave"])] = row
    out = []
    for repo, waves in by_repo.items():
        if 0 not in waves or 1 not in waves:
            continue
        ok = True
        for wave in (0, 1):
            row = waves[wave]
            if not row["baseline_sha"]:
                ok = False
            if float(row["commits"]) < 10.0 or float(row["kloc"]) < 1.0:
                ok = False
            if float(row["memcap_frac"]) > 0.25:
                ok = False
        if ok:
            out.append((repo, waves))
    return out


def stable_tie(text):
    return hashlib.sha256(text.encode()).hexdigest()


def choose_sample(pairs, target, seed):
    """Stratify by role and outcome-volume tercile, then take a fixed random subset.

    Ordering is random across strata, so a partially completed run is still an
    outcome-blind random subset of the predefined sample.
    """
    enriched = []
    for repo, waves in pairs:
        volume = float(waves[0]["kloc"]) + float(waves[1]["kloc"])
        enriched.append((repo, waves[0]["role"], volume))
    volumes = sorted(x[2] for x in enriched)
    q1 = volumes[len(volumes) // 3]
    q2 = volumes[(2 * len(volumes)) // 3]

    def band(volume):
        return 0 if volume <= q1 else 1 if volume <= q2 else 2

    strata = defaultdict(list)
    for repo, role, volume in enriched:
        strata[(role, band(volume))].append((repo, volume))
    rng = random.Random(seed)
    for key in strata:
        strata[key].sort(key=lambda x: (stable_tie(f"{seed}:{x[0]}"), x[0]))
    total = sum(len(v) for v in strata.values())
    selected = []
    allocated = 0
    quotas = {}
    for key, values in sorted(strata.items()):
        exact = target * len(values) / total
        n = max(1, int(exact))
        quotas[key] = n
        allocated += n
    # Distribute the remainder by fractional part, then fill/trim deterministically.
    while allocated < target:
        best = max(strata, key=lambda k: (target * len(strata[k]) / total) - quotas.get(k, 0))
        quotas[best] += 1
        allocated += 1
    while allocated > target:
        candidates = [k for k, n in quotas.items() if n > 1]
        worst = min(candidates, key=lambda k: (target * len(strata[k]) / total) - quotas.get(k, 0))
        quotas[worst] -= 1
        allocated -= 1
    for key, values in sorted(strata.items()):
        for repo, volume in values[:quotas[key]]:
            selected.append({
                "repo": repo,
                "slug": os.path.basename(repo),
                "role": key[0],
                "activity_band": key[1],
                "outcome_kloc_2waves": volume,
                "stratum_size": len(values),
            })
    rng.shuffle(selected)
    for i, row in enumerate(selected, 1):
        row["sample_order"] = i
    return selected


def write_sample(rows, path):
    fields = ["sample_order", "repo", "slug", "role", "activity_band", "outcome_kloc_2waves", "stratum_size"]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=180)
    parser.add_argument("--seed", type=int, default=20261212)
    args = parser.parse_args()

    cohorts = load_cohorts(os.path.join(RUN, "cohorts.tsv"))
    commits = load_commits(os.path.join(RUN, "window_worklist.tsv"), cohorts)
    panel = defaultdict(list)
    with open(os.path.join(EST, "panel.tsv")) as f:
        for row in csv.DictReader(f, delimiter="\t"):
            if row["repo"] in cohorts:
                panel[row["repo"]].append(row)

    wave_path = os.path.join(HERE, "wave_panel.tsv")
    rows = write_wave_panel(cohorts, commits, panel, wave_path)
    pairs = eligible_pairs(rows)
    sample = choose_sample(pairs, min(args.target, len(pairs)), args.seed)
    write_sample(sample, os.path.join(HERE, "sample_repos.tsv"))
    print(f"wave_rows={len(rows)} repos={len(panel)} eligible_pairs={len(pairs)} sample={len(sample)}")
    print(f"wrote {wave_path} and sample_repos.tsv")


if __name__ == "__main__":
    main()
