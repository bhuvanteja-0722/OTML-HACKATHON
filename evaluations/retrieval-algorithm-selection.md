# Retrieval algorithm selection

PaperTrail uses hybrid reciprocal rank fusion (RRF) for local passage retrieval. It combines dense semantic search with lexical search and then ranks candidates by the reciprocal ranks from both lists. For comparison questions, the agent also tracks paper-level evidence requirements and searches a specific paper when a broad retrieval pass misses it.

## Selection evidence

The supplied `research-paper-assistant` backend includes a retrieval ablation over its 30-question set. Its recorded results were:

| Pipeline | Paper recall@6 | Term coverage | Average latency |
| --- | ---: | ---: | ---: |
| Dense only | 0.909 | 0.821 | 36.1 ms |
| Hybrid RRF | 0.886 | 0.853 | 27.4 ms |
| Hybrid RRF + cross-encoder reranking | 0.818 | 0.840 | 1727.0 ms |

Hybrid RRF is the best fit for the supplied rubric. It is within 0.023 of dense-only paper recall, has the best exact-term coverage and latency, and avoids the reranker's observed loss in paper coverage. That matters for the rubric's high-weight checks for evidence from both papers and relevant passages. The agent's per-paper evidence requirements cover comparison gaps after the initial retrieval pass.

These are the measurements recorded in the supplied backend's `evaluation/results/latest_eval.json`; they are not a fresh run against PaperTrail's own corpus. PaperTrail returns the raw `rrf_score` alongside the normalized `score` so the fused ranking can be inspected in API evidence.

## Run a local comparison

The supplied backend's ablation harness can be run from its project directory with:

```bash
uv run python evaluation/run_eval.py --ablation-only
```

To compare PaperTrail on a labeled question CSV, import it in the app's evaluation view and score each run against the rubric. The current PaperTrail corpus does not include a machine-labeled set for all six rubric criteria, so exact rubric percentages require those labels.
