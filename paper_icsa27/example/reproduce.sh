#!/usr/bin/env bash
# Reproduces the gRPC include-cycle case study from the ICSA 2027 showcase paper.
# Needs: git, docker, network. Takes about a minute; downloads two shallow gRPC
# snapshots (~2 x 60 MB) and the pinned archcheck 0.1.8 image.
#
#   ./reproduce.sh [--compile] [workdir]      default workdir: ./work
#
# --compile (optional) also runs C++17 syntax-only checks with the host compiler
# ($CXX, default g++) on both sides of the fix: alts_tsi_handshaker.h included
# first in its own translation unit, and alts_tsi_handshaker.cc. Abseil is pinned
# to the submodule commit gRPC itself records at both revisions.
#
# Exit 0 = every observed result matches expected/ (and, with --compile, all four
# syntax checks pass); 1 = a mismatch or a failed check (details printed).
set -euo pipefail

COMPILE=0
if [ "${1:-}" = --compile ]; then COMPILE=1; shift; fi

IMG="${ARCHCHECK_IMAGE:-ghcr.io/blurman-ai/archcheck@sha256:90c78d786bcb7f0b9be7bc109f599e02536f5b64207ff382829023fc59facdfa}"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mkdir -p "${1:-$HERE/work}" && cd "${1:-$HERE/work}" && pwd)"
REPO="$WORK/grpc"
OUT="$WORK/out"

FIX=179ffc6bd937212efd05a16ff5bf60d1d7442a9e      # grpc/grpc#43010, 2026-08-26: breaks the cycle
PRE=76b0613cc8f5422e071dccb7f06cb1c4767d76d5      # its parent
ORIGIN=cd768ec12aaf6b3d2090f8a32f259ad140006488   # 2018-11-01 "use gRPC thread model": creates it
ORIGIN_PARENT=b741454fe45e1a868ff967c557be9caddc3a569a
ABSL=76bb24329e8bf5f39704eb10d21b9a80befa7c81     # third_party/abseil-cpp submodule at PRE and FIX

mkdir -p "$OUT"
if [ ! -d "$REPO/.git" ]; then
  git init -q "$REPO"
  git -C "$REPO" remote add origin https://github.com/grpc/grpc.git
fi
for c in "$FIX" "$ORIGIN"; do
  if git -C "$REPO" cat-file -e "$c^{commit}" 2>/dev/null && git -C "$REPO" cat-file -e "$c~1^{commit}" 2>/dev/null; then
    continue   # already fetched by an earlier run
  fi
  echo "fetching grpc $c (depth 2)"
  git -C "$REPO" fetch -q --depth 2 origin "$c"
done

# step NAME CHECKOUT_REF ARCHCHECK_ARGS... -> $OUT/NAME.txt (stdout + exit code)
step() {
  local name=$1 ref=$2 rc
  shift 2
  git -C "$REPO" -c advice.detachedHead=false checkout -q "$ref"
  set +e
  docker run --rm -u "$(id -u):$(id -g)" -v "$REPO:/work" "$IMG" "$@" >"$OUT/$name.full" 2>"$OUT/$name.err"
  rc=$?
  set -e
  case $name in
    check_*) grep -E '\[SF\.9\]|violation\(s\)' "$OUT/$name.full" >"$OUT/$name.txt" || true ;;
    *) cp "$OUT/$name.full" "$OUT/$name.txt" ;;
  esac
  echo "exit=$rc" >>"$OUT/$name.txt"
}

step check_before        "$PRE"    .
step check_after         "$FIX"    .
step diff_fix            "$FIX"    --diff "$PRE..$FIX" .
step diff_reverse        "$PRE"    --diff "$FIX..$PRE" .
step check_origin_parent "$ORIGIN_PARENT" .
step check_origin        "$ORIGIN" .
step diff_origin         "$ORIGIN" --diff "$ORIGIN_PARENT..$ORIGIN" .

status=0
shopt -s nullglob
expected=("$HERE"/expected/*.txt)
[ ${#expected[@]} -gt 0 ] || { echo "no expected/*.txt next to the script" >&2; exit 2; }
for f in "${expected[@]}"; do
  n=$(basename "$f")
  if diff -u "$f" "$OUT/$n" >"$OUT/$n.diff"; then
    echo "MATCH     $n"
  else
    echo "MISMATCH  $n"; cat "$OUT/$n.diff"; status=1
  fi
done

# compile_check REF: syntax-only checks of the edited header and its .cc at REF.
compile_check() {
  local ref=$1 hdr=src/core/tsi/alts/handshaker/alts_tsi_handshaker.h rc=0
  local flags=(-std=c++17 -fsyntax-only -I . -I include -I src/core/ext/upb-gen
               -I src/core/ext/upbdefs-gen -I third_party/upb -I "$WORK/abseil")
  git -C "$REPO" -c advice.detachedHead=false checkout -q "$ref"
  ( cd "$REPO" && printf '#include "%s"\n' "$hdr" | "$CXX" "${flags[@]}" -x c++ - ) \
    >"$OUT/compile_$ref.log" 2>&1 || rc=1
  ( cd "$REPO" && "$CXX" "${flags[@]}" "${hdr%.h}.cc" ) >>"$OUT/compile_$ref.log" 2>&1 || rc=1
  return $rc
}

if [ $COMPILE = 1 ]; then
  CXX=${CXX:-g++}
  "$CXX" --version | head -1
  if [ ! -d "$WORK/abseil/.git" ]; then
    git init -q "$WORK/abseil"
    git -C "$WORK/abseil" remote add origin https://github.com/abseil/abseil-cpp.git
  fi
  if ! git -C "$WORK/abseil" cat-file -e "$ABSL^{commit}" 2>/dev/null; then
    echo "fetching abseil-cpp $ABSL (depth 1)"
    git -C "$WORK/abseil" fetch -q --depth 1 origin "$ABSL"
  fi
  git -C "$WORK/abseil" -c advice.detachedHead=false checkout -q "$ABSL"
  for ref in "$PRE" "$FIX"; do
    if compile_check "$ref"; then
      echo "COMPILED  ${ref:0:7}: alts_tsi_handshaker.h standalone + alts_tsi_handshaker.cc (C++17, syntax-only)"
    else
      echo "FAILED    ${ref:0:7}: see $OUT/compile_$ref.log"; status=1
    fi
  done
fi
exit $status
