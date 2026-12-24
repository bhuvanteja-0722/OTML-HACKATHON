from __future__ import annotations

import hashlib
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import fitz
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from qdrant_client import models

from ..config import settings
from ..db import connect
from .vectors import vector_store


def _guess_title(text: str, filename: str) -> str:
    for line in text.splitlines():
        clean = re.sub(r"\s+", " ", line).strip()
        if 10 < len(clean) < 180 and not clean.lower().startswith(("arxiv:", "abstract", "contents")):
            return clean
    return Path(filename).stem.replace("_", " ").replace("-", " ").title()


def index_pdf(filename: str, content: bytes) -> dict:
    if not content.startswith(b"%PDF"):
        raise ValueError("The uploaded file is not a readable PDF.")
    paper_id = hashlib.sha256(content).hexdigest()[:24]
    with fitz.open(stream=content, filetype="pdf") as pdf:
        pages = [page.get_text("text") or "" for page in pdf]
    full_text = "\n".join(pages)
    title = _guess_title(full_text, filename)
    splitter = RecursiveCharacterTextSplitter(chunk_size=1150, chunk_overlap=180, add_start_index=True)
    documents: list[Document] = []
    for page_number, page_text in enumerate(pages, start=1):
        text = page_text.strip()
        if not text:
            continue
        section = "Paper text"
        for line in text.splitlines():
            clean = re.sub(r"\s+", " ", line).strip()
            if len(clean) < 90 and re.match(r"^(\d+(\.\d+)*\s+)?[A-Z][^.!?]{2,80}$", clean):
                section = clean
                break
        parts = splitter.split_text(text)
        for chunk_index, part in enumerate(parts):
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{paper_id}:{page_number}:{chunk_index}:{part[:100]}"))
            documents.append(Document(page_content=part, metadata={
                "paper_id": paper_id, "paper_title": title, "filename": filename,
                "section": section, "page": page_number, "chunk_id": point_id,
            }))
    if not documents:
        raise ValueError("No selectable text was found in this PDF. OCR it first, then upload the searchable PDF.")

    pdf_dir = settings.data_dir / "papers"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        pdf_dir.chmod(0o700)
    pdf_path = pdf_dir / f"{paper_id}.pdf"
    pdf_path.write_bytes(content)
    if os.name == "posix":
        pdf_path.chmod(0o600)
    for doc in documents:
        doc.metadata["source_url"] = f"/api/papers/{paper_id}/source#page={doc.metadata['page']}"

    with connect() as con:
        existing = con.execute("SELECT id FROM papers WHERE id=?", (paper_id,)).fetchone()
        if existing:
            con.execute("DELETE FROM chunk_search WHERE paper_id=?", (paper_id,))
            con.execute("DELETE FROM papers WHERE id=?", (paper_id,))
        con.execute("INSERT INTO papers VALUES(?,?,?,?,?,?)", (
            paper_id, title, filename, len(pages), len(documents), datetime.now(timezone.utc).isoformat()
        ))
        con.executemany("INSERT INTO chunks(id,paper_id,section,page,body,source_url) VALUES(?,?,?,?,?,?)", [
            (doc.metadata["chunk_id"], paper_id, doc.metadata["section"], doc.metadata["page"], doc.page_content, doc.metadata["source_url"])
            for doc in documents
        ])
        con.executemany("INSERT INTO chunk_search(chunk_id,paper_id,title,section,body) VALUES(?,?,?,?,?)", [
            (doc.metadata["chunk_id"], paper_id, title, doc.metadata["section"], doc.page_content)
            for doc in documents
        ])
    vector_store().add_documents(documents, ids=[doc.metadata["chunk_id"] for doc in documents])
    return {"id": paper_id, "title": title, "filename": filename, "page_count": len(pages), "chunk_count": len(documents)}


def delete_paper(paper_id: str) -> bool:
    with connect() as con:
        row = con.execute("SELECT id FROM papers WHERE id=?", (paper_id,)).fetchone()
        if not row:
            return False
        ids = [x[0] for x in con.execute("SELECT id FROM chunks WHERE paper_id=?", (paper_id,)).fetchall()]
        con.execute("DELETE FROM chunk_search WHERE paper_id=?", (paper_id,))
        con.execute("DELETE FROM papers WHERE id=?", (paper_id,))
    if ids:
        vector_store().client.delete(settings.qdrant_collection, points_selector=models.PointIdsList(points=ids))
    (settings.data_dir / "papers" / f"{paper_id}.pdf").unlink(missing_ok=True)
    return True


def search_index(query: str, limit: int = 6, paper_id: str | None = None) -> list[dict]:
    """Fuse semantic and full-text retrieval with reciprocal rank fusion."""
    store = vector_store()
    filters = None
    if paper_id:
        # Qdrant's LangChain filter syntax uses payload metadata.
        filters = {"paper_id": paper_id}
    dense = store.similarity_search_with_relevance_scores(query, k=max(limit * 2, 8), filter=filters)
    tokens = list(dict.fromkeys(re.findall(r"[\w-]{2,}", query.lower())))[:16]
    keyword_rows = []
    if tokens:
        match_query = " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)
        with connect() as con:
            sql = """SELECT f.chunk_id, f.paper_id, f.title, f.section, f.body, c.page, c.source_url, p.filename
                     FROM chunk_search f JOIN chunks c ON c.id=f.chunk_id
                     JOIN papers p ON p.id=f.paper_id WHERE chunk_search MATCH ?"""
            params: list[str | int] = [match_query]
            if paper_id:
                sql += " AND f.paper_id=?"
                params.append(paper_id)
            sql += " ORDER BY bm25(chunk_search) LIMIT ?"
            params.append(max(limit * 2, 8))
            keyword_rows = [dict(row) for row in con.execute(sql, params).fetchall()]

    fused: dict[str, dict] = {}
    for rank, (doc, similarity) in enumerate(dense, start=1):
        chunk_id = doc.metadata.get("chunk_id", "")
        if not chunk_id:
            continue
        fused[chunk_id] = {
            "paper_id": doc.metadata.get("paper_id", ""),
            "title": doc.metadata.get("paper_title", doc.metadata.get("title", "Untitled paper")),
            "filename": doc.metadata.get("filename", ""), "section": doc.metadata.get("section", "Paper text"),
            "page": doc.metadata.get("page", 1), "text": doc.page_content,
            "chunk_id": chunk_id, "source_url": doc.metadata.get("source_url", ""),
            "dense_score": float(similarity), "keyword_score": None,
            "_rrf": 1 / (60 + rank), "url": doc.metadata.get("url", ""),
        }
    for rank, row in enumerate(keyword_rows, start=1):
        entry = fused.setdefault(row["chunk_id"], {
            "paper_id": row["paper_id"], "title": row["title"], "filename": row["filename"],
            "section": row["section"], "page": row["page"], "text": row["body"],
            "chunk_id": row["chunk_id"], "source_url": row["source_url"],
            "dense_score": None, "keyword_score": None, "_rrf": 0.0, "url": "",
        })
        entry["keyword_score"] = 1 / rank
        entry["_rrf"] += 1 / (60 + rank)
    output = sorted(fused.values(), key=lambda item: item["_rrf"], reverse=True)[:limit]
    for item in output:
        item["score"] = round(min(1.0, item.pop("_rrf") * 30), 4)
    return output


def read_section(paper_id: str, section: str) -> list[dict]:
    with connect() as con:
        paper = con.execute("SELECT title,filename FROM papers WHERE id=?", (paper_id,)).fetchone()
        if not paper:
            return []
        rows = con.execute("SELECT id,section,page,body,source_url FROM chunks WHERE paper_id=? AND (lower(section) LIKE ? OR lower(body) LIKE ?) ORDER BY page LIMIT 8", (paper_id, f"%{section.lower()}%", f"%{section.lower()}%")).fetchall()
    return [{"paper_id": paper_id, "title": paper["title"], "filename": paper["filename"], "chunk_id": row["id"], "source_url": row["source_url"], "section": row["section"], "page": row["page"], "text": row["body"], "score": 1.0, "url": ""} for row in rows]
