from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from operations.models import Complaint, GatePass
from sales.models import Booking, Customer, Installment, Payment
from sales.services import record_payment

from .forms import ComplaintForm, GatePassForm
from .models import Announcement


def portal_access(view):
    """Residents use the portal; staff who can see customers may preview a customer's portal."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not (request.user.has_module("portal") or request.user.has_module("customers_view")):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper


def _resident_customer(request):
    """The logged-in resident's own customer profile (or None)."""
    if request.user.role != "resident":
        return None
    return Customer.objects.filter(user=request.user).first()


@portal_access
def home(request):
    previewing = request.user.role != "resident"
    customer = None
    if previewing:
        # Staff / admin preview: ?customer=<id>
        cid = request.GET.get("customer", "")
        if cid.isdigit():
            customer = Customer.objects.filter(pk=cid).first()
        if customer is None:
            return render(request, "portal/choose.html", {"customers": Customer.objects.order_by("full_name")})
    else:
        customer = _resident_customer(request)
        if customer is None:
            return render(request, "portal/no_profile.html")

    bookings = list(
        customer.bookings.filter(status=Booking.Status.CONFIRMED)
        .select_related("plot__block__phase__society")
        .prefetch_related("installments__payments")
    )
    properties = []
    for booking in bookings:
        installments = list(booking.installments.all())
        for item in installments:
            payments = list(item.payments.all())
            item.awaiting = any(p.status == Payment.Status.PENDING for p in payments)
            item.receipt = next((p for p in payments if p.status == Payment.Status.VERIFIED), None)
        properties.append({"booking": booking, "installments": installments})

    society = bookings[0].plot.block.phase.society if bookings else None
    announcements = Announcement.objects.filter(society=society)[:5] if society else []
    complaint_choices = [(b.plot_id, b.plot.plot_number) for b in bookings]

    context = {
        "customer": customer,
        "previewing": previewing,
        "properties": properties,
        "announcements": announcements,
        "complaints": customer.complaints.all()[:5],
        "gate_passes": customer.gate_passes.all()[:5],
        "complaint_form": ComplaintForm(),
        "gate_pass_form": GatePassForm(),
        "plot_choices": complaint_choices,
    }
    return render(request, "portal/home.html", context)


def _require_resident(request):
    customer = _resident_customer(request)
    if customer is None:
        raise PermissionDenied
    return customer


@portal_access
@require_POST
def pay(request, installment_id):
    """Resident submits an online payment. It waits for the accountant to verify it."""
    customer = _require_resident(request)
    item = get_object_or_404(Installment.objects.select_related("booking"), pk=installment_id, booking__customer=customer)
    try:
        payment = record_payment(item, Payment.Method.ONLINE, request.POST.get("reference", ""), request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Payment submitted ({payment.receipt_no}). It will show as paid once the office verifies it.")
    return redirect("portal:home")


@portal_access
@require_POST
def complaint_create(request):
    customer = _require_resident(request)
    form = ComplaintForm(request.POST)
    if form.is_valid():
        complaint = form.save(commit=False)
        complaint.customer = customer
        plot_id = request.POST.get("plot", "")
        owned = customer.bookings.filter(status=Booking.Status.CONFIRMED)
        booking = (owned.filter(plot_id=plot_id).first() if plot_id.isdigit() else None) or owned.first()
        complaint.plot = booking.plot if booking else None
        complaint.save()
        messages.success(request, f"Ticket {complaint.ticket_no} submitted.")
    else:
        messages.error(request, "Please choose a category and describe the issue.")
    return redirect("portal:home")


@portal_access
@require_POST
def gate_pass_create(request):
    customer = _require_resident(request)
    form = GatePassForm(request.POST)
    if form.is_valid():
        gate_pass = form.save(commit=False)
        gate_pass.customer = customer
        gate_pass.save()
        messages.success(request, f"Gate pass for {gate_pass.guest_name} sent to security.")
    else:
        messages.error(request, "Please enter the guest name and a valid date.")
    return redirect("portal:home")
