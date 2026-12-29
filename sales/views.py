import base64
import io
from datetime import date

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from PIL import Image, ImageOps

from accounts.permissions import module_required
from society.models import Plot

from .forms import BookingForm, CustomerForm
from .models import Booking, Customer, Installment, Payment
from .receipts import build_receipt_pdf
from .services import (
    add_months, cancel_booking, change_plot, clean_note_number, confirm_booking, record_payment, record_recovery, refund_payment,
    reject_payment, verify_payment,
)


# ---------- Customers (Module 5) ----------

@module_required("customers_view")
def customer_list(request):
    query = request.GET.get("q", "").strip()
    customers = Customer.objects.annotate(n_bookings=Count("bookings"))
    if query:
        customers = customers.filter(
            Q(full_name__icontains=query) | Q(cnic__icontains=query) | Q(phone__icontains=query)
        )
    return render(request, "sales/customer_list.html", {"customers": customers, "q": query})


@module_required("customers_manage")
def customer_create(request):
    form = CustomerForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        customer = form.save()
        messages.success(request, f"Customer {customer.full_name} registered.")
        if request.GET.get("next") == "booking":
            url = f"/bookings/new/?customer={customer.pk}"
            if request.GET.get("plot", "").isdigit():
                url += f"&plot={request.GET['plot']}"
            return redirect(url)
        return redirect("sales:customer_detail", pk=customer.pk)
    return render(request, "sales/customer_form.html", {"form": form, "title": "Register new customer"})


@module_required("customers_manage")
def customer_update(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    form = CustomerForm(request.POST or None, request.FILES or None, instance=customer)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Customer updated.")
        return redirect("sales:customer_detail", pk=customer.pk)
    return render(request, "sales/customer_form.html", {"form": form, "title": f"Edit {customer.full_name}"})


@module_required("customers_view")
def customer_detail(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    bookings = customer.bookings.select_related("plot__block__phase")
    return render(request, "sales/customer_detail.html", {"customer": customer, "bookings": bookings})


# ---------- Bookings (Module 4) + Installments (Module 6) ----------

@module_required("bookings_view")
def booking_list(request):
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    bookings = Booking.objects.select_related("customer", "plot")
    if query:
        bookings = bookings.filter(
            Q(customer__full_name__icontains=query) | Q(plot__plot_number__icontains=query) | Q(customer__cnic__icontains=query)
            | Q(note_number__icontains=query)
        )
    if status in Booking.Status.values:
        bookings = bookings.filter(status=status)
    return render(request, "sales/booking_list.html", {
        "bookings": bookings, "q": query, "selected_status": status, "statuses": Booking.Status.choices,
    })


@module_required("bookings_manage")
def booking_create(request):
    today = timezone.localdate()
    initial = {"first_due_date": add_months(today, 1)}
    plot_id, customer_id = request.GET.get("plot", ""), request.GET.get("customer", "")
    if plot_id.isdigit():
        plot = Plot.objects.filter(pk=plot_id, status=Plot.Status.AVAILABLE).first()
        if plot:
            initial.update(plot=plot.pk, total_price=plot.price)
    if customer_id.isdigit():
        initial["customer"] = customer_id

    form = BookingForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        booking = form.save(commit=False)
        booking.booked_by = request.user
        try:
            confirm_booking(booking)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Booking {booking.reference} confirmed for plot {booking.plot.plot_number}.")
            return redirect("sales:booking_detail", pk=booking.pk)

    plot_prices = {str(plot.pk): plot.price for plot in form.fields["plot"].queryset}
    return render(request, "sales/booking_form.html", {"form": form, "plot_prices": plot_prices, "plot_id": plot_id})


def _booking_context(booking):
    installments = list(booking.installments.prefetch_related("payments"))
    pending = [i for i in installments if i.status == "pending"]
    overdue = [i for i in installments if i.is_overdue]
    return {
        "booking": booking,
        "installments": installments,
        "overdue_count": len(overdue),
        "late_fee_total": sum(i.late_fee for i in overdue),
        "next_due": pending[0] if pending else None,
    }


@module_required("bookings_view")
def booking_detail(request, pk):
    booking = get_object_or_404(Booking.objects.select_related("customer", "plot__block__phase"), pk=pk)
    return render(request, "sales/booking_detail.html", _booking_context(booking))


@module_required("bookings_manage")
@require_POST
def booking_cancel(request, pk):
    booking = get_object_or_404(Booking, pk=pk)
    if booking.status == Booking.Status.CONFIRMED:
        cancel_booking(booking, request.POST.get("reason", "").strip())
        messages.success(request, f"Booking {booking.reference} cancelled and plot {booking.plot.plot_number} is available again.")
    return redirect("sales:booking_detail", pk=booking.pk)


@module_required("bookings_view")
def booking_change_plot(request, pk):
    booking = get_object_or_404(Booking.objects.select_related("customer", "plot__block__phase"), pk=pk)
    if not request.user.may_change_plot:
        raise PermissionDenied
    if booking.status != Booking.Status.CONFIRMED:
        messages.error(request, "This booking is cancelled.")
        return redirect("sales:booking_detail", pk=booking.pk)
    if request.method == "POST":
        new_plot = request.POST.get("plot", "")
        try:
            booking = change_plot(booking, int(new_plot) if new_plot.isdigit() else 0,
                                  request.POST.get("reason", ""), request.user)
        except ValidationError as error:
            messages.error(request, _first_error(error))
        else:
            messages.success(request, f"{booking.reference} ab plot {booking.plot.plot_number} par hai. Sales contract dobara print karein.")
            return redirect("sales:booking_detail", pk=booking.pk)
    plots = (Plot.objects.filter(status=Plot.Status.AVAILABLE,
                                 block__phase__society_id=booking.plot.block.phase.society_id)
             .select_related("block__phase"))
    plots = sorted(plots, key=lambda p: (p.block.name, len(p.plot_number), p.plot_number))
    return render(request, "sales/change_plot.html", {
        "booking": booking, "plots": plots, "chosen": request.POST.get("plot", ""), "reason": request.POST.get("reason", "")})


@module_required("bookings_manage")
@require_POST
def booking_note_number(request, pk):
    booking = get_object_or_404(Booking, pk=pk)
    try:
        booking.note_number = clean_note_number(request.POST.get("note_number", ""), booking.pk)
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        booking.save(update_fields=["note_number"])
        messages.success(request, "Note number save ho gaya.")
    return redirect("sales:booking_detail", pk=booking.pk)


@module_required("payments_view")
def customer_ledger(request, pk):
    """Every rupee received from one customer, booking by booking, with the running balance."""
    customer = get_object_or_404(Customer, pk=pk)
    bookings = customer.bookings.select_related("plot__block__phase__society").order_by("booking_date", "pk")
    wanted = request.GET.get("booking", "")
    if wanted.isdigit():
        bookings = bookings.filter(pk=wanted)
    sections, totals = [], {"price": 0, "paid": 0, "balance": 0}
    for booking in bookings:
        balance, rows = booking.net_price, []
        entries = [(booking.booking_date, f"RV-{booking.reference}", label, value, 0)
                   for label, value in (("Booking amount (token)", booking.booking_amount),
                                        ("Down payment", booking.down_payment)) if value]
        payments = booking.payments.filter(status=Payment.Status.VERIFIED).select_related("installment").order_by("paid_on", "pk")
        entries += [(p.paid_on, p.voucher_label, f"Installment #{p.installment.number} ({p.get_method_display()})",
                     p.amount - p.late_fee, p.late_fee) for p in payments]
        for day, voucher, text, amount, fee in entries:
            balance -= amount
            rows.append({"date": day, "voucher": voucher, "text": text, "amount": amount, "fee": fee, "balance": balance})
        cancelled = booking.status == Booking.Status.CANCELLED
        sections.append({"booking": booking, "rows": rows, "cancelled": cancelled,
                         "waiting": booking.payments.filter(status=Payment.Status.PENDING)})
        if not cancelled:
            totals["price"] += booking.net_price
            totals["paid"] += booking.total_paid
            totals["balance"] += booking.balance
    society = sections[0]["booking"].plot.block.phase.society if sections else customer.society
    return render(request, "sales/ledger_print.html", {
        "customer": customer, "sections": sections, "totals": totals, "society": society,
        "logo": _image_data(society.logo) if society else "", "today": timezone.localdate()})


def _image_data(field_file):
    """A stored picture as a data: URI, so it prints without /media/ being public. "" if missing or unreadable."""
    if not field_file:
        return ""
    try:
        with field_file.open("rb") as handle, Image.open(handle) as original:
            picture = ImageOps.exif_transpose(original)
            picture.thumbnail((600, 600))
            buffer = io.BytesIO()
            picture.convert("RGBA").save(buffer, "PNG")
    except (OSError, ValueError):
        return ""
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


@module_required("bookings_view")
def booking_print(request, pk):
    booking = get_object_or_404(Booking.objects.select_related("customer", "plot__block__phase__society"), pk=pk)
    customer, plot = booking.customer, booking.plot
    society = plot.block.phase.society
    context = _booking_context(booking)
    context.update(
        society=society,
        logo=_image_data(society.logo),
        buyer_photo=_image_data(customer.photo),
        nominee_photo=_image_data(customer.nominee_photo),
        rate_per_marla=round(booking.total_price / plot.size_marla) if plot.size_marla else 0,
    )
    return render(request, "sales/booking_print.html", context)


@module_required("bookings_view")
def installment_statement(request, pk):
    booking = get_object_or_404(Booking.objects.select_related("customer", "plot__block__phase__society"), pk=pk)
    context = _booking_context(booking)
    context["today"] = timezone.localdate()
    return render(request, "sales/statement_print.html", context)


# ---------- Payments & receipts (Module 7) ----------

def _first_error(error: ValidationError) -> str:
    return " ".join(error.messages)


@module_required("payments_view")
def payment_list(request):
    today = timezone.localdate()
    flt = request.GET.get("f", "all")
    items = Installment.objects.filter(booking__status=Booking.Status.CONFIRMED).select_related(
        "booking__customer", "booking__plot"
    ).prefetch_related("payments")
    if flt == "pending":
        items = items.filter(status=Installment.Status.PENDING, due_date__gte=today)
    elif flt == "overdue":
        items = items.filter(status=Installment.Status.PENDING, due_date__lt=today)
    elif flt == "paid":
        items = items.filter(status=Installment.Status.PAID)
    else:
        flt = "all"
        # Hide the far future: show anything paid, overdue or due in the next 45 days.
        items = items.filter(Q(status=Installment.Status.PAID) | Q(due_date__lte=add_months(today, 1) ))
    items = items.order_by("-due_date")[:200]

    pending_payments = Payment.objects.filter(status=Payment.Status.PENDING).select_related(
        "booking__customer", "booking__plot", "installment"
    )
    pending_items = Installment.objects.filter(booking__status=Booking.Status.CONFIRMED, status=Installment.Status.PENDING)
    receivable = sum(i.amount_due for i in pending_items)
    inflow_today = Payment.objects.filter(status=Payment.Status.VERIFIED, paid_on=today).aggregate(t=Sum("amount"))["t"] or 0
    inflow_month = Payment.objects.filter(
        status=Payment.Status.VERIFIED, paid_on__year=today.year, paid_on__month=today.month
    ).aggregate(t=Sum("amount"))["t"] or 0

    rows = []
    for item in items:
        awaiting = next((p for p in item.payments.all() if p.status == Payment.Status.PENDING), None)
        verified = next((p for p in item.payments.all() if p.status == Payment.Status.VERIFIED), None)
        rows.append({"item": item, "awaiting": awaiting, "verified": verified})

    return render(request, "sales/payment_list.html", {
        "rows": rows, "flt": flt, "pending_payments": pending_payments, "receivable": receivable,
        "inflow_today": inflow_today, "inflow_month": inflow_month,
        "overdue_count": pending_items.filter(due_date__lt=today).count(),
    })


@module_required("payments_record")
def payment_record(request, installment_id):
    item = get_object_or_404(
        Installment.objects.select_related("booking__customer", "booking__plot"), pk=installment_id
    )
    if request.method == "POST":
        try:
            payment = record_payment(item, request.POST.get("method", ""), request.POST.get("reference", ""), request.user)
        except ValidationError as error:
            messages.error(request, _first_error(error))
        else:
            if payment.status == Payment.Status.VERIFIED:
                messages.success(request, f"Payment received. Receipt {payment.receipt_no} is ready.")
            else:
                messages.success(request, f"Payment {payment.receipt_no} recorded and waiting for verification.")
            return redirect(request.POST.get("next") or "sales:payment_list")
    return render(request, "sales/payment_form.html", {
        "item": item, "methods": Payment.Method.choices, "next": request.GET.get("next", ""),
    })


def _payment_action(request, pk, action, success):
    payment = get_object_or_404(Payment, pk=pk)
    try:
        if action == "verify":
            verify_payment(payment, request.user)
        elif action == "reject":
            reject_payment(payment, request.POST.get("reason", ""))
        else:
            refund_payment(payment, request.POST.get("reason", ""))
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        messages.success(request, success.format(no=payment.receipt_no))
    return redirect(request.POST.get("next") or "sales:payment_list")


@module_required("payments_verify")
@require_POST
def payment_verify(request, pk):
    return _payment_action(request, pk, "verify", "Payment {no} verified.")


@module_required("payments_verify")
@require_POST
def payment_reject(request, pk):
    return _payment_action(request, pk, "reject", "Payment {no} rejected. The installment is due again.")


@module_required("payments_verify")
@require_POST
def payment_refund(request, pk):
    return _payment_action(request, pk, "refund", "Payment {no} refunded. The installment is due again.")


def _number(value):
    value = str(value).replace(",", "").strip()
    return int(value) if value.isdigit() else 0


@module_required("payments_record")
def recovery_voucher(request):
    """One page to take an installment from a customer: pick the booking, enter the money, print the voucher."""
    bookings = Booking.objects.filter(status=Booking.Status.CONFIRMED).select_related("customer", "plot").order_by(
        "customer__full_name")
    chosen = request.POST.get("booking") or request.GET.get("booking", "")
    booking = bookings.filter(pk=chosen).first() if str(chosen).isdigit() else None
    today = timezone.localdate()

    if request.method == "POST" and booking:
        try:
            paid_on = date.fromisoformat(request.POST.get("paid_on") or today.isoformat())
            payments = record_recovery(
                booking, _number(request.POST.get("amount", "")), request.POST.get("method", ""),
                request.POST.get("reference", ""), request.user, paid_on=paid_on,
                with_late_fee=bool(request.POST.get("late_fee")))
        except ValueError:
            messages.error(request, "Enter a valid payment date.")
        except ValidationError as error:
            messages.error(request, _first_error(error))
        else:
            messages.success(request, f"Recovery voucher {payments[0].voucher_no} saved.")
            return redirect("sales:voucher_print", pk=payments[0].pk)

    context = {"bookings": bookings, "booking": booking, "today": today, "methods": Payment.Method.choices,
               "recent": Payment.objects.select_related("booking__customer", "booking__plot", "installment")[:15]}
    if booking:
        context.update(_booking_context(booking))
        context["short_total"] = sum(i.remaining for i in context["installments"] if i.is_short or i.is_overdue)
    return render(request, "sales/recovery.html", context)


def _words(number):
    """1250000 -> 'Twelve Lakh Fifty Thousand'."""
    ones = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
            "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen")
    tens = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")
    if number < 20:
        return ones[number]
    if number < 100:
        return f"{tens[number // 10]} {ones[number % 10]}".strip()
    for size, name in ((10_000_000, "Crore"), (100_000, "Lakh"), (1000, "Thousand"), (100, "Hundred")):
        if number >= size:
            return f"{_words(number // size)} {name} {_words(number % size)}".strip()


def _voucher_page(request, booking, **voucher):
    context = _booking_context(booking)
    society = booking.plot.block.phase.society
    context.update(
        voucher, society=society, logo=_image_data(society.logo), amount_words=_words(voucher["amount"]) or "Zero",
        short_rows=[i for i in context["installments"] if i.is_short or i.is_overdue],
    )
    context["short_total"] = sum(i.remaining for i in context["short_rows"])
    return render(request, "sales/voucher_print.html", context)


@module_required("payments_view")
def voucher_print(request, pk):
    payment = get_object_or_404(
        Payment.objects.select_related("booking__customer", "booking__plot__block__phase__society"), pk=pk)
    same = payment.booking.payments.filter(voucher_no=payment.voucher_no) if payment.voucher_no \
        else payment.booking.payments.filter(pk=payment.pk)
    rows = list(same.select_related("installment").order_by("installment__number"))
    statuses = {p.status for p in rows}
    if statuses == {Payment.Status.VERIFIED}:
        stamp = ""
    elif Payment.Status.PENDING in statuses:
        stamp = "PENDING VERIFICATION"
    else:
        stamp = "CANCELLED / REFUNDED"
    return _voucher_page(
        request, payment.booking, number=payment.voucher_label, date=payment.paid_on, stamp=stamp,
        method=payment.get_method_display(), reference=payment.reference, amount=sum(p.amount for p in rows),
        lines=[(f"Installment #{p.installment.number} (due {p.installment.due_date:%d-%b-%y})"
                + (f", including late fee PKR {p.late_fee:,}" if p.late_fee else ""), p.amount) for p in rows])


@module_required("payments_view")
def booking_receipt(request, pk):
    """Receipt voucher for the money taken at booking time (booking amount + down payment)."""
    booking = get_object_or_404(Booking.objects.select_related("customer", "plot__block__phase__society"), pk=pk)
    lines = [(label, value) for label, value in (("Booking amount (token)", booking.booking_amount),
                                                 ("Down payment", booking.down_payment)) if value]
    stamp = "BOOKING CANCELLED" if booking.status == Booking.Status.CANCELLED else ""
    return _voucher_page(request, booking, number=f"RV-{booking.reference}", date=booking.booking_date, stamp=stamp,
                         method="", reference="", amount=booking.initial_paid, lines=lines)


def _verify_url(request, payment):
    base = getattr(settings, "SITE_URL", "").rstrip("/")
    path = reverse("sales:receipt_verify", args=[payment.token])
    return f"{base}{path}" if base else request.build_absolute_uri(path)


def receipt_pdf(request, pk):
    """Staff with payments access, or the resident who owns the booking."""
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    payment = get_object_or_404(
        Payment.objects.select_related("booking__customer", "booking__plot__block__phase__society", "installment"), pk=pk
    )
    is_owner = payment.booking.customer.user_id == request.user.id
    if not (is_owner or request.user.has_module("payments_view")):
        raise PermissionDenied
    pdf = build_receipt_pdf(payment, _verify_url(request, payment))
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{payment.receipt_no}.pdf"'
    return response


def receipt_verify(request, token):
    """Public page the receipt's QR code opens. Shows only non-sensitive facts."""
    payment = get_object_or_404(Payment.objects.select_related("booking__plot__block__phase__society"), token=token)
    return render(request, "sales/receipt_verify.html", {"payment": payment, "society": payment.booking.plot.block.phase.society})

@module_required("customers_manage")
@require_POST
def customer_delete(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    if customer.bookings.exists() or customer.maintenance_bills.exists() or customer.transfers_out.exists() \
            or customer.transfers_in.exists():
        messages.error(request, f"{customer.full_name} has bookings, bills or transfers, so the record cannot be "
                                "deleted. Financial history is always kept.")
        return redirect("sales:customer_detail", pk=pk)
    name = customer.full_name
    customer.delete()
    messages.success(request, f"Customer {name} deleted.")
    return redirect("sales:customer_list")
