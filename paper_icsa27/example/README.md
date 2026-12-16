# Reproducible example: the gRPC ALTS include cycle

Companion artifact for the ICSA 2027 Software Architecture Showcase paper
*"Archcheck: Gating Include Cycles in C++ Pull Requests, a gRPC Case"*.

It replays, with a pinned archcheck 0.1.8 image, the life of one include cycle in gRPC:

| step | gRPC commit | what archcheck reports | exit |
|---|---|---|---|
| `check_origin_parent` | `b741454` (2018-11-01, parent) | no SF.9 cycle | 0 |
| `check_origin` | `cd768ec` "use gRPC thread model" | `alts_handshaker_client.h → alts_tsi_handshaker.h → alts_handshaker_client.h` | 1 |
| `diff_origin` | `b741454..cd768ec` | `grown_cycles (gating): size 0 -> 2`, `gate: fail` | 1 |
| `check_before` | `76b0613` (2026-08, parent of the fix) | the same cycle, the only gating finding in the tree | 1 |
| `check_after` | `179ffc6` grpc/grpc#43010 | no SF.9 cycle | 0 |
| `diff_fix` | `76b0613..179ffc6` | `removed_edges: 1`, `gate: ok` | 0 |
| `diff_reverse` | `179ffc6..76b0613` | re-adding the edge: `size 0 -> 2`, `gate: fail` | 1 |

The cycle existed for 23,681 commits (2018-11-01 to 2026-08-26) until the fix, found with
archcheck, was merged upstream as
[`179ffc6`](https://github.com/grpc/grpc/commit/179ffc6bd937212efd05a16ff5bf60d1d7442a9e).

## Run

Requirements: `git`, `docker`, network access. About one minute; it fetches two shallow
gRPC snapshots (depth 2) and the image.

```bash
./reproduce.sh                 # work dir defaults to ./work
./reproduce.sh --compile       # also C++17 syntax-only checks (needs g++ or $CXX)
```

`--compile` checks, at the parent of the fix and at the fix, that
`alts_tsi_handshaker.h` compiles when included first in its own translation unit and
that `alts_tsi_handshaker.cc` compiles, against the Abseil commit gRPC pins as its
`third_party/abseil-cpp` submodule (`76bb243`). This backs the claim that the removed
include was not needed. Compiler logs go to `work/out/compile_<sha>.log`.

Each step's output goes to `work/out/<step>.txt` (full stdout in `<step>.full`) and is
compared with `expected/<step>.txt`. The script prints `MATCH`/`MISMATCH` per step and
exits 0 only if all seven match. For the whole-tree checks only the SF.9 lines, the
summary line and the exit code are compared (the full report on gRPC has ~6,900
advisory lines); the `--diff` outputs are compared in full.

The counts of `UNRESOLVED_LOCAL_INCLUDE` notes depend on scan context in 0.1.8: if the
scanned tree has no `.git` of its own and sits inside another git work tree, gRPC's
checked-in generated upb sources are handled differently (3,197 notes instead of 5,474).
The script always scans its own git checkout, so its results are stable; the SF.9 gate
and all other counts are the same in every context we tried.

To use another archcheck build: `ARCHCHECK_IMAGE=archcheck:local ./reproduce.sh`.

## Pins

- image: `ghcr.io/blurman-ai/archcheck@sha256:90c78d786bcb7f0b9be7bc109f599e02536f5b64207ff382829023fc59facdfa` (tag `0.1.8`)
- gRPC: `179ffc6bd937212efd05a16ff5bf60d1d7442a9e`, `76b0613cc8f5422e071dccb7f06cb1c4767d76d5`,
  `cd768ec12aaf6b3d2090f8a32f259ad140006488`, `b741454fe45e1a868ff967c557be9caddc3a569a`

Outputs were cross-checked against runs on a full (non-shallow) gRPC clone: identical
except that the full-clone runs spelled the refs as short hashes.
