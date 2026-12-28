"""QR payment receipt as a PDF (ReportLab only, no extra QR library needed)."""
from io import BytesIO

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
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


def build_receipt_pdf(payment, verify_url: str) -> bytes:
    booking = payment.booking
    customer = booking.customer
    plot = booking.plot
    society = plot.block.phase.society
    item = payment.installment

    buffer = BytesIO()
    width, height = A5
    pdf = canvas.Canvas(buffer, pagesize=A5)
    pdf.setTitle(f"Receipt {payment.receipt_no}")

    # Header band
    pdf.setFillColor(DARK)
    pdf.rect(0, height - 32 * mm, width, 32 * mm, stroke=0, fill=1)
    pdf.setFillColor(BRAND_ORANGE)
    pdf.rect(0, height - 33.2 * mm, width, 1.2 * mm, stroke=0, fill=1)
    tx = 12 * mm + _draw_logo(pdf, 12 * mm, height - 24 * mm, 22 * mm, 15 * mm)
    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(tx, height - 14 * mm, (society.name or "Malik Lal Din Azafi Abadi")[:40])
    pdf.setFont("Helvetica", 8.5)
    pdf.drawString(tx, height - 20 * mm, (society.address or "")[:70])
    pdf.drawString(tx, height - 25 * mm, f"Reg. No: {society.registration_no}" if society.registration_no else "")
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawRightString(width - 12 * mm, height - 14 * mm, "PAYMENT RECEIPT")
    pdf.setFont("Helvetica", 9)
    pdf.drawRightString(width - 12 * mm, height - 20 * mm, payment.receipt_no)

    # Status stamp
    status_label = payment.get_status_display().upper()
    stamp_color = {"verified": GREEN, "pending": colors.HexColor("#d97706")}.get(payment.status, colors.HexColor("#dc2626"))
    pdf.setFillColor(stamp_color)
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawRightString(width - 12 * mm, height - 28 * mm, status_label)

    # Detail rows
    rows = [
        ("Received from", customer.full_name),
        ("CNIC", customer.cnic),
        ("Plot", f"{plot.plot_number} ({plot.size_label}), {plot.block.phase.name} - {plot.block.name}"),
        ("Booking", booking.reference),
        ("Installment", f"#{item.number} of {booking.installments.count()}  (due {item.due_date:%d %b %Y})"),
        ("Invoice", item.invoice_no),
        ("Payment date", f"{payment.paid_on:%d %b %Y}"),
        ("Method", payment.get_method_display() + (f"  -  {payment.reference}" if payment.reference else "")),
    ]
    y = height - 42 * mm
    for label, value in rows:
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 8.5)
        pdf.drawString(12 * mm, y, label)
        pdf.setFillColor(DARK)
        pdf.setFont("Helvetica-Bold", 9.5)
        pdf.drawString(42 * mm, y, str(value)[:62])
        y -= 7 * mm

    # Amount box
    y -= 2 * mm
    pdf.setStrokeColor(GREEN)
    pdf.setFillColor(colors.HexColor("#ecfdf5"))
    pdf.roundRect(12 * mm, y - 16 * mm, width - 24 * mm, 20 * mm, 3 * mm, stroke=1, fill=1)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 8.5)
    pdf.drawString(16 * mm, y - 2 * mm, "Amount received")
    if payment.late_fee:
        pdf.drawString(16 * mm, y - 10 * mm, f"Installment {pkr(payment.amount - payment.late_fee)} + late fee {pkr(payment.late_fee)}")
    pdf.setFillColor(GREEN)
    pdf.setFont("Helvetica-Bold", 17)
    pdf.drawRightString(width - 16 * mm, y - 8 * mm, pkr(payment.amount))

    # Balance line
    y -= 24 * mm
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 8.5)
    pdf.drawString(12 * mm, y, f"Total paid {pkr(booking.total_paid)} ({booking.paid_percent}%)   |   Remaining balance {pkr(booking.balance)}")

    # QR code (scan to verify the receipt online)
    qr = QrCodeWidget(verify_url)
    x1, y1, x2, y2 = qr.getBounds()
    size = 26 * mm
    drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    drawing.add(qr)
    renderPDF.draw(drawing, pdf, 12 * mm, 14 * mm)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 7.5)
    pdf.drawString(42 * mm, 30 * mm, "Scan the QR code to verify this receipt online.")
    pdf.drawString(42 * mm, 25.5 * mm, "This is a computer generated receipt.")
    pdf.setFillColor(DARK)
    pdf.setFont("Helvetica", 7.5)
    pdf.drawRightString(width - 12 * mm, 18 * mm, "Authorized signature: ____________________")

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
