"""
Pure rendering for the weekly digest email (no I/O, easy to test).

Input is a list of sections — one per event type, in display order — each with
the standards that had that event this period. A standard that changed several
times is shown once with a change count.
"""

from dataclasses import dataclass
from html import escape

# Display order and labels. document_uploaded is deliberately absent: it never
# enters the digest (see EMAIL_DIGEST_EXCLUDED_EVENT_TYPES).
SECTION_ORDER: list[tuple[str, str]] = [
    ("withdrawn", "Withdrawn"),
    ("replaced", "Replaced"),
    ("new", "New standards"),
    ("updated", "Updated"),
    ("amended", "Amended"),
    ("status_change", "Status changes"),
    ("purchased", "Purchased"),
]

@dataclass
class DigestItem:
    standard_id: str
    iso_reference: str
    title: str
    status: str
    count: int  # how many times this event hit this standard in the period
    edition: str = ""
    committee: str = ""


@dataclass
class DigestSection:
    event_type: str
    label: str
    items: list[DigestItem]  # already deduplicated


def one_section_per_standard(sections: list[DigestSection]) -> list[DigestSection]:
    """Show each standard once, in the first section (display order) it belongs to.

    A standard that was both updated and amended in the same period would otherwise
    be listed twice and counted twice in the total. Sections left empty are dropped.
    """
    seen: set[str] = set()
    result: list[DigestSection] = []
    for sec in sections:
        items = [i for i in sec.items if i.standard_id not in seen]
        seen.update(i.standard_id for i in items)
        if items:
            result.append(DigestSection(sec.event_type, sec.label, items))
    return result


def _status(value: object) -> str:
    return str(getattr(value, "value", value) or "").upper()


def render_digest(
    *,
    recipient_name: str,
    sections: list[DigestSection],
    frontend_url: str,
    period_label: str,
) -> tuple[str, str, int]:
    """Return (html, text, total_standard_count)."""
    total = sum(len(s.items) for s in sections)
    base = frontend_url.rstrip("/")

    rows = ""
    lines = []
    for sec in sections:
        n = len(sec.items)
        rows += (
            '<tr><td style="padding:10px 12px;border-bottom:1px solid #d9dce3;font-size:14px;color:#131825;">'
            f"{escape(sec.label)}</td>"
            '<td align="right" style="padding:10px 12px;border-bottom:1px solid #d9dce3;font-size:14px;'
            f'font-weight:700;color:#131825;">{n}</td></tr>'
        )
        lines.append(f"  - {sec.label}: {n}")
    html_sections = [
        '<table width="100%" border="0" cellspacing="0" cellpadding="0" style="margin-top:24px;">'
        '<tr><td colspan="2" style="background-color:#efcb48;padding:9px 12px;font-size:14px;'
        'font-weight:700;color:#131825;">Summary</td></tr>'
        f"{rows}</table>"
    ]
    text_sections = ["Summary\n" + "\n".join(lines)]

    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>StandardSphere weekly digest</title></head>
<body style="margin:0;padding:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background-color:#fcfcfc;color:#131825;">
<table width="100%" border="0" cellspacing="0" cellpadding="0" style="background-color:#fcfcfc;padding:40px 20px;"><tr><td align="center">
<table width="600" border="0" cellspacing="0" cellpadding="0" style="background-color:#ffffff;border:1px solid #d9dce3;border-top:6px solid #efcb48;">
<tr><td style="padding:28px 32px 0 32px;">
<h1 style="color:#131825;font-size:22px;margin:0;">StandardSphere</h1>
<p style="color:#5a6272;font-size:14px;margin:6px 0 0 0;">Weekly standards digest &middot; {escape(period_label)}</p></td></tr>
<tr><td style="padding:32px;">
<p style="font-size:16px;margin-top:0;">Hello {escape(recipient_name)},</p>
<p style="font-size:15px;color:#131825;">{total} standard{'s' if total != 1 else ''} had updates since the last digest. The attached PDF lists every standard with a link.</p>
{''.join(html_sections)}
<p style="margin-top:32px;text-align:center;"><a href="{escape(base)}" style="background-color:#efcb48;color:#131825;text-decoration:none;padding:12px 28px;border-radius:6px;font-weight:600;display:inline-block;">Open dashboard</a></p>
</td></tr>
<tr><td style="background-color:#f0f1f5;padding:20px;text-align:center;border-top:1px solid #d9dce3;">
<p style="font-size:12px;color:#5a6272;margin:0;">Automated digest from StandardSphere. You receive it because your email is mapped to these lifecycle events.</p>
</td></tr></table></td></tr></table></body></html>"""

    text = (
        f"Hello {recipient_name},\n\n"
        f"StandardSphere weekly digest ({period_label}) - {total} standard"
        f"{'s' if total != 1 else ''} had updates. The full report is attached as a PDF.\n\n"
        + "\n\n".join(text_sections)
        + f"\n\nDashboard: {base}\n\n--\nAutomated digest from StandardSphere.\n"
    )
    return html, text, total
