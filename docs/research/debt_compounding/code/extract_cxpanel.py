#!/usr/bin/env python3
"""Extract continuous per-function cognitive complexity for selected panel files.

The extraction is endpoint-based: shallow partial fetches of wave SHAs, exact-path
materialization with git restore, then the same token-level scorer used by archcheck.
Rows are appended only after a repository completes, so the scan is resumable by slug.
"""
import argparse
import csv
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scan_snapshots as ss

CX_DUMP = os.path.join(HERE, "cx_dump")
SCRATCH = os.path.join(HERE, "scratch_cxpanel")
OUT_FUNCS = os.path.join(HERE, "cxpanel_func_rows.jsonl")
OUT_FILES = os.path.join(HERE, "cxpanel_file_rows.jsonl")
OUT_STATUS = os.path.join(HERE, "cxpanel_status.jsonl")
write_lock = threading.Lock()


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


def append_jsonl(path, rows):
    if not rows:
        return
    with write_lock:
        with open(path, "a") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_z(data):
    return [x for x in data.split("\0") if x]


def git(repo, args, timeout=300, env=None):
    return ss.run_group(["git", "-C", repo] + args, timeout=timeout,
                        env=env or {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"})


def init_repo(repo_dir, url):
    os.makedirs(repo_dir, exist_ok=True)
    for cmd in (["git", "init", "-q", repo_dir],
                ["git", "-C", repo_dir, "remote", "add", "origin", url],
                ["git", "-C", repo_dir, "config", "filter.lfs.smudge", ""],
                ["git", "-C", repo_dir, "config", "filter.lfs.required", "false"]):
        res = ss.run_group(cmd, timeout=30, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if res["rc"] != 0:
            return res["err"]
    return None


def pathspec_bytes(paths):
    return b"".join(b":(literal)" + p.encode("utf-8", "surrogateescape") + b"\0" for p in sorted(paths))


def load_wave_inputs():
    panel = list(csv.DictReader(open(os.path.join(HERE, "wave_panel.tsv")), delimiter="\t"))
    sample = {r["slug"]: r for r in csv.DictReader(open(os.path.join(HERE, "sample_repos.tsv")), delimiter="\t")}
    shas = defaultdict(dict)
    for r in panel:
        if r["slug"] in sample:
            shas[r["slug"]][int(r["wave"])] = r["baseline_sha"]
    w2 = {}
    if os.path.exists(os.path.join(HERE, "wave2_shas.tsv")):
        for r in csv.DictReader(open(os.path.join(HERE, "wave2_shas.tsv")), delimiter="\t"):
            if r["slug"] in sample:
                w2[r["slug"]] = r["sha"]
    targets = defaultdict(lambda: {0: set(), 1: set(), 2: set()})
    for r in load_jsonl(os.path.join(HERE, "filelevel_panel.jsonl")):
        if r["status"] in ("M", "R") and r["in_w0"] and r["in_w1"] and r["churn_add"] + r["churn_del"] >= 5:
            targets[r["slug"]][0].add(r["path0"])
            targets[r["slug"]][1].add(r["path"])
        if r["status"] == "A" and r["in_w1"] and r["loc1"] >= 10:
            targets[r["slug"]][1].add(r["path"])
    w2files = defaultdict(set)
    for r in load_jsonl(os.path.join(HERE, "file_rows_wave2.jsonl")):
        w2files[r["slug"]].add(r["path"])
    renames12 = defaultdict(dict)
    for r in load_jsonl(os.path.join(HERE, "diff_rows_wave2.jsonl")):
        if r.get("old_path"):
            renames12[r["slug"]][r["old_path"]] = r["path"]
    for slug, by_wave in targets.items():
        if slug not in w2files:
            continue
        have2 = w2files[slug]
        for p in sorted(by_wave[1]):
            p2 = renames12[slug].get(p, p)
            if p2 in have2:
                by_wave[2].add(p2)
    return sample, shas, w2, targets


def list_wave(repo_dir, sha, paths, timeout):
    if not paths:
        return {"rc": 0, "paths": [], "blobs": {}, "error": ""}
    listed = git(repo_dir, ["ls-tree", "-r", "-z", "--format=%(objectname)%x09%(path)", sha], timeout=timeout)
    if listed["rc"] != 0:
        return {"rc": listed["rc"], "paths": [], "blobs": {},
                "error": "ls-tree: " + " ".join(listed["err"].split())[:250]}
    entries = {}
    for tok in read_z(listed["out"]):
        blob, sep, path = tok.partition("\t")
        if sep:
            entries[path] = blob
    use = sorted(set(paths) & set(entries))
    return {"rc": 0, "paths": use, "blobs": {p: entries[p] for p in use}, "error": ""}


def fetch_blobs(repo_dir, blob_ids, timeout, chunk_size):
    ids = sorted(set(blob_ids))
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
    for start in range(0, len(ids), chunk_size):
        chunk = ids[start:start + chunk_size]
        data = ("\n".join(chunk) + "\n").encode()
        cmd = ["git", "-C", repo_dir, "fetch", "-q", "--filter=blob:none", "--no-tags",
               "--no-write-fetch-head", "--recurse-submodules=no", "origin", "--stdin"]
        last_err = ""
        for _attempt in range(2):
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env=env, start_new_session=True)
            try:
                _out, err = proc.communicate(data, timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.communicate()
                last_err = "timeout"
                continue
            if proc.returncode == 0:
                break
            last_err = err.decode("utf-8", "replace")[:250]
            time.sleep(2)
        else:
            return {"rc": 1, "error": last_err, "fetched": start}
    return {"rc": 0, "error": "", "fetched": len(ids)}


def materialize_wave(repo_dir, out_dir, sha, paths, index_path, timeout):
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    use = sorted(paths)
    if not use:
        return {"rc": 0, "paths": [], "error": ""}
    spec = os.path.join(os.path.dirname(index_path), "pathspec_w" + os.path.basename(index_path))
    with open(spec, "wb") as f:
        f.write(pathspec_bytes(use))
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_INDEX_FILE": index_path}
    res = ss.run_group(["git", "-C", repo_dir, "--work-tree", out_dir, "restore", "--source", sha,
                        "--worktree", "--pathspec-from-file", spec, "--pathspec-file-nul"],
                       timeout=timeout, env=env)
    err = " ".join(res["err"].split())[:250]
    return {"rc": res["rc"], "paths": use if res["rc"] == 0 else [], "error": err}


def score_wave(slug, wave, out_dir, paths):
    if not paths:
        return [], []
    inp = b"\0".join(p.encode("utf-8", "surrogateescape") for p in sorted(paths)) + b"\0"
    proc = subprocess.Popen([CX_DUMP, out_dir], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=False, start_new_session=True)
    try:
        out, err = proc.communicate(inp, timeout=600)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise RuntimeError("cx_dump timeout")
    if proc.returncode != 0:
        raise RuntimeError("cx_dump failed: " + err.decode("utf-8", "replace")[:250])
    funcs = []
    by_file = defaultdict(list)
    errors = []
    for ln in out.decode("utf-8", "replace").splitlines():
        if not ln.strip():
            continue
        d = json.loads(ln)
        if d.get("kind") == "file_error":
            errors.append(d["path"])
            continue
        d["slug"] = slug
        d["wave"] = wave
        funcs.append(d)
        by_file[d["path"]].append(d)
    files = []
    for p in sorted(paths):
        rows = by_file.get(p, [])
        cxs = [x["cx"] for x in rows]
        files.append({"slug": slug, "wave": wave, "path": p, "n_functions": len(rows),
                      "cx_sum": sum(cxs), "cx_max": max(cxs, default=0),
                      "cx_zero": sum(1 for x in cxs if x == 0),
                      "meaningful_loc_sum": sum(x["meaningful_loc"] for x in rows),
                      "read_error": p in errors})
    return funcs, files


def process_repo(slug, shas, target, args):
    url, _ = ss.github_url(slug)
    safe = ss.safe_name(slug)
    repo_dir = os.path.join(SCRATCH, safe, "repo")
    workroot = os.path.join(SCRATCH, safe, "work")
    status = {"slug": slug, "status": "ok", "dur_s": 0.0}
    start = time.time()
    func_rows, file_rows = [], []
    try:
        if os.path.exists(os.path.join(SCRATCH, safe)):
            shutil.rmtree(os.path.join(SCRATCH, safe), ignore_errors=True)
        err = init_repo(repo_dir, url)
        if err:
            status.update(status="init_failed", error=err[:250])
            return status, [], []
        fetch_shas = sorted(set(shas.values()))
        fetch = git(repo_dir, ["fetch", "-q", "--depth", "1", "--filter=blob:none", "--no-tags", "origin"] + fetch_shas,
                    timeout=args.fetch_timeout)
        if fetch["rc"] != 0:
            status.update(status="fetch_failed", error=" ".join(fetch["err"].split())[:250])
            return status, [], []
        infos = {}
        needed_blobs = set()
        for wave in sorted(shas):
            info = list_wave(repo_dir, shas[wave], target.get(wave, set()), args.restore_timeout)
            if info["rc"] != 0:
                status.update(status=f"ls_tree_failed_w{wave}", error=info["error"])
                return status, [], []
            infos[wave] = info
            needed_blobs.update(info["blobs"].values())
        if needed_blobs:
            pref = fetch_blobs(repo_dir, needed_blobs, args.fetch_timeout, args.blob_chunk)
            if pref["rc"] != 0:
                status.update(status="blob_fetch_failed", error=pref["error"])
                return status, [], []
            status["n_blobs"] = pref["fetched"]
        for wave in sorted(shas):
            out_dir = os.path.join(workroot, "w" + str(wave))
            index_path = os.path.join(SCRATCH, safe, "index_w" + str(wave))
            mat = materialize_wave(repo_dir, out_dir, shas[wave], infos[wave]["paths"], index_path,
                                   args.restore_timeout)
            if mat["rc"] != 0:
                status.update(status=f"restore_failed_w{wave}", error=mat["error"])
                return status, [], []
            funcs, files = score_wave(slug, wave, out_dir, mat["paths"])
            func_rows.extend(funcs)
            file_rows.extend(files)
            status[f"n_paths_w{wave}"] = len(mat["paths"])
            status[f"n_funcs_w{wave}"] = len(funcs)
            shutil.rmtree(out_dir, ignore_errors=True)
    except Exception as exc:
        status.update(status="exception", error=str(exc)[:250])
        return status, [], []
    finally:
        status["dur_s"] = round(time.time() - start, 1)
        shutil.rmtree(os.path.join(SCRATCH, safe), ignore_errors=True)
    return status, func_rows, file_rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--max-repos", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--fetch-timeout", type=int, default=300)
    ap.add_argument("--restore-timeout", type=int, default=900)
    ap.add_argument("--blob-chunk", type=int, default=300)
    args = ap.parse_args()
    os.makedirs(SCRATCH, exist_ok=True)
    sample, shas01, shas2, targets = load_wave_inputs()
    for slug in list(targets):
        if slug in shas2 and slug in shas01:
            shas01[slug][2] = shas2[slug]
    done = set()
    if os.path.exists(OUT_STATUS):
        for ln in open(OUT_STATUS):
            try:
                d = json.loads(ln)
                if d.get("status") == "ok":
                    done.add(d["slug"])
            except json.JSONDecodeError:
                pass
    todo = []
    for slug, by_wave in targets.items():
        if slug in done or slug not in shas01 or 0 not in shas01[slug] or 1 not in shas01[slug]:
            continue
        if not by_wave[0] and not by_wave[1]:
            continue
        todo.append((slug, shas01[slug], by_wave))
    order = {r["slug"]: i for i, r in enumerate(csv.DictReader(open(os.path.join(HERE, "sample_repos.tsv")), delimiter="\t"))}
    todo.sort(key=lambda x: order.get(x[0], 9999))
    if args.only:
        wanted = set(args.only.split(","))
        todo = [x for x in todo if x[0] in wanted]
    if args.max_repos:
        todo = todo[:args.max_repos]
    print(f"cxpanel todo={len(todo)} done={len(done)}", flush=True)
    n = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process_repo, slug, shas, target, args): slug for slug, shas, target in todo}
        for fut in as_completed(futs):
            status, func_rows, file_rows = fut.result()
            if func_rows or file_rows:
                append_jsonl(OUT_FUNCS, func_rows)
                append_jsonl(OUT_FILES, file_rows)
            append_jsonl(OUT_STATUS, [status])
            n += 1
            print(f"[{n}/{len(futs)}] {status['slug']}: {status['status']} dur={status.get('dur_s')}s "
                  f"funcs={status.get('n_funcs_w0', 0)}/{status.get('n_funcs_w1', 0)}/{status.get('n_funcs_w2', 0)} "
                  f"{status.get('error', '')}", flush=True)


if __name__ == "__main__":
    main()
