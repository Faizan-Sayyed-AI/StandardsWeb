"""
Send ONE preview digest (email + PDF) to a single address, right now.

Read-only: does not claim a slot, consume the digest queue or touch work items,
so the real Monday/Thursday digest is unaffected. Shows the pending queue
(plus work items); if the queue is empty, the latest ISO and ASTM standards.

    python scripts/send_digest_preview.py you@example.com
"""

import asyncio
import sys
from datetime import datetime
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from zoneinfo import ZoneInfo

import aiosmtplib
from sqlalchemy import select

from app.config import settings
from app.core.email_digest_pdf import build_digest_pdf
from app.core.email_digest_template import DigestItem, DigestSection, render_digest
from app.core.smtp_config import get_active_smtp_settings
from app.database import async_session_factory
from app.models import AstmWorkItem, EmailDigestQueueItem, Standard


def _item(s: Standard, count: int = 1) -> DigestItem:
    return DigestItem(
        standard_id=str(s.id),
        iso_reference=s.iso_reference,
        title=s.title,
        status=str(getattr(s.status, "value", s.status)).upper(),
        count=count,
        edition=str(s.edition or ""),
        committee=str(s.tc_committee or ""),
    )


async def main(to: str) -> None:
    async with async_session_factory() as db:
        queued = (await db.execute(
            select(EmailDigestQueueItem.event_type, EmailDigestQueueItem.standard_id)
            .where(EmailDigestQueueItem.digest_run_id.is_(None))
        )).all()
        work_items = (await db.execute(
            select(AstmWorkItem).where(AstmWorkItem.digest_run_id.is_(None), AstmWorkItem.standard_id.is_not(None))
        )).scalars().all()

        sections: list[DigestSection] = []
        if queued or work_items:
            ids = {sid for _, sid in queued} | {w.standard_id for w in work_items}
            stds = {s.id: s for s in (await db.execute(select(Standard).where(Standard.id.in_(ids)))).scalars()}
            by_event: dict[str, dict] = {}
            for et, sid in queued:
                if sid in stds:
                    by_event.setdefault(et, {}).setdefault(sid, 0)
                    by_event[et][sid] += 1
            for et, label in (("new", "New standards"), ("updated", "Updated"), ("replaced", "Replaced"),
                              ("withdrawn", "Withdrawn"), ("amended", "Amended"), ("status_change", "Status changes")):
                if et in by_event:
                    items = sorted((_item(stds[sid], n) for sid, n in by_event[et].items()), key=lambda i: i.iso_reference)
                    sections.append(DigestSection(et, label, items))
            wi = sorted(
                (DigestItem(str(w.standard_id), w.wk_number, f"Revises {w.target_designation}: {w.title}", "WORK ITEM", 1,
                            committee=str(stds[w.standard_id].tc_committee or "")) for w in work_items if w.standard_id in stds),
                key=lambda i: i.iso_reference,
            )
            if wi:
                sections.append(DigestSection("work_item", "Upcoming revisions", wi))
        else:
            for label, is_astm in (("Latest ISO standards", False), ("Latest ASTM standards", True)):
                cond = Standard.standards_body == "ASTM" if is_astm else (Standard.standards_body != "ASTM") | Standard.standards_body.is_(None)
                rows = (await db.execute(select(Standard).where(cond).order_by(Standard.created_at.desc()).limit(8))).scalars().all()
                if rows:
                    sections.append(DigestSection("new", label, [_item(s) for s in rows]))

        if not sections:
            print("Nothing to preview.")
            return

        smtp = await get_active_smtp_settings(db)
        period = datetime.now(ZoneInfo(settings.EMAIL_DIGEST_TIMEZONE)).strftime("%d %b %Y")
        kw = dict(recipient_name=to, sections=sections, frontend_url=settings.frontend_base_url, period_label=period)
        html, text, total = render_digest(**kw)
        pdf = build_digest_pdf(**kw)

        msg = MIMEMultipart("mixed")
        msg["Subject"] = f"[StandardSphere] Digest PREVIEW: {total} standards"
        msg["From"] = smtp["SMTP_FROM_ADDRESS"]
        msg["To"] = to
        body = MIMEMultipart("alternative")
        body.attach(MIMEText(text, "plain"))
        body.attach(MIMEText(html, "html"))
        msg.attach(body)
        att = MIMEApplication(pdf, _subtype="pdf")
        att.add_header("Content-Disposition", "attachment", filename="StandardSphere_Digest_PREVIEW.pdf")
        msg.attach(att)

        client = aiosmtplib.SMTP(hostname=smtp["SMTP_HOST"], port=smtp["SMTP_PORT"], start_tls=smtp["SMTP_USE_TLS"])
        await client.connect()
        if smtp["SMTP_USER"] and smtp["SMTP_PASSWORD"]:
            await client.login(smtp["SMTP_USER"], smtp["SMTP_PASSWORD"])
        await client.send_message(msg)
        await client.quit()
        print(f"Sent preview with {total} standards to {to} ({len(queued)} queued events, {len(work_items)} work items).")


if __name__ == "__main__":
    if len(sys.argv) != 2 or "@" not in sys.argv[1]:
        sys.exit("usage: python scripts/send_digest_preview.py you@example.com")
    asyncio.run(main(sys.argv[1]))
