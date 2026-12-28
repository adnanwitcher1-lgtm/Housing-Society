"""A4 PDFs of the issued documents, each page carrying a QR code that opens the verification page."""
from io import BytesIO

from django.conf import settings
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from operations.letters import BRAND_ORANGE, DARK, MUTED, _draw_logo, _wrap, pkr

BOTTOM = 40 * mm      # the footer (and its QR code) lives below this line


class _Page:
    def __init__(self, doc, title, verify_url):
        self.doc, self.title, self.verify_url = doc, title, verify_url
        self.society = doc.booking.plot.block.phase.society
        self.buffer = BytesIO()
        self.pdf = canvas.Canvas(self.buffer, pagesize=A4)
        self.pdf.setTitle(f"{title.title()} {doc.number}")
        self.width, self.height = A4
        self.page_no = 0
        self._start_page()

    # ---- page furniture ----
    def _start_page(self):
        self.page_no += 1
        pdf = self.pdf
        pdf.setFillColor(DARK)
        pdf.rect(0, self.height - 32 * mm, self.width, 32 * mm, stroke=0, fill=1)
        pdf.setFillColor(BRAND_ORANGE)
        pdf.rect(0, self.height - 33.5 * mm, self.width, 1.5 * mm, stroke=0, fill=1)
        tx = 18 * mm + _draw_logo(pdf, 18 * mm, self.height - 24 * mm, 24 * mm, 16 * mm)
        pdf.setFillColor(colors.white)
        pdf.setFont("Helvetica-Bold", 17)
        pdf.drawString(tx, self.height - 15 * mm, (self.society.name or "Malik Lal Din Azafi Abadi")[:44])
        pdf.setFont("Helvetica", 9.5)
        pdf.drawString(tx, self.height - 22 * mm, (self.society.address or "")[:80])
        if self.society.registration_no:
            pdf.drawString(tx, self.height - 27 * mm, f"Reg. No: {self.society.registration_no}")
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawRightString(self.width - 18 * mm, self.height - 15 * mm, self.title)
        pdf.setFont("Helvetica", 10)
        pdf.drawRightString(self.width - 18 * mm, self.height - 22 * mm, self.doc.number)
        if self.doc.state != "valid":
            pdf.setFillColor(colors.HexColor("#fca5a5"))
            pdf.setFont("Helvetica-Bold", 12)
            pdf.drawRightString(self.width - 18 * mm, self.height - 28 * mm, self.doc.state.upper())
        self.y = self.height - 44 * mm

    def _qr(self, x, y, size):
        widget = QrCodeWidget(self.verify_url)
        x0, y0, x1, y1 = widget.getBounds()
        drawing = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
        drawing.add(widget)
        renderPDF.draw(drawing, self.pdf, x, y)

    def _footer(self):
        pdf = self.pdf
        self._qr(self.width - 40 * mm, 11 * mm, 24 * mm)
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 7.5)
        pdf.drawString(18 * mm, 24 * mm, f"{self.doc.number}   |   Page {self.page_no}")
        pdf.drawString(18 * mm, 20 * mm, "Scan the QR code, or open this address, to verify that this document is genuine:")
        pdf.drawString(18 * mm, 16.5 * mm, self.verify_url[:100])
        if not getattr(settings, "DOCUMENT_WORDING_REVIEWED", False):
            pdf.setFillColor(colors.HexColor("#dc2626"))
            pdf.drawString(18 * mm, 11 * mm, "DRAFT WORDING: not yet reviewed by the society's legal advisor.")

    def _room(self, needed):
        if self.y - needed < BOTTOM:
            self._footer()
            self.pdf.showPage()
            self._start_page()

    # ---- content ----
    def gap(self, size=4):
        self.y -= size * mm

    def text(self, text, size=10.5, bold=False, leading=5.6):
        font = "Helvetica-Bold" if bold else "Helvetica"
        for line in _wrap(self.pdf, text, font, size, self.width - 36 * mm):
            self._room(leading * mm)
            self.pdf.setFillColor(DARK)
            self.pdf.setFont(font, size)
            self.pdf.drawString(18 * mm, self.y, line)
            self.y -= leading * mm

    def heading(self, text):
        self._room(14 * mm)
        self.y -= 3 * mm
        self.pdf.setFillColor(DARK)
        self.pdf.setFont("Helvetica-Bold", 11)
        self.pdf.drawString(18 * mm, self.y, text)
        self.y -= 6 * mm

    def row(self, label, value):
        self._room(8 * mm)
        self.pdf.setFillColor(MUTED)
        self.pdf.setFont("Helvetica", 9.5)
        self.pdf.drawString(18 * mm, self.y, label)
        self.pdf.setFillColor(DARK)
        self.pdf.setFont("Helvetica-Bold", 10)
        self.pdf.drawString(78 * mm, self.y, str(value)[:70])
        self.y -= 2.5 * mm
        self.pdf.setStrokeColor(colors.HexColor("#e2e8f0"))
        self.pdf.line(18 * mm, self.y, self.width - 18 * mm, self.y)
        self.y -= 4 * mm

    def schedule_row(self, a, b, c, bold=False):
        self._room(7 * mm)
        self.pdf.setFillColor(DARK)
        self.pdf.setFont("Helvetica-Bold" if bold else "Helvetica", 9.5)
        self.pdf.drawString(18 * mm, self.y, str(a))
        self.pdf.drawString(50 * mm, self.y, str(b))
        self.pdf.drawRightString(self.width - 18 * mm, self.y, str(c))
        self.y -= 6 * mm

    def signatures(self, labels):
        pairs = [labels[i:i + 2] for i in range(0, len(labels), 2)]
        self._room(34 * mm * len(pairs))
        for pair in pairs:
            self.y -= 18 * mm
            for x, label in zip((18 * mm, self.width - 78 * mm), pair):
                self.pdf.setStrokeColor(DARK)
                self.pdf.line(x, self.y, x + 60 * mm, self.y)
                self.pdf.setFillColor(MUTED)
                self.pdf.setFont("Helvetica", 9)
                self.pdf.drawString(x, self.y - 5 * mm, label)
            self.y -= 10 * mm

    def finish(self):
        self._footer()
        self.pdf.showPage()
        self.pdf.save()
        return self.buffer.getvalue()


def _plot_rows(page, booking):
    plot = booking.plot
    page.row("Plot", f"{plot.plot_number} ({plot.size_label}), {plot.get_category_display()}")
    page.row("Location", f"{plot.block.phase.name} - {plot.block.name}")


def _price_rows(page, booking):
    page.row("Total price", pkr(booking.total_price))
    if booking.discount:
        page.row("Discount", f"- {pkr(booking.discount)}")
    page.row("Net price", pkr(booking.net_price))
    page.row("Booking amount + down payment", pkr(booking.initial_paid))
    page.row("Balance in installments", pkr(booking.financed_amount))


def build_allotment_pdf(doc, verify_url) -> bytes:
    booking, customer = doc.booking, doc.booking.customer
    page = _Page(doc, "ALLOTMENT LETTER", verify_url)
    page.text(f"Date: {doc.issued_at:%d %B %Y}        Booking: {booking.reference}")
    page.gap(4)
    page.text(f"Subject: Allotment of Plot {booking.plot.plot_number}", bold=True, size=12)
    page.gap(2)
    page.text(f"Dear {customer.full_name},")
    page.text(f"We are pleased to confirm that the plot described below in {page.society.name} has been allotted to "
              f"{customer.full_name} (CNIC {customer.cnic}) under booking {booking.reference} dated "
              f"{booking.booking_date:%d %B %Y}.")
    page.gap(2)
    _plot_rows(page, booking)
    _price_rows(page, booking)
    page.row("Installments", f"{booking.num_installments}, every {booking.interval_months} month(s), "
                             f"from {booking.first_due_date:%d %b %Y}")
    page.gap(2)
    page.text("This allotment is subject to the rules and regulations of the Society and to payment of the "
              "installments on their due dates. Possession is handed over after the full price has been paid, "
              "the plot has been inspected and the Society has approved the handover.")
    page.gap(2)
    page.signatures(["Authorized signatory"])
    return page.finish()


def build_agreement_pdf(doc, verify_url) -> bytes:
    booking, customer = doc.booking, doc.booking.customer
    page = _Page(doc, "SALE AGREEMENT", verify_url)
    page.text(f"Date: {doc.issued_at:%d %B %Y}        Booking: {booking.reference}")
    page.heading("The parties")
    page.text(f"The Society: {page.society.name}, {page.society.address or ''}".strip(", "))
    page.text(f"The Buyer: {customer.full_name}, CNIC {customer.cnic}, phone {customer.phone}"
              + (f", address {customer.address}" if customer.address else ""))
    page.heading("The plot")
    _plot_rows(page, booking)
    page.heading("Price and payment")
    _price_rows(page, booking)
    page.row("Installments", f"{booking.num_installments}, every {booking.interval_months} month(s)")

    page.heading("Payment schedule")
    page.schedule_row("No.", "Due date", "Amount", bold=True)
    for item in booking.installments.order_by("number"):
        page.schedule_row(item.number, f"{item.due_date:%d %b %Y}", pkr(item.amount))

    page.heading("Terms")
    values = {"society": page.society.name, "late_fee": f"{getattr(settings, 'LATE_FEE_FLAT', 5000):,}",
              "transfer_fee_percent": getattr(settings, "TRANSFER_FEE_PERCENT", 2)}
    for number, clause in enumerate(getattr(settings, "AGREEMENT_CLAUSES", []), start=1):
        try:
            clause = clause.format(**values)
        except (KeyError, IndexError, ValueError):
            pass
        page.text(f"{number}. {clause}", size=10)
        page.gap(1)
    page.gap(2)
    page.signatures(["Buyer", "Authorized signatory (Society)", "Witness 1", "Witness 2"])
    return page.finish()


def build_noc_pdf(doc, verify_url) -> bytes:
    booking, customer = doc.booking, doc.booking.customer
    page = _Page(doc, "NO OBJECTION CERTIFICATE", verify_url)
    page.text(f"Date: {doc.issued_at:%d %B %Y}        Booking: {booking.reference}")
    page.gap(4)
    page.text(f"Subject: No objection certificate for Plot {booking.plot.plot_number}", bold=True, size=12)
    page.gap(2)
    page.text(f"This is to certify that {page.society.name} has no objection to the following purpose in respect of "
              f"the plot described below, owned by {customer.full_name} (CNIC {customer.cnic}):")
    page.gap(1)
    page.text(doc.purpose, bold=True)
    page.gap(2)
    _plot_rows(page, booking)
    page.gap(2)
    page.text(f"As of {doc.issued_at:%d %B %Y}, no installment against this plot was overdue and no payment was "
              "waiting for verification.")
    page.text(f"This certificate is valid until {doc.valid_until:%d %B %Y}. It is issued at the request of the owner "
              "and does not release the owner from any obligation to the Society.")
    page.gap(2)
    page.signatures(["Authorized signatory"])
    return page.finish()