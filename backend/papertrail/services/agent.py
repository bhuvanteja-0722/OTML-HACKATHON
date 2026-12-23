from __future__ import annotations

import json
import re
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, TypedDict
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from langchain.chat_models import init_chat_model
from langgraph.graph import END, START, StateGraph

from ..config import settings
from ..db import connect, list_papers
from .papers import read_section, search_index


class ResearchState(TypedDict, total=False):
    run_id: str
    question: str
    search_query: str
    action: str
    paper_id: str
    section: str
    sources: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    tool_calls: int
    rewritten: bool
    answer: str
    prompt_tokens: int
    output_tokens: int
    started: float
    latency_ms: int


def get_llm():
    if not settings.google_api_key:
        return None
    return init_chat_model(
        f"google_genai:{settings.google_model}",
        api_key=settings.google_api_key,
        temperature=0.15,
    )


def _content(response: Any) -> str:
    content = getattr(response, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content)


def _usage(response: Any) -> tuple[int, int]:
    metadata = getattr(response, "usage_metadata", None) or {}
    return int(metadata.get("input_tokens", metadata.get("prompt_token_count", 0))), int(metadata.get("output_tokens", metadata.get("candidates_token_count", 0)))


def _fallback_route(question: str) -> dict[str, str]:
    if re.search(r"\b(recent|latest|new paper|arxiv|outside (the )?library)\b", question, re.I):
        return {"action": "search_arxiv", "query": question, "paper_id": "", "section": ""}
    selected = next((paper for paper in list_papers() if paper["title"].lower() in question.lower()), None)
    section = re.search(r"\b(abstract|introduction|method(?:ology)?|results|discussion|conclusion|limitations|experiments?)\b", question, re.I)
    if selected and section:
        return {"action": "read_section", "query": question, "paper_id": selected["id"], "section": section.group(1)}
    return {"action": "search_index", "query": question, "paper_id": "", "section": ""}


def choose_route(question: str, trace: list[dict[str, Any]]) -> dict[str, Any]:
    llm = get_llm()
    if not llm:
        return {**_fallback_route(question), "prompt_tokens": 0, "output_tokens": 0}
    papers = [{"id": item["id"], "title": item["title"]} for item in list_papers()]
    prior = json.dumps(trace[-1].get("results", [])[:4] if trace else [], ensure_ascii=False)[:2400]
    prompt = f'''You are the PaperTrail research router. Return only one JSON object.
Choose action from search_index, read_section, search_arxiv, answer.
Use search_arxiv for recent/new/outside papers. Use read_section only when the question clearly names an indexed paper and a section. Otherwise use search_index. For weak prior retrieval, rewrite its query once; never rewrite a second time. Never invent paper ids.
Schema: {{"action":"search_index|read_section|search_arxiv|answer","query":"search terms","paper_id":"existing id or empty","section":"section or empty"}}
Question: {question}
Papers: {json.dumps(papers, ensure_ascii=False)}
Prior retrieval: {prior}'''
    response = llm.invoke(prompt)
    raw = _content(response)
    prompt_tokens, output_tokens = _usage(response)
    try:
        match = re.search(r"\{.*\}", raw, re.S)
        route = json.loads(match.group(0) if match else raw)
        if route.get("action") in {"search_index", "read_section", "search_arxiv", "answer"}:
            return {"action": route["action"], "query": str(route.get("query") or question), "paper_id": str(route.get("paper_id") or ""), "section": str(route.get("section") or ""), "prompt_tokens": prompt_tokens, "output_tokens": output_tokens}
    except (ValueError, AttributeError, TypeError):
        pass
    return {**_fallback_route(question), "prompt_tokens": prompt_tokens, "output_tokens": output_tokens}


def search_arxiv(query: str) -> list[dict[str, Any]]:
    params = urlencode({"search_query": f"all:{query}", "start": 0, "max_results": 5, "sortBy": "relevance"})
    request = Request("https://export.arxiv.org/api/query?" + params, headers={"User-Agent": "PaperTrail/1.0 research-assistant"})
    with urlopen(request, timeout=18) as response:
        root = ET.fromstring(response.read())
    ns = {"a": "http://www.w3.org/2005/Atom"}
    rows = []
    for entry in root.findall("a:entry", ns):
        rows.append({
            "title": re.sub(r"\s+", " ", entry.findtext("a:title", "", ns)).strip(),
            "text": re.sub(r"\s+", " ", entry.findtext("a:summary", "", ns)).strip(),
            "url": entry.findtext("a:id", "", ns), "published": entry.findtext("a:published", "", ns)[:10],
            "section": "arXiv abstract", "page": None, "paper_id": "", "score": 0.0,
        })
    return rows


def _weak(sources: list[dict[str, Any]]) -> bool:
    return not sources or max(float(source.get("score", 0) or 0) for source in sources) < 0.18


def _plan(state: ResearchState) -> dict[str, Any]:
    route = choose_route(state["question"], state.get("trace", []))
    trace = list(state.get("trace", []))
    trace.append({"step": len(trace) + 1, "kind": "model", "tool": "route_planner", "query": route["query"],
                  "result_count": 0, "results": [], "prompt_tokens": route["prompt_tokens"], "output_tokens": route["output_tokens"]})
    return {"action": route["action"], "search_query": route["query"], "paper_id": route["paper_id"], "section": route["section"],
            "trace": trace, "prompt_tokens": state.get("prompt_tokens", 0) + route["prompt_tokens"],
            "output_tokens": state.get("output_tokens", 0) + route["output_tokens"]}


def _run_tool(state: ResearchState) -> dict[str, Any]:
    if state.get("tool_calls", 0) >= settings.max_agent_tool_calls:
        return {"action": "answer"}
    action, query = state.get("action", "search_index"), state.get("search_query", state["question"])
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    if action == "search_index":
        results = search_index(query, limit=6)
    elif action == "read_section":
        results = read_section(state.get("paper_id", ""), state.get("section", "") or query)
    elif action == "search_arxiv":
        try:
            results = search_arxiv(query)
        except Exception as exc:
            results = [{"error": f"arXiv search failed: {type(exc).__name__}"}]
    trace = list(state.get("trace", []))
    trace.append({"step": len(trace) + 1, "kind": "tool", "tool": action, "query": query,
                  "result_count": len(results), "results": results[:6],
                  "latency_ms": round((time.perf_counter() - started) * 1000)})
    return {"sources": results, "trace": trace, "tool_calls": state.get("tool_calls", 0) + 1}


def _rewrite(state: ResearchState) -> dict[str, Any]:
    if state.get("rewritten"):
        return {"action": "answer"}
    llm = get_llm()
    rewritten = state["question"]
    prompt_tokens = output_tokens = 0
    if llm:
        response = llm.invoke("Rewrite this once as a concise semantic search query for research papers. Return only the query.\n" + state["question"])
        rewritten = _content(response).strip().strip('"') or rewritten
        prompt_tokens, output_tokens = _usage(response)
    trace = list(state.get("trace", []))
    trace.append({"step": len(trace) + 1, "kind": "rewrite", "tool": "query_rewrite", "query": rewritten, "result_count": 0, "results": [], "prompt_tokens": prompt_tokens, "output_tokens": output_tokens})
    return {"search_query": rewritten, "rewritten": True, "action": "search_index", "trace": trace,
            "prompt_tokens": state.get("prompt_tokens", 0) + prompt_tokens,
            "output_tokens": state.get("output_tokens", 0) + output_tokens}


def _synthesize(state: ResearchState) -> dict[str, Any]:
    llm = get_llm()
    sources = state.get("sources", [])
    evidence = "\n\n".join(
        f"[{index}] {source.get('title','')} — {source.get('section','')}, page {source.get('page') or 'n/a'}; {source.get('url','')}\n{source.get('text','')}"
        for index, source in enumerate(sources, 1)
    ) or "No paper evidence was retrieved."
    prompt = f'''Answer the research question using only the evidence below. Cite factual claims inline as [1] or [2]. Compare papers directly when asked. Explain gaps in available evidence. Include a compact References section with title, section, page, and URL when present. Never invent findings.
Question: {state['question']}
Evidence:
{evidence[:16000]}'''
    prompt_tokens = output_tokens = 0
    if llm:
        try:
            response = llm.invoke(prompt)
            answer = _content(response)
            prompt_tokens, output_tokens = _usage(response)
        except Exception as exc:
            answer = f"Gemini could not complete synthesis ({type(exc).__name__}). The retrieved source evidence is listed below."
    else:
        answer = "Gemini is not configured. Add GOOGLE_API_KEY to the backend `.env` file to synthesize a cited answer. Retrieved evidence is available below."
    trace = list(state.get("trace", []))
    trace.append({"step": len(trace) + 1, "kind": "model", "tool": "grounded_answer", "query": state["question"], "result_count": len(sources), "results": [], "latency_ms": 0})
    return {"answer": answer, "trace": trace,
            "prompt_tokens": state.get("prompt_tokens", 0) + prompt_tokens,
            "output_tokens": state.get("output_tokens", 0) + output_tokens}


def _after_tool(state: ResearchState) -> str:
    if state.get("tool_calls", 0) >= settings.max_agent_tool_calls:
        return "synthesize"
    if state.get("action") in {"search_arxiv", "read_section", "answer"}:
        return "synthesize"
    if _weak(state.get("sources", [])) and not state.get("rewritten", False):
        return "rewrite"
    return "synthesize"


def build_graph():
    graph = StateGraph(ResearchState)
    graph.add_node("plan", _plan)
    graph.add_node("tool", _run_tool)
    graph.add_node("rewrite", _rewrite)
    graph.add_node("synthesize", _synthesize)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "tool")
    graph.add_conditional_edges("tool", _after_tool, {"rewrite": "rewrite", "synthesize": "synthesize"})
    graph.add_edge("rewrite", "tool")
    graph.add_edge("synthesize", END)
    return graph.compile()


def run_research(question: str) -> dict[str, Any]:
    initial: ResearchState = {"run_id": str(uuid.uuid4()), "question": question.strip(), "search_query": question.strip(),
                              "trace": [], "sources": [], "tool_calls": 0, "rewritten": False,
                              "started": time.perf_counter(), "prompt_tokens": 0, "output_tokens": 0}
    result = build_graph().invoke(initial, config={"recursion_limit": 16})
    result["latency_ms"] = round((time.perf_counter() - initial["started"]) * 1000)
    result["created_at"] = datetime.now(timezone.utc).isoformat()
    with connect() as con:
        con.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)", (
            result["run_id"], result["question"], result.get("answer", ""), json.dumps(result.get("trace", []), ensure_ascii=False),
            json.dumps(result.get("sources", []), ensure_ascii=False), result["latency_ms"], result.get("tool_calls", 0),
            result.get("prompt_tokens", 0), result.get("output_tokens", 0), result["created_at"],
        ))
    return result


def run_baseline(question: str) -> dict[str, Any]:
    started = time.perf_counter()
    sources = search_index(question, limit=5)
    llm = get_llm()
    evidence = "\n\n".join(f"[{i}] {x['title']} · {x['section']} p.{x['page']}\n{x['text']}" for i, x in enumerate(sources, 1)) or "No passages found."
    prompt = f"Answer only from the evidence; cite [n] and state uncertainty.\nQuestion: {question}\nEvidence:\n{evidence[:10000]}"
    prompt_tokens = output_tokens = 0
    answer = ("Gemini is not configured. Add GOOGLE_API_KEY to the backend `.env` file. "
              "Retrieved evidence is available below." if sources else
              "Baseline retrieval found no matching passages in the indexed corpus.")
    if llm:
        try:
            response = llm.invoke(prompt)
            answer = _content(response)
            prompt_tokens, output_tokens = _usage(response)
        except Exception as exc:
            answer = f"Baseline model failed ({type(exc).__name__})."
    return {"answer": answer, "sources": sources, "latency_ms": round((time.perf_counter() - started) * 1000), "tool_calls": 1, "prompt_tokens": prompt_tokens, "output_tokens": output_tokens}
