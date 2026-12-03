"""Row builders for the Print / PDF buttons on the list pages. Each one honours the page's own filters."""
from datetime import date

from django.db.models import Q
from django.utils import timezone

from crm.models import Lead
from operations.models import MaintenanceBill, PossessionRequest, PropertyTransfer
from sales.models import Booking, Customer, Payment
from society.models import Plot


def _d(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _total(rows, col):
    return sum(r[col] for r in rows if isinstance(r[col], int))


def plots(request):
    q, status, block = request.GET.get("q", "").strip(), request.GET.get("status", ""), request.GET.get("block", "")
    items = Plot.objects.select_related("block__phase")
    if block.isdigit():
        items = items.filter(block_id=block)
    if status in Plot.Status.values:
        items = items.filter(status=status)
    if q:
        items = items.filter(Q(plot_number__icontains=q) | Q(owner_name__icontains=q))
    rows = [[p.plot_number, f"{p.block.phase.name} / {p.block.name}", p.size_label, p.get_category_display(),
             p.price, p.get_status_display(), p.get_possession_status_display(), p.owner_name or "-"] for p in items]
    return {"title": "Plot Records", "headers": ["Plot", "Phase / Block", "Size", "Category", "Price (PKR)", "Status",
                                                  "Possession", "Owner"],
            "rows": rows, "money": [4], "footer": ["TOTAL", f"{len(rows)} plots", "", "", _total(rows, 4), "", "", ""]}


def customers(request):
    q = request.GET.get("q", "").strip()
    items = Customer.objects.all()
    if q:
        items = items.filter(Q(full_name__icontains=q) | Q(cnic__icontains=q) | Q(phone__icontains=q))
    rows = [[c.full_name, c.cnic, c.phone, c.email or "-", (c.address or "-").replace("\n", " "),
             c.bookings.count(), f"{c.created_at:%d %b %Y}"] for c in items]
    return {"title": "Member / Customer Records", "headers": ["Name", "CNIC", "Phone", "Email", "Address", "Bookings",
                                                               "Registered"],
            "rows": rows, "money": [], "footer": ["TOTAL", f"{len(rows)} members", "", "", "", _total(rows, 5), ""]}


def bookings(request):
    q, status = request.GET.get("q", "").strip(), request.GET.get("status", "")
    items = Booking.objects.select_related("customer", "plot")
    if q:
        items = items.filter(Q(customer__full_name__icontains=q) | Q(plot__plot_number__icontains=q)
                             | Q(customer__cnic__icontains=q))
    if status in Booking.Status.values:
        items = items.filter(status=status)
    rows = [[b.reference, b.plot.plot_number, b.customer.full_name, f"{b.booking_date:%d %b %Y}", b.net_price,
             b.total_paid, b.net_price - b.total_paid, b.get_status_display()] for b in items]
    return {"title": "Bookings", "headers": ["Booking", "Plot", "Customer", "Date", "Net price", "Paid", "Balance",
                                              "Status"],
            "rows": rows, "money": [4, 5, 6],
            "footer": ["TOTAL", "", "", "", _total(rows, 4), _total(rows, 5), _total(rows, 6), ""]}


def payments(request):
    status = request.GET.get("status", "")
    d_from, d_to = _d(request.GET.get("from")), _d(request.GET.get("to"))
    items = Payment.objects.select_related("booking__customer", "booking__plot", "installment")
    if status in Payment.Status.values:
        items = items.filter(status=status)
    if d_from:
        items = items.filter(paid_on__gte=d_from)
    if d_to:
        items = items.filter(paid_on__lte=d_to)
    items = items.order_by("-paid_on", "-id")
    rows = [[p.receipt_no, f"{p.paid_on:%d %b %Y}", p.booking.customer.full_name, p.booking.plot.plot_number,
             f"#{p.installment.number}" if hasattr(p.installment, "number") else "-", p.get_method_display(),
             p.reference or "-", p.amount, p.get_status_display()] for p in items]
    verified = sum(r[7] for r, p in zip(rows, items) if p.status == Payment.Status.VERIFIED)
    return {"title": "Payment Records", "headers": ["Receipt", "Date", "Customer", "Plot", "Installment", "Method",
                                                     "Reference", "Amount (PKR)", "Status"],
            "rows": rows, "money": [7], "summary": [("Payments", str(len(rows))), ("Verified total", f"PKR {verified:,}")],
            "footer": ["TOTAL", "", "", "", "", "", "", _total(rows, 7), ""]}


def possession(request):
    status, q = request.GET.get("status", ""), request.GET.get("q", "").strip()
    items = PossessionRequest.objects.select_related("booking__plot", "booking__customer")
    if status in PossessionRequest.Stage.values:
        items = items.filter(status=status)
    if q:
        items = items.filter(Q(booking__plot__plot_number__icontains=q) | Q(booking__customer__full_name__icontains=q)
                             | Q(booking__customer__cnic__icontains=q))
    rows = [[r.reference, r.booking.plot.plot_number, r.booking.customer.full_name, f"{r.created_at:%d %b %Y}",
             r.charges_amount, r.get_status_display()] for r in items]
    return {"title": "Possession Records", "headers": ["Request", "Plot", "Owner", "Requested", "Charges (PKR)", "Stage"],
            "rows": rows, "money": [4], "footer": ["TOTAL", f"{len(rows)} requests", "", "", _total(rows, 4), ""]}


def transfers(request):
    status, q = request.GET.get("status", ""), request.GET.get("q", "").strip()
    items = PropertyTransfer.objects.select_related("booking__plot", "from_customer", "to_customer")
    if status in PropertyTransfer.Stage.values:
        items = items.filter(status=status)
    if q:
        items = items.filter(Q(booking__plot__plot_number__icontains=q) | Q(from_customer__full_name__icontains=q)
                             | Q(to_customer__full_name__icontains=q))
    rows = [[t.reference, t.booking.plot.plot_number, t.from_customer.full_name,
             t.to_customer.full_name if t.to_customer else "-", f"{t.created_at:%d %b %Y}", t.get_status_display()]
            for t in items]
    return {"title": "Property Transfers", "headers": ["Request", "Plot", "From", "To", "Requested", "Stage"],
            "rows": rows, "money": [], "footer": ["TOTAL", f"{len(rows)} transfers", "", "", "", ""]}


def maintenance(request):
    today = timezone.localdate()
    status, q = request.GET.get("status", ""), request.GET.get("q", "").strip()
    month = request.GET.get("month", "")
    items = MaintenanceBill.objects.select_related("plot__block", "customer")
    try:
        period = date.fromisoformat(month + "-01") if month else None
    except ValueError:
        period = None
    if period:
        items = items.filter(period=period)
    if status == "overdue":
        items = items.filter(status="unpaid", due_date__lt=today)
    elif status in MaintenanceBill.Status.values:
        items = items.filter(status=status)
    if q:
        items = items.filter(Q(plot__plot_number__icontains=q) | Q(customer__full_name__icontains=q))
    rows = [[b.reference, b.month_label, b.plot.plot_number, b.customer.full_name, f"{b.due_date:%d %b %Y}", b.amount,
             b.get_status_display()] for b in items]
    paid = sum(r[5] for r, b in zip(rows, items) if b.status == "paid")
    return {"title": "Maintenance Bills", "headers": ["Bill", "Month", "Plot", "Owner", "Due date", "Amount (PKR)", "Status"],
            "rows": rows, "money": [5], "summary": [("Bills", str(len(rows))), ("Collected", f"PKR {paid:,}")],
            "footer": ["TOTAL", "", "", "", "", _total(rows, 5), ""]}


def leads(request):
    q = request.GET.get("q", "").strip()
    items = Lead.objects.all()
    if q:
        items = items.filter(Q(name__icontains=q) | Q(phone__icontains=q))
    rows = [[l.name, l.phone, l.get_status_display(), f"{l.created_at:%d %b %Y}"] for l in items]
    return {"title": "Leads", "headers": ["Name", "Phone", "Status", "Created"], "rows": rows, "money": [],
            "footer": ["TOTAL", f"{len(rows)} leads", "", ""]}


# kind -> (module permission, builder)
LIST_EXPORTS = {
    "plots": ("plots_view", plots),
    "customers": ("customers_view", customers),
    "bookings": ("bookings_view", bookings),
    "payments": ("payments_view", payments),
    "possession": ("possession_view", possession),
    "transfers": ("transfers_view", transfers),
    "maintenance": ("maintenance_view", maintenance),
    "leads": ("crm_view", leads),
}
