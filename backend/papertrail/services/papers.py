from __future__ import annotations

import csv
import hashlib
import io
import math
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import fitz
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from ..config import settings
from ..db import chunks_for_paper, delete_paper_chunks, delete_paper_record, get_paper, lexical_search, upsert_paper
from .vectors import dense_search, upsert_chunks

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".txt", ".md", ".csv"}
MAX_ARCHIVE_MEMBERS = 2000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


def _guess_title(text: str, filename: str) -> str:
    for line in text.splitlines():
        clean = re.sub(r"\s+", " ", line).strip()
        if 10 < len(clean) < 180 and not clean.lower().startswith(("arxiv:", "abstract", "contents")):
            return clean
    return Path(filename).stem.replace("_", " ").replace("-", " ").title()


def _validate_office_archive(content: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_MEMBERS or sum(x.file_size for x in members) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ValueError("This Office document expands beyond the safe indexing limits.")
            if any(x.file_size / max(x.compress_size, 1) > 1000 for x in members):
                raise ValueError("This Office document has an unsafe compression ratio.")
    except zipfile.BadZipFile as exc:
        raise ValueError("The uploaded Office document is damaged or invalid.") from exc


def _extract_pages(filename: str, content: bytes) -> list[tuple[int, str, str]]:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError("Use a PDF, DOCX, PPTX, TXT, Markdown, or CSV file.")
    if suffix == ".pdf":
        if not content.startswith(b"%PDF"):
            raise ValueError("The uploaded file is not a readable PDF.")
        try:
            with fitz.open(stream=content, filetype="pdf") as pdf:
                return [(n, "", p.get_text("text") or "") for n, p in enumerate(pdf, start=1)]
        except Exception as exc:
            raise ValueError("The uploaded PDF is damaged or invalid.") from exc
    if suffix == ".docx":
        _validate_office_archive(content)
        from docx import Document as WordDocument
        try:
            document = WordDocument(io.BytesIO(content))
        except Exception as exc:
            raise ValueError("The uploaded Word document is damaged or invalid.") from exc
        blocks = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            blocks.extend(" | ".join(c.text.strip() for c in row.cells) for row in table.rows)
        return [(1, "", "\n".join(blocks))]
    if suffix == ".pptx":
        _validate_office_archive(content)
        from pptx import Presentation
        try:
            presentation = Presentation(io.BytesIO(content))
        except Exception as exc:
            raise ValueError("The uploaded slide deck is damaged or invalid.") from exc
        return [(n, f"Slide {n}: {s.shapes.title.text.strip()}" if s.shapes.title and s.shapes.title.text else f"Slide {n}",
                 "\n".join(sh.text for sh in s.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()))
                for n, s in enumerate(presentation.slides, start=1)]
    decoded = content.decode("utf-8-sig", errors="replace")
    if suffix == ".csv":
        decoded = "\n".join(" | ".join(c.strip() for c in row) for row in csv.reader(io.StringIO(decoded)))
    return [(1, "", decoded)]


def index_document(filename: str, content: bytes) -> dict:
    suffix = Path(filename).suffix.lower()
    paper_id = hashlib.sha256(content).hexdigest()[:24]
    pages = _extract_pages(filename, content)
    title = _guess_title("\n".join(text for _, _, text in pages), filename)
    splitter = RecursiveCharacterTextSplitter(chunk_size=1150, chunk_overlap=180, add_start_index=True)
    records = []
    for page, section_hint, body in pages:
        section = section_hint or "Paper text"
        for line in body.splitlines():
            clean = re.sub(r"\s+", " ", line).strip()
            if len(clean) < 90 and re.match(r"^(\d+(\.\d+)*\s+)?[A-Z][^.!?]{2,80}$", clean):
                section = clean
                break
        for n, text in enumerate(splitter.split_text(body.strip())):
            chunk_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{paper_id}:{page}:{n}:{text[:100]}"))
            source_url = f"/api/papers/{paper_id}/source" + (f"#page={page}" if suffix == ".pdf" else "")
            records.append({"chunk_id": chunk_id, "paper_id": paper_id, "paper_title": title,
                            "filename": Path(filename).name, "section": section, "page": page,
                            "source_url": source_url, "text": text})
    if not records:
        if suffix == ".pdf":
            raise ValueError("No selectable text was found in this PDF. OCR it first, then upload the searchable PDF.")
        raise ValueError("No extractable text was found in this file.")

    source_dir = settings.data_dir / "papers"
    source_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        source_dir.chmod(0o700)
    source_path = source_dir / f"{paper_id}{suffix}"
    for old in source_dir.glob(f"{paper_id}.*"):
        if old != source_path:
            old.unlink(missing_ok=True)
    source_path.write_bytes(content)
    if os.name == "posix":
        source_path.chmod(0o600)

    # Embed/upsert before replacing metadata so a failed embedding leaves the old record usable.
    upsert_chunks(records)
    paper = {"id": paper_id, "title": title, "filename": Path(filename).name, "page_count": len(pages),
             "chunk_count": len(records), "added_at": datetime.now(timezone.utc).isoformat()}
    upsert_paper(paper)
    return paper


def index_pdf(filename: str, content: bytes) -> dict:
    return index_document(filename, content)


def delete_paper(paper_id: str) -> bool:
    if get_paper(paper_id) is None:
        return False
    delete_paper_chunks(paper_id)
    delete_paper_record(paper_id)
    for source in (settings.data_dir / "papers").glob(f"{paper_id}.*"):
        source.unlink(missing_ok=True)
    return True


def search_index(query: str, limit: int = 6, paper_id: str | None = None) -> list[dict]:
    """Fuse Qdrant dense retrieval and Qdrant payload full-text matching."""
    fetch = max(limit * 4, 20)
    dense = dense_search(query, fetch, paper_id)
    tokens = list(dict.fromkeys(re.findall(r"[\w-]{2,}", query.lower())))[:16]
    candidates = lexical_search(tokens, paper_id, limit=max(fetch * 20, 500))
    # BM25-style ranking over Qdrant payloads. All documents and chunks remain in Qdrant.
    terms = set(tokens)
    docs = [row for row in candidates if terms.intersection(re.findall(r"[\w-]{2,}", row.get("text", "").lower()))]
    n = max(len(docs), 1)
    df = {token: sum(token in set(re.findall(r"[\w-]{2,}", row.get("text", "").lower())) for row in docs) for token in terms}
    scored = []
    for row in docs:
        words = re.findall(r"[\w-]{2,}", row.get("text", "").lower())
        counts = {token: words.count(token) for token in terms}
        score = sum(math.log(1 + (n - df[token] + .5) / (df[token] + .5)) * (count * 2.2 / (count + 1.2 * (.25 + .75 * len(words) / 220)))
                    for token, count in counts.items() if count)
        scored.append((score, row))
    keywords = [row for _, row in sorted(scored, key=lambda item: item[0], reverse=True)[:fetch]]
    fused: dict[str, dict] = {}
    for rank, row in enumerate(dense, 1):
        entry = dict(row)
        entry.update({"title": row.get("paper_title", "Untitled paper"), "dense_score": row.get("dense_score"),
                      "keyword_score": None, "_rrf": 1 / (60 + rank)})
        fused[row["chunk_id"]] = entry
    for rank, row in enumerate(keywords, 1):
        entry = fused.setdefault(row["chunk_id"], {**row, "title": row.get("paper_title", "Untitled paper"),
                                                    "dense_score": None, "keyword_score": None, "_rrf": 0})
        entry["keyword_score"] = 1 / rank
        entry["_rrf"] += 1 / (60 + rank)
    output = sorted(fused.values(), key=lambda row: row["_rrf"], reverse=True)[:limit]
    for row in output:
        # Keep the raw fused score available for audits while retaining the
        # normalized score used by the agent's weak-evidence threshold.
        row["rrf_score"] = round(row.pop("_rrf"), 6)
        row["score"] = round(min(1.0, row["rrf_score"] * 30), 4)
        row["url"] = ""
    return output


def read_section(paper_id: str, section: str) -> list[dict]:
    paper = get_paper(paper_id)
    if not paper:
        return []
    needle = section.lower()
    rows = [row for row in chunks_for_paper(paper_id)
            if needle in row.get("section", "").lower() or needle in row.get("text", "").lower()]
    rows.sort(key=lambda row: (row.get("page", 0), row.get("chunk_id", "")))
    return [{**row, "title": paper["title"], "filename": paper["filename"], "score": 1.0, "url": ""}
            for row in rows[:8]]
