"""Amendment drafts in the ISO feed must not be mistaken for their base standard."""
from types import SimpleNamespace

from app.models.standard import StandardStatus
from app.tasks.feeds import _visible_change, parse_iso_entry


def _entry(title: str, stage: str = "20.00") -> dict:
    return {
        "title": title,
        "summary": f"Currently at stage {stage}, TC/SC: ISO/TC 194",
        "link": "https://www.iso.org/x",
    }


def test_awi_amendment_gets_its_own_reference():
    p = parse_iso_entry(_entry("ISO 10993-1:2025 /AWI Amd 1 - Biological evaluation of medical devices"))
    assert p["iso_reference"] == "ISO 10993-1:2025/AWI Amd 1"
    assert p["title"] == "Biological evaluation of medical devices"
    assert p["event_type_hint"] == "amended"


def test_other_draft_prefixes_and_extensions():
    for title, ref in [
        ("ISO 14937:2009 /WD Amd 1 - Sterilization", "ISO 14937:2009/WD Amd 1"),
        ("ISO 1101:1983 /Ext 1:1983 - Technical drawings", "ISO 1101:1983/Ext 1:1983"),
        ("ISO 6631:2025 /DIS Amd 2 - Something", "ISO 6631:2025/DIS Amd 2"),
    ]:
        p = parse_iso_entry(_entry(title))
        assert p["iso_reference"] == ref, p["iso_reference"]
        assert p["event_type_hint"] == "amended"


def test_plain_standard_is_untouched():
    p = parse_iso_entry(_entry("ISO 10993-1:2025 - Biological evaluation of medical devices", "60.60"))
    assert p["iso_reference"] == "ISO 10993-1:2025"
    assert p["event_type_hint"] == "new"


def _std(**kw):
    base = dict(title="T", status=StandardStatus.active, stage_code="60.60", tc_committee="ISO/TC 194",
                edition="2025", published_date=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _parsed(**kw):
    base = dict(title="T", stage="60.60", edition="2025", published_date=None)
    base.update(kw)
    return base


def test_visible_change_detection():
    s = _std()
    assert not _visible_change(s, _parsed(), StandardStatus.active, "ISO/TC 194")
    assert _visible_change(s, _parsed(stage="90.92"), StandardStatus.active, "ISO/TC 194")
    assert _visible_change(s, _parsed(title="Other"), StandardStatus.active, "ISO/TC 194")
    assert _visible_change(s, _parsed(), StandardStatus.withdrawn, "ISO/TC 194")
