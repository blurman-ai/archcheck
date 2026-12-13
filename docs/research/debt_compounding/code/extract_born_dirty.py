#!/usr/bin/env python3
"""Extract first-version complexity for files that are new in wave1 and endpoint-high.

For each wave0->wave1 added file with wave1 max cognitive complexity >= threshold,
find the latest addition commit of that exact path inside the interval, materialize
that first version, and score it with the same token-level complexity implementation.
Repository rows are appended only after completion, making the scan resumable.
"""
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scan_snapshots as ss
from extract_cxpanel import CX_DUMP, append_jsonl, fetch_blobs, init_repo, load_jsonl

SCRATCH = os.path.join(HERE, "scratch_born_dirty")
OUT_ROWS = os.path.join(HERE, "born_dirty_rows.jsonl")
OUT_STATUS = os.path.join(HERE, "born_dirty_status.jsonl")
THRESH = 40


def git(repo, args, timeout=120):
    return ss.run_group(["git", "-C", repo] + args, timeout=timeout,
                        env={**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"})


def load_targets():
    cx = {}
    for d in load_jsonl(os.path.join(HERE, "cxpanel_file_rows.jsonl")):
        cx[(d["slug"], d["wave"], d["path"])] = d
    out = defaultdict(list)
    for r in load_jsonl(os.path.join(HERE, "filelevel_panel.jsonl")):
        if r["slug"] == "SteamTracking_GameTracking-Deadlock":
            continue
        if not (r["status"] == "A" and r["in_w1"] and r["loc1"] >= 10):
            continue
        s = cx.get((r["slug"], 1, r["path"]))
        if not s or s["cx_max"] < THRESH:
            continue
        out[r["slug"]].append({"path": r["path"], "endpoint_cx_max": s["cx_max"], "endpoint_cx_sum": s["cx_sum"],
                               "endpoint_n_functions": s["n_functions"], "endpoint_loc": r["loc1"],
                               "mod_cx_per_kloc0": r.get("mod_cx_per_kloc0", 0)})
    waves = defaultdict(dict)
    for r in csv.DictReader(open(os.path.join(HERE, "wave_panel.tsv")), delimiter="\t"):
        if r["slug"] in out and r["wave"] in ("0", "1"):
            waves[r["slug"]][int(r["wave"])] = {"sha": r["baseline_sha"], "ts": int(r["baseline_ts"])}
    return {slug: rows for slug, rows in out.items() if 0 in waves.get(slug, {}) and 1 in waves.get(slug, {})}, waves


def cat_blob(repo, blob_id, timeout=60):
    proc = subprocess.Popen(["git", "-C", repo, "cat-file", "blob", blob_id], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), __import__("signal").SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        return {"rc": 124, "out": b"", "err": b"timeout"}
    return {"rc": proc.returncode, "out": out, "err": err}


def write_blob(repo, blob_id, dest_root, rel):
    res = cat_blob(repo, blob_id)
    if res["rc"] != 0:
        return False, res["err"].decode("utf-8", "replace")[:160]
    dest = os.path.join(dest_root, rel)
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(dest, "wb") as f:
        f.write(res["out"])
    return True, ""


def score_tree(root, paths, timeout=300):
    if not paths:
        return {}, []
    inp = b"\0".join(p.encode("utf-8", "surrogateescape") for p in sorted(paths)) + b"\0"
    proc = subprocess.Popen([CX_DUMP, root], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=False, start_new_session=True)
    try:
        out, err = proc.communicate(inp, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), __import__("signal").SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise RuntimeError("cx_dump timeout")
    if proc.returncode != 0:
        raise RuntimeError("cx_dump failed: " + err.decode("utf-8", "replace")[:200])
    by_file = defaultdict(list)
    errors = []
    for ln in out.decode("utf-8", "replace").splitlines():
        if not ln.strip():
            continue
        d = json.loads(ln)
        if d.get("kind") == "file_error":
            errors.append(d["path"])
        elif d.get("kind") == "function":
            by_file[d["path"]].append(d)
    stats = {}
    for p in paths:
        rows = by_file.get(p, [])
        cxs = [x["cx"] for x in rows]
        stats[p] = {"birth_n_functions": len(rows), "birth_cx_sum": sum(cxs), "birth_cx_max": max(cxs, default=0),
                    "birth_meaningful_loc": sum(x["meaningful_loc"] for x in rows),
                    "birth_read_error": p in errors}
    return stats, errors


def find_addition(repo, wave0, wave1, path):
    args = ["log", "--format=%H%x09%ct", "--diff-filter=A", "-n", "1", f"{wave0}..{wave1}", "--", path]
    res = git(repo, args, timeout=180)
    if res["rc"] != 0:
        return {"status": "log_error", "error": " ".join(res["err"].split())[:180]}
    line = res["out"].strip().splitlines()
    if not line:
        return {"status": "no_addition_found"}
    sha, sep, ts = line[0].partition("\t")
    return {"status": "ok", "birth_sha": sha, "birth_ts": int(ts or 0)}


def process_repo(slug, rows, waves, args):
    url, _ = ss.github_url(slug)
    safe = ss.safe_name(slug)
    base = os.path.join(SCRATCH, safe)
    repo = os.path.join(base, "repo")
    work = os.path.join(base, "birth")
    status = {"slug": slug, "status": "ok", "n_target": len(rows), "dur_s": 0.0}
    start = time.time()
    out_rows = []
    try:
        if os.path.exists(base):
            shutil.rmtree(base, ignore_errors=True)
        err = init_repo(repo, url)
        if err:
            status.update(status="init_failed", error=err[:200])
            return status, []
        w0, w1 = waves[slug][0], waves[slug][1]
        fetch = git(repo, ["fetch", "-q", "--depth", "1", "--filter=blob:none", "--no-tags", "origin", w1["sha"]],
                    timeout=args.fetch_timeout)
        if fetch["rc"] != 0:
            status.update(status="fetch_failed", error=" ".join(fetch["err"].split())[:200])
            return status, []
        since = max(0, w0["ts"] - 4 * 86400)
        deep = git(repo, ["fetch", "-q", "--filter=blob:none", "--no-tags", f"--shallow-since=@{since}",
                          "origin", w1["sha"]], timeout=args.fetch_timeout)
        if deep["rc"] != 0:
            status.update(status="deepen_failed", error=" ".join(deep["err"].split())[:200])
            return status, []
        have0 = git(repo, ["cat-file", "-e", w0["sha"] + "^{commit}"], timeout=30)
        if have0["rc"] != 0:
            deep2 = git(repo, ["fetch", "-q", "--filter=blob:none", "--no-tags", "--deepen", "3000", "origin", w1["sha"]],
                        timeout=args.fetch_timeout)
            have0 = git(repo, ["cat-file", "-e", w0["sha"] + "^{commit}"], timeout=30)
            if deep2["rc"] != 0 or have0["rc"] != 0:
                status.update(status="wave0_missing", error="wave0 not in deepened history")
                return status, []
        infos = []
        for rec in rows:
            z = find_addition(repo, w0["sha"], w1["sha"], rec["path"])
            rec2 = dict(rec)
            rec2.update(z)
            infos.append(rec2)
        found = [x for x in infos if x["status"] == "ok"]
        blob_by_path = {}
        for x in found:
            rev = git(repo, ["rev-parse", x["birth_sha"] + ":" + x["path"]], timeout=60)
            if rev["rc"] == 0:
                x["birth_blob"] = rev["out"].strip()
                blob_by_path[x["path"]] = x["birth_blob"]
            else:
                x["status"] = "birth_blob_missing"
                x["error"] = " ".join(rev["err"].split())[:160]
        ids = sorted(set(blob_by_path.values()))
        if ids:
            pref = fetch_blobs(repo, ids, args.fetch_timeout, args.blob_chunk)
            if pref["rc"] != 0:
                status.update(status="blob_fetch_failed", error=pref["error"])
                return status, []
        os.makedirs(work, exist_ok=True)
        scored_paths = []
        for x in found:
            if x.get("status") != "ok" or "birth_blob" not in x:
                continue
            ok, errtxt = write_blob(repo, x["birth_blob"], work, x["path"])
            if ok:
                scored_paths.append(x["path"])
            else:
                x["status"] = "birth_materialize_failed"
                x["error"] = errtxt
        stats, errors = score_tree(work, scored_paths)
        for x in infos:
            if x.get("status") == "ok" and x["path"] in stats:
                x.update(stats[x["path"]])
                x["born_high"] = x["birth_cx_max"] >= THRESH
                x["age_days_at_wave1"] = max(0.0, (w1["ts"] - x.get("birth_ts", w1["ts"])) / 86400.0)
                x["grown_or_born"] = "born_high" if x["born_high"] else "grown_dirty"
            x["slug"] = slug
            out_rows.append(x)
        status["n_found"] = len(found)
        status["n_scored"] = len(scored_paths)
        status["n_no_addition"] = sum(1 for x in infos if x["status"] == "no_addition_found")
    except Exception as exc:
        status.update(status="exception", error=str(exc)[:240])
        return status, []
    finally:
        status["dur_s"] = round(time.time() - start, 1)
        shutil.rmtree(base, ignore_errors=True)
    return status, out_rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--max-repos", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--fetch-timeout", type=int, default=240)
    ap.add_argument("--blob-chunk", type=int, default=200)
    args = ap.parse_args()
    os.makedirs(SCRATCH, exist_ok=True)
    targets, waves = load_targets()
    done = set()
    if os.path.exists(OUT_STATUS):
        for ln in open(OUT_STATUS):
            try:
                d = json.loads(ln)
                if d.get("status") == "ok":
                    done.add(d["slug"])
            except json.JSONDecodeError:
                pass
    only = {x for x in args.only.split(",") if x}
    todo = [s for s in sorted(targets) if s not in done and (not only or s in only)]
    if args.max_repos:
        todo = todo[:args.max_repos]
    print(f"born-dirty extraction todo={len(todo)} target_files={sum(len(targets[s]) for s in todo)}", flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(process_repo, slug, targets[slug], waves, args): slug for slug in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            slug = futs[fut]
            try:
                status, rows = fut.result()
            except Exception as exc:
                status, rows = {"slug": slug, "status": "worker_exception", "error": str(exc)[:240]}, []
            append_jsonl(OUT_ROWS, rows)
            append_jsonl(OUT_STATUS, [status])
            print(f"[{i}/{len(todo)}] {slug}: {status['status']} found={status.get('n_found')} scored={status.get('n_scored')} dur={status.get('dur_s')}s", flush=True)


if __name__ == "__main__":
    main()
