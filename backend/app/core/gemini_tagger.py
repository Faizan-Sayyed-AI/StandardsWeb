"""
Document AI tagging with the Gemini API (TAGGING_PROVIDER=gemini).

Same result shape as the Claude and external taggers, so document_tags,
search_text and the UI work unchanged:

    {"document_type", "summary", "department", "category_01_metadata", ... "category_09_long_tail_phrases"}

Two calls per document:
  1. Research: Gemini with Google Search grounding looks up what the standard
     covers (scope, other names, related standards, methods, industries).
  2. Structure: a second call, without tools, turns the research and the start of
     the document into the tag JSON. (Search grounding and a JSON response schema
     cannot be combined in one request, hence two calls.)

Only the standard's number and title plus the first MAX_CHARS characters of the
document are sent, not the whole file. The key goes in a request header, never in
the URL, so it cannot end up in access logs. httpx is already a dependency; no
extra package is needed.
"""

import asyncio
import json
import re

import httpx
import structlog

from app.core.claude_tagger import (
    CATEGORY_KEYS,
    MAX_ITEMS_PER_CATEGORY,
    PermanentTaggingError,
    extract_text,
    normalize_result,
)

log = structlog.get_logger(__name__)

API_BASE = "https://generativelanguage.googleapis.com/v1beta"

_CATEGORY_HELP = {
    "category_01_metadata": "identifying facts: designation/number, edition or year, publisher or committee, scope type",
    "category_02_primary_subject": "the main subjects the standard is about",
    "category_03_technical_methods": "test methods, procedures, techniques and processes it specifies or references",
    "category_04_nlp_ai_models": "AI, machine-learning or NLP models it mentions (usually empty for standards)",
    "category_05_application_domain": "industries, products and uses it applies to",
    "category_06_system_architecture": "systems, equipment, components, materials or structures it describes",
    "category_07_statistical_mathematical": "statistical or mathematical methods, quantities, formulas and units it uses",
    "category_08_semantic_conceptual": "key concepts, defined terms, abbreviations and alternative names",
    "category_09_long_tail_phrases": "specific multi-word phrases someone might search for to find this standard",
}

RESEARCH_PROMPT = (
    "You help index technical standards so people can find them by search. Use Google Search to find what the "
    "standard below covers. Reply with short plain notes only (no preamble): its scope and purpose, other names and "
    "abbreviations, related standards, the test methods or requirements it contains, the industries and products that "
    "use it, and the department or discipline that owns it."
)

STRUCTURE_PROMPT = (
    "You index technical standards so people can find them by search. Using the research notes and the start of the "
    "document, return the standard's tags as JSON.\n\n"
    "- document_type: one lowercase word or short phrase, e.g. standard, technical report, specification, guideline.\n"
    "- summary: one or two plain sentences, under 300 characters, on what the standard covers and who uses it. "
    "State facts only; never mention searching, sources, uncertainty or that the text is incomplete.\n"
    "- department: the engineering or business discipline that owns it, e.g. Mechanical Engineering, Quality Assurance.\n"
    "- Each category is a list of short phrases (a few words each, at most "
    f"{MAX_ITEMS_PER_CATEGORY} per list). Use an empty list when nothing fits; never pad a list.\n"
    + "\n".join(f"  - {k}: {v}" for k, v in _CATEGORY_HELP.items())
)

# Gemini's responseSchema uses upper-case type names.
_STR_LIST = {"type": "ARRAY", "items": {"type": "STRING"}}
RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "document_type": {"type": "STRING"},
        "summary": {"type": "STRING"},
        "department": {"type": "STRING"},
        **{k: _STR_LIST for k in CATEGORY_KEYS},
    },
    "required": ["document_type", "summary", "department", *CATEGORY_KEYS],
}

# HTTP statuses that retrying cannot fix: bad key, no access, unknown model.
_PERMANENT = {401, 403, 404}


def _error_message(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("error", {}).get("message") or resp.text)[:300]
    except Exception:  # noqa: BLE001
        return resp.text[:300]


def _parts_text(data: dict) -> str:
    cand = (data.get("candidates") or [{}])[0]
    return "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if isinstance(p, dict))


_OVERLOAD = {500, 502, 503, 504}
_QUICK_RETRY_DELAYS = (2.0, 4.0, 8.0)  # seconds; Google's 503 "high demand" usually clears fast
_FALLBACK_MODEL = "gemini-3.5-flash-lite"


async def _post(client: httpx.AsyncClient, model: str, api_key: str, body: dict) -> httpx.Response:
    return await client.post(
        f"{API_BASE}/models/{model}:generateContent",
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json=body,
    )


async def _generate(client: httpx.AsyncClient, model: str, api_key: str, body: dict) -> dict:
    # Google answers 503 when the model is overloaded. Retry within the call a few
    # times, then try the lighter model once, so an upload is not left waiting minutes
    # for the Celery retry.
    resp = await _post(client, model, api_key, body)
    for delay in _QUICK_RETRY_DELAYS:
        if resp.status_code not in _OVERLOAD:
            break
        await asyncio.sleep(delay)
        resp = await _post(client, model, api_key, body)
    if resp.status_code in _OVERLOAD and model != _FALLBACK_MODEL:
        log.warning("gemini_model_fallback", model=model, fallback=_FALLBACK_MODEL)
        resp = await _post(client, _FALLBACK_MODEL, api_key, body)
    if resp.status_code in _PERMANENT:
        raise PermanentTaggingError(f"Gemini API configuration problem ({resp.status_code}): {_error_message(resp)}")
    if resp.status_code == 400:
        # A bad key also answers 400 ("API key not valid"); a bad request is permanent too.
        raise PermanentTaggingError(f"Gemini rejected the request: {_error_message(resp)}")
    resp.raise_for_status()  # 429 and persistent 5xx are retried by the Celery task
    return resp.json()


def _excerpt(path: str, mime_type: str, max_chars: int) -> tuple[str, bool]:
    try:
        text, _pages = extract_text(path, mime_type)
    except Exception as exc:  # noqa: BLE001 — scans and odd files just mean no excerpt
        log.warning("gemini_extract_failed", error=str(exc) or type(exc).__name__)
        return "", False
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:max_chars], len(text) > max_chars


async def tag_file(
    path: str,
    filename: str,
    mime_type: str,
    *,
    reference: str,
    title: str,
    api_key: str,
    model: str,
    max_chars: int,
    use_search: bool = True,
    client: httpx.AsyncClient | None = None,  # injectable for tests
) -> dict:
    """Tag one local file with Gemini and return the document_tags-shaped result."""
    excerpt, truncated = _excerpt(path, mime_type, max_chars)
    subject = f"Standard: {reference}\nTitle: {title}\nFilename: {filename}"
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0))

    notes = ""
    queries: list[str] = []
    sources: list[str] = []
    try:
        if use_search:
            try:
                data = await _generate(
                    client,
                    model,
                    api_key,
                    {
                        "systemInstruction": {"parts": [{"text": RESEARCH_PROMPT}]},
                        "contents": [{"role": "user", "parts": [{"text": subject}]}],
                        "tools": [{"google_search": {}}],
                    },
                )
                notes = _parts_text(data).strip()
                grounding = ((data.get("candidates") or [{}])[0]).get("groundingMetadata") or {}
                queries = [str(q) for q in grounding.get("webSearchQueries", [])][:8]
                sources = [
                    str(c["web"]["uri"]) for c in grounding.get("groundingChunks", []) if isinstance(c.get("web"), dict)
                ][:8]
            except PermanentTaggingError as exc:
                # A rejected key must stop everything; a model without search support need not.
                if "configuration problem" in str(exc):
                    raise
                log.warning("gemini_research_skipped", reason=str(exc)[:200])
            except httpx.HTTPStatusError as exc:
                # No quota for Google Search on this plan (429): tag without the research
                # step rather than failing the upload. It starts working once the quota exists.
                if exc.response.status_code != 429:
                    raise
                log.warning("gemini_research_skipped", reason="search quota exceeded (429)")

        content = f"{subject}\n\n"
        if notes:
            content += f"<research_notes>\n{notes}\n</research_notes>\n\n"
        if excerpt:
            content += f"<document_start>\n{excerpt}\n</document_start>"
        data = await _generate(
            client,
            model,
            api_key,
            {
                "systemInstruction": {"parts": [{"text": STRUCTURE_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": content}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseSchema": RESPONSE_SCHEMA,
                    "temperature": 0.2,
                },
            },
        )
    finally:
        if own_client:
            await client.aclose()

    block = (data.get("promptFeedback") or {}).get("blockReason")
    if block:
        raise PermanentTaggingError(f"Gemini declined to process this document ({block})")
    cand = (data.get("candidates") or [{}])[0]
    if cand.get("finishReason") == "MAX_TOKENS":
        raise RuntimeError("Gemini's answer was cut off")
    text = _parts_text(data)
    try:
        result = normalize_result(json.loads(text))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Gemini returned invalid JSON: {exc}") from exc

    usage = data.get("usageMetadata") or {}
    # Keys that start with "_" are internal: the API never returns them.
    result["_meta"] = {
        "provider": "gemini",
        "model": model,
        "researched": bool(notes),
        "search_queries": queries,
        "sources": sources,
        "excerpt_truncated": truncated,
        "input_tokens": usage.get("promptTokenCount"),
        "output_tokens": usage.get("candidatesTokenCount"),
    }
    log.info("gemini_tag_complete", filename=filename, model=model, researched=bool(notes))
    return result
