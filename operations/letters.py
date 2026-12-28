"""Property transfer letter as a PDF (ReportLab only, same style as the payment receipt)."""
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

GREEN = colors.HexColor("#059669")
DARK = colors.HexColor("#363435")
MUTED = colors.HexColor("#64748b")


from pathlib import Path
from django.conf import settings as _dj_settings

BRAND_ORANGE = colors.HexColor("#f58634")


def _draw_logo(pdf, x, y, max_w=24 * mm, max_h=16 * mm):
    for rel in ("static/images/logo.jpg", "staticfiles/images/logo.jpg"):
        p = Path(getattr(_dj_settings, "BASE_DIR", ".")) / rel
        if p.exists():
            try:
                pdf.drawImage(str(p), x, y, width=max_w, height=max_h, preserveAspectRatio=True, mask="auto")
                return max_w + 4 * mm
            except Exception:
                return 0
    return 0


def pkr(value) -> str:
    return f"PKR {int(value):,}"


def _wrap(pdf, text, font, size, max_width):
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if pdf.stringWidth(trial, font, size) <= max_width:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def build_transfer_letter_pdf(transfer) -> bytes:
    booking = transfer.booking
    plot = booking.plot
    society = plot.block.phase.society
    old_owner, new_owner = transfer.from_customer, transfer.to_customer

    buffer = BytesIO()
    width, height = A4
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setTitle(f"Transfer Letter {transfer.letter_no}")

    # Header band
    pdf.setFillColor(DARK)
    pdf.rect(0, height - 38 * mm, width, 38 * mm, stroke=0, fill=1)
    pdf.setFillColor(BRAND_ORANGE)
    pdf.rect(0, height - 39.5 * mm, width, 1.5 * mm, stroke=0, fill=1)
    tx = 18 * mm + _draw_logo(pdf, 18 * mm, height - 28 * mm, 26 * mm, 18 * mm)
    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(tx, height - 17 * mm, (society.name or "Malik Lal Din Azafi Abadi")[:44])
    pdf.setFont("Helvetica", 9.5)
    pdf.drawString(tx, height - 24 * mm, (society.address or "")[:80])
    pdf.drawString(tx, height - 30 * mm, f"Reg. No: {society.registration_no}" if society.registration_no else "")
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawRightString(width - 18 * mm, height - 17 * mm, "TRANSFER LETTER")
    pdf.setFont("Helvetica", 10)
    pdf.drawRightString(width - 18 * mm, height - 24 * mm, transfer.letter_no)

    y = height - 54 * mm
    pdf.setFillColor(DARK)
    pdf.setFont("Helvetica", 10)
    pdf.drawString(18 * mm, y, f"Date: {transfer.completed_at:%d %B %Y}")
    pdf.drawRightString(width - 18 * mm, y, f"Transfer ref: {transfer.reference}   |   Booking: {booking.reference}")

    y -= 14 * mm
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(18 * mm, y, "Subject: Transfer of ownership of Plot " + plot.plot_number)

    body = (
        f"This is to certify that, with the approval of the society administration, the ownership rights of "
        f"Plot {plot.plot_number} ({plot.size_label}), {plot.block.phase.name} - {plot.block.name}, "
        f"{society.name}, have been transferred from {old_owner.full_name} (CNIC {old_owner.cnic}) "
        f"to {new_owner.full_name} (CNIC {new_owner.cnic}). All dues of the previous owner were cleared "
        f"before the transfer and the transfer fee has been received."
    )
    y -= 10 * mm
    pdf.setFont("Helvetica", 10.5)
    for line in _wrap(pdf, body, "Helvetica", 10.5, width - 36 * mm):
        pdf.drawString(18 * mm, y, line)
        y -= 6 * mm

    # Detail table
    y -= 4 * mm
    rows = [
        ("Plot", f"{plot.plot_number} ({plot.size_label}), {plot.get_category_display()}"),
        ("Location", f"{plot.block.phase.name} - {plot.block.name}"),
        ("Previous owner", f"{old_owner.full_name}  (CNIC {old_owner.cnic})"),
        ("New owner", f"{new_owner.full_name}  (CNIC {new_owner.cnic})"),
        ("New owner phone", new_owner.phone),
        ("Transfer fee", f"{pkr(transfer.fee_amount)} - paid on {transfer.fee_paid_on:%d %b %Y} ({transfer.get_fee_method_display()})"),
        ("Fee reference", transfer.fee_reference or "-"),
        ("Remaining balance carried over", pkr(booking.balance)),
        ("Approved by", (transfer.approved_by.get_full_name() or transfer.approved_by.username) if transfer.approved_by else "Society administration"),
        ("Approval date", f"{transfer.approved_at:%d %b %Y}" if transfer.approved_at else "-"),
    ]
    pdf.setStrokeColor(colors.HexColor("#e2e8f0"))
    for label, value in rows:
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 9.5)
        pdf.drawString(18 * mm, y, label)
        pdf.setFillColor(DARK)
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(75 * mm, y, str(value)[:70])
        y -= 3 * mm
        pdf.line(18 * mm, y, width - 18 * mm, y)
        y -= 6 * mm

    y -= 2 * mm
    note = ("The new owner takes over the remaining installment schedule of this booking and is bound by the "
            "rules and regulations of the society.")
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 9.5)
    for line in _wrap(pdf, note, "Helvetica", 9.5, width - 36 * mm):
        pdf.drawString(18 * mm, y, line)
        y -= 5 * mm

    # Signatures
    pdf.setFillColor(DARK)
    pdf.setFont("Helvetica", 9.5)
    base = 38 * mm
    for x, label in ((18 * mm, "Previous owner"), (80 * mm, "New owner"), (width - 62 * mm, "Authorized signatory")):
        pdf.line(x, base, x + 44 * mm, base)
        pdf.drawString(x, base - 5 * mm, label)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 8)
    pdf.drawCentredString(width / 2, 16 * mm, "This is a computer generated letter issued by the society management system.")

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
def build_possession_letter_pdf(req) -> bytes:
    booking = req.booking
    plot = booking.plot
    society = plot.block.phase.society
    owner = booking.customer

    buffer = BytesIO()
    width, height = A4
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setTitle(f"Possession Letter {req.letter_no}")

    pdf.setFillColor(DARK)
    pdf.rect(0, height - 38 * mm, width, 38 * mm, stroke=0, fill=1)
    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(18 * mm, height - 17 * mm, society.name[:44])
    pdf.setFont("Helvetica", 9.5)
    pdf.drawString(18 * mm, height - 24 * mm, (society.address or "")[:80])
    pdf.drawString(18 * mm, height - 30 * mm, f"Reg. No: {society.registration_no}" if society.registration_no else "")
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawRightString(width - 18 * mm, height - 17 * mm, "POSSESSION LETTER")
    pdf.setFont("Helvetica", 10)
    pdf.drawRightString(width - 18 * mm, height - 24 * mm, req.letter_no)

    y = height - 54 * mm
    pdf.setFillColor(DARK)
    pdf.setFont("Helvetica", 10)
    pdf.drawString(18 * mm, y, f"Date: {req.possession_date:%d %B %Y}")
    pdf.drawRightString(width - 18 * mm, y, f"Request ref: {req.reference}   |   Booking: {booking.reference}")

    y -= 14 * mm
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(18 * mm, y, "Subject: Possession of Plot " + plot.plot_number)

    receiver = req.received_by_name + (f" (CNIC {req.received_by_cnic})" if req.received_by_cnic else "")
    body = (
        f"This is to certify that Plot {plot.plot_number} ({plot.size_label}), {plot.block.phase.name} - "
        f"{plot.block.name}, {society.name}, owned by {owner.full_name} (CNIC {owner.cnic}), has been paid for in full. "
        f"The plot was inspected on {req.inspected_on:%d %B %Y} and its physical possession was handed over on "
        f"{req.possession_date:%d %B %Y} to {receiver}."
    )
    y -= 10 * mm
    pdf.setFont("Helvetica", 10.5)
    for line in _wrap(pdf, body, "Helvetica", 10.5, width - 36 * mm):
        pdf.drawString(18 * mm, y, line)
        y -= 6 * mm

    y -= 4 * mm
    charges = "None" if not req.charges_amount else (
        f"{pkr(req.charges_amount)} - paid on {req.charges_paid_on:%d %b %Y}"
        + (f" ({req.get_charges_method_display()})" if req.charges_method else ""))
    rows = [
        ("Plot", f"{plot.plot_number} ({plot.size_label}), {plot.get_category_display()}"),
        ("Location", f"{plot.block.phase.name} - {plot.block.name}"),
        ("Owner", f"{owner.full_name}  (CNIC {owner.cnic})"),
        ("Total price (fully paid)", pkr(booking.net_price)),
        ("Possession charges", charges),
        ("Site inspection", f"{req.inspected_on:%d %b %Y}" + (f" by {req.inspected_by.get_full_name() or req.inspected_by.username}" if req.inspected_by else "")),
        ("Possession date", f"{req.possession_date:%d %b %Y}"),
        ("Received by", receiver),
        ("Approved by", (req.approved_by.get_full_name() or req.approved_by.username) if req.approved_by else "Society administration"),
        ("Approval date", f"{req.approved_at:%d %b %Y}" if req.approved_at else "-"),
    ]
    pdf.setStrokeColor(colors.HexColor("#e2e8f0"))
    for label, value in rows:
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 9.5)
        pdf.drawString(18 * mm, y, label)
        pdf.setFillColor(DARK)
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(75 * mm, y, str(value)[:70])
        y -= 3 * mm
        pdf.line(18 * mm, y, width - 18 * mm, y)
        y -= 6 * mm

    pdf.setFillColor(DARK)
    pdf.setFont("Helvetica", 9.5)
    base = 38 * mm
    for x, label in ((18 * mm, "Owner / person receiving possession"), (width - 70 * mm, "Authorized signatory")):
        pdf.line(x, base, x + 52 * mm, base)
        pdf.drawString(x, base - 5 * mm, label)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 8)
    pdf.drawCentredString(width / 2, 16 * mm, "This is a computer generated letter issued by the society management system.")

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
