from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import services
from .forms import ComplaintUpdateForm, TransferRequestForm, VisitorForm
from .letters import build_transfer_letter_pdf
from .models import Complaint, GatePass, PropertyTransfer, Visitor


def _first_error(error: ValidationError) -> str:
    return " ".join(error.messages)


def _staff_users():
    return get_user_model().objects.filter(is_active=True, role="maintenance_staff").order_by("first_name", "username")


# ======================================================================
# Complaints & Maintenance (Modules 10 & 11)
# ======================================================================

@module_required("complaints_view")
def complaint_list(request):
    status = request.GET.get("status", "")
    category = request.GET.get("category", "")
    priority = request.GET.get("priority", "")
    mine = request.GET.get("mine") == "1"
    query = request.GET.get("q", "").strip()

    counts = {row["status"]: row["n"] for row in Complaint.objects.values("status").annotate(n=Count("id"))}
    complaints = Complaint.objects.select_related("customer", "plot", "assigned_to")
    if status in Complaint.Status.values:
        complaints = complaints.filter(status=status)
    if category in Complaint.Category.values:
        complaints = complaints.filter(category=category)
    if priority in Complaint.Priority.values:
        complaints = complaints.filter(priority=priority)
    if mine:
        complaints = complaints.filter(assigned_to=request.user)
    if query:
        cond = Q(customer__full_name__icontains=query) | Q(plot__plot_number__icontains=query) | Q(description__icontains=query)
        digits = query.upper().replace("CMP-", "")
        if digits.isdigit():
            cond |= Q(pk=int(digits) - 300)
        complaints = complaints.filter(cond)

    return render(request, "operations/complaint_list.html", {
        "complaints": complaints[:200],
        "counts": {
            "total": sum(counts.values()),
            "pending": counts.get("pending", 0),
            "in_progress": counts.get("in_progress", 0),
            "resolved": counts.get("resolved", 0),
        },
        "statuses": Complaint.Status.choices, "categories": Complaint.Category.choices, "priorities": Complaint.Priority.choices,
        "selected_status": status, "selected_category": category, "selected_priority": priority,
        "mine": mine, "q": query,
    })


def _can_work(user, complaint) -> bool:
    if user.has_module("complaints_manage"):
        return True
    return user.has_module("complaints_work") and complaint.assigned_to_id == user.id


@module_required("complaints_view")
def complaint_detail(request, pk):
    complaint = get_object_or_404(
        Complaint.objects.select_related("customer", "plot__block__phase", "assigned_to"), pk=pk)
    can_manage = request.user.has_module("complaints_manage")
    can_work = _can_work(request.user, complaint)
    can_take = (request.user.has_module("complaints_work") and complaint.assigned_to_id is None
                and complaint.status != Complaint.Status.RESOLVED)
    form = ComplaintUpdateForm(
        initial={"status": complaint.status, "priority": complaint.priority,
                 "assigned_to": complaint.assigned_to_id, "remarks": complaint.remarks},
        staff_qs=_staff_users(),
    )
    return render(request, "operations/complaint_detail.html", {
        "c": complaint, "form": form, "can_manage": can_manage, "can_work": can_work, "can_take": can_take,
        "updates": complaint.updates.select_related("user"),
    })


@module_required("complaints_view")
@require_POST
def complaint_update(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    user = request.user

    if request.POST.get("action") == "take":
        if not (user.has_module("complaints_work") and complaint.assigned_to_id is None):
            raise PermissionDenied
        services.update_complaint(complaint, user, assigned_to=user, set_assignee=True,
                                  status=Complaint.Status.IN_PROGRESS)
        messages.success(request, f"{complaint.ticket_no} is now assigned to you.")
        return redirect("operations:complaint_detail", pk=pk)

    if not _can_work(user, complaint):
        raise PermissionDenied
    form = ComplaintUpdateForm(request.POST, staff_qs=_staff_users())
    if not form.is_valid():
        messages.error(request, "Please check the status and the assignee.")
        return redirect("operations:complaint_detail", pk=pk)
    data = form.cleaned_data
    manager = user.has_module("complaints_manage")
    changed = services.update_complaint(
        complaint, user,
        status=data["status"],
        priority=data["priority"] if manager else None,
        assigned_to=data["assigned_to"], set_assignee=manager,
        remarks=data["remarks"],
    )
    messages.success(request, f"{complaint.ticket_no} updated." if changed else "Nothing was changed.")
    return redirect("operations:complaint_detail", pk=pk)


# ======================================================================
# Security & Visitor management (Module 12)
# ======================================================================

@module_required("gate_view")
def gate_log(request):
    today = timezone.localdate()
    can_manage = request.user.has_module("gate_manage")

    form = VisitorForm()
    if request.method == "POST":
        if not can_manage:
            raise PermissionDenied
        form = VisitorForm(request.POST)
        if form.is_valid():
            visitor = form.save(commit=False)
            visitor.logged_by = request.user
            # A visit with no resident (office, delivery) needs no approval.
            visitor.status = Visitor.Status.WAITING if visitor.host_id else Visitor.Status.APPROVED
            visitor.save()
            messages.success(request, f"{visitor.visitor_name} registered. "
                             + ("Waiting for the resident's approval." if visitor.host_id else "Ready to enter."))
            return redirect("operations:gate_log")

    expected = GatePass.objects.filter(status=GatePass.Status.EXPECTED, visit_date__gte=today).select_related("customer")
    inside_passes = GatePass.objects.filter(status=GatePass.Status.INSIDE).select_related("customer")
    waiting = Visitor.objects.filter(status__in=[Visitor.Status.WAITING, Visitor.Status.APPROVED]).select_related("host")
    inside_visitors = Visitor.objects.filter(status=Visitor.Status.INSIDE).select_related("host")

    # History: finished visits from both sources, newest first.
    query = request.GET.get("q", "").strip()
    hist_visitors = Visitor.objects.filter(status__in=[Visitor.Status.EXITED, Visitor.Status.DENIED]).select_related("host")
    hist_passes = GatePass.objects.filter(status__in=[GatePass.Status.EXITED, GatePass.Status.CANCELLED]).select_related("customer")
    if query:
        hist_visitors = hist_visitors.filter(Q(visitor_name__icontains=query) | Q(vehicle_no__icontains=query) | Q(cnic__icontains=query))
        hist_passes = hist_passes.filter(Q(guest_name__icontains=query) | Q(vehicle_no__icontains=query))
    history = [
        {"kind": "Walk-in", "name": v.visitor_name, "host": v.host.full_name if v.host else "Office",
         "vehicle": v.vehicle_no, "purpose": v.purpose, "in": v.entered_at, "out": v.exited_at,
         "status": v.status, "label": v.get_status_display(), "when": v.exited_at or v.created_at}
        for v in hist_visitors[:40]
    ] + [
        {"kind": "Gate pass", "name": p.guest_name, "host": p.customer.full_name, "vehicle": p.vehicle_no,
         "purpose": "Pre-approved guest", "in": p.entered_at, "out": p.exited_at,
         "status": p.status, "label": p.get_status_display(), "when": p.exited_at or p.created_at}
        for p in hist_passes[:40]
    ]
    history.sort(key=lambda row: row["when"], reverse=True)

    return render(request, "operations/gate_log.html", {
        "form": form, "can_manage": can_manage, "today": today,
        "expected": expected, "inside_passes": inside_passes, "waiting": waiting, "inside_visitors": inside_visitors,
        "inside_count": inside_passes.count() + inside_visitors.count(),
        "expected_today": expected.filter(visit_date=today).count(),
        "visitors_today": Visitor.objects.filter(created_at__date=today).count()
                          + GatePass.objects.filter(entered_at__date=today).count(),
        "history": history[:40], "q": query,
    })


PASS_ACTIONS = {"enter": services.pass_enter, "exit": services.pass_exit, "cancel": services.pass_cancel}


@module_required("gate_manage")
@require_POST
def pass_action(request, pk, action):
    gate_pass = get_object_or_404(GatePass, pk=pk)
    if action not in PASS_ACTIONS:
        raise PermissionDenied
    try:
        PASS_ACTIONS[action](gate_pass)
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        messages.success(request, f"{gate_pass.guest_name}: {gate_pass.get_status_display().lower()}.")
    return redirect("operations:gate_log")


VISITOR_ACTIONS = {
    "approve": lambda v: services.visitor_decide(v, True),
    "deny": lambda v: services.visitor_decide(v, False),
    "enter": services.visitor_enter,
    "exit": services.visitor_exit,
}


@module_required("gate_manage")
@require_POST
def visitor_action(request, pk, action):
    visitor = get_object_or_404(Visitor, pk=pk)
    if action not in VISITOR_ACTIONS:
        raise PermissionDenied
    try:
        VISITOR_ACTIONS[action](visitor)
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        messages.success(request, f"{visitor.visitor_name}: {visitor.get_status_display().lower()}.")
    return redirect("operations:gate_log")


# ======================================================================
# Property transfer (Module 8)
# ======================================================================

TRANSFER_STEPS = [(1, "Transfer request"), (2, "Dues clearance"), (3, "Transfer fee"), (4, "Admin approval"), (5, "Transfer letter")]


@module_required("transfers_view")
def transfer_list(request):
    status = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()
    counts = {row["status"]: row["n"] for row in PropertyTransfer.objects.values("status").annotate(n=Count("id"))}
    transfers = PropertyTransfer.objects.select_related("booking__plot", "from_customer", "to_customer")
    if status in PropertyTransfer.Stage.values:
        transfers = transfers.filter(status=status)
    if query:
        transfers = transfers.filter(
            Q(booking__plot__plot_number__icontains=query) | Q(from_customer__full_name__icontains=query)
            | Q(new_owner_name__icontains=query) | Q(new_owner_cnic__icontains=query))
    open_count = sum(n for s, n in counts.items() if s not in ("completed", "rejected"))
    return render(request, "operations/transfer_list.html", {
        "transfers": transfers[:200], "q": query, "selected_status": status, "statuses": PropertyTransfer.Stage.choices,
        "open_count": open_count, "completed_count": counts.get("completed", 0), "rejected_count": counts.get("rejected", 0),
        "awaiting_approval": counts.get("fee_paid", 0) + counts.get("approved", 0),
    })


@module_required("transfers_manage")
def transfer_create(request):
    initial = {}
    booking_id = request.GET.get("booking", "")
    if booking_id.isdigit():
        initial["booking"] = booking_id
    form = TransferRequestForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            transfer = services.create_transfer(
                data["booking"], new_owner_name=data["new_owner_name"].strip(), new_owner_cnic=data["new_owner_cnic"],
                new_owner_phone=data["new_owner_phone"], new_owner_address=data["new_owner_address"],
                reason=data["reason"], user=request.user)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Transfer {transfer.reference} requested. Next: clear the dues.")
            return redirect("operations:transfer_detail", pk=transfer.pk)
    return render(request, "operations/transfer_form.html", {"form": form})


@module_required("transfers_view")
def transfer_detail(request, pk):
    transfer = get_object_or_404(
        PropertyTransfer.objects.select_related("booking__plot__block__phase", "from_customer", "to_customer",
                                                "requested_by", "approved_by"), pk=pk)
    user = request.user
    problem = services.dues_problem(transfer.booking) if transfer.is_open else ""
    return render(request, "operations/transfer_detail.html", {
        "t": transfer, "steps": TRANSFER_STEPS, "dues_problem": problem,
        "can_manage": user.has_module("transfers_manage"), "can_fee": user.has_module("transfers_fee"),
        "can_approve": user.has_module("transfers_approve"),
        "methods": PropertyTransfer.FeeMethod.choices,
        "history": PropertyTransfer.objects.filter(booking__plot=transfer.booking.plot, status="completed")
                                           .exclude(pk=transfer.pk).select_related("from_customer", "to_customer"),
    })


# action -> (module needed, handler(transfer, request), success message)
def _do_fee(transfer, request):
    services.record_fee(transfer, request.POST.get("method", ""), request.POST.get("reference", ""))


TRANSFER_ACTIONS = {
    "clear_dues": ("transfers_manage", lambda t, r: services.clear_dues(t), "Dues are clear. Next: collect the transfer fee."),
    "pay_fee": ("transfers_fee", _do_fee, "Transfer fee recorded. Waiting for admin approval."),
    "approve": ("transfers_approve", lambda t, r: services.approve_transfer(t, r.user), "Transfer approved. Complete it to issue the letter."),
    "complete": ("transfers_approve", lambda t, r: services.complete_transfer(t), "Ownership transferred. The transfer letter is ready."),
    "reject": ("transfers_approve", lambda t, r: services.reject_transfer(t, r.POST.get("reason", "")), "Transfer rejected."),
}


@module_required("transfers_view")
@require_POST
def transfer_action(request, pk, action):
    transfer = get_object_or_404(PropertyTransfer, pk=pk)
    if action not in TRANSFER_ACTIONS:
        raise PermissionDenied
    module, handler, success = TRANSFER_ACTIONS[action]
    if not request.user.has_module(module):
        raise PermissionDenied
    try:
        handler(transfer, request)
    except ValidationError as error:
        messages.error(request, _first_error(error))
    else:
        messages.success(request, success)
    return redirect("operations:transfer_detail", pk=pk)


@module_required("transfers_view")
def transfer_letter(request, pk):
    transfer = get_object_or_404(
        PropertyTransfer.objects.select_related(
            "booking__plot__block__phase__society", "from_customer", "to_customer", "approved_by"), pk=pk)
    if transfer.status != PropertyTransfer.Stage.COMPLETED:
        messages.error(request, "The transfer letter is issued only after the transfer is completed.")
        return redirect("operations:transfer_detail", pk=pk)
    response = HttpResponse(build_transfer_letter_pdf(transfer), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{transfer.letter_no}.pdf"'
    return response

@module_required("complaints_manage")
@require_POST
def complaint_delete(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    reference = complaint.reference if hasattr(complaint, "reference") else f"#{pk}"
    complaint.delete()
    messages.success(request, f"Complaint {reference} deleted.")
    return redirect("operations:complaint_list")


@module_required("transfers_manage")
@require_POST
def transfer_delete(request, pk):
    transfer = get_object_or_404(PropertyTransfer, pk=pk)
    if transfer.status == PropertyTransfer.Stage.COMPLETED:
        messages.error(request, "A completed transfer is a permanent record and cannot be deleted.")
        return redirect("operations:transfer_detail", pk=pk)
    reference = transfer.reference
    transfer.delete()
    messages.success(request, f"Transfer {reference} deleted.")
    return redirect("operations:transfer_list")
