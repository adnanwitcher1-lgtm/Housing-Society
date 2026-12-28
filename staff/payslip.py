from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from operations.letters import BRAND_ORANGE, DARK, MUTED, _draw_logo, pkr
from society.models import Society


def build_payslip_pdf(slip) -> bytes:
    employee = slip.employee
    society = getattr(employee, "society", None) or Society.objects.order_by("pk").first()
    buffer = BytesIO()
    width, height = A4
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setTitle(f"Payslip {slip.reference}")

    pdf.setFillColor(DARK)
    pdf.rect(0, height - 32 * mm, width, 32 * mm, stroke=0, fill=1)
    pdf.setFillColor(BRAND_ORANGE)
    pdf.rect(0, height - 33.5 * mm, width, 1.5 * mm, stroke=0, fill=1)
    tx = 18 * mm + _draw_logo(pdf, 18 * mm, height - 24 * mm, 24 * mm, 16 * mm)
    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(tx, height - 16 * mm, (society.name if society else "Malik Lal Din Azafi Abadi")[:44])
    pdf.setFont("Helvetica", 10)
    pdf.drawString(tx, height - 24 * mm, f"Salary slip for {slip.month_label}")
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawRightString(width - 18 * mm, height - 16 * mm, "PAYSLIP")
    pdf.setFont("Helvetica", 10)
    pdf.drawRightString(width - 18 * mm, height - 24 * mm, slip.reference)

    cursor = {"y": height - 44 * mm}

    def heading(text):
        cursor["y"] -= 3 * mm
        pdf.setFillColor(DARK)
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(18 * mm, cursor["y"], text)
        cursor["y"] -= 6 * mm

    def row(label, value, bold=False):
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 9.5)
        pdf.drawString(18 * mm, cursor["y"], label)
        pdf.setFillColor(DARK)
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", 10)
        pdf.drawRightString(width - 18 * mm, cursor["y"], str(value))
        cursor["y"] -= 2.5 * mm
        pdf.setStrokeColor(colors.HexColor("#e2e8f0"))
        pdf.line(18 * mm, cursor["y"], width - 18 * mm, cursor["y"])
        cursor["y"] -= 4 * mm

    heading("Employee")
    row("Name", employee.full_name)
    row("Employee code", employee.code)
    row("CNIC", employee.cnic)
    row("Department / designation", f"{employee.department.name} / {employee.designation.name}")
    row("Joined", f"{employee.join_date:%d %b %Y}")

    heading("Attendance")
    row("Working days in the month", slip.month_days)
    row("Days counted for this employee", slip.scheduled_days)
    row("Present (late included)", f"{slip.present_days} ({slip.late_days} late)")
    row("Half days", slip.half_days)
    row("Absent", slip.absent_days)
    row("Paid leave", slip.paid_leave_days)
    row("Unpaid leave", slip.unpaid_leave_days)
    row("Not marked (paid)", slip.unmarked_days)

    heading("Pay")
    row("Basic salary (per month)", pkr(slip.basic_salary))
    row("Earned for the days employed", pkr(slip.earned))
    row("Less: absences, half days, unpaid leave", f"- {pkr(slip.deduction)}")
    row("Add: allowances", f"+ {pkr(slip.allowances)}")
    row("Less: other deductions", f"- {pkr(slip.other_deductions)}")
    row("NET PAY", pkr(slip.net_pay), bold=True)
    if slip.adjustment_note:
        row("Note", slip.adjustment_note[:70])
    if slip.status == "paid":
        row("Paid on", f"{slip.paid_on:%d %b %Y} by {slip.get_method_display()}"
            + (f" ({slip.payment_reference})" if slip.payment_reference else ""))

    pdf.setFillColor(DARK)
    pdf.setFont("Helvetica", 9.5)
    base = 30 * mm
    for x, label in ((18 * mm, "Employee"), (width - 70 * mm, "Accountant")):
        pdf.line(x, base, x + 52 * mm, base)
        pdf.drawString(x, base - 5 * mm, label)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 8)
    pdf.drawCentredString(width / 2, 14 * mm, "This is a computer generated payslip issued by the society management system.")

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()