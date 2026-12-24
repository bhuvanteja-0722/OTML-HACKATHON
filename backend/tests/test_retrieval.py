from unittest.mock import patch

from papertrail.services import papers


def test_search_index_returns_auditable_rrf_scores() -> None:
    dense = [
        {
            "chunk_id": "shared",
            "paper_id": "paper-a",
            "paper_title": "Paper A",
            "text": "exact exact semantic evidence",
            "dense_score": 0.8,
        },
        {
            "chunk_id": "dense-only",
            "paper_id": "paper-b",
            "paper_title": "Paper B",
            "text": "semantic evidence",
            "dense_score": 0.7,
        },
    ]
    lexical = [
        {
            "chunk_id": "shared",
            "paper_id": "paper-a",
            "paper_title": "Paper A",
            "text": "exact exact semantic evidence",
        },
        {
            "chunk_id": "lexical-only",
            "paper_id": "paper-c",
            "paper_title": "Paper C",
            "text": "exact evidence",
        },
    ]

    with (
        patch.object(papers, "dense_search", return_value=dense),
        patch.object(papers, "lexical_search", return_value=lexical),
    ):
        results = papers.search_index("exact", limit=3)

    assert results[0]["chunk_id"] == "shared"
    assert results[0]["rrf_score"] == round(2 / 61, 6)
    assert results[0]["score"] == round(results[0]["rrf_score"] * 30, 4)
    assert all("_rrf" not in result for result in results)
    assert all("rrf_score" in result for result in results)
