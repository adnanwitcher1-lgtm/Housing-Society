from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required
from audit import services as audit

from . import payroll
from .models import Payslip
from .payslip import build_payslip_pdf


def _month(value):
    try:
        year, month = (value or "").split("-")
        return date(int(year), int(month), 1)
    except (ValueError, AttributeError):
        return timezone.localdate().replace(day=1)


def _error(error):
    return " ".join(error.messages)


def _int(value):
    try:
        return int((value or "").strip() or 0)
    except ValueError:
        raise ValidationError("Enter whole numbers only.")


@module_required("payroll_view")
def payroll_home(request):
    period = _month(request.GET.get("month"))
    slips = Payslip.objects.filter(period=period).select_related("employee__department")
    totals = slips.aggregate(earned=Sum("earned"), deduction=Sum("deduction"), net=Sum("net_pay"))
    counts = {r["status"]: r["n"] for r in slips.values("status").order_by().annotate(n=Count("id"))}
    user = request.user
    return render(request, "staff/payroll.html", {
        "period": period, "month_value": period.strftime("%Y-%m"), "slips": slips,
        "earned": totals["earned"] or 0, "deduction": totals["deduction"] or 0, "net": totals["net"] or 0,
        "draft": counts.get("draft", 0), "approved": counts.get("approved", 0), "paid": counts.get("paid", 0),
        "month_over": timezone.localdate() > payroll.month_bounds(period)[1],
        "can_manage": user.has_module("payroll_manage"), "can_approve": user.has_module("payroll_approve"),
        "can_pay": user.has_module("payroll_pay"),
    })


@module_required("payroll_view")
@require_POST
def payroll_action(request, action):
    needs = {"generate": "payroll_manage", "approve_all": "payroll_approve", "pay_all": "payroll_pay"}
    if action not in needs or not request.user.has_module(needs[action]):
        raise PermissionDenied
    period = _month(request.POST.get("month"))
    try:
        if action == "generate":
            r = payroll.generate_payroll(period, request.user)
            messages.success(request, f"Payroll for {period:%B %Y}: {r['created']} created, {r['updated']} refreshed, "
                                      f"{r['locked']} already approved or paid, {r['skipped']} skipped (no salary).")
            if r["failed"]:
                messages.error(request, "Net pay would be negative for: " + ", ".join(r["failed"]))
        elif action == "approve_all":
            messages.success(request, f"{payroll.approve_all(period, request.user)} payslip(s) approved.")
        else:
            messages.success(request, f"{payroll.pay_all(period, request.user, request.POST.get('method', ''))} salaries paid.")
    except ValidationError as error:
        messages.error(request, _error(error))
    return redirect(f"{reverse('staff:payroll')}?month={period:%Y-%m}")


@module_required("payroll_view")
def payslip_detail(request, pk):
    slip = get_object_or_404(Payslip.objects.select_related("employee__department", "employee__designation",
                                                            "approved_by", "paid_by"), pk=pk)
    user = request.user
    return render(request, "staff/payslip.html", {
        "s": slip, "month_over": timezone.localdate() > payroll.month_bounds(slip.period)[1],
        "methods": Payslip.Method.choices, "can_manage": user.has_module("payroll_manage"),
        "can_approve": user.has_module("payroll_approve"), "can_pay": user.has_module("payroll_pay"),
    })


SLIP_ACTIONS = {
    "adjust": ("payroll_manage", lambda s, r: payroll.adjust_payslip(
        s, allowances=_int(r.POST.get("allowances")), other_deductions=_int(r.POST.get("other_deductions")),
        note=r.POST.get("note", "")), "Payslip updated."),
    "approve": ("payroll_approve", lambda s, r: payroll.approve_payslip(s, r.user), "Payslip approved."),
    "reopen": ("payroll_approve", lambda s, r: payroll.reopen_payslip(s), "Payslip reopened as a draft."),
    "pay": ("payroll_pay", lambda s, r: payroll.pay_payslip(
        s, r.user, r.POST.get("method", ""), r.POST.get("reference", "")), "Salary paid."),
}


@module_required("payroll_view")
@require_POST
def payslip_action(request, pk, action):
    slip = get_object_or_404(Payslip, pk=pk)
    if action not in SLIP_ACTIONS:
        raise PermissionDenied
    module, handler, success = SLIP_ACTIONS[action]
    if not request.user.has_module(module):
        raise PermissionDenied
    try:
        handler(slip, request)
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, success)
    return redirect("staff:payslip", pk=pk)


@module_required("payroll_view")
def payslip_pdf(request, pk):
    slip = get_object_or_404(Payslip.objects.select_related("employee__department", "employee__designation"), pk=pk)
    response = HttpResponse(build_payslip_pdf(slip), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{slip.reference}.pdf"'
    audit.record("download", obj=slip, details="Downloaded the payslip PDF")
    return response