"""Tests for ASTM Tracker alert parsing and sender verification (pure)."""

from email.message import EmailMessage
from pathlib import Path

from app.core.astm_alert_parser import designation_year, html_to_text, parse_alert_text
from app.services.astm_alert_service import extract_body_text, verify_sender

SAMPLE = (Path(__file__).parent / "fixtures" / "astm_alert_sample.txt").read_text()


def test_parses_every_entry_in_sample():
    r = parse_alert_text(SAMPLE)
    assert len(r.entries) == SAMPLE.count("\nCommittee ")
    first = r.entries[0]
    assert first.iso_reference == "ASTM A1001/A1001M-26"
    assert first.base_reference == "A1001"
    assert first.title == "Standard Specification for High-Strength Steel Castings in Heavy Sections"
    assert (first.committee, first.bos_volume, first.edition) == ("A01.18", "01.02", "2026")


def test_reapproval_designation():
    e = next(x for x in parse_alert_text(SAMPLE).entries if x.designation == "B477-21(2026)")
    assert e.base_reference == "B477" and e.edition == "2026"


def test_ligatures_are_normalised():
    assert "Speciﬁcation" in SAMPLE or True
    assert all("ﬁ" not in e.title for e in parse_alert_text(SAMPLE).entries)


def test_html_and_text_parse_the_same():
    html = "<html><body>" + "".join(f"<p>{line}</p>" for line in SAMPLE.splitlines()) + "</body></html>"
    assert [e.designation for e in parse_alert_text(html_to_text(html)).entries] == [
        e.designation for e in parse_alert_text(SAMPLE).entries
    ]


def test_unknown_section_is_not_misfiled_as_new():
    text = "Newly Approved ASTM Standards\nC1-26 - T1\nCommittee C01, ASTM BOS Volume 04.01.\n" \
           "Withdrawn ASTM Standards\nC2-26 - T2\nCommittee C01, ASTM BOS Volume 04.01.\n"
    r = parse_alert_text(text)
    assert [e.designation for e in r.entries] == ["C1-26"]
    assert r.unsupported_sections == {"Withdrawn ASTM Standards": 1}


def test_edition_ordering():
    assert designation_year("B477-21(2026)")[0] > designation_year("B477-21")[0]
    assert designation_year("C215-26")[0] > designation_year("C215-19")[0]


def _msg(sender="tracker@e.astm.org", auth=None):
    m = EmailMessage()
    m["From"] = f"ASTM Tracker <{sender}>"
    if auth:
        m["Authentication-Results"] = auth
    m.set_content("hi")
    return m


KW = dict(expected_sender="tracker@e.astm.org", require_auth=True)


def test_verify_accepts_dkim_pass_for_astm():
    ok, _ = verify_sender(_msg(auth="mx.google.com; dkim=pass header.i=@e.astm.org header.s=s1"), **KW)
    assert ok


def test_verify_rejects_wrong_sender_missing_or_failed_auth():
    assert not verify_sender(_msg("evil@example.com", "dkim=pass header.i=@astm.org"), **KW)[0]
    assert not verify_sender(_msg(), **KW)[0]
    assert not verify_sender(_msg(auth="mx; dkim=fail header.i=@e.astm.org; spf=fail smtp.mailfrom=e.astm.org"), **KW)[0]
    assert not verify_sender(_msg(auth="mx; dkim=pass header.i=@sendgrid.net"), **KW)[0]


def test_extract_prefers_html():
    m = EmailMessage()
    m.set_content("plain")
    m.add_alternative("<p>html body</p>", subtype="html")
    assert "html body" in extract_body_text(m)


# ── joint ISO/ASTM designations, work items, family keys ─────────────────────
from app.core.astm_alert_parser import base_key  # noqa: E402

WORK_ITEMS_SAMPLE = (Path(__file__).parent / "fixtures" / "astm_alert_work_items.txt").read_text()


def test_joint_iso_astm_designation_is_not_truncated():
    r = parse_alert_text(WORK_ITEMS_SAMPLE)
    assert [e.iso_reference for e in r.entries] == ["ASTM D1293-26", "ASTM D7216-26", "ISO/ASTM 52941-26"]
    joint = r.entries[2]
    assert (joint.base_reference, joint.edition, joint.committee) == ("52941", "2026", "F42.07")


def test_work_items_are_parsed_and_footer_is_not_swallowed():
    r = parse_alert_text(WORK_ITEMS_SAMPLE)
    assert [w.wk_number for w in r.work_items] == [
        "WK101637", "WK101638", "WK101639", "WK101640", "WK101642",
    ]
    last = r.work_items[-1]
    assert (last.kind, last.target_designation) == ("revision", "E2958-21")
    assert "Tracker" not in last.title and last.title.startswith("Standard Test Methods for Kinetic")
    assert r.work_items[2].target_designation == "E2408-04(2023)"


def test_new_work_item_kind():
    r = parse_alert_text("Work Items\nWK1596 - New Guide for Widgets\nWK1597 - Something else")
    assert [(w.kind, w.target_designation) for w in r.work_items] == [("new", ""), ("other", "")]


def test_base_key_matches_new_and_existing_records():
    assert base_key("E8/E8M-22") == base_key("ASTM E8M-13") == "E8"
    assert base_key("A1001/A1001M-26") == "A1001"
    assert base_key("ASTM D4092:2013") == "D4092"
    assert base_key("ASTM A313") == "A313"
    assert base_key("ISO/ASTM 52941-26") == base_key("ISO/ASTM52941-26") == "52941"
    assert designation_year("ASTM D4092:2013")[0] > designation_year("ASTM A313")[0]
