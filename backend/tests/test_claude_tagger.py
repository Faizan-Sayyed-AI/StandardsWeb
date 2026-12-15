import asyncio
import io
import json
import os
import tempfile
import zipfile
from types import SimpleNamespace

import anthropic
import httpx2

from app.core.claude_tagger import (
    CATEGORY_KEYS,
    MAX_ITEMS_PER_CATEGORY,
    PermanentTaggingError,
    choose_input,
    normalize_result,
    tag_file,
)

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _tmp(data: bytes, suffix: str = "") -> str:
    f = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    f.write(data)
    f.close()
    return f.name


def _pdf_with_text(pages: int = 3) -> str:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for p in range(pages):
        y = 800
        for i in range(30):
            c.drawString(40, y, f"Page {p + 1} line {i}: the tensile test shall be performed on three specimens of metal.")
            y -= 20
        c.showPage()
    c.save()
    return _tmp(buf.getvalue(), ".pdf")


def _pdf_scanned(pages: int = 2) -> str:
    """Pages that carry no text layer at all, like a scan."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for _ in range(pages):
        c.rect(50, 50, 200, 200, fill=1)
        c.showPage()
    c.save()
    return _tmp(buf.getvalue(), ".pdf")


def _ooxml(member: str, xml: str) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(member, xml)
    return _tmp(buf.getvalue())


GOOD = {
    "document_type": "standard",
    "summary": "Tensile testing of metals.",
    "department": "Materials Engineering",
    **{k: [] for k in CATEGORY_KEYS},
    "category_02_primary_subject": ["Tensile testing", "tensile testing", " Metals "],
}


class FakeClient:
    """Stands in for anthropic.AsyncAnthropic; records the request it was given."""

    def __init__(self, text=None, stop_reason="end_turn", raises=None):
        self.calls = []
        self._text, self._stop, self._raises = text, stop_reason, raises
        self.messages = SimpleNamespace(create=self._create)

    async def _create(self, **kw):
        self.calls.append(kw)
        if self._raises:
            raise self._raises
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self._text)],
            stop_reason=self._stop,
            usage=SimpleNamespace(input_tokens=1234, output_tokens=56),
            _request_id="req_test",
        )

    async def close(self):  # pragma: no cover
        pass


def _run(client, path, mime=PDF, **kw):
    return asyncio.run(
        tag_file(path, "doc.pdf", mime, api_key="k", model="claude-opus-5-5", max_chars=kw.pop("max_chars", 10_000), client=client, **kw)
    )


def _api_error(cls, status):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("boom", response=httpx2.Response(status, request=req), body=None)


# ── result normalisation ────────────────────────────────────────────────────
def test_normalize_dedupes_trims_and_fills_missing_keys():
    r = normalize_result({"summary": " ok ", "category_02_primary_subject": ["A", "a", " A  b ", "", 5]})
    assert r["summary"] == "ok"
    assert r["category_02_primary_subject"] == ["A", "A b", "5"]
    assert all(r[k] == [] for k in CATEGORY_KEYS if k != "category_02_primary_subject")
    assert r["document_type"] == "" and r["department"] == ""


def test_normalize_caps_list_length_and_rejects_empty():
    r = normalize_result({"summary": "s", "category_01_metadata": [f"item {i}" for i in range(40)]})
    assert len(r["category_01_metadata"]) == MAX_ITEMS_PER_CATEGORY
    for bad in (None, [], {"summary": ""}):
        try:
            normalize_result(bad)
            raise AssertionError("should have raised")
        except RuntimeError:
            pass


# ── choosing the input ──────────────────────────────────────────────────────
def test_pdf_with_text_is_sent_as_text():
    inp = choose_input(_pdf_with_text(), PDF, 100_000)
    assert inp.kind == "text" and "tensile test" in inp.text and not inp.truncated


def test_scanned_pdf_is_sent_as_pdf():
    inp = choose_input(_pdf_scanned(), PDF, 100_000)
    assert inp.kind == "pdf" and inp.pdf_bytes.startswith(b"%PDF")


def test_long_text_is_truncated_and_flagged():
    inp = choose_input(_pdf_with_text(3), PDF, 500)
    assert inp.kind == "text" and len(inp.text) == 500 and inp.truncated


def test_docx_and_xlsx_text():
    d = choose_input(_ooxml("word/document.xml", "<w:p><w:t>Metric</w:t></w:p><w:p><w:t>threads &amp; fits</w:t></w:p>"), DOCX, 1000)
    assert d.kind == "text" and d.text == "Metric\nthreads & fits"
    x = choose_input(_ooxml("xl/sharedStrings.xml", "<si><t>Steel</t></si><si><t>Grade A</t></si>"), XLSX, 1000)
    assert x.text == "Steel\nGrade A"


def test_unreadable_files_fail_permanently():
    for path, mime in ((_tmp(b"not a pdf"), PDF), (_tmp(b"not a zip"), DOCX), (_tmp(b"x"), "text/plain")):
        try:
            choose_input(path, mime, 1000)
            raise AssertionError("should have raised")
        except PermanentTaggingError:
            pass


# ── the call ────────────────────────────────────────────────────────────────
def test_request_shape_text_input():
    c = FakeClient(text=json.dumps(GOOD))
    r = _run(c, _pdf_with_text())
    kw = c.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["output_config"]["effort"] == "low"
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["output_config"]["format"]["schema"]["additionalProperties"] is False
    blocks = kw["messages"][0]["content"]
    assert blocks[0]["type"] == "text" and "<document>" in blocks[0]["text"]   # text, not page images
    assert r["category_02_primary_subject"] == ["Tensile testing", "Metals"]
    assert r["_meta"]["input_kind"] == "text" and r["_meta"]["input_tokens"] == 1234


def test_request_shape_scanned_pdf_uses_document_block():
    c = FakeClient(text=json.dumps(GOOD))
    _run(c, _pdf_scanned())
    block = c.calls[0]["messages"][0]["content"][0]
    assert block["type"] == "document" and block["source"]["media_type"] == "application/pdf"


def test_refusal_and_bad_answers():
    path = _pdf_with_text()
    try:
        _run(FakeClient(text="", stop_reason="refusal"), path)
        raise AssertionError
    except PermanentTaggingError:
        pass
    for client in (FakeClient(text="{}", stop_reason="max_tokens"), FakeClient(text="not json"), FakeClient(text="{}")):
        try:
            _run(client, path)
            raise AssertionError
        except RuntimeError as e:
            assert not isinstance(e, PermanentTaggingError)   # retryable


def test_api_errors_are_classified():
    path = _pdf_with_text()
    for cls, status in ((anthropic.AuthenticationError, 401), (anthropic.BadRequestError, 400), (anthropic.NotFoundError, 404)):
        try:
            _run(FakeClient(raises=_api_error(cls, status)), path)
            raise AssertionError
        except PermanentTaggingError:
            pass
    # rate limits / server errors must stay retryable
    for cls, status in ((anthropic.RateLimitError, 429), (anthropic.InternalServerError, 500)):
        try:
            _run(FakeClient(raises=_api_error(cls, status)), path)
            raise AssertionError
        except PermanentTaggingError:
            raise AssertionError("should be retryable")
        except anthropic.APIStatusError:
            pass
