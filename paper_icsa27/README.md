# ICSA 2027 Software Architecture Showcase submission

"Archcheck: Gating Include Cycles in C++ Pull Requests: A Reproducible Case from gRPC".
Deadline 2026-12-20 AoE, IEEE 2-column, max 4 pages + 1 page of references, EasyChair
(https://easychair.org/conferences?conf=icsa2027), single-anonymous review.

- `paper.tex`, `refs.bib` — the paper; `IEEEtran.cls`/`IEEEtran.bst` V1.8b copied from TeX Live.
- `example/` — the reproducible artifact (`example/reproduce.sh`, see `example/README.md`).

Build (the Legion system TeX lacks Times fonts, so use the TeX Live image):

```bash
docker run --rm -u $(id -u):$(id -g) -e HOME=/tmp -v "$PWD:/w" -w /w texlive/texlive:latest-medium \
  latexmk -pdf -interaction=nonstopmode paper.tex
```
