# PaperTrail

**Research, with receipts.** PaperTrail is a local-first research workspace for asking grounded questions across PDF papers. It exposes the retrieved passages and the agent's route so readers can inspect the evidence behind an answer.

## What it does

- Indexes PDFs, DOCX, PPTX, TXT, Markdown, and CSV files into local Qdrant collections for vectors, paper metadata, full-text payloads, and run history.
- Fuses dense semantic retrieval and Qdrant full-text payload matching with reciprocal rank fusion, so conceptual matches and exact technical terms both surface.
- Uses hybrid RRF for retrieval; the supplied benchmark found that cross-encoder reranking reduced multi-paper recall. Retrieved evidence exposes both the normalized score and raw `rrf_score` for inspection.
- Routes a question to semantic corpus search, a named paper section, or arXiv search.
- Allows one query rewrite after weak local retrieval and caps tool calls at five.
- Produces evidence-linked answers with page/section citations and visible vector, lexical, and fused retrieval signals when Gemini is configured.
- Builds per-paper evidence requirements for comparisons, searches again inside a paper when its evidence is missing, and reports any gap instead of asking the model to fill it.
- Retains each passage's paper ID, chunk ID, section, page or slide, and local source URL; PDF citations open at the cited page and other source files can be downloaded from their citations.
- Records each run's retrieval route, sources, latency, and reported model token counts.
- Compares a one-pass retrieval baseline with the agent on an imported CSV question set (up to 30 questions).
- Includes an original interactive Three.js research-paper stack and citation graph.
- Includes a searchable paper library with local reading status, selected-paper comparison prompts, and a browser-local research notebook. Saved answers retain their source passages and can be annotated and exported as Markdown.

The browser app and backend are separate pieces of a regular web project. The Colab notebook informed the model and retrieval choices; PaperTrail runs locally and does not need Colab.

## Run locally

Python 3.11 or newer is recommended. From this directory:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
```

Add your Gemini key to `backend/.env` as `GOOGLE_API_KEY=...`. Keep that file private; it is ignored by Git and should only be readable by your user (`chmod 600 backend/.env`). The key is read by the backend and is never sent to browser code or returned by the API. Without a key, local document indexing and retrieval remain available, while Gemini routing and synthesis are disabled.

Start the app from the `backend` directory with the virtual environment active:

```bash
uvicorn papertrail.main:app --reload
```

Then open <http://127.0.0.1:8000>. The first document indexing request downloads the Hugging Face embedding model. Scanned PDFs need OCR before upload. Data is stored under `papertrail/data/` by default.

## Evaluation CSV

Import a CSV with a `question` column. Optional columns are `category` and `expected_answer`. The app can generate a 30-question starter set (10 facts, 10 comparisons, 10 new-literature questions) using the titles in the current corpus. Fill `expected_answer` values before running when you want to hand-score answers. The UI exports the run responses and lets you mark whether each answer meets your criteria; it does not claim automatic correctness scoring.

See [the retrieval algorithm selection](evaluations/retrieval-algorithm-selection.md) for the measured RRF vs. reranking comparison and evaluation limits.

## Configuration

Settings can be placed in `backend/.env` or supplied as environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `GOOGLE_API_KEY` | empty | Gemini routing, rewriting, and synthesis |
| `LYZR_API_KEY` | empty | Optional Lyzr answer synthesis key |
| `LYZR_AGENT_ID` | empty | Deployed Lyzr agent ID; required together with `LYZR_API_KEY` |
| `LYZR_USER_ID` | `papertrail-local` | Lyzr user/session identity |
| `GOOGLE_MODEL` | `gemini-3.1-flash-lite` | Gemini model name |
| `EMBEDDING_MODEL` | `sentence-transformers/all-mpnet-base-v2` | Local sentence embeddings |
| `PAPERTRAIL_DATA_DIR` | `../data` from `backend/` | Local Qdrant storage and uploaded source files |
| `QDRANT_COLLECTION` | `papertrail_papers` | Local vector collection |
| `MAX_AGENT_TOOL_CALLS` | `5` | Retrieval-call bound |

## Project layout

```text
backend/
  papertrail/       FastAPI API, agent graph, document index, local Qdrant store
  requirements.txt
  .env.example
frontend/
  index.html        Responsive app shell
  assets/           Styles, interactions, and Three.js scene
data/               Local-only corpus and Qdrant database
```

## Notes

- PDF extraction uses selectable text; it does not run OCR. DOCX tables and paragraphs, PPTX slide text, and plain text/Markdown/CSV files are indexed locally.
- Uploaded original PDFs and the extracted index are stored locally under `data/`; they are not included in Git.
- Keep provider keys in `backend/.env` or environment variables. Never commit `.env` files or place keys in frontend code. The health endpoint reports only whether each provider is configured.
- Reading status and saved notebook entries are kept in the current browser's local storage. Export the notebook to Markdown for a portable backup; clearing browser storage removes these local-only items.
- On macOS/Linux, PaperTrail restricts local data directories to owner access and source files to owner read/write access. If a key was ever committed or shared, revoke it with its provider and create a replacement.
- arXiv search requires network access from the backend.
- Evaluation runs call both answer paths for each question and can take time, especially during the initial embedding-model download.
- Opik is included in the dependency set to match the notebook's tooling; the current UI trace and run history are stored in Qdrant.

## Storage migration

All active paper metadata, chunks, full-text retrieval payloads, embeddings, and run history are stored in local Qdrant. On first startup after this upgrade, PaperTrail imports any existing `data/papertrail.sqlite3` records into Qdrant once and marks the migration complete. The legacy SQLite file is read only during that import and is not used for normal app operations; keep it until you have confirmed the migrated library and run history.

## Data needed

No external dataset is required to use PaperTrail. Your research documents are the RAG corpus. For the evaluation lab, a useful benchmark is 30 questions (facts, comparisons, and new literature) with manually checked expected answers. The app can draft the question template from your indexed titles.

## Lyzr Studio

PaperTrail uses Gemini for route planning and query rewriting. When both `LYZR_API_KEY` and `LYZR_AGENT_ID` are set, the retrieved question and passages are sent to the deployed Lyzr agent for answer synthesis. Without both values, PaperTrail uses Gemini synthesis. `LYZR_USER_ID` defaults to `papertrail-local` and can be changed for your Studio configuration. Keep all provider keys in the untracked `backend/.env` file.

## Included test corpus

The project includes a safe, fictional test corpus in `sample-documents/test-data/`:

| Fixture | Format | Subject / expected behavior |
| --- | --- | --- |
| `valid/synthetic-retrieval-benchmark.docx` | DOCX | Retrieval metrics; expected hybrid Recall@5 **0.84** and unsupported-claim rate **4%** |
| `valid/synthetic-rain-garden-study.pdf` | PDF | Urban ecology; runoff reduction **31%** and sedge infiltration **42 mm/hour** |
| `valid/synthetic-exoplanet-survey.pptx` | PPTX | Astronomy; Kappa-7 period **11.2 days**, Blue Finch photometer |
| `invalid/broken-word-document.docx` | DOCX | Invalid Office archive; should return HTTP 422 |
| `invalid/broken-research-paper.pdf` | PDF | Invalid PDF structure; should return HTTP 422 |
| `invalid/unsupported-format.bin` | BIN | Unsupported extension; should return HTTP 415 |

These documents are synthetic and are not scientific evidence. Upload the three valid fixtures through **Paper library**, then ask one question per subject and check every returned citation against its expected value. The questions should stay within the relevant topic; asking for a value from a different subject should produce a clear evidence gap. Upload each invalid fixture through the same interface and confirm the stated error. The API also rejects uploads over 35 MB with HTTP 413.

## Privacy, contact, and error routes

- `/privacy` explains local storage, provider passage sharing, browser-local notebook state, and the current no-login access model.
- `/contact` links to the project’s GitHub Issues page.
- Browser requests receive designed pages for 404, 502, 503, 504, and 505 statuses. API paths keep JSON errors so the frontend can display them.
- Responses include `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and a restrictive `Permissions-Policy`.

## Capacity and responsive checks

PaperTrail currently has no accounts, session authentication, or per-user corpus separation. It is a single-host local development app, so there is no meaningful “number of people logged in” capacity figure yet. A concurrency check of health/static requests measures only lightweight HTTP serving; it does not predict concurrent Gemini/Lyzr request capacity, which depends on provider quotas, network latency, CPU, memory, and deployment workers. Do not expose this local server to the public internet as a multi-user service without authentication, request limits, and isolated data access.

The layout includes phone (≤760 px), narrow-phone (≤400 px), and tablet/desktop breakpoints. The responsive review was run at 390 px phone, 768 px tablet, 1366 px laptop, and 1920 px desktop widths. See [VERIFICATION.md](VERIFICATION.md) for measured results and pipeline checks.
