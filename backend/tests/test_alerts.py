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
