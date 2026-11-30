from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import records
from .models import Designation, Employee, EmployeeRecord


def _error(error):
    return " ".join(error.messages)


def _int(value, label):
    value = (value or "").strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        raise ValidationError(f"{label} must be a whole number.")


def _day(value):
    if not (value or "").strip():
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError("Enter a valid date.")


@module_required("staff_records")
def records_page(request, pk):
    employee = get_object_or_404(Employee.objects.select_related("department", "designation"), pk=pk)
    kind = request.GET.get("kind", "")
    items = employee.records.select_related("created_by")
    if kind in EmployeeRecord.Kind.values:
        items = items.filter(kind=kind)
    manual = [(v, label) for v, label in EmployeeRecord.Kind.choices if v in EmployeeRecord.MANUAL_KINDS]
    return render(request, "staff/records.html", {
        "e": employee, "summary": records.summary(employee), "items": items[:200],
        "selected_kind": kind, "kinds": EmployeeRecord.Kind.choices, "manual_kinds": manual,
        "designations": Designation.objects.filter(is_active=True).exclude(pk=employee.designation_id).select_related("department"),
        "today": timezone.localdate(),
    })


def _do_add(employee, request):
    records.add_record(
        employee, request.user, kind=request.POST.get("kind", ""), title=request.POST.get("title", ""),
        details=request.POST.get("details", ""), rating=_int(request.POST.get("rating"), "The rating"),
        period_label=request.POST.get("period_label", ""), day=_day(request.POST.get("date")))


def _do_salary(employee, request):
    new_salary = _int(request.POST.get("new_salary"), "The new salary")
    effective = _day(request.POST.get("effective_date"))
    if new_salary is None or effective is None:
        raise ValidationError("Enter the new salary and the date it starts.")
    records.change_salary(employee, request.user, new_salary, effective, request.POST.get("reason", ""))


def _do_designation(employee, request):
    designation = Designation.objects.filter(pk=request.POST.get("designation") or 0).first()
    if not designation:
        raise ValidationError("Choose the new designation.")
    records.change_designation(employee, request.user, designation, request.POST.get("reason", ""))


RECORD_ACTIONS = {
    "add": (_do_add, "Record added."),
    "salary": (_do_salary, "Salary changed and recorded."),
    "designation": (_do_designation, "Designation changed and recorded."),
}


@module_required("staff_records")
@require_POST
def records_action(request, pk, action):
    employee = get_object_or_404(Employee, pk=pk)
    if action not in RECORD_ACTIONS:
        raise PermissionDenied
    handler, success = RECORD_ACTIONS[action]
    try:
        handler(employee, request)
    except ValidationError as error:
        messages.error(request, _error(error))
    else:
        messages.success(request, success)
    return redirect("staff:records", pk=pk)