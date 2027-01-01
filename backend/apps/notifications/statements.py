"""Monthly account statements (PDF and CSV) built straight from the ledger.

Opening balance = sum of the wallet's postings before the month; every line shows the running balance; the closing
balance equals the wallet balance at month end, so a statement always reconciles to the ledger.
Downloads use a signed 5-minute link (`POST /v1/statements` -> url), so the app can open it in a browser without
handing it a session token.
"""

from __future__ import annotations

import csv
import io
import re
from calendar import monthrange
from datetime import datetime
from itertools import cycle
from typing import Any
from xml.sax.saxutils import escape

from django.db.models import Sum
from django.utils import timezone

from apps.core.currency import MINOR_UNITS
from apps.core.errors import BilyonError
from apps.ledger.models import AccountKind, Posting

LABELS = {
    "P2P": "Payment",
    "DEPOSIT": "Money added",
    "FX_EXCHANGE": "Currency exchange",
    "FX_TRANSFER": "International",
    "MERCHANT_PAYMENT": "Merchant payment",
    "MERCHANT_REFUND": "Refund",
    "MERCHANT_PAYOUT": "Business payout",
    "MERCHANT_REFUND_REVERSED": "Refund returned",
    "GUEST_PAYMENT": "Paid on another phone",
    "PAYMENT_HOLD": "Set aside for a business",
    "PAYMENT_HOLD_RELEASED": "Set-aside money returned",
    "BULK_PAYOUT_PAID": "Paid by a business",
    "BILL_REFUND": "Bill refund",
    "CASH_IN": "Cash in",
    "CASHOUT_HOLD": "Cash out",
    "CASHOUT_RELEASE": "Cash out returned",
    "BILL_PAYMENT": "Bill / airtime",
    "REQUEST_PAYMENT": "Request paid",
    "SPLIT_PAYMENT": "Split bill",
    "GESTURE_FLICK": "Flick payment",
    "GESTURE_GRAB": "Tap & drop",
    "LINK_ESCROW": "Payment link",
    "LINK_CLAIM": "Payment link",
    "LINK_REFUND": "Link refund",
    "OFFLINE_RESERVE": "Offline reserve",
    "OFFLINE_SETTLE": "Offline payment",
    "OFFLINE_RELEASE": "Offline release",
    "ADJUSTMENT": "Adjustment",
    "MINIAPP_PAYMENT": "Mini-app",
}


def _period(month: str) -> tuple[datetime, datetime]:
    try:
        y, m = (int(x) for x in month.split("-"))
        start = datetime(y, m, 1, tzinfo=timezone.get_current_timezone())
    except (ValueError, TypeError) as exc:
        raise BilyonError("Month must look like 2026-11", code="INVALID_MONTH") from exc
    if start.date() > timezone.localdate():
        raise BilyonError("That month hasn't started yet", code="INVALID_MONTH")
    end = datetime(y, m, monthrange(y, m)[1], 23, 59, 59, 999999, tzinfo=timezone.get_current_timezone())
    return start, end


def build(user: Any, month: str, currency: str) -> dict[str, Any]:
    start, end = _period(month)
    base = Posting.objects.filter(account__owner=user, account__kind=AccountKind.USER_WALLET, currency=currency)
    opening = int(base.filter(entry__created_at__lt=start).aggregate(v=Sum("amount"))["v"] or 0)
    rows, bal, total_in, total_out = [], opening, 0, 0
    for p in (
        base.filter(entry__created_at__gte=start, entry__created_at__lte=end)
        .select_related("entry")
        .order_by("entry__created_at", "id")
    ):
        bal += p.amount
        total_in += max(p.amount, 0)
        total_out += -min(p.amount, 0)
        md = p.entry.metadata or {}
        desc = (md.get("merchant", {}) or {}).get("name") or md.get("biller_name") or p.entry.description or ""
        rows.append(
            {
                "date": p.entry.created_at,
                "type": LABELS.get(p.entry.kind, p.entry.kind.title()),
                "description": str(desc)[:60],
                "reference": str(p.entry_id)[:8].upper(),
                "amount": p.amount,
                "balance": bal,
            }
        )
    return {
        "user": user,
        "month": month,
        "currency": currency,
        "start": start,
        "end": end,
        "opening": opening,
        "closing": bal,
        "total_in": total_in,
        "total_out": total_out,
        "rows": rows,
    }


def _fmt(v: int, currency: str) -> str:
    exp = MINOR_UNITS.get(currency, 2)
    return f"{v / 10**exp:,.{exp}f}"


def to_csv(s: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "type", "description", "reference", "amount", "balance", "currency"])
    w.writerow(
        [s["start"].date().isoformat(), "Opening balance", "", "", "", _fmt(s["opening"], s["currency"]), s["currency"]]
    )
    for r in s["rows"]:
        w.writerow(
            [
                timezone.localtime(r["date"]).isoformat(),
                r["type"],
                r["description"],
                r["reference"],
                _fmt(r["amount"], s["currency"]),
                _fmt(r["balance"], s["currency"]),
                s["currency"],
            ]
        )
    w.writerow(
        [s["end"].date().isoformat(), "Closing balance", "", "", "", _fmt(s["closing"], s["currency"]), s["currency"]]
    )
    return buf.getvalue().encode()


def _fonts() -> None:
    from pathlib import Path

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "Bilyon" in pdfmetrics.getRegisteredFontNames():
        return
    folder = Path(__file__).resolve().parent.parent / "core" / "fonts"
    for name, file in {"Bilyon": "BilyonSans-Regular", "BilyonSemi": "BilyonSans-SemiBold", "BilyonWide": "BilyonSans-Wide",
                       "BilyonMoney": "BilyonSans-Money", "Ethiopic": "NotoSansEthiopic-Regular"}.items():
        pdfmetrics.registerFont(TTFont(name, str(folder / f"{file}.ttf")))


def _text(value: Any) -> str:
    """Names are typed by people: escape them, and write Amharic in a font that has it."""
    return re.sub(r"[\u1200-\u139f\u2d80-\u2ddf\uab00-\uab2f]+", r'<font name="Ethiopic">\g<0></font>', escape(str(value)))


def _mark(c: Any, x: float, y: float, size: float, ink: Any) -> None:
    """The B: a phone's edge with two coins (apps/core/static/bilyon/mark.svg), `size` high, bottom left at x, y."""
    from reportlab.lib import colors

    k = size / 20
    c.setFillColor(colors.HexColor("#FFCB05"))
    c.roundRect(x, y, 3.4 * k, 20 * k, 1.7 * k, stroke=0, fill=1)
    c.setFillColor(ink)
    for cx, cy, r in ((7.7, 15.3, 4.7), (9.2, 4.6, 4.6)):  # flat on the left, round on the right
        c.wedge(x + (cx - r) * k, y + (cy - r) * k, x + (cx + r) * k, y + (cy + r) * k, -90, 180, stroke=0, fill=1)
        c.rect(x + 5.6 * k, y + (cy - r) * k, (cx - 5.6) * k, 2 * r * k, stroke=0, fill=1)


def to_pdf(s: dict[str, Any]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import BaseDocTemplate, Frame, NextPageTemplate, PageTemplate, Paragraph, Spacer, Table, TableStyle

    _fonts()
    cur, u, wide = s["currency"], s["user"], A4[0]
    green, ink, muted, line = (colors.HexColor(x) for x in ("#0C3A2B", "#10271E", "#51645B", "#DCE5DF"))
    yellow, leaf, soft = colors.HexColor("#FFCB05"), colors.HexColor("#0A6B48"), colors.HexColor("#F0F4F1")
    unit = "Br " if cur == "ETB" else f"{cur} "
    body = ParagraphStyle("b", fontName="Bilyon", fontSize=8.6, leading=11.5, textColor=ink)
    small = ParagraphStyle("s", parent=body, fontSize=8, textColor=muted)
    right = ParagraphStyle("r", parent=body, alignment=2)
    now = timezone.localtime()

    def foot(c: Any, doc: Any) -> None:
        c.setFont("Bilyon", 7.5)
        c.setFillColor(muted)
        c.drawString(16 * mm, 10 * mm, f"Made on {now:%d %B %Y} at {now:%H:%M}. Every line comes from Bilyon's ledger. "
                                       "Something wrong? Contact support in the app.")
        c.drawRightString(wide - 16 * mm, 10 * mm, f"Page {doc.page}")

    def first(c: Any, doc: Any) -> None:
        top = A4[1]
        c.setFillColor(green)
        c.rect(0, top - 58 * mm, wide, 58 * mm, stroke=0, fill=1)
        _mark(c, 16 * mm, top - 23 * mm, 8 * mm, colors.white)
        c.setFillColor(colors.white)
        c.setFont("BilyonWide", 15)
        c.drawString(24.5 * mm, top - 21 * mm, "Bilyon")
        c.setFont("BilyonSemi", 15)
        c.drawRightString(wide - 16 * mm, top - 20.6 * mm, "Statement")
        c.setFont("Bilyon", 9.5)
        c.setFillColor(colors.HexColor("#B5CCC1"))
        c.drawRightString(wide - 16 * mm, top - 26 * mm, f"{s['start']:%d %B} to {s['end']:%d %B %Y}")
        who = Paragraph(f'<font name="BilyonSemi" size="13" color="#FFFFFF">{_text(u.display_name)}</font><br/>'
                        f'<font color="#B5CCC1">{_text(u.phone or "@" + u.handle)}<br/>'
                        f'{"Birr wallet" if cur == "ETB" else cur + " wallet"}</font>',
                        ParagraphStyle("w", parent=body, fontSize=9.5, leading=14))
        who.wrapOn(c, 110 * mm, 30 * mm)
        who.drawOn(c, 16 * mm, top - 50 * mm)
        # the woven edge, in its simplest form: a row of diamonds between two threads
        y = top - 61.4 * mm
        c.setFillColor(green)
        c.rect(0, y, wide, 3.4 * mm, stroke=0, fill=1)
        for i, tint in zip(range(int(wide / (4 * mm)) + 1), cycle((yellow, colors.HexColor("#4CC38A"), yellow,
                                                                   colors.HexColor("#FF6B4A")))):
            c.saveState()
            c.translate(2 * mm + i * 4 * mm, y + 1.7 * mm)
            c.rotate(45)
            c.setFillColor(tint)
            c.rect(-0.75 * mm, -0.75 * mm, 1.5 * mm, 1.5 * mm, stroke=0, fill=1)
            c.restoreState()
        c.setFillColor(yellow)
        c.rect(0, y, wide, 0.4 * mm, stroke=0, fill=1)
        c.rect(0, y + 3 * mm, wide, 0.4 * mm, stroke=0, fill=1)
        foot(c, doc)

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title=f"Bilyon statement {s['month']}", author="Bilyon")
    side, wd = 16 * mm, wide - 32 * mm
    doc.addPageTemplates([
        PageTemplate("first", [Frame(side, 17 * mm, wd, A4[1] - 85 * mm, 0, 0, 0, 0)], onPage=first),
        PageTemplate("next", [Frame(side, 17 * mm, wd, A4[1] - 33 * mm, 0, 0, 0, 0)], onPage=foot)])
    sums = Table([["You started with", "Came in", "Went out", "You ended with"],
                  [unit + _fmt(s[k], cur) for k in ("opening", "total_in", "total_out", "closing")]], colWidths=[wd / 4] * 4)
    sums.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, 0), "Bilyon", 8.5), ("TEXTCOLOR", (0, 0), (-1, 0), muted),
        ("FONT", (0, 1), (-1, 1), "BilyonMoney", 13), ("TEXTCOLOR", (0, 1), (-1, 1), ink), ("BACKGROUND", (0, 0), (-1, -1), soft),
        ("TOPPADDING", (0, 0), (-1, 0), 9), ("BOTTOMPADDING", (0, 0), (-1, 0), 1), ("TOPPADDING", (0, 1), (-1, 1), 4),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 13), ("LEFTPADDING", (0, 0), (-1, -1), 10), ("ROUNDEDCORNERS", [8, 8, 8, 8])]))
    data: list[list[Any]] = [["When", "What", "Reference", "Amount", "Balance"]]
    for r in s["rows"]:
        what = f'<font name="BilyonSemi">{_text(r["description"])}</font><br/>' if r["description"] else ""
        came = r["amount"] > 0
        data.append([Paragraph(f"{timezone.localtime(r['date']):%d %b, %H:%M}", small),
                     Paragraph(f'{what}<font size="8" color="#51645B">{_text(r["type"])}</font>', body),
                     Paragraph(r["reference"], small),
                     Paragraph(f'<font name="BilyonSemi" color="{"#0A6B48" if came else "#10271E"}">{"+" if came else ""}'
                               f'{_fmt(r["amount"], cur)}</font>', right), Paragraph(_fmt(r["balance"], cur), right)])
    if len(data) == 1:
        data.append(["", Paragraph("Nothing came in or went out this month.", body), "", "", ""])
    t = Table(data, colWidths=[27 * mm, wd - 109 * mm, 24 * mm, 29 * mm, 29 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, 0), "Bilyon", 8.5), ("TEXTCOLOR", (0, 0), (-1, 0), muted), ("ALIGN", (3, 0), (-1, 0), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, leaf), ("LINEBELOW", (0, 1), (-1, -1), 0.4, line),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (-1, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    doc.build([NextPageTemplate("next"), sums, Spacer(1, 7 * mm), t])
    return buf.getvalue()
