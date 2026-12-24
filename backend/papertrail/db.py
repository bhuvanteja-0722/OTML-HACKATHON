import sqlite3
import os
from contextlib import contextmanager
from typing import Iterator

from .config import settings


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(settings.sqlite_path)
    if os.name == "posix":
        os.chmod(settings.sqlite_path, 0o600)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize() -> None:
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS papers (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, filename TEXT NOT NULL,
            page_count INTEGER NOT NULL, chunk_count INTEGER NOT NULL, added_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chunks (
            id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            section TEXT NOT NULL, page INTEGER NOT NULL, body TEXT NOT NULL,
            source_url TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL,
            trace_json TEXT NOT NULL, sources_json TEXT NOT NULL,
            latency_ms INTEGER NOT NULL, tool_calls INTEGER NOT NULL,
            prompt_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS chunk_search USING fts5(
            chunk_id UNINDEXED, paper_id UNINDEXED, title, section, body,
            tokenize='unicode61 remove_diacritics 2'
        );
        CREATE INDEX IF NOT EXISTS chunks_paper_page ON chunks(paper_id, page);
        CREATE INDEX IF NOT EXISTS runs_created ON runs(created_at DESC);
        INSERT INTO chunk_search(chunk_id, paper_id, title, section, body)
        SELECT c.id, c.paper_id, p.title, c.section, c.body
        FROM chunks c JOIN papers p ON p.id=c.paper_id
        WHERE NOT EXISTS (SELECT 1 FROM chunk_search f WHERE f.chunk_id=c.id);
        """)
        columns = {row["name"] for row in con.execute("PRAGMA table_info(chunks)")}
        if "source_url" not in columns:
            con.execute("ALTER TABLE chunks ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")


def list_papers() -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT * FROM papers ORDER BY added_at DESC").fetchall()
    return [dict(row) for row in rows]


def recent_runs(limit: int = 40) -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(row) for row in rows]
