"""Pure tests for the weekly digest: slot scheduling and rendering."""

from datetime import datetime, timezone

from app.core.email_digest_template import (
    DigestItem,
    DigestSection,
    render_digest,
)
from app.services.email_digest_service import due_slot_key

KW = dict(days="mon,thu", hour=11, tz_name="Asia/Kolkata")


def utc(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


def test_monday_1100_ist_is_a_slot():
    # 2026-11-23 is a Monday; 11:00 IST == 05:30 UTC
    assert due_slot_key(utc(2026, 11, 23, 5, 30), **KW) == "2026-11-23"


def test_before_1100_ist_is_not_a_slot():
    assert due_slot_key(utc(2026, 11, 23, 5, 29), **KW) is None


def test_catches_up_later_the_same_day():
    assert due_slot_key(utc(2026, 11, 23, 12, 0), **KW) == "2026-11-23"


def test_thursday_is_a_slot_and_tuesday_is_not():
    assert due_slot_key(utc(2026, 11, 26, 6, 0), **KW) == "2026-11-26"  # Thursday
    assert due_slot_key(utc(2026, 11, 24, 6, 0), **KW) is None  # Tuesday


def test_day_is_decided_in_local_time_not_utc():
    # Sunday 22:00 UTC is already Monday 03:30 IST — before the hour, so no slot.
    assert due_slot_key(utc(2026, 11, 22, 22, 0), **KW) is None
    # Monday 20:00 UTC is Tuesday 01:30 IST — wrong day.
    assert due_slot_key(utc(2026, 11, 23, 20, 0), **KW) is None


def _item(i, count=1):
    return DigestItem(f"id-{i}", f"ISO {i}", f"Title <{i}>", "PUBLISHED", count)


def test_email_is_summary_only():
    html, text, total = render_digest(
        recipient_name="Ann & Bob",
        sections=[
            DigestSection("new", "New standards", [_item(1), _item(2, count=3)]),
            DigestSection("updated", "Updated", [_item(3)]),
        ],
        frontend_url="https://example.test/",
        period_label="26 Nov 2026",
    )
    assert total == 3
    assert "Ann &amp; Bob" in html
    assert "New standards" in html and "Updated" in html
    assert "New standards: 2" in text and "Updated: 1" in text
    # no per-standard detail in the body
    assert "ISO 1" not in html and "ISO 1" not in text
    assert "Title" not in html and "Title" not in text
    assert "https://example.test//" not in html


def test_pdf_has_clickable_links_and_lists_everything():
    from app.core.email_digest_pdf import build_digest_pdf

    items = [_item(i) for i in range(12)]
    pdf = build_digest_pdf(
        recipient_name="Ann",
        sections=[DigestSection("updated", "Updated", items)],
        frontend_url="https://example.test/",
        period_label="26 Nov 2026",
    )
    assert pdf.startswith(b"%PDF")
    # link annotations point at the app (uncompressed URIs appear in the annots)
    assert b"https://example.test/standards/id-0" in pdf
    assert f"https://example.test/standards/id-{11}".encode() in pdf  # no cap
    assert b"example.test//" not in pdf


def test_standard_in_two_sections_is_shown_and_counted_once():
    from app.core.email_digest_template import one_section_per_standard

    def item(sid, ref):
        return DigestItem(standard_id=sid, iso_reference=ref, title="t", status="ACTIVE", count=1)

    sections = [
        DigestSection("updated", "Updated", [item("a", "ISO 1"), item("b", "ISO 2")]),
        DigestSection("amended", "Amended", [item("b", "ISO 2")]),
        DigestSection("withdrawn", "Withdrawn", [item("c", "ISO 3")]),
    ]
    result = one_section_per_standard(sections)
    assert [s.event_type for s in result] == ["updated", "withdrawn"]
    assert [len(s.items) for s in result] == [2, 1]
    _html, _text, total = render_digest(recipient_name="X", sections=result, frontend_url="http://x", period_label="p")
    assert total == 3
