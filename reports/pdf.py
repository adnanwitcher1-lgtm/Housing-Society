"""Professional landscape A4 table PDF used by every Print / PDF button (reports and list pages)."""
from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from operations.letters import BRAND_ORANGE, DARK, MUTED, _draw_logo

MARGIN = 12 * mm
ROW_H = 6.6 * mm
HEAD_H = 24 * mm


def _fit(pdf, text, font, size, width):
    """Cut text so it fits `width` points, adding an ellipsis."""
    text = "" if text is None else str(text)
    if pdf.stringWidth(text, font, size) <= width:
        return text
    while text and pdf.stringWidth(text + "...", font, size) > width:
        text = text[:-1]
    return text + "..."


def _col_widths(pdf, headers, rows, total):
    """Share the page width in proportion to the longest cell of each column (min/max capped)."""
    wants = []
    for i, header in enumerate(headers):
        longest = max([pdf.stringWidth(str(header), "Helvetica-Bold", 8)]
                      + [pdf.stringWidth(str(r[i]), "Helvetica", 8) for r in rows[:150]] + [20])
        wants.append(min(longest + 10, 190))
    scale = total / sum(wants)
    return [w * scale for w in wants]


def build_table_pdf(*, title, headers, rows, society=None, subtitle="", footer=None, money_cols=(),
                    summary=None, printed_by=""):
    """Return PDF bytes. `rows`/`footer` hold plain values; columns in `money_cols` are right-aligned.

    `summary` is an optional list of (label, value) pairs shown in a box under the heading."""
    width, height = landscape(A4)
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(width, height))
    pdf.setTitle(title)
    usable = width - 2 * MARGIN
    rows = [["" if c is None else c for c in r] for r in rows]
    widths = _col_widths(pdf, headers, rows, usable)
    money = set(money_cols)
    state = {"page": 0}
    society_name = (getattr(society, "name", "") or "Society")[:60]
    printed = f"Printed {timezone.localtime():%d %b %Y %H:%M}" + (f" by {printed_by}" if printed_by else "")

    def fmt(i, value):
        if i in money and isinstance(value, (int, float)):
            return f"{value:,.0f}"
        return "" if value is None else str(value)

    def start_page():
        state["page"] += 1
        pdf.setFillColor(DARK)
        pdf.rect(0, height - HEAD_H, width, HEAD_H, stroke=0, fill=1)
        pdf.setFillColor(BRAND_ORANGE)
        pdf.rect(0, height - HEAD_H - 1.2 * mm, width, 1.2 * mm, stroke=0, fill=1)
        tx = MARGIN + _draw_logo(pdf, MARGIN, height - 19 * mm, 20 * mm, 13 * mm)
        pdf.setFillColor(colors.white)
        pdf.setFont("Helvetica-Bold", 15)
        pdf.drawString(tx, height - 11 * mm, society_name)
        pdf.setFont("Helvetica", 8.5)
        address = getattr(society, "address", "") or ""
        pdf.drawString(tx, height - 16.5 * mm, address[:110])
        phone = getattr(society, "phone", "") or ""
        if phone:
            pdf.drawString(tx, height - 21 * mm, f"Tel: {phone}")
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawRightString(width - MARGIN, height - 11 * mm, title[:60])
        pdf.setFont("Helvetica", 8.5)
        pdf.drawRightString(width - MARGIN, height - 17 * mm, subtitle[:120])
        y = height - HEAD_H - 8 * mm
        return y

    def footer_line():
        pdf.setStrokeColor(colors.HexColor("#e2e8f0"))
        pdf.line(MARGIN, 11 * mm, width - MARGIN, 11 * mm)
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 7.5)
        pdf.drawString(MARGIN, 7 * mm, printed)
        pdf.drawRightString(width - MARGIN, 7 * mm, f"Page {state['page']}")

    def draw_header(y):
        pdf.setFillColor(colors.HexColor("#f1f5f9"))
        pdf.rect(MARGIN, y - ROW_H + 1.6 * mm, usable, ROW_H, stroke=0, fill=1)
        pdf.setFillColor(DARK)
        pdf.setFont("Helvetica-Bold", 8)
        x = MARGIN
        for i, header in enumerate(headers):
            text = _fit(pdf, header, "Helvetica-Bold", 8, widths[i] - 6)
            if i in money:
                pdf.drawRightString(x + widths[i] - 3, y - 2.2 * mm + 1.6 * mm, text)
            else:
                pdf.drawString(x + 3, y - 2.2 * mm + 1.6 * mm, text)
            x += widths[i]
        return y - ROW_H

    def draw_row(y, values, bold=False, shade=False):
        if shade:
            pdf.setFillColor(colors.HexColor("#f8fafc"))
            pdf.rect(MARGIN, y - ROW_H + 1.6 * mm, usable, ROW_H, stroke=0, fill=1)
        font = "Helvetica-Bold" if bold else "Helvetica"
        pdf.setFillColor(DARK)
        pdf.setFont(font, 8)
        x = MARGIN
        for i, value in enumerate(values):
            text = _fit(pdf, fmt(i, value), font, 8, widths[i] - 6)
            if i in money:
                pdf.drawRightString(x + widths[i] - 3, y - 2.2 * mm + 1.6 * mm, text)
            else:
                pdf.drawString(x + 3, y - 2.2 * mm + 1.6 * mm, text)
            x += widths[i]
        pdf.setStrokeColor(colors.HexColor("#e2e8f0"))
        pdf.line(MARGIN, y - ROW_H + 1.6 * mm, MARGIN + usable, y - ROW_H + 1.6 * mm)
        return y - ROW_H

    y = start_page()
    if summary:
        pdf.setFillColor(colors.HexColor("#fff7ed"))
        box_h = 11 * mm
        pdf.roundRect(MARGIN, y - box_h + 3 * mm, usable, box_h, 3, stroke=0, fill=1)
        cell = usable / max(len(summary), 1)
        for n, (label, value) in enumerate(summary):
            pdf.setFillColor(MUTED)
            pdf.setFont("Helvetica", 7.5)
            pdf.drawString(MARGIN + n * cell + 4 * mm, y - 1.5 * mm, str(label).upper()[:28])
            pdf.setFillColor(DARK)
            pdf.setFont("Helvetica-Bold", 10.5)
            pdf.drawString(MARGIN + n * cell + 4 * mm, y - 6.5 * mm, _fit(pdf, value, "Helvetica-Bold", 10.5, cell - 8 * mm))
        y -= box_h + 3 * mm
    y = draw_header(y)
    if not rows:
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica-Oblique", 9)
        pdf.drawString(MARGIN + 3, y - 3 * mm, "No records for this selection.")
    for n, values in enumerate(rows):
        if y < 20 * mm:
            footer_line()
            pdf.showPage()
            y = draw_header(start_page())
        y = draw_row(y, values, shade=n % 2 == 1)
    if footer and rows:
        if y < 24 * mm:
            footer_line()
            pdf.showPage()
            y = draw_header(start_page())
        y = draw_row(y - 1 * mm, footer, bold=True)
    footer_line()
    pdf.save()
    return buffer.getvalue()
