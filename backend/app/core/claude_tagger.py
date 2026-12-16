"""
Document AI tagging with the Claude API.

An alternative to the external tagging service (TAGGING_PROVIDER=claude). It
returns the same structure that service does, so document_tags, search_text and
the UI work unchanged:

    {"document_type", "summary", "department", "category_01_metadata", ... "category_09_long_tail_phrases"}

Input handling, cheapest first:
  * PDF with a text layer -> extract the text (pypdf) and send plain text;
  * DOCX / XLSX            -> extract text from the OOXML parts;
  * PDF with no usable text (scans) -> send the PDF itself as a document block.
Page images are what make PDF input expensive, so text is sent whenever it can be.

The `anthropic` package and pypdf are imported lazily, so the app starts without
them while the external provider is in use.
"""

import base64
import html
import logging
import re
import zipfile
from dataclasses import dataclass

import structlog

log = structlog.get_logger(__name__)

# pypdf warns on every font it cannot fully decode (the text still extracts via
# the font's ToUnicode map), which floods the worker log on real standards.
logging.getLogger("pypdf").setLevel(logging.ERROR)

CATEGORY_KEYS = [
    "category_01_metadata",
    "category_02_primary_subject",
    "category_03_technical_methods",
    "category_04_nlp_ai_models",
    "category_05_application_domain",
    "category_06_system_architecture",
    "category_07_statistical_mathematical",
    "category_08_semantic_conceptual",
    "category_09_long_tail_phrases",
]

_CATEGORY_HELP = {
    "category_01_metadata": "identifying facts: designation/number, edition or year, publisher or committee, scope type",
    "category_02_primary_subject": "the main subjects the document is about",
    "category_03_technical_methods": "test methods, procedures, techniques and processes it specifies or references",
    "category_04_nlp_ai_models": "AI, machine-learning or NLP models and methods it mentions (usually empty for standards)",
    "category_05_application_domain": "industries, products and uses it applies to",
    "category_06_system_architecture": "systems, equipment, components, materials or structures it describes",
    "category_07_statistical_mathematical": "statistical or mathematical methods, quantities, formulas and units it uses",
    "category_08_semantic_conceptual": "key concepts, defined terms and principles",
    "category_09_long_tail_phrases": "specific multi-word phrases someone might search for to find this document",
}

MAX_ITEMS_PER_CATEGORY = 15
MAX_ITEM_CHARS = 120
MAX_SUMMARY_CHARS = 1500

TAG_SCHEMA = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string"},
        "summary": {"type": "string"},
        "department": {"type": "string"},
        **{k: {"type": "array", "items": {"type": "string"}} for k in CATEGORY_KEYS},
    },
    "required": ["document_type", "summary", "department", *CATEGORY_KEYS],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "You index technical standards and related documents so people can find them by search. "
    "Read the document and return its tags as JSON.\n\n"
    "- document_type: one lowercase word or short phrase, e.g. standard, technical report, specification, guideline.\n"
    "- summary: two or three plain-English sentences on what the document covers and who would use it.\n"
    "- department: the engineering or business discipline that owns it, e.g. Mechanical Engineering, Quality Assurance.\n"
    "- Each category is a list of short phrases (a few words each, at most "
    f"{MAX_ITEMS_PER_CATEGORY} per list), taken from the document's own content. Use an empty list when nothing fits; "
    "never pad a list.\n"
    + "\n".join(f"  - {k}: {v}" for k, v in _CATEGORY_HELP.items())
    + "\n\nBase every tag on the document text. If the document is too short or unclear to tag, say so in the "
    "summary and leave the lists empty rather than guessing."
)

# A PDF averaging fewer characters per page than this has no usable text layer
# (a scan), so it is sent as a PDF instead of extracted text.
MIN_CHARS_PER_PAGE = 200
# The API takes 32 MB per request and 600 pages per PDF; base64 adds a third.
MAX_PDF_BYTES = 22 * 1024 * 1024
MAX_PDF_PAGES = 600

_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class PermanentTaggingError(RuntimeError):
    """A failure retrying cannot fix (bad key, rejected or unreadable document)."""


@dataclass
class TaggingInput:
    kind: str  # "text" | "pdf"
    text: str = ""
    pdf_bytes: bytes = b""
    truncated: bool = False


# ── text extraction ─────────────────────────────────────────────────────────
def _pdf_text(path: str) -> tuple[str, int]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PermanentTaggingError("The PDF is password-protected")
        pages = [(p.extract_text() or "") for p in reader.pages]
    except PermanentTaggingError:
        raise
    except Exception as exc:  # noqa: BLE001 — pypdf raises many types on damaged files
        raise PermanentTaggingError(f"The PDF could not be read: {exc}") from exc
    return "\n\n".join(pages), len(pages)


def _ooxml_text(path: str, member: str, paragraph_end: str) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read(member).decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise PermanentTaggingError(f"The file could not be read: {exc}") from exc
    xml = xml.replace(paragraph_end, "\n")
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def extract_text(path: str, mime_type: str) -> tuple[str, int | None]:
    """Return (text, page_count or None). Raises PermanentTaggingError for unreadable files."""
    if mime_type == "application/pdf":
        return _pdf_text(path)
    if mime_type == _DOCX:
        return _ooxml_text(path, "word/document.xml", "</w:p>"), None
    if mime_type == _XLSX:
        return _ooxml_text(path, "xl/sharedStrings.xml", "</si>"), None
    raise PermanentTaggingError(f"Unsupported file type for tagging: {mime_type}")


def choose_input(path: str, mime_type: str, max_chars: int) -> TaggingInput:
    text, pages = extract_text(path, mime_type)
    text = text.strip()
    usable = len(text) >= MIN_CHARS_PER_PAGE * (pages or 1)
    if mime_type != "application/pdf" or usable:
        if not text:
            raise PermanentTaggingError("No text could be extracted from the file")
        truncated = len(text) > max_chars
        return TaggingInput("text", text=text[:max_chars], truncated=truncated)

    # Scanned PDF: let the model read the pages itself.
    if pages and pages > MAX_PDF_PAGES:
        raise PermanentTaggingError(f"Scanned PDF has {pages} pages; the limit is {MAX_PDF_PAGES}")
    with open(path, "rb") as fh:
        data = fh.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise PermanentTaggingError("Scanned PDF is too large to send (over 22 MB) and has no text layer")
    return TaggingInput("pdf", pdf_bytes=data)


# ── result handling ─────────────────────────────────────────────────────────
def _clean_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in value:
        s = re.sub(r"\s+", " ", str(item)).strip()[:MAX_ITEM_CHARS]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
        if len(out) >= MAX_ITEMS_PER_CATEGORY:
            break
    return out


def normalize_result(obj: object) -> dict:
    """Coerce a model answer into exactly the shape document_tags expects."""
    if not isinstance(obj, dict):
        raise RuntimeError("The model returned a non-object result")
    result: dict = {
        "document_type": str(obj.get("document_type") or "").strip()[:100],
        "summary": str(obj.get("summary") or "").strip()[:MAX_SUMMARY_CHARS],
        "department": str(obj.get("department") or "").strip()[:255],
    }
    for key in CATEGORY_KEYS:
        result[key] = _clean_list(obj.get(key))
    if not result["summary"]:
        raise RuntimeError("The model returned no summary")
    return result


# ── the call ────────────────────────────────────────────────────────────────
def _build_content(inp: TaggingInput, filename: str) -> list[dict]:
    instruction = {"type": "text", "text": "Tag this document."}
    if inp.kind == "pdf":
        return [
            {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.standard_b64encode(inp.pdf_bytes).decode("ascii"),
                },
            },
            instruction,
        ]
    return [
        {"type": "text", "text": f"Filename: {filename}\n\n<document>\n{inp.text}\n</document>"},
        instruction,
    ]


async def tag_file(
    path: str,
    filename: str,
    mime_type: str,
    *,
    api_key: str,
    model: str,
    max_chars: int,
    client=None,  # noqa: ANN001 — injectable for tests
) -> dict:
    """Tag one local file with Claude and return the document_tags-shaped result."""
    import json

    import anthropic

    inp = choose_input(path, mime_type, max_chars)
    own_client = client is None
    if own_client:
        client = anthropic.AsyncAnthropic(api_key=api_key, timeout=anthropic.Timeout(600.0, connect=15.0))
    try:
        resp = await client.messages.create(
            model=model,
            max_tokens=4000,
            system=SYSTEM_PROMPT,
            # Extraction, not reasoning: low effort keeps cost and latency down.
            output_config={
                "effort": "low",
                "format": {"type": "json_schema", "schema": TAG_SCHEMA},
            },
            messages=[{"role": "user", "content": _build_content(inp, filename)}],
        )
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError) as exc:
        # Wrong/expired key or unknown model: every document would fail the same way.
        raise PermanentTaggingError(f"Claude API configuration problem: {exc.message}") from exc
    except anthropic.BadRequestError as exc:
        raise PermanentTaggingError(f"Claude rejected the document: {exc.message}") from exc
    finally:
        if own_client:
            await client.close()

    if resp.stop_reason == "refusal":
        raise PermanentTaggingError("Claude declined to process this document")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("Claude's answer was cut off")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        result = normalize_result(json.loads(text))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Claude returned invalid JSON: {exc}") from exc

    usage = getattr(resp, "usage", None)
    result["_meta"] = {
        "provider": "claude",
        "model": model,
        "input_kind": inp.kind,
        "truncated": inp.truncated,
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
        "request_id": getattr(resp, "_request_id", None),
    }
    log.info("claude_tag_complete", filename=filename, **{k: v for k, v in result["_meta"].items() if k != "provider"})
    return result
