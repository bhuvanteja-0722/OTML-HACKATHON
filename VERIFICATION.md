# PaperTrail verification notes

Run locally with the project's sample corpus. All sample papers are synthetic.

## Completed checks

- Imported the existing synthetic DOCX and verified a retrieved answer reports hybrid Recall@5 `0.84` and unsupported-claim rate `4%` with a paper/page citation. One section-specific formulation routed to a section name that did not exist and returned no evidence; a broader corpus-search formulation succeeded without filling the gap.
- Imported the synthetic rain-garden PDF. Asked about runoff reduction and sedge infiltration; the response returned `31%` and `42 mm/hour` and cited the rain-garden study.
- Imported the synthetic exoplanet PPTX. Extraction completed across three slides. The separate LLM answer request exceeded the interactive check window, so answer quality for this fixture is not marked verified. A standalone retrieval-process check later exited inside a native embedding dependency; the running app remained available.
- Invalid `.docx` fixture returned HTTP 422 with a clear damaged/invalid Office document message. Invalid PDF now returns HTTP 422 with a clear damaged/invalid PDF message; an earlier run exposed and helped fix a 500 response.
- Unsupported `.bin` upload returned HTTP 415. A file over the 35 MB limit returned HTTP 413. A PDF-suffix file with non-PDF bytes returned HTTP 422.
- Parser-level fixture checks extracted all three valid formats and rejected all three invalid fixtures. Added ZIP container count, expanded-size, and compression-ratio limits for DOCX/PPTX imports.
- Checked `/privacy` and `/contact` (HTTP 200), browser 404 (HTML 404), and API 404 (JSON 404).
- Checked security response headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Permissions-Policy` disabling camera, microphone, and geolocation.
- Sent 30 simultaneous `/api/health` requests: 30 succeeded, 0 failed; median 24.7 ms, p95 33.5 ms, max 34 ms in this local run.
- Checked layout widths at 390 px phone, 768 px tablet, 1366 px laptop, and 1920 px desktop. No horizontal document overflow at any width. At 390 px the nav collapses and opens from its menu control; at 768 px the full header fits.

## Limits

The concurrency check covers only lightweight health requests on the local server. It does not predict concurrent LLM capacity, authenticated-user capacity, or a deployed server's throughput. PaperTrail currently has no login or per-user data isolation. The exoplanet answer request took longer than the interactive window; use the Evaluation Lab or retry when provider latency is lower before treating that answer path as verified. Gateway error pages are implemented for 502, 503, 504, and 505 but were not induced from an actual upstream failure during this check.
