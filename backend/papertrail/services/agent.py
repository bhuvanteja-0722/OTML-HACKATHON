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
    tool_reason: str
    evidence_requirements: list[dict[str, str]]
    attempted_requirements: list[str]
    sources: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    tool_calls: int
    rewritten: bool
    answer: str
    synthesis_provider: str
    prompt_tokens: int
    output_tokens: int
    started: float
    latency_ms: int


def get_llm():
    api_key = settings.google_api_key.get_secret_value()
    if not api_key:
        return None
    return init_chat_model(
        f"google_genai:{settings.google_model}",
        api_key=api_key,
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


def _lyzr_synthesize(question: str, evidence: str, requirements: list[dict[str, str]]) -> tuple[str, int, int]:
    payload = {
        "user_id": settings.lyzr_user_id,
        "agent_id": settings.lyzr_agent_id,
        "session_id": f"papertrail-{uuid.uuid4()}",
        "message": (
            "Answer the research question only from the supplied retrieved evidence. "
            "Cite each factual claim as [1], [2], and so on matching the evidence order. "
            "For each evidence requirement, state what the source supports. If a requirement has no matching passage, "
            "say that the evidence is missing and never infer the missing paper's position. Include a compact references list.\n\n"
            f"Question: {question}\nEvidence requirements: {json.dumps(requirements, ensure_ascii=False)}\n"
            f"Retrieved passages:\n{evidence[:16000]}"
        ),
        "system_prompt_variables": {},
        "filter_variables": {},
    }
    request = Request(
        "https://agent-prod.studio.lyzr.ai/v3/inference/chat/",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "x-api-key": settings.lyzr_api_key.get_secret_value()},
        method="POST",
    )
    with urlopen(request, timeout=60) as response:
        result = json.loads(response.read())
    answer = str(result.get("response") or result.get("answer") or "").strip()
    if not answer:
        raise ValueError("Lyzr returned an empty answer")
    usage = result.get("usage") or result.get("usage_metadata") or {}
    prompt_tokens = int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
    output_tokens = int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
    return answer, prompt_tokens, output_tokens


def _fallback_route(question: str) -> dict[str, str]:
    if re.search(r"\b(recent|latest|new paper|arxiv|outside (the )?library)\b", question, re.I):
        return {"action": "search_arxiv", "query": question, "paper_id": "", "section": "", "reason": "The question asks for new or recent work beyond the local library."}
    selected = next((paper for paper in list_papers() if paper["title"].lower() in question.lower()), None)
    section = re.search(r"\b(abstract|introduction|method(?:ology)?|results|discussion|conclusion|limitations|experiments?)\b", question, re.I)
    if selected and section:
        return {"action": "read_section", "query": question, "paper_id": selected["id"], "section": section.group(1), "reason": f"The question names an indexed paper and its {section.group(1)} section."}
    return {"action": "search_index", "query": question, "paper_id": "", "section": "", "reason": "Search the local hybrid index for semantic and exact-term evidence."}


def choose_route(question: str, trace: list[dict[str, Any]]) -> dict[str, Any]:
    llm = get_llm()
    if not llm:
        return {**_fallback_route(question), "prompt_tokens": 0, "output_tokens": 0}
    papers = [{"id": item["id"], "title": item["title"]} for item in list_papers()]
    prior = json.dumps(trace[-1].get("results", [])[:4] if trace else [], ensure_ascii=False)[:2400]
    prompt = f'''You are the PaperTrail research router. Return only one JSON object.
Choose action from search_index, read_section, search_arxiv, answer. Include a short reason for your choice.
Use search_arxiv for recent/new/outside papers. Use read_section only when the question clearly names an indexed paper and a section. Otherwise use search_index. For weak prior retrieval, rewrite its query once; never rewrite a second time. Never invent paper ids.
Schema: {{"action":"search_index|read_section|search_arxiv|answer","query":"search terms","paper_id":"existing id or empty","section":"section or empty","reason":"short tool selection reason"}}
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
            return {"action": route["action"], "query": str(route.get("query") or question), "paper_id": str(route.get("paper_id") or ""), "section": str(route.get("section") or ""), "reason": str(route.get("reason") or "Selected the route most likely to return direct evidence."), "prompt_tokens": prompt_tokens, "output_tokens": output_tokens}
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


def _evidence_requirements(question: str, action: str) -> list[dict[str, str]]:
    papers = list_papers()
    if action != "search_index" or len(papers) < 2 or not re.search(r"\b(compare|comparison|versus|vs\.?|differ|both|these papers)\b", question, re.I):
        return []
    named = [paper for paper in papers if paper["title"].casefold() in question.casefold()]
    if len(named) >= 2:
        selected = named[:2]
    elif named:
        selected = named + [paper for paper in papers if paper["id"] != named[0]["id"]][:1]
    else:
        selected = papers[:2]
    if re.search(r"evaluat|benchmark|metric|memory", question, re.I):
        section = "evaluation"
    elif re.search(r"method|approach|algorithm|architecture", question, re.I):
        section = "method"
    elif re.search(r"result|performance|outcome", question, re.I):
        section = "results"
    elif re.search(r"limitation|weakness|failure", question, re.I):
        section = "limitations"
    else:
        section = "evidence"
    return [{"paper_id": paper["id"], "title": paper["title"], "section": section,
             "query": f"{paper['title']} {section} {question}"} for paper in selected]


def _coverage(requirements: list[dict[str, str]], sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    coverage = []
    for requirement in requirements:
        matches = [source for source in sources if source.get("paper_id") == requirement["paper_id"]]
        coverage.append({**requirement, "covered": bool(matches),
                         "chunk_ids": [source.get("chunk_id", "") for source in matches if source.get("chunk_id")]})
    return coverage


def _missing_requirement(state: ResearchState) -> dict[str, str] | None:
    covered = {item["paper_id"] for item in _coverage(state.get("evidence_requirements", []), state.get("sources", [])) if item["covered"]}
    attempted = set(state.get("attempted_requirements", []))
    return next((item for item in state.get("evidence_requirements", [])
                 if item["paper_id"] not in covered and item["paper_id"] not in attempted), None)


def _plan(state: ResearchState) -> dict[str, Any]:
    route = choose_route(state["question"], state.get("trace", []))
    comparison = re.search(r"\b(compare|comparison|versus|vs\.?|differ|both|these papers)\b", state["question"], re.I)
    if comparison and len(list_papers()) >= 2 and route["action"] not in {"search_arxiv", "search_index"}:
        route["action"] = "search_index"
        route["query"] = state["question"]
        route["reason"] = "A multi-paper comparison needs local evidence from each paper before synthesis."
    requirements = _evidence_requirements(state["question"], route["action"])
    trace = list(state.get("trace", []))
    trace.append({"step": len(trace) + 1, "kind": "model", "tool": "route_planner", "query": route["query"],
                  "reason": route["reason"], "result_count": 0, "results": [], "prompt_tokens": route["prompt_tokens"], "output_tokens": route["output_tokens"]})
    return {"action": route["action"], "search_query": route["query"], "paper_id": route["paper_id"], "section": route["section"],
            "tool_reason": route["reason"], "evidence_requirements": requirements, "attempted_requirements": [],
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
    trace.append({"step": len(trace) + 1, "kind": "tool", "tool": action, "query": query, "reason": state.get("tool_reason", "Selected by the research agent."),
                  "result_count": len(results), "results": results[:6],
                  "latency_ms": round((time.perf_counter() - started) * 1000)})
    return {"sources": results, "trace": trace, "tool_calls": state.get("tool_calls", 0) + 1}


def _fill_evidence_gap(state: ResearchState) -> dict[str, Any]:
    requirement = _missing_requirement(state)
    if not requirement or state.get("tool_calls", 0) >= settings.max_agent_tool_calls:
        return {}
    started = time.perf_counter()
    results = search_index(requirement["query"], limit=3, paper_id=requirement["paper_id"])
    calls = 1
    trace = list(state.get("trace", []))
    reason = f"Fill missing {requirement['section']} evidence for {requirement['title']} after the first pass returned no passage from this paper."
    trace.append({"step": len(trace) + 1, "kind": "tool", "tool": "targeted_section_search", "query": requirement["query"],
                  "reason": reason, "result_count": len(results), "results": results[:6],
                  "latency_ms": round((time.perf_counter() - started) * 1000)})
    if not results and state.get("tool_calls", 0) + calls < settings.max_agent_tool_calls:
        started = time.perf_counter()
        results = read_section(requirement["paper_id"], requirement["section"])
        calls += 1
        trace.append({"step": len(trace) + 1, "kind": "tool", "tool": "read_named_section", "query": requirement["section"],
                  "reason": "The targeted hybrid search returned no passages, so read the requested section directly.", "result_count": len(results), "results": results[:6],
                  "latency_ms": round((time.perf_counter() - started) * 1000)})
    previous = list(state.get("sources", []))
    known = {source.get("chunk_id") or (source.get("paper_id"), source.get("page"), source.get("text")) for source in previous}
    additions = [source for source in results if (source.get("chunk_id") or (source.get("paper_id"), source.get("page"), source.get("text"))) not in known]
    attempted = list(state.get("attempted_requirements", []))
    attempted.append(requirement["paper_id"])
    return {"sources": previous + additions, "trace": trace, "tool_calls": state.get("tool_calls", 0) + calls,
            "attempted_requirements": attempted}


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
        f"[{index}] paper_id={source.get('paper_id','')} chunk_id={source.get('chunk_id','')} | {source.get('title','')} — {source.get('section','')}, page {source.get('page') or 'n/a'} | source={source.get('source_url') or source.get('url','')}\n{source.get('text','')}"
        for index, source in enumerate(sources, 1)
    ) or "No paper evidence was retrieved."
    requirements = state.get("evidence_requirements", [])
    coverage = _coverage(requirements, sources)
    gaps = [item for item in coverage if not item["covered"]]
    prompt = f'''Answer using only the evidence below. Cite each factual claim inline with the matching source [n]. For comparisons, address each evidence requirement separately and clearly state when a paper is missing evidence; never infer its side from the other paper. Include a compact References list with title, section, page, chunk_id, and source URL. Never invent findings.
Question: {state['question']}
Evidence requirements: {json.dumps(requirements, ensure_ascii=False)}
Evidence:
{evidence[:16000]}'''
    prompt_tokens = output_tokens = 0
    provider = "evidence_only"
    synthesis_started = time.perf_counter()
    if settings.lyzr_configured:
        try:
            answer, prompt_tokens, output_tokens = _lyzr_synthesize(state["question"], evidence, requirements)
            provider = "lyzr"
        except Exception as exc:
            if llm:
                try:
                    response = llm.invoke(prompt)
                    answer = _content(response)
                    prompt_tokens, output_tokens = _usage(response)
                    provider = "gemini_fallback"
                except Exception as fallback_exc:
                    answer = f"Lyzr and Gemini synthesis failed ({type(fallback_exc).__name__}). Retrieved evidence is listed below."
                    provider = "evidence_only"
            else:
                answer = f"Lyzr synthesis failed ({type(exc).__name__}). Retrieved evidence is listed below."
    elif llm:
        try:
            response = llm.invoke(prompt)
            answer = _content(response)
            prompt_tokens, output_tokens = _usage(response)
            provider = "gemini"
        except Exception as exc:
            answer = f"Gemini could not complete synthesis ({type(exc).__name__}). The retrieved source evidence is listed below."
    else:
        answer = "Gemini is not configured. Add GOOGLE_API_KEY to the backend `.env` file to synthesize a cited answer. Retrieved evidence is available below."
    trace = list(state.get("trace", []))
    trace.append({"step": len(trace) + 1, "kind": "model", "tool": f"{provider}_synthesis", "query": state["question"],
                  "reason": "Synthesize against the retrieved evidence and explicit evidence requirements.",
                  "result_count": len(sources), "results": [],
                  "latency_ms": round((time.perf_counter() - synthesis_started) * 1000),
                  "prompt_tokens": prompt_tokens, "output_tokens": output_tokens})
    return {"answer": answer, "trace": trace, "synthesis_provider": provider,
            "evidence_coverage": coverage, "evidence_gaps": gaps,
            "prompt_tokens": state.get("prompt_tokens", 0) + prompt_tokens,
            "output_tokens": state.get("output_tokens", 0) + output_tokens}


def _after_tool(state: ResearchState) -> str:
    if state.get("tool_calls", 0) >= settings.max_agent_tool_calls:
        return "synthesize"
    if state.get("action") in {"search_arxiv", "read_section", "answer"}:
        return "synthesize"
    if _missing_requirement(state):
        return "fill_gap"
    if _weak(state.get("sources", [])) and not state.get("rewritten", False):
        return "rewrite"
    return "synthesize"


def _after_gap(state: ResearchState) -> str:
    if state.get("tool_calls", 0) < settings.max_agent_tool_calls and _missing_requirement(state):
        return "fill_gap"
    if state.get("tool_calls", 0) < settings.max_agent_tool_calls and _weak(state.get("sources", [])) and not state.get("rewritten", False):
        return "rewrite"
    return "synthesize"


def build_graph():
    graph = StateGraph(ResearchState)
    graph.add_node("plan", _plan)
    graph.add_node("tool", _run_tool)
    graph.add_node("fill_gap", _fill_evidence_gap)
    graph.add_node("rewrite", _rewrite)
    graph.add_node("synthesize", _synthesize)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "tool")
    graph.add_conditional_edges("tool", _after_tool, {"fill_gap": "fill_gap", "rewrite": "rewrite", "synthesize": "synthesize"})
    graph.add_conditional_edges("fill_gap", _after_gap, {"fill_gap": "fill_gap", "rewrite": "rewrite", "synthesize": "synthesize"})
    graph.add_edge("rewrite", "tool")
    graph.add_edge("synthesize", END)
    return graph.compile()


def run_research(question: str) -> dict[str, Any]:
    initial: ResearchState = {"run_id": str(uuid.uuid4()), "question": question.strip(), "search_query": question.strip(),
                              "trace": [], "sources": [], "tool_calls": 0, "rewritten": False,
                              "evidence_requirements": [], "attempted_requirements": [],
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
