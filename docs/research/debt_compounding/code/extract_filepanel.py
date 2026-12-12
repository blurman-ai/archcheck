#!/usr/bin/env python3
"""Extract file-level panel data for the debt-compounding within-repo study.

Per repository: one partial clone, both baseline SHAs fetched, sequential sparse
checkouts. Outputs per-file rows (loc, satd, includes), resolved internal include
edges, and the wave0->wave1 diff (numstat + status) restricted to C/C++ paths.

Resumable at slug granularity. No archcheck invocation: violation data already
exists in raw/*.check.out and is joined at analysis time.
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scan_snapshots as ss

SCRATCH = os.path.join(HERE, "scratch_filepanel")
OUT_FILES = os.path.join(HERE, "file_rows.jsonl")
OUT_DIFF = os.path.join(HERE, "diff_rows.jsonl")
OUT_EDGES = os.path.join(HERE, "edge_rows.jsonl")
OUT_STATUS = os.path.join(HERE, "filepanel_status.jsonl")

INCLUDE_RE = re.compile(r"^\s*#\s*include\s*([<\"])([^>\"]+)[>\"]")
PATHSPEC = ["*." + ext.lstrip(".") for ext in ss.PROJECT_EXTENSIONS]

write_lock = __import__("threading").Lock()


def git(repo, args, timeout=300, env=None):
    return ss.run_group(["git", "-C", repo] + args, timeout=timeout,
                        env=env or {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"})


def measure_detailed(root):
    """Per-file rows using exactly the scan_snapshots filtering pipeline."""
    self_norm = ss.norm_dir(os.path.basename(root.rstrip(os.sep)))
    rows = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git" and d not in {"build", ".cache", ".idea", ".vscode", "out"}
                       and not d.startswith("cmake-build-")]
        for filename in filenames:
            if not filename.endswith(ss.PROJECT_EXTENSIONS):
                continue
            path = os.path.join(dirpath, filename)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            try:
                with open(path, "rb") as f:
                    content = f.read()
            except OSError:
                continue
            rows.append((rel, content))
    candidates = []
    for rel, content in rows:
        if ss.path_excluded(rel, self_norm) or ss.has_generated_header(content) or ss.has_minified_content(content):
            continue
        candidates.append((rel, content, ss.has_vendor_license_header(content)))
    banner_dominant = bool(candidates) and sum(1 for _, _, b in candidates if b) * 2 > len(candidates)
    out = []
    for rel, content, banner in candidates:
        if banner and not banner_dominant:
            continue
        text = content.decode("utf-8", "ignore")
        includes = [(m.group(1), m.group(2)) for m in (INCLUDE_RE.match(ln) for ln in text.splitlines()) if m]
        out.append({"path": rel, "loc": ss.count_lines(content), "satd": ss.count_satd_comments(text),
                    "includes": includes})
    return out


def norm_join(base, target):
    parts = []
    for seg in (base + "/" + target).split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts)


def resolve_edges(files):
    index = {f["path"] for f in files}
    by_suffix = {}
    for p in index:
        parts = p.split("/")
        for i in range(len(parts)):
            by_suffix.setdefault("/".join(parts[i:]), []).append(p)
    edges = []
    unresolved = 0
    for f in files:
        d = os.path.dirname(f["path"])
        for kind, target in f["includes"]:
            hit = None
            if kind == '"':
                cand = norm_join(d, target)
                if cand in index:
                    hit = cand
            if hit is None and target in index:
                hit = target
            if hit is None:
                cands = by_suffix.get(target, [])
                if len(cands) == 1:
                    hit = cands[0]
            if hit is not None and hit != f["path"]:
                edges.append((f["path"], hit))
            elif hit is None:
                unresolved += 1
    return sorted(set(edges)), unresolved


def parse_numstat_z(text):
    """Parse git diff --numstat -z -M output."""
    toks = text.split("\0")
    rows = []
    i = 0
    while i < len(toks):
        head = toks[i]
        i += 1
        if not head.strip():
            continue
        parts = head.split("\t")
        if len(parts) < 3:
            continue
        added, deleted = parts[0], parts[1]
        path = parts[2]
        old = None
        if not path:
            # rename: next two tokens are old and new
            if i + 1 < len(toks):
                old, path = toks[i], toks[i + 1]
                i += 2
            else:
                break
        rows.append({"path": path, "old_path": old,
                     "added": int(added) if added.isdigit() else 0,
                     "deleted": int(deleted) if deleted.isdigit() else 0})
    return rows


def parse_status_z(text):
    toks = text.split("\0")
    rows = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        i += 1
        if not tok.strip():
            continue
        parts = tok.split("\t")
        status = parts[0]
        if status.startswith("R") or status.startswith("C"):
            # with -z the token is status alone; two paths follow
            if len(parts) > 1:
                old, new = parts[1], parts[2] if len(parts) > 2 else ""
                rows.append({"status": status[0], "path": new, "old_path": old})
            elif i + 1 < len(toks):
                old, new = toks[i], toks[i + 1]
                i += 2
                rows.append({"status": status[0], "path": new, "old_path": old})
        else:
            for p in parts[1:]:
                if p:
                    rows.append({"status": status[0], "path": p, "old_path": None})
    return rows


def append_jsonl(path, rows):
    if not rows:
        return
    with write_lock:
        with open(path, "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")


def process_repo(repo_row, shas, args):
    slug = repo_row["slug"]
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
        fetch = git(repo_dir, ["fetch", "-q", "--filter=blob:none", "--no-tags", "origin"] + list(shas.values()),
                    timeout=args.fetch_timeout)
        if fetch["rc"] != 0:
            status.update(status="fetch_failed", error=" ".join(fetch["err"].split())[:300])
            return status
        file_rows, edge_rows = [], []
        wave_map = shas
        for wave in sorted(wave_map):
            sha = wave_map[wave]
            co = git(repo_dir, ["checkout", "-q", "-f", "--detach", sha], timeout=args.checkout_timeout)
            if co["rc"] != 0:
                status.update(status="checkout_failed", error=f"wave{wave}: " + " ".join(co["err"].split())[:200])
                return status
            files = measure_detailed(repo_dir)
            edges, unresolved = resolve_edges(files)
            for frec in files:
                file_rows.append({"slug": slug, "wave": wave, "path": frec["path"], "loc": frec["loc"],
                                  "satd": frec["satd"]})
            edge_rows.append({"slug": slug, "wave": wave, "n_edges": len(edges), "unresolved": unresolved,
                              "n_files": len(files), "edges": edges})
        if 0 in wave_map and 1 in wave_map:
            ns = git(repo_dir, ["diff", "--numstat", "-z", "-M", wave_map[0], wave_map[1], "--"] + PATHSPEC,
                     timeout=300)
            numrows = parse_numstat_z(ns["out"]) if ns["rc"] == 0 else []
            paths0 = {f["path"] for f in file_rows if f["wave"] == 0}
            paths1 = {f["path"] for f in file_rows if f["wave"] == 1}
            diff_rows = []
            for r in numrows:
                if r.get("old_path"):
                    st = "R"
                elif r["path"] in paths1 and r["path"] not in paths0:
                    st = "A"
                elif r["path"] in paths0 and r["path"] not in paths1:
                    st = "D"
                else:
                    st = "M"
                # files filtered out of authored scope do not appear in paths0/1;
                # infer add/delete from set membership fallback
                if r["path"] not in paths0 and r["path"] not in paths1 and not r.get("old_path"):
                    st = "X"  # outside authored scope at both waves
                diff_rows.append({"slug": slug, **r, "status": st})
            append_jsonl(OUT_DIFF, diff_rows)
            status["n_diff"] = len(diff_rows)
        append_jsonl(OUT_FILES, file_rows)
        append_jsonl(OUT_EDGES, edge_rows)
        status["n_file_rows"] = len(file_rows)
    except Exception as exc:  # keep the fleet alive, record and move on
        status.update(status="exception", error=str(exc)[:300])
    finally:
        status["dur_s"] = round(time.time() - start, 1)
        if not args.keep:
            shutil.rmtree(repo_dir, ignore_errors=True)
        append_jsonl(OUT_STATUS, [status])
    return status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-repos", type=int, default=0)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--fetch-timeout", type=int, default=300)
    ap.add_argument("--checkout-timeout", type=int, default=600)
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    os.makedirs(SCRATCH, exist_ok=True)
    panel = list(csv.DictReader(open(os.path.join(HERE, "wave_panel.tsv")), delimiter="\t"))
    sample = {r["slug"]: r for r in csv.DictReader(open(os.path.join(HERE, "sample_repos.tsv")), delimiter="\t")}
    by_slug = {}
    for r in panel:
        if r["slug"] in sample:
            by_slug.setdefault(r["slug"], {})[int(r["wave"])] = r["baseline_sha"]
    done = set()
    if os.path.exists(OUT_STATUS):
        for ln in open(OUT_STATUS):
            try:
                d = json.loads(ln)
                if d.get("status") == "ok":
                    done.add(d["slug"])
            except json.JSONDecodeError:
                pass
    todo = [(sample[s], shas) for s, shas in by_slug.items() if s not in done and len(shas) == 2]
    if args.only:
        wanted = set(args.only.split(","))
        todo = [(r, s) for r, s in todo if r["slug"] in wanted]
    order = {r["slug"]: i for i, r in enumerate(csv.DictReader(open(os.path.join(HERE, "sample_repos.tsv")), delimiter="\t"))}
    todo.sort(key=lambda t: order.get(t[0]["slug"], 9999))
    if args.max_repos:
        todo = todo[:args.max_repos]
    print(f"todo={len(todo)} done={len(done)}", flush=True)
    ok = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process_repo, row, shas, args): row["slug"] for row, shas in todo}
        for fut in as_completed(futs):
            res = fut.result()
            ok += res["status"] == "ok"
            print(f"[{ok}/{len(todo)}] {res['slug']}: {res['status']} dur={res.get('dur_s')}s "
                  f"files={res.get('n_file_rows','')} diff={res.get('n_diff','')} {res.get('error','')}", flush=True)


if __name__ == "__main__":
    main()
