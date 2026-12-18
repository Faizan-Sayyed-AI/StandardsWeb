import asyncio
import json
import os
import tempfile

import httpx

from app.core.claude_tagger import CATEGORY_KEYS, PermanentTaggingError
from app.core.gemini_tagger import tag_file

KEY = "test-key-not-real"


def _docx_like_text_file() -> str:
    # A path that cannot be parsed as PDF/DOCX: the tagger must carry on without an excerpt.
    f = tempfile.NamedTemporaryFile(delete=False, suffix=".bin")
    f.write(b"not a real document")
    f.close()
    return f.name


def _answer(text: str, **extra) -> dict:
    cand = {"content": {"parts": [{"text": text}]}, "finishReason": "STOP", **extra}
    return {"candidates": [cand], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}


GOOD = {
    "document_type": "standard",
    "summary": "Covers fatigue testing of knee components. Used by implant makers.",
    "department": "Quality Assurance",
    **{k: ["a phrase", "A Phrase", "second"] for k in CATEGORY_KEYS},
}


def _run(handler, **kw):
    seen: list[httpx.Request] = []

    def wrapped(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return handler(req)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(wrapped)) as client:
            return await tag_file(
                _docx_like_text_file(), "x.pdf", "application/pdf",
                reference="ASTM F3210", title="Fatigue Testing", api_key=KEY,
                model="gemini-test", max_chars=6000, client=client, **kw,
            )

    return asyncio.run(go()), seen


def _two_step(req: httpx.Request) -> httpx.Response:
    body = json.loads(req.content)
    if "tools" in body:
        return httpx.Response(200, json=_answer(
            "Fatigue testing of total knee femoral components.",
            groundingMetadata={"webSearchQueries": ["astm f3210"], "groundingChunks": [{"web": {"uri": "https://x.test/a"}}]},
        ))
    return httpx.Response(200, json=_answer(json.dumps(GOOD)))


def test_two_calls_research_then_structure():
    result, seen = _run(_two_step)
    assert len(seen) == 2
    assert "tools" in json.loads(seen[0].content) and "tools" not in json.loads(seen[1].content)
    assert json.loads(seen[1].content)["generationConfig"]["responseMimeType"] == "application/json"
    assert "Fatigue testing of total knee" in json.loads(seen[1].content)["contents"][0]["parts"][0]["text"]
    assert result["summary"].startswith("Covers fatigue")
    assert result["category_02_primary_subject"] == ["a phrase", "second"]  # de-duplicated
    assert result["_meta"]["researched"] is True and result["_meta"]["search_queries"] == ["astm f3210"]


def test_key_is_sent_in_a_header_never_in_the_url():
    _, seen = _run(_two_step)
    for req in seen:
        assert req.headers["x-goog-api-key"] == KEY
        assert KEY not in str(req.url)


def test_search_can_be_turned_off():
    result, seen = _run(_two_step, use_search=False)
    assert len(seen) == 1 and result["_meta"]["researched"] is False


def test_rejected_key_is_permanent():
    try:
        _run(lambda r: httpx.Response(403, json={"error": {"message": "API key not valid"}}))
    except PermanentTaggingError as exc:
        assert "configuration problem" in str(exc)
    else:
        raise AssertionError("expected PermanentTaggingError")


def test_research_failure_without_key_problem_still_tags():
    def handler(req):
        if "tools" in json.loads(req.content):
            return httpx.Response(400, json={"error": {"message": "search not supported"}})
        return httpx.Response(200, json=_answer(json.dumps(GOOD)))

    result, seen = _run(handler)
    assert len(seen) == 2 and result["_meta"]["researched"] is False


def test_search_quota_exceeded_still_tags_without_research():
    def handler(req):
        if "tools" in json.loads(req.content):
            return httpx.Response(429, json={"error": {"message": "quota"}})
        return httpx.Response(200, json=_answer(json.dumps(GOOD)))

    result, seen = _run(handler)
    assert len(seen) == 2 and result["_meta"]["researched"] is False and result["summary"]


def test_rate_limit_is_retryable_not_permanent():
    try:
        _run(lambda r: httpx.Response(429, json={"error": {"message": "slow down"}}))
    except PermanentTaggingError:
        raise AssertionError("429 must be retried, not permanent")
    except httpx.HTTPStatusError:
        pass


def test_blocked_and_cut_off_answers():
    try:
        _run(lambda r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}, "candidates": []}), use_search=False)
    except PermanentTaggingError:
        pass
    else:
        raise AssertionError("expected PermanentTaggingError")
    try:
        _run(lambda r: httpx.Response(200, json=_answer("{", finishReason="MAX_TOKENS")), use_search=False)
    except RuntimeError as exc:
        assert "cut off" in str(exc) or "invalid JSON" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")


def test_invalid_json_is_retryable():
    try:
        _run(lambda r: httpx.Response(200, json=_answer("not json")), use_search=False)
    except PermanentTaggingError:
        raise AssertionError("invalid JSON should be retried")
    except RuntimeError as exc:
        assert "invalid JSON" in str(exc)


def test_overload_is_retried_quickly_then_succeeds(monkeypatch=None):
    from app.core import gemini_tagger

    gemini_tagger._QUICK_RETRY_DELAYS, saved = (0, 0, 0), gemini_tagger._QUICK_RETRY_DELAYS
    try:
        calls = {"n": 0}

        def handler(req):
            calls["n"] += 1
            if calls["n"] < 3:
                return httpx.Response(503, json={"error": {"message": "high demand"}})
            return httpx.Response(200, json=_answer(json.dumps(GOOD)))

        result, _seen = _run(handler, use_search=False)
        assert calls["n"] == 3 and result["summary"]
    finally:
        gemini_tagger._QUICK_RETRY_DELAYS = saved


def test_persistent_overload_falls_back_to_lite_model():
    from app.core import gemini_tagger

    gemini_tagger._QUICK_RETRY_DELAYS, saved = (0, 0, 0), gemini_tagger._QUICK_RETRY_DELAYS
    try:
        def handler(req):
            if "flash-lite" in str(req.url):
                return httpx.Response(200, json=_answer(json.dumps(GOOD)))
            return httpx.Response(503, json={"error": {"message": "high demand"}})

        result, seen = _run(handler, use_search=False)
        assert result["summary"] and "flash-lite" in str(seen[-1].url)
    finally:
        gemini_tagger._QUICK_RETRY_DELAYS = saved
