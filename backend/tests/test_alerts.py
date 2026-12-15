"""Tests for the alert rules (app.services.alert_service)."""

from types import SimpleNamespace

from app.models.notification import NotificationSeverity
from app.services import alert_service as a


def _std(ref="ISO 10993-1:2018", title="Biological evaluation", stage_name=None, status="active"):
    return SimpleNamespace(iso_reference=ref, title=title, stage_name=stage_name, status=status)


def test_withdrawn_and_replaced_are_critical_everything_else_is_important():
    assert a.severity_for("withdrawn") == NotificationSeverity.critical
    assert a.severity_for("replaced") == NotificationSeverity.critical
    for evt in ("updated", "amended", "status_change"):
        assert a.severity_for(evt) == NotificationSeverity.warning


def test_only_lifecycle_events_raise_alerts():
    assert set(a.ALERT_EVENTS) == {"withdrawn", "replaced", "updated", "amended", "status_change"}
    for evt in ("new", "purchased", "document_uploaded"):
        assert evt not in a.ALERT_EVENTS


def test_alert_text_names_the_standard_and_the_action():
    title, body = a.alert_content("withdrawn", _std(), "ISO 10993-1:2018")
    assert title == "Withdrawn: ISO 10993-1:2018"
    assert "Action needed" in body
    title, body = a.alert_content("updated", _std("ASTM D638-22"), "ASTM D638-14")
    assert title == "Revised: ASTM D638-22"
    assert "You hold ASTM D638-14." in body
    # No "you hold" repeat when the changed standard is the held one.
    assert "You hold" not in a.alert_content("updated", _std(), "ISO 10993-1:2018")[1]
    title, body = a.alert_content("status_change", _std(stage_name="Under review"), None)
    assert "Under review" in body


def test_status_change_text_uses_the_plain_status_value():
    from enum import Enum

    class Status(str, Enum):
        active = "active"

    body = a.alert_content("status_change", _std(status=Status.active), None)[1]
    assert "now active" in body and "Status." not in body


def test_first_sync_of_empty_details_is_not_an_alert():
    old = {"stage": None, "status": "withdrawn", "title": "T", "published_date": None}
    new = {"stage": "95.99", "status": "withdrawn", "title": "T", "published_date": "2024-03-01"}
    assert a.classify_change("updated", old, new) is None


def test_stage_move_is_a_stage_change_and_a_withdrawal_when_it_ends_withdrawn():
    old = {"stage": "60.60", "status": "active", "title": "T"}
    moved = a.classify_change("updated", old, {"stage": "90.92", "status": "active", "title": "T", "stage_name": "to be revised"})
    assert moved["event_type"] == "status_change" and moved["new_stage"] == "90.92"
    gone = a.classify_change("updated", old, {"stage": "95.99", "status": "withdrawn", "title": "T"})
    assert gone == {"event_type": "withdrawn"}


def test_title_change_is_details_changed_and_nothing_changed_is_nothing():
    old = {"stage": "60.60", "status": "active", "title": "Old"}
    c = a.classify_change("updated", old, {"stage": "60.60", "status": "active", "title": "New"})
    assert c["kind"] == "details" and c["field"] == "Title"
    assert a.classify_change("updated", old, dict(old)) is None


def test_astm_new_revision_still_reads_as_revised():
    c = a.classify_change("updated", {"previous_edition": "ASTM F1-20"}, {"title": "T"})
    assert c["kind"] == "revised"
    title, _ = a.alert_content("updated", _std(), None, c)
    assert title.startswith("Revised:") and a.alert_label(title) == "Revised"


def test_alert_wording_matches_what_happened():
    t, b = a.alert_content("status_change", _std(), None, {"event_type": "status_change", "old_stage": "60.60", "new_stage": "90.92", "stage_name": "to be revised"})
    assert t.startswith("Stage changed:") and "60.60 to 90.92" in b
    t, b = a.alert_content("updated", _std(), None, {"kind": "details", "field": "Title", "old": "Old", "new": "New"})
    assert a.alert_label(t) == "Details changed" and "Old → New" in b
