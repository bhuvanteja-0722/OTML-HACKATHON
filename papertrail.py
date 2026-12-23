"""PaperTrail — a single-file, agentic research-paper assistant.

Run: streamlit run papertrail.py
Optional Gemini support: set GOOGLE_API_KEY in the environment or Streamlit secrets.
PDF parsing uses PyMuPDF when installed; the retrieval core has a stdlib fallback.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import streamlit as st

APP_DIR = Path(os.getenv("PAPERTRAIL_HOME", Path.home() / ".papertrail"))
DB_PATH = APP_DIR / "papers.sqlite3"
MAX_TOOL_CALLS = 5
MODEL = os.getenv("PAPERTRAIL_MODEL", "gemini-2.0-flash")

st.set_page_config(page_title="PaperTrail | Research assistant", page_icon="◉", layout="wide", initial_sidebar_state="expanded")
st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Mono:wght@400;500&family=Manrope:wght@400;500;600;700;800&display=swap');
:root{--ink:#17231f;--muted:#708078;--paper:#f5f6f1;--line:#e2e7df;--green:#176b52;--mint:#dcefe5;--amber:#dc9e46}
html,body,[class*="css"]{font-family:'Manrope',sans-serif;color:var(--ink)} .stApp{background:var(--paper)}
.block-container{max-width:1240px;padding-top:2.2rem;padding-bottom:3rem}
[data-testid="stSidebar"]{background:#eef2ec;border-right:1px solid var(--line)}
[data-testid="stSidebar"] .block-container{padding-top:1.5rem}
.hero{background:#173c32;color:#f4f8f1;border-radius:22px;padding:30px 34px;margin:4px 0 22px;position:relative;overflow:hidden}
.hero:after{content:'◌';position:absolute;right:25px;top:-57px;font-size:210px;line-height:1;color:#ffffff0c}
.hero small{font:500 11px 'DM Mono';letter-spacing:.15em;text-transform:uppercase;color:#a9d7bd}.hero h1{font-size:38px;line-height:1.12;margin:13px 0 8px;color:#fff}.hero p{margin:0;color:#c5d9ce;font-size:15px;max-width:650px}
.eyebrow{font:500 10px 'DM Mono';text-transform:uppercase;letter-spacing:.14em;color:var(--green)}
.card{background:#fff;border:1px solid var(--line);border-radius:15px;padding:18px 20px;margin:8px 0}
.paper-id{font:500 11px 'DM Mono';color:var(--green);background:var(--mint);border-radius:20px;padding:4px 8px}
.stButton>button{border-radius:10px;font-weight:700}.stTabs [data-baseweb="tab-list"]{gap:8px}.stTabs [data-baseweb="tab"]{border-radius:9px 9px 0 0}
[data-testid="stMetric"]{background:white;border:1px solid var(--line);border-radius:14px;padding:14px 16px}
code{font-family:'DM Mono',monospace}
</style>""", unsafe_allow_html=True)


def db() -> sqlite3.Connection:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE IF NOT EXISTS papers (id TEXT PRIMARY KEY, title TEXT NOT NULL, filename TEXT NOT NULL, added REAL NOT NULL)")
    con.execute("""CREATE TABLE IF NOT EXISTS chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, paper_id TEXT NOT NULL, section TEXT NOT NULL,
        page INTEGER NOT NULL, body TEXT NOT NULL, FOREIGN KEY(paper_id) REFERENCES papers(id))""")
    con.execute("""CREATE TABLE IF NOT EXISTS traces (
        id INTEGER PRIMARY KEY AUTOINCREMENT, query TEXT NOT NULL, started REAL NOT NULL,
        elapsed REAL NOT NULL, calls INTEGER NOT NULL, tools TEXT NOT NULL, answer TEXT NOT NULL)""")
    return con


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def title_from(text: str, filename: str) -> str:
    for line in text.splitlines():
        line = clean(line)
        if 8 < len(line) < 150 and not line.lower().startswith(("arxiv:", "abstract", "contents")):
            return line
    return Path(filename).stem.replace("_", " ").replace("-", " ").title()


def parse_pdf(data: bytes, filename: str) -> tuple[str, list[dict[str, Any]]]:
    try:
        import fitz  # type: ignore
        doc = fitz.open(stream=data, filetype="pdf")
        pages = [p.get_text("text") for p in doc]
    except ImportError:
        try:
            from pypdf import PdfReader  # type: ignore
            import io
            pages = [p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages]
        except ImportError as exc:
            raise RuntimeError("Install PyMuPDF or pypdf to read PDFs.") from exc
    full = "\n".join(pages)
    title = title_from(full, filename)
    sections: list[dict[str, Any]] = []
    for page_num, page_text in enumerate(pages, 1):
        lines = [clean(x) for x in page_text.splitlines() if clean(x)]
        section = "Paper text"
        buf: list[str] = []
        for line in lines:
            # Keep concise standalone headings as navigation metadata.
            is_heading = len(line) <= 90 and (re.match(r"^(\d+(\.\d+)*\s+)?[A-Z][^.!?]{2,80}$", line) or line.isupper())
            if is_heading and len(" ".join(buf)) > 260:
                sections.append({"section": section, "page": page_num, "body": " ".join(buf)})
                buf = []
                section = line[:100]
            else:
                buf.append(line)
        if buf:
            sections.append({"section": section, "page": page_num, "body": " ".join(buf)})
    return title, sections


def add_pdf(name: str, data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()[:16]
    title, chunks = parse_pdf(data, name)
    con = db()
    con.execute("DELETE FROM chunks WHERE paper_id=?", (digest,))
    con.execute("INSERT OR REPLACE INTO papers VALUES(?,?,?,?)", (digest, title, name, time.time()))
    con.executemany("INSERT INTO chunks(paper_id,section,page,body) VALUES(?,?,?,?)", [(digest, x["section"], x["page"], x["body"]) for x in chunks])
    con.commit(); con.close()
    return digest


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9'-]*", text.lower())


def search_index(query: str, limit: int = 6, paper_id: str | None = None) -> list[dict[str, Any]]:
    """Local BM25-style retrieval; no cloud vector service or key required."""
    con = db()
    sql = "SELECT c.*,p.title,p.filename FROM chunks c JOIN papers p ON p.id=c.paper_id"
    args: tuple[Any, ...] = ()
    if paper_id:
        sql += " WHERE p.id=?"; args = (paper_id,)
    rows = [dict(r) for r in con.execute(sql, args).fetchall()]
    con.close()
    if not rows: return []
    q = tokenize(query)
    docs = [tokenize(r["section"] + " " + r["body"]) for r in rows]
    avgdl = max(1, sum(map(len, docs)) / len(docs))
    df = {term: sum(term in set(d) for d in docs) for term in set(q)}
    scored = []
    for row, terms in zip(rows, docs):
        freq: dict[str, int] = {}
        for term in terms: freq[term] = freq.get(term, 0) + 1
        score = 0.0
        for term in q:
            if term not in freq: continue
            idf = __import__("math").log(1 + (len(rows) - df[term] + .5) / (df[term] + .5))
            tf = freq[term]
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(terms) / avgdl))
        if score > 0: scored.append((score, row))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [{**r, "score": round(s, 3)} for s, r in scored[:limit]]


def read_section(paper_id: str, section: str) -> list[dict[str, Any]]:
    con = db()
    rows = con.execute("SELECT c.*,p.title FROM chunks c JOIN papers p ON p.id=c.paper_id WHERE p.id=? AND (lower(c.section) LIKE ? OR lower(c.body) LIKE ?) ORDER BY c.page LIMIT 5", (paper_id, f"%{section.lower()}%", f"%{section.lower()}%")).fetchall()
    con.close()
    return [dict(r) for r in rows]


def search_arxiv(query: str, limit: int = 5) -> list[dict[str, str]]:
    """Search the public arXiv Atom API, with a descriptive user agent."""
    from urllib.parse import quote
    url = "https://export.arxiv.org/api/query?search_query=all:" + quote(query) + f"&start=0&max_results={min(limit,5)}&sortBy=relevance"
    req = urllib.request.Request(url, headers={"User-Agent": "PaperTrail/1.0 (research demo; contact: local-user)"})
    with urllib.request.urlopen(req, timeout=12) as res: xml = res.read().decode("utf-8", "replace")
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml); ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for item in root.findall("a:entry", ns):
        out.append({"title": clean(item.findtext("a:title", "", ns)), "summary": clean(item.findtext("a:summary", "", ns))[:500], "url": item.findtext("a:id", "", ns), "published": item.findtext("a:published", "", ns)[:10]})
    return out


def call_gemini(prompt: str) -> str | None:
    key = os.getenv("GOOGLE_API_KEY", "")
    if not key:
        try: key = st.secrets.get("GOOGLE_API_KEY", "")
        except Exception: key = ""
    if not key: return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={key}"
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": .2, "maxOutputTokens": 1300}}
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as res: obj = json.loads(res.read())
        return obj["candidates"][0]["content"]["parts"][0]["text"]
    except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as exc:
        return f"Model request failed: {exc}"


def route(query: str, history: list[dict[str, Any]]) -> tuple[str, str]:
    """Choose a tool and one argument; one rewrite is permitted for weak retrieval."""
    prompt = f'''You are a research-paper assistant router. Choose exactly one action and return ONLY JSON.
Actions: search_index, read_section, search_arxiv, answer.
Use search_arxiv when the question asks for recent/new/outside papers. Use read_section when it names a paper and section. Otherwise search_index. If prior retrieval is weak, rewrite its query once. Never invent paper IDs. JSON schema: {{"action":"...","query":"...","paper_id":"optional existing id","section":"optional"}}.
Question: {query}
Existing paper IDs: {json.dumps([r["id"] for r in papers()])}
Previous tool results: {json.dumps(history[-1].get("result",[]) if history else [], ensure_ascii=False)[:5000]}'''
    raw = call_gemini(prompt)
    if raw:
        try:
            match = re.search(r"\{.*\}", raw, re.S)
            obj = json.loads(match.group(0) if match else raw)
            if obj.get("action") in {"search_index", "read_section", "search_arxiv", "answer"}:
                return obj["action"], clean(obj.get("query", query)) or query
        except (ValueError, AttributeError): pass
    # Deterministic fallback keeps the app usable without an API key.
    if re.search(r"\b(new|recent|latest|arxiv|outside papers)\b", query, re.I): return "search_arxiv", query
    return "search_index", query


def papers() -> list[dict[str, Any]]:
    con = db(); result = [dict(r) for r in con.execute("SELECT p.*,COUNT(c.id) AS chunks FROM papers p LEFT JOIN chunks c ON c.paper_id=p.id GROUP BY p.id ORDER BY p.added DESC")]; con.close(); return result


def answer_question(query: str) -> tuple[str, list[dict[str, Any]], float]:
    started = time.time(); trace: list[dict[str, Any]] = []; retrieved: list[dict[str, Any]] = []; rewrite_used = False
    for step in range(MAX_TOOL_CALLS):
        action, routed_query = route(query, trace)
        if trace and action == "search_index" and not rewrite_used: rewrite_used = True
        elif trace and action == "search_index" and rewrite_used: action = "answer"
        record: dict[str, Any] = {"step": step + 1, "tool": action, "input": routed_query}
        if action == "search_index":
            retrieved = search_index(routed_query)
            record["result"] = [{"paper": x["title"], "section": x["section"], "page": x["page"], "score": x["score"], "excerpt": x["body"][:350]} for x in retrieved]
            if not retrieved and not rewrite_used: rewrite_used = True
        elif action == "read_section":
            known = papers(); pid = next((x["id"] for x in known if x["id"] in routed_query), known[0]["id"] if known else "")
            retrieved = read_section(pid, routed_query) if pid else []
            record["result"] = [{"paper": x.get("title", ""), "section": x["section"], "page": x["page"], "excerpt": x["body"][:500]} for x in retrieved]
        elif action == "search_arxiv":
            try: record["result"] = search_arxiv(routed_query)
            except Exception as exc: record["result"] = [{"error": str(exc)}]
        else: record["result"] = []
        trace.append(record)
        if action in {"search_index", "read_section"} and retrieved:
            if len(retrieved) >= 2 and step < MAX_TOOL_CALLS - 1: continue
            break
        if action == "search_arxiv": break
        if step >= 2: break
    source_text = "\n\n".join(f"[{i+1}] {x['title']} — {x['section']}, p. {x['page']}\n{x['body']}" for i,x in enumerate(retrieved[:6]))
    if not source_text:
        source_text = json.dumps(trace[-1].get("result", []) if trace else [], ensure_ascii=False)
    prompt = f'''Answer the student's research question using only the supplied evidence. Compare methods directly when asked. Cite each claim inline as [1], [2] and include a short References list with paper title, section, page, and arXiv URL when supplied. Clearly say what evidence is missing. Do not invent facts.
Question: {query}
Evidence:
{source_text[:12000]}'''
    answer = call_gemini(prompt)
    if not answer:
        if retrieved:
            excerpts = "\n\n".join(f"**{x['title']} — {x['section']}, p. {x['page']}**\n{x['body'][:900]} [source {i+1}]" for i,x in enumerate(retrieved[:4]))
            answer = "I found these relevant passages. Add `GOOGLE_API_KEY` to enable a synthesized, cited comparison.\n\n" + excerpts
        else: answer = "I couldn't find supporting passages in your indexed papers. Add relevant PDFs or set `GOOGLE_API_KEY` to enable a fresh arXiv search and synthesized answer."
    elapsed = time.time() - started
    con = db(); con.execute("INSERT INTO traces(query,started,elapsed,calls,tools,answer) VALUES(?,?,?,?,?,?)", (query, started, elapsed, len(trace), json.dumps([x["tool"] for x in trace]), answer)); con.commit(); con.close()
    return answer, trace, elapsed


def header():
    st.markdown('<div class="hero"><small>Research agent · local-first</small><h1>PaperTrail</h1><p>Ask across papers, inspect the evidence, and see why the assistant looked where it did.</p></div>', unsafe_allow_html=True)


def main():
    with st.sidebar:
        st.markdown("### ◉ PaperTrail")
        st.caption("Agentic RAG for research")
        st.divider()
        st.markdown('<span class="eyebrow">Your library</span>', unsafe_allow_html=True)
        ps = papers()
        st.metric("Indexed papers", len(ps))
        st.caption(f"{sum(p['chunks'] for p in ps)} searchable sections")
        st.divider()
        st.markdown("**Agent guardrails**")
        st.caption("3 research tools · max 5 calls · one query rewrite")
        st.caption("Every answer keeps a readable tool trace.")
        st.divider()
        st.caption("Model: " + MODEL + (" · connected" if (os.getenv("GOOGLE_API_KEY") or ("GOOGLE_API_KEY" in st.secrets)) else " · add a key for synthesis"))
    header()
    tab_ask, tab_library, tab_trace, tab_eval = st.tabs(["Ask a question", "Paper library", "Agent traces", "Quick evaluation"])
    with tab_ask:
        left, right = st.columns([1.55, .85], gap="large")
        with left:
            st.markdown('<span class="eyebrow">Research desk</span>', unsafe_allow_html=True)
            question = st.text_area("What do you want to compare?", placeholder="How do these papers evaluate agent memory differently?", height=100, label_visibility="collapsed")
            ask = st.button("Run research agent  ↗", type="primary", use_container_width=True, disabled=not question.strip())
            if ask:
                if not ps: st.warning("Add at least one paper in Paper library first.")
                else:
                    with st.spinner("Choosing a search path and checking the evidence…"):
                        ans, trace, elapsed = answer_question(question.strip())
                    st.session_state["last_answer"] = ans; st.session_state["last_trace"] = trace
                    st.session_state["last_elapsed"] = elapsed
            if st.session_state.get("last_answer"):
                st.markdown("#### Answer")
                st.markdown(st.session_state["last_answer"])
                trace = st.session_state.get("last_trace", [])
                st.caption(f"{len(trace)} tool calls · {st.session_state.get('last_elapsed',0):.1f}s")
                with st.expander("See agent trace", expanded=True):
                    for item in trace:
                        st.markdown(f"**{item['step']}. `{item['tool']}`** · `{item['input']}`")
                        if item.get("result"): st.json(item["result"])
        with right:
            st.markdown('<span class="eyebrow">How it works</span>', unsafe_allow_html=True)
            st.markdown('<div class="card"><b>01 · Search the local index</b><br><small>Find evidence across your uploaded papers.</small></div><div class="card"><b>02 · Read a paper section</b><br><small>Inspect a targeted section when the question needs it.</small></div><div class="card"><b>03 · Find new papers</b><br><small>Search arXiv for evidence beyond your library.</small></div>', unsafe_allow_html=True)
            st.info("Agent calls are capped at five. Retrieval can be rewritten once when evidence looks weak.")
    with tab_library:
        st.markdown('<span class="eyebrow">Library setup</span>', unsafe_allow_html=True)
        st.subheader("Add research papers")
        uploads = st.file_uploader("Upload arXiv PDFs", type=["pdf"], accept_multiple_files=True, help="PDFs are parsed and indexed locally on this machine.")
        if uploads and st.button("Index selected papers", type="primary"):
            progress = st.progress(0, text="Preparing paper index…")
            for i, file in enumerate(uploads):
                try: add_pdf(file.name, file.getvalue()); progress.progress((i+1)/len(uploads), text=f"Indexed {file.name}")
                except Exception as exc: st.error(f"Could not index {file.name}: {exc}")
            st.success("Library updated."); st.rerun()
        st.markdown("#### Indexed collection")
        if ps:
            for p in ps:
                with st.container(border=True):
                    a,b = st.columns([5,1]); a.markdown(f"**{p['title']}**  \n`{p['filename']}` · {p['chunks']} sections")
                    if b.button("Remove", key="rm"+p["id"]):
                        con=db(); con.execute("DELETE FROM chunks WHERE paper_id=?",(p["id"],)); con.execute("DELETE FROM papers WHERE id=?",(p["id"],)); con.commit(); con.close(); st.rerun()
        else: st.info("Your library is empty. Upload 20–30 papers on one research topic to get started.")
    with tab_trace:
        st.markdown('<span class="eyebrow">Decision transparency</span>', unsafe_allow_html=True); st.subheader("Recent agent runs")
        con=db(); logs=[dict(x) for x in con.execute("SELECT * FROM traces ORDER BY id DESC LIMIT 30")]; con.close()
        if logs:
            for log in logs:
                with st.expander(f"{log['query']}  ·  {log['calls']} calls  ·  {log['elapsed']:.1f}s"):
                    st.caption(" → ".join(json.loads(log["tools"])))
                    st.markdown(log["answer"])
        else: st.info("No runs yet. Ask a question to create the first trace.")
    with tab_eval:
        st.markdown('<span class="eyebrow">Baseline vs agent</span>', unsafe_allow_html=True); st.subheader("Question set")
        st.write("Use this small rubric to compare plain retrieval with agentic retrieval across the case study’s three question types.")
        qs = [("Single fact", "What dataset did the paper use?"), ("Comparison", "How do these two papers evaluate agent memory differently?"), ("New paper", "Find a recent paper on long-term agent memory and compare its evaluation.")]
        for typ, q in qs: st.markdown(f"<div class='card'><span class='paper-id'>{typ}</span><p style='margin:12px 0 0'>{q}</p></div>", unsafe_allow_html=True)
        st.caption("Score correctness and sensible tool choice by hand. Compare cost and latency against one-shot retrieval; easy fact questions may not need the agent.")


if __name__ == "__main__":
    main()
