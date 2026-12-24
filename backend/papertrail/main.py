from __future__ import annotations

import mimetypes
from pathlib import Path
import re
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import settings
from .db import get_paper, initialize, list_papers, recent_runs
from .services.agent import run_baseline, run_research
from .services.papers import SUPPORTED_EXTENSIONS, delete_paper, index_document

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

app = FastAPI(title="PaperTrail", version="0.1.0", description="Agentic research-paper assistant")
app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")
MAX_UPLOAD_BYTES = 35 * 1024 * 1024


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error_page(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", ""):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)
    status = exc.status_code if exc.status_code in {404, 502, 503, 504, 505} else 503 if exc.status_code >= 500 else 404
    page = FRONTEND / "errors" / f"{status}.html"
    if not page.is_file():
        return HTMLResponse("<h1>Service unavailable</h1><a href='/'>Return to PaperTrail</a>", status_code=status)
    return HTMLResponse(page.read_text(encoding="utf-8"), status_code=status)


@app.on_event("startup")
def on_startup() -> None:
    initialize()


class AskRequest(BaseModel):
    question: str = Field(min_length=4, max_length=2000)


class EvaluationQuestion(BaseModel):
    question: str = Field(min_length=4, max_length=2000)
    category: str = ""
    expected_answer: str = ""


class EvaluationRequest(BaseModel):
    questions: list[EvaluationQuestion] = Field(min_length=1, max_length=30)


@app.get("/")
def home() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")


@app.get("/privacy")
def privacy() -> FileResponse:
    return FileResponse(FRONTEND / "privacy.html")


@app.get("/contact")
def contact() -> FileResponse:
    return FileResponse(FRONTEND / "contact.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    key_configured = bool(settings.google_api_key.get_secret_value())
    try:
        from .services.vectors import ensure_vector_collection, qdrant_client
        ensure_vector_collection()
        qdrant_client().collection_exists(settings.qdrant_collection)
        stack = {"langgraph": True, "qdrant": True, "huggingface_embeddings": True}
        ready = True
    except ImportError as exc:
        stack = {"langgraph": False, "qdrant": False, "huggingface_embeddings": False}
        ready = False
        detail = str(exc)
    return {"ok": True, "name": "PaperTrail", "model": settings.google_model, "embedding_model": settings.embedding_model,
            "google_key_configured": key_configured, "retrieval_stack_ready": ready, "stack": stack,
            "lyzr_configured": settings.lyzr_configured,
            "retrieval_mode": "hybrid_dense_qdrant_text_rrf", "reranking": "reciprocal_rank_fusion",
            "agent_tool_limit": settings.max_agent_tool_calls, "missing_dependency": None if ready else detail}


@app.get("/api/papers")
def papers() -> list[dict[str, Any]]:
    return list_papers()


@app.get("/api/papers/{paper_id}/source")
def paper_source(paper_id: str) -> FileResponse:
    if not re.fullmatch(r"[a-f0-9]{24}", paper_id):
        raise HTTPException(status_code=404, detail="Paper source not found.")
    paper = get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Source document not found.")
    filename = Path(paper["filename"]).name
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Source document not found.")
    path = settings.data_dir / "papers" / f"{paper_id}{suffix}"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Original source file is unavailable.")
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    disposition = "inline" if suffix == ".pdf" else "attachment"
    return FileResponse(path, media_type=media_type, filename=filename, content_disposition_type=disposition)


@app.post("/api/papers")
def upload_paper(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or Path(file.filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Upload a PDF, DOCX, PPTX, TXT, Markdown, or CSV file.")
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Documents must be 35 MB or smaller.")
    try:
        return index_document(file.filename, content)
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=f"Retrieval dependency unavailable: {exc.name}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not index the document ({type(exc).__name__}).") from exc


@app.delete("/api/papers/{paper_id}")
def remove_paper(paper_id: str) -> dict[str, bool]:
    if not delete_paper(paper_id):
        raise HTTPException(status_code=404, detail="Paper not found.")
    return {"deleted": True}


@app.post("/api/ask")
def ask(payload: AskRequest) -> dict[str, Any]:
    if not list_papers() and not any(word in payload.question.lower() for word in ("arxiv", "recent", "new paper", "latest")):
        raise HTTPException(status_code=409, detail="Upload at least one paper, or ask PaperTrail to find recent work on arXiv.")
    try:
        return run_research(payload.question)
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=f"Research stack dependency unavailable: {exc.name}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Research run failed ({type(exc).__name__}).") from exc


@app.get("/api/runs")
def runs() -> list[dict[str, Any]]:
    return recent_runs()


@app.post("/api/evaluate")
def evaluate(payload: EvaluationRequest) -> dict[str, Any]:
    if not list_papers():
        raise HTTPException(status_code=409, detail="Upload the paper corpus before evaluating retrieval.")
    rows = []
    for item in payload.questions:
        baseline = run_baseline(item.question)
        agent = run_research(item.question)
        route = [step.get("tool", "") for step in agent.get("trace", []) if step.get("kind") == "tool"]
        rows.append({"question": item.question, "category": item.category, "expected_answer": item.expected_answer,
                     "baseline": baseline, "agent": agent, "agent_route": route,
                     "agent_correct": None, "baseline_correct": None})
    def mean(key: str, run: str) -> float:
        return sum(row[run].get(key, 0) for row in rows) / len(rows)
    route_counts: dict[str, int] = {}
    for row in rows:
        route_name = " → ".join(row["agent_route"]) or "no retrieval route"
        route_counts[route_name] = route_counts.get(route_name, 0) + 1
    return {"count": len(rows), "results": rows,
            "summary": {"baseline_mean_latency_ms": mean("latency_ms", "baseline"),
                        "agent_mean_latency_ms": mean("latency_ms", "agent"),
                        "baseline_mean_tool_calls": mean("tool_calls", "baseline"),
                        "agent_mean_tool_calls": mean("tool_calls", "agent"),
                        "agent_route_counts": route_counts,
                        "baseline_mean_sources": sum(len(row["baseline"].get("sources", [])) for row in rows) / len(rows),
                        "agent_mean_sources": sum(len(row["agent"].get("sources", [])) for row in rows) / len(rows),
                        "baseline_prompt_tokens": sum(row["baseline"].get("prompt_tokens", 0) for row in rows),
                        "agent_prompt_tokens": sum(row["agent"].get("prompt_tokens", 0) for row in rows),
                        "baseline_output_tokens": sum(row["baseline"].get("output_tokens", 0) for row in rows),
                        "agent_output_tokens": sum(row["agent"].get("output_tokens", 0) for row in rows)}}
