import asyncio
import json

import httpx

from app.core.gemini_revision import MAX_CHANGES, normalize, summarize_revision

KEY = "test-key-not-real"


def _answer(obj) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(obj)}]}, "finishReason": "STOP"}]}


def _run(handler, **kw):
    seen = []

    def wrapped(req):
        seen.append(req)
        return handler(req)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(wrapped)) as client:
            return await summarize_revision(
                kind=kw.get("kind", "edition"),
                reference="ISO 10993-1:2025",
                title="Biological evaluation of medical devices",
                previous_reference="ISO 10993-1:2018",
                previous_title="Biological evaluation of medical devices",
                api_key=KEY,
                model="m",
                client=client,
            )

    return asyncio.run(go()), seen


GOOD = {
    "known": True,
    "summary": "Aligned with the risk-management process.",
    "changes": [
        {"location": "Annex B", "topic": "Endpoints table", "change": "revised", "detail": "Reworked."},
        {"location": "Clause 6", "topic": "Evaluation plan", "change": "new", "detail": "Added."},
    ],
}


def test_good_answer_is_kept_and_only_designations_are_sent():
    result, seen = _run(lambda req: httpx.Response(200, json=_answer(GOOD)))
    assert result["summary"] and len(result["changes"]) == 2
    body = seen[0].content.decode()
    assert "ISO 10993-1:2025" in body and "ISO 10993-1:2018" in body
    assert KEY not in str(seen[0].url) and seen[0].headers["x-goog-api-key"] == KEY


def test_unsure_model_gives_nothing():
    result, _ = _run(lambda req: httpx.Response(200, json=_answer({"known": False, "summary": "x", "changes": []})))
    assert result is None


def test_bad_locations_become_general_and_junk_is_dropped():
    out = normalize(
        {
            "known": True,
            "summary": "s",
            "changes": [
                {"location": "page 4 or so", "topic": "A", "change": "new", "detail": "d"},
                {"location": "Annex A", "topic": "B", "change": "maybe", "detail": "d"},
                {"location": "Annex A", "topic": "", "change": "new", "detail": ""},
                "junk",
            ],
        }
    )
    assert [c["location"] for c in out["changes"]] == ["General"]


def test_duplicates_and_cap():
    items = [{"location": "Clause %d" % i, "topic": "t%d" % i, "change": "new", "detail": "d"} for i in range(20)]
    items.append(dict(items[0]))
    out = normalize({"known": True, "summary": "s", "changes": items})
    assert len(out["changes"]) == MAX_CHANGES


def test_empty_summary_gives_nothing():
    assert normalize({"known": True, "summary": "  ", "changes": []}) is None


def test_amendment_prompt_names_the_parent():
    _, seen = _run(lambda req: httpx.Response(200, json=_answer(GOOD)), kind="corrigendum")
    assert "corrigendum" in seen[0].content.decode()
