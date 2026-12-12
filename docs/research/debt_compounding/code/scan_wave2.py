#!/usr/bin/env python3
"""Scan wave2 snapshots (+8 weeks after wave1) for the refactoring-recurrence substudy (Q3).

Per repo: fresh partial clone, fetch wave1+wave2 SHAs, checkout wave1 to materialize
blobs, checkout wave2, measure per-file rows, run pinned archcheck check at wave2,
and compute the wave1->wave2 numstat diff for C/C++ paths. Resumable per slug.
"""
import argparse
import csv
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scan_snapshots as ss
import extract_filepanel as ef

SCRATCH = os.path.join(HERE, "scratch_wave2")
RAW2 = os.path.join(HERE, "raw_wave2")
OUT_FILES = os.path.join(HERE, "file_rows_wave2.jsonl")
OUT_DIFF = os.path.join(HERE, "diff_rows_wave2.jsonl")
OUT_STATUS = os.path.join(HERE, "wave2_status.jsonl")


def process(slug, sha1, sha2, args):
    url, _ = ss.github_url(slug)
    safe = ss.safe_name(slug)
    repo_dir = os.path.join(SCRATCH, safe)
    status = {"slug": slug, "status": "ok", "dur_s": 0.0}
    start = time.time()
    try:
        if os.path.exists(repo_dir):
            shutil.rmtree(repo_dir, ignore_errors=True)
        err = ss.prepare_repo(repo_dir, url)
        if err:
            status.update(status="init_failed", error=err[:200])
            return status
        fetch = ef.git(repo_dir, ["fetch", "-q", "--filter=blob:none", "--no-tags", "origin", sha1, sha2],
                       timeout=args.fetch_timeout)
        if fetch["rc"] != 0:
            status.update(status="fetch_failed", error=" ".join(fetch["err"].split())[:300])
            return status
        for sha in (sha1, sha2):
            co = ef.git(repo_dir, ["checkout", "-q", "-f", "--detach", sha], timeout=args.checkout_timeout)
            if co["rc"] != 0:
                status.update(status="checkout_failed", error=" ".join(co["err"].split())[:200])
                return status
        files = ef.measure_detailed(repo_dir)
        # archcheck check at wave2
        os.makedirs(RAW2, exist_ok=True)
        time_path = os.path.join(RAW2, f"{safe}_w2.check.time")
        res = ss.run_archcheck(["--format", "json", repo_dir], cwd=repo_dir, time_path=time_path,
                               timeout=args.scan_timeout, memcap_kb=args.memcap_kb)
        with open(os.path.join(RAW2, f"{safe}_w2.check.out"), "w") as f:
            f.write(res["out"])
        with open(os.path.join(RAW2, f"{safe}_w2.check.err"), "w") as f:
            f.write(res["err"])
        rows = [{"slug": slug, "wave": 2, "path": r["path"], "loc": r["loc"], "satd": r["satd"]} for r in files]
        ef.append_jsonl(OUT_FILES, rows)
        ns = ef.git(repo_dir, ["diff", "--numstat", "-z", "-M", sha1, sha2, "--"] + ef.PATHSPEC, timeout=300)
        numrows = ef.parse_numstat_z(ns["out"]) if ns["rc"] == 0 else []
        paths1 = set()  # not needed for wave2 analysis; status inference skipped
        diff_rows = [{"slug": slug, **r} for r in numrows]
        ef.append_jsonl(OUT_DIFF, diff_rows)
        status["n_files"] = len(rows)
        status["n_diff"] = len(diff_rows)
    except Exception as exc:
        status.update(status="exception", error=str(exc)[:300])
    finally:
        status["dur_s"] = round(time.time() - start, 1)
        if not args.keep:
            shutil.rmtree(repo_dir, ignore_errors=True)
        ef.append_jsonl(OUT_STATUS, [status])
    return status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-repos", type=int, default=0)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--fetch-timeout", type=int, default=600)
    ap.add_argument("--checkout-timeout", type=int, default=600)
    ap.add_argument("--scan-timeout", type=int, default=300)
    ap.add_argument("--memcap-kb", type=int, default=3 * 1024 * 1024)
    ap.add_argument("--slugs", default="", help="comma list; default all sampled repos with wave2 shas")
    args = ap.parse_args()
    os.makedirs(SCRATCH, exist_ok=True)
    wave2 = {}
    for r in csv.DictReader(open(os.path.join(HERE, "wave2_shas.tsv")), delimiter="\t"):
        wave2[r["slug"]] = (r["sha"], int(r["ts"]))
    wave1 = {}
    for r in csv.DictReader(open(os.path.join(HERE, "wave_panel.tsv")), delimiter="\t"):
        if r["wave"] == "1":
            wave1[r["slug"]] = r["baseline_sha"]
    sample = [r["slug"] for r in csv.DictReader(open(os.path.join(HERE, "sample_repos.tsv")), delimiter="\t")]
    done = set()
    if os.path.exists(OUT_STATUS):
        for ln in open(OUT_STATUS):
            try:
                d = json.loads(ln)
                if d.get("status") == "ok":
                    done.add(d["slug"])
            except json.JSONDecodeError:
                pass
    todo = [s for s in sample if s in wave2 and s in wave1 and s not in done]
    if args.slugs:
        wanted = set(args.slugs.split(","))
        todo = [s for s in todo if s in wanted]
    if args.max_repos:
        todo = todo[:args.max_repos]
    print(f"wave2 todo={len(todo)} done={len(done)}", flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process, s, wave1[s], wave2[s][0], args): s for s in todo}
        n = 0
        for fut in as_completed(futs):
            res = fut.result()
            n += 1
            print(f"[{n}/{len(futs)}] {res['slug']}: {res['status']} dur={res.get('dur_s')}s "
                  f"files={res.get('n_files', '')} {res.get('error', '')}", flush=True)


if __name__ == "__main__":
    main()
