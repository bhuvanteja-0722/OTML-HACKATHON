# PaperTrail test data

These are synthetic fixtures made for local upload and retrieval checks. They do not describe real experiments or real-world findings.

## Valid files

- `valid/synthetic-retrieval-benchmark.docx` — retrieval methods and fictional Recall@5 values (hybrid fusion: 0.84; unsupported-claim rate: 4%).
- `valid/synthetic-rain-garden-study.pdf` — unrelated environmental engineering topic (runoff reduction: 31%; sedge infiltration: 42 mm/hour).
- `valid/synthetic-exoplanet-survey.pptx` — unrelated astronomy topic (Kappa-7 orbital period: 11.2 days; instrument: Blue Finch photometer).

## Invalid files

- `invalid/broken-word-document.docx` — plain text with a DOCX extension; should be rejected cleanly.
- `invalid/broken-research-paper.pdf` — invalid PDF bytes; should return 422.
- `invalid/unsupported-format.bin` — unsupported extension; should return 415.

The 35 MB limit can be checked with an oversized temporary upload; a large fixture is not stored in the repository.

## Quick expected-answer checks

- “What Recall@5 is reported for hybrid reciprocal-rank fusion?” → `0.84`, explicitly marked synthetic.
- “What runoff reduction is reported for the rain gardens?” → `31 percent`, explicitly marked synthetic.
- “What orbital period is reported for Kappa-7?” → `11.2 days`, explicitly marked synthetic.
- A question about Kappa-7 should not cite the rain-garden document.
