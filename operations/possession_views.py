from datetime import date

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required
from sales.models import Booking
from society.models import Plot

from . import services
from .forms import StyledMixin
from .letters import build_possession_letter_pdf
from .models import PossessionRequest
from .views import _first_error

POSSESSION_STEPS = [(1, "Request"), (2, "Dues clearance"), (3, "Site inspection"),
                    (4, "Possession charges"), (5, "Admin approval"), (6, "Handover & letter")]


class PossessionRequestForm(StyledMixin, forms.Form):
    booking = forms.ModelChoiceField(queryset=Booking.objects.none(), label="Booking / plot to hand over")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["booking"].queryset = (
            Booking.objects.filter(status=Booking.Status.CONFIRMED)
            .exclude(plot__possession_status=Plot.Possession.POSSESSED).select_related("customer", "plot"))
        self._style()


@module_required("possession_view")
def possession_list(request):
    status = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()
    counts = {row["status"]: row["n"] for row in PossessionRequest.objects.values("status").annotate(n=Count("id"))}
    items = PossessionRequest.objects.select_related("booking__plot", "booking__customer")
    if status in PossessionRequest.Stage.values:
        items = items.filter(status=status)
    if query:
        items = items.filter(Q(booking__plot__plot_number__icontains=query)
                             | Q(booking__customer__full_name__icontains=query)
                             | Q(booking__customer__cnic__icontains=query))
    open_count = sum(n for s, n in counts.items() if s not in ("handed_over", "rejected"))
    # Plots marked "possession given" (also directly on the plot form) must show here even without a request.
    done = {r.booking.plot_id: r for r in PossessionRequest.objects.filter(
        status=PossessionRequest.Stage.HANDED_OVER).select_related("booking__customer")}
    possessed = []
    for plot in Plot.objects.filter(possession_status=Plot.Possession.POSSESSED).select_related("block__phase"):
        req = done.get(plot.pk)
        if query and query.lower() not in f"{plot.plot_number} {plot.owner_name} {req.booking.customer.full_name if req else ''}".lower():
            continue
        possessed.append({"plot": plot, "req": req,
                          "owner": req.booking.customer.full_name if req else (plot.owner_name or "-")})
    return render(request, "operations/possession_list.html", {
        "possessed": possessed, "possessed_count": len(possessed),
        "items": items[:200], "q": query, "selected_status": status, "statuses": PossessionRequest.Stage.choices,
        "open_count": open_count, "awaiting_admin": counts.get("charges_paid", 0) + counts.get("approved", 0),
        "done_count": counts.get("handed_over", 0), "rejected_count": counts.get("rejected", 0),
    })


@module_required("possession_manage")
def possession_create(request):
    initial = {}
    booking_id = request.GET.get("booking", "")
    if booking_id.isdigit():
        initial["booking"] = booking_id
    form = PossessionRequestForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            req = services.create_possession(form.cleaned_data["booking"], user=request.user)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Possession request {req.reference} created. Next: clear the dues.")
            return redirect("operations:possession_detail", pk=req.pk)
    return render(request, "operations/possession_form.html", {"form": form})


@module_required("possession_view")
def possession_detail(request, pk):
    req = get_object_or_404(PossessionRequest.objects.select_related(
        "booking__plot__block__phase", "booking__customer", "approved_by", "inspected_by", "handed_over_by"), pk=pk)
    user = request.user
    problem = ""
    if req.status in (PossessionRequest.Stage.REQUESTED, PossessionRequest.Stage.CHARGES_PAID):
        problem = services.possession_dues_problem(req.booking)
    return render(request, "operations/possession_detail.html", {
        "t": req, "steps": POSSESSION_STEPS, "dues_problem": problem, "today": timezone.localdate(),
        "can_manage": user.has_module("possession_manage"), "can_fee": user.has_module("possession_fee"),
        "can_approve": user.has_module("possession_approve"),
        "methods": PossessionRequest.ChargeMethod.choices,
    })


def _do_inspect(req, request):
    passed = request.POST.get("result") == "pass"
    services.possession_inspect(req, request.user, passed, request.POST.get("remarks", ""))
    return None if passed else "Inspection failed. Fix the problem and inspect again."


def _do_hand_over(req, request):
    raw = request.POST.get("possession_date", "")
    try:
        day = date.fromisoformat(raw) if raw else None
    except ValueError:
        raise ValidationError("Enter a valid possession date.")
    services.possession_hand_over(
        req, request.user, received_by_name=request.POST.get("received_by_name", ""),
        received_by_cnic=request.POST.get("received_by_cnic", ""), possession_date=day,
        notes=request.POST.get("notes", ""))


# action -> (module needed, handler(req, request) that may return a message, default success message)
POSSESSION_ACTIONS = {
    "clear_dues": ("possession_manage", lambda r, q: services.possession_clear_dues(r), "Dues are clear. Next: site inspection."),
    "inspect": ("possession_manage", _do_inspect, "Inspection passed."),
    "pay_charges": ("possession_fee", lambda r, q: services.possession_record_charges(
        r, q.POST.get("method", ""), q.POST.get("reference", "")), "Possession charges recorded. Waiting for admin approval."),
    "approve": ("possession_approve", lambda r, q: services.possession_approve(r, q.user), "Approved. Hand over the plot to issue the letter."),
    "hand_over": ("possession_approve", _do_hand_over, "Possession handed over. The possession letter is ready."),
    "reject": ("possession_approve", lambda r, q: services.possession_reject(r, q.POST.get("reason", "")), "Possession request rejected."),
}


@module_required("possession_view")
@require_POST
def possession_action(request, pk, action):
    req = get_object_or_404(PossessionRequest, pk=pk)
    if action not in POSSESSION_ACTIONS:
        raise PermissionDenied
    module, handler, success = POSSESSION_ACTIONS[action]
    if not request.user.has_module(module):
        raise PermissionDenied
    try:
        message = handler(req, request)
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        messages.success(request, message or success)
    return redirect("operations:possession_detail", pk=pk)


@module_required("possession_view")
def possession_letter(request, pk):
    req = get_object_or_404(PossessionRequest.objects.select_related(
        "booking__plot__block__phase__society", "booking__customer", "approved_by", "inspected_by"), pk=pk)
    if req.status != PossessionRequest.Stage.HANDED_OVER:
        messages.error(request, "The possession letter is issued only after the plot is handed over.")
        return redirect("operations:possession_detail", pk=pk)
    response = HttpResponse(build_possession_letter_pdf(req), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{req.letter_no}.pdf"'
    return response

@module_required("possession_manage")
@require_POST
def possession_delete(request, pk):
    req = get_object_or_404(PossessionRequest, pk=pk)
    if req.status == PossessionRequest.Stage.HANDED_OVER:
        messages.error(request, "Possession has already been handed over. This is a permanent record and cannot be deleted.")
        return redirect("operations:possession_detail", pk=pk)
    reference = req.reference
    req.delete()
    messages.success(request, f"Possession request {reference} deleted.")
    return redirect("operations:possession_list")
