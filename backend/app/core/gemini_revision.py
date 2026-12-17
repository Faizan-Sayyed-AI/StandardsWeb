"""
"What changed" summaries for a standard, written by Gemini from what it already knows.

No document text is sent: only the two designations and titles. The model is told to
answer only when it reliably knows the changes, and to leave out any clause or annex
it is not sure of. Whatever comes back is validated and trimmed here, so the database
only ever holds short, well-formed rows.
"""

import json
import re

import httpx
import structlog

from app.core.gemini_tagger import _generate, _parts_text

log = structlog.get_logger(__name__)

MAX_CHANGES = 8
CHANGE_KINDS = ("new", "revised", "removed", "clarified")

_LOCATION_RE = re.compile(
    r"^(Clauses?|Sections?|Annex(?:es)?|Appendix|Appendices|Tables?|Figures?|Foreword|Introduction|Scope|Bibliography|General)\b",
    re.I,
)

PROMPT = (
    "You write the 'what changed' note shown on a standards library page. You know the revision history of "
    "published standards.\n\n"
    "Rules:\n"
    "- Say what the newer document changed compared with the older one. Be factual, short and specific.\n"
    "- Set known=true ONLY if you reliably know what changed. If you are unsure, or do not know these documents, "
    "set known=false and leave the rest empty. Never guess.\n"
    "- summary: one or two plain sentences, under 260 characters, on the overall change (for example the main "
    "reason for the revision). Do not mention searching, sources, certainty or that you are an AI.\n"
    f"- changes: at most {MAX_CHANGES} items, most important first. Include an item only if you are sure of it.\n"
    "  - location: where in the document, written as 'Clause 4.2', 'Annex B', 'Section 6', 'Foreword', 'Scope', "
    "'Table 1' and so on. Use 'General' when you know a change but not its clause. NEVER invent a clause or annex "
    "number; if you are not sure of the number, use 'General' or leave the item out.\n"
    "  - topic: a few words naming the subject, for example 'Risk management' or 'Endpoints table'.\n"
    "  - change: one of new, revised, removed, clarified.\n"
    "  - detail: one short sentence (under 140 characters) on what actually changed."
)

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "known": {"type": "BOOLEAN"},
        "summary": {"type": "STRING"},
        "changes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "location": {"type": "STRING"},
                    "topic": {"type": "STRING"},
                    "change": {"type": "STRING", "enum": list(CHANGE_KINDS)},
                    "detail": {"type": "STRING"},
                },
                "required": ["location", "topic", "change", "detail"],
            },
        },
    },
    "required": ["known", "summary", "changes"],
}


def _clean(text: object, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def normalize(raw: dict) -> dict | None:
    """Validate the model's answer. None means: nothing reliable to show."""
    if not isinstance(raw, dict) or raw.get("known") is not True:
        return None
    summary = _clean(raw.get("summary"), 300)
    if not summary:
        return None
    changes: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw.get("changes") or []:
        if not isinstance(item, dict):
            continue
        change = _clean(item.get("change"), 20).lower()
        topic = _clean(item.get("topic"), 80)
        detail = _clean(item.get("detail"), 160)
        location = _clean(item.get("location"), 40)
        if change not in CHANGE_KINDS or not (topic or detail):
            continue
        if not _LOCATION_RE.match(location):
            location = "General"
        key = (location.lower(), topic.lower())
        if key in seen:
            continue
        seen.add(key)
        changes.append({"location": location, "topic": topic, "change": change, "detail": detail})
        if len(changes) >= MAX_CHANGES:
            break
    return {"summary": summary, "changes": changes}


async def summarize_revision(
    *,
    kind: str,
    reference: str,
    title: str,
    previous_reference: str,
    previous_title: str | None,
    api_key: str,
    model: str,
    client: httpx.AsyncClient | None = None,  # injectable for tests
) -> dict | None:
    """Ask Gemini what `reference` changed compared with `previous_reference`."""
    if kind == "edition":
        ask = f"Newer edition: {reference} - {title}\nPrevious edition: {previous_reference}"
        if previous_title:
            ask += f" - {previous_title}"
    else:
        label = "corrigendum" if kind == "corrigendum" else "amendment"
        ask = f"The {label} {reference} ({title}) to the standard {previous_reference}. What does this {label} change?"
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0))
    try:
        data = await _generate(
            client,
            model,
            api_key,
            {
                "systemInstruction": {"parts": [{"text": PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": ask}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseSchema": RESPONSE_SCHEMA,
                    "temperature": 0.1,
                },
            },
        )
    finally:
        if own_client:
            await client.aclose()
    try:
        raw = json.loads(_parts_text(data))
    except ValueError as exc:
        raise RuntimeError("Gemini returned invalid JSON for the revision summary") from exc
    return normalize(raw)
