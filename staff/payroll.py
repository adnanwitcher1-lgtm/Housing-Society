"""Salary sheet (Module 14): monthly payslips built from attendance and leave."""
import calendar
import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import Attendance, Employee, LeaveRequest, Payslip
from .services import working_days

log = logging.getLogger(__name__)


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def month_bounds(period):
    start = period.replace(day=1)
    return start, start.replace(day=calendar.monthrange(start.year, start.month)[1])


def calculate(employee, period):
    """Attendance snapshot and pay for one employee-month, or None when they were not employed in it.

    pay = basic x (scheduled days - deduction days) / working days of the month. Absent and unpaid leave cost a
    whole day, a half day costs half a day. Days with no attendance record are paid but counted as 'unmarked'.
    """
    start, end = month_bounds(period)
    first = max(start, employee.join_date)
    last = min(end, employee.leave_date) if employee.leave_date else end
    if first > last:
        return None
    scheduled = working_days(first, last)
    month_days = len(working_days(start, end))
    if not scheduled or not month_days:
        return None

    status_by_day = dict(Attendance.objects.filter(employee=employee, date__gte=first, date__lte=last)
                         .values_list("date", "status"))
    unpaid_dates = set()
    for leave in LeaveRequest.objects.filter(employee=employee, kind=LeaveRequest.Kind.UNPAID,
                                             status=LeaveRequest.Status.APPROVED,
                                             start_date__lte=last, end_date__gte=first):
        unpaid_dates.update(working_days(max(leave.start_date, first), min(leave.end_date, last)))

    present = late = half = absent = paid_leave = unpaid_leave = unmarked = 0
    for day in scheduled:
        status = status_by_day.get(day)
        if status == Attendance.Status.PRESENT:
            present += 1
        elif status == Attendance.Status.LATE:
            present += 1
            late += 1
        elif status == Attendance.Status.HALF_DAY:
            half += 1
        elif status == Attendance.Status.ABSENT:
            absent += 1
        elif status == Attendance.Status.LEAVE:
            if day in unpaid_dates:
                unpaid_leave += 1
            else:
                paid_leave += 1
        else:
            unmarked += 1

    basic = employee.basic_salary
    halves_off = 2 * absent + 2 * unpaid_leave + half
    payable_halves = 2 * len(scheduled) - halves_off
    earned = (basic * 2 * len(scheduled) + month_days) // (2 * month_days)       # rounded to the nearest rupee
    net_basic = (basic * payable_halves + month_days) // (2 * month_days)
    return {
        "basic_salary": basic, "month_days": month_days, "scheduled_days": len(scheduled),
        "present_days": present, "late_days": late, "half_days": half, "absent_days": absent,
        "paid_leave_days": paid_leave, "unpaid_leave_days": unpaid_leave, "unmarked_days": unmarked,
        "earned": earned, "deduction": earned - net_basic,
    }


def _set_net(slip):
    net = slip.earned - slip.deduction + slip.allowances - slip.other_deductions
    _require(net >= 0, f"{slip.employee.full_name}: the deductions are more than the pay, so the net pay would be negative.")
    slip.net_pay = net


def _ledger(event, obj):
    """Post the money to the ledger. A ledger problem must never block the payroll."""
    try:
        from finance import autopost

        with transaction.atomic():
            getattr(autopost, event)(obj)
    except Exception:
        log.exception("Could not post %s to the ledger", event)


@transaction.atomic
def generate_payroll(period, user=None):
    """Create (or refresh) the draft payslips of a month. Approved and paid payslips are never touched."""
    start, end = month_bounds(period)
    _require(start <= timezone.localdate().replace(day=1), "You cannot run payroll for a future month.")
    result = {"created": 0, "updated": 0, "locked": 0, "skipped": 0, "failed": []}
    people = (Employee.objects.filter(join_date__lte=end)
              .filter(Q(status=Employee.Status.ACTIVE) | Q(leave_date__gte=start)).order_by("full_name"))
    for employee in people:
        calc = calculate(employee, start) if employee.basic_salary > 0 else None
        if calc is None:
            result["skipped"] += 1
            continue
        slip = Payslip.objects.filter(employee=employee, period=start).first()
        if slip and slip.status != Payslip.Status.DRAFT:
            result["locked"] += 1
            continue
        is_new = slip is None
        slip = slip or Payslip(employee=employee, period=start)
        for key, value in calc.items():
            setattr(slip, key, value)
        try:
            _set_net(slip)
        except ValidationError:
            result["failed"].append(employee.full_name)
            continue
        slip.save()
        result["created" if is_new else "updated"] += 1
    return result


def _locked(slip_id):
    return Payslip.objects.select_for_update().select_related("employee").get(pk=slip_id)


@transaction.atomic
def adjust_payslip(slip, *, allowances, other_deductions, note=""):
    slip = _locked(slip.pk)
    _require(slip.status == Payslip.Status.DRAFT, "Only a draft payslip can be adjusted. Reopen it first.")
    allowances, other_deductions = int(allowances or 0), int(other_deductions or 0)
    _require(allowances >= 0 and other_deductions >= 0, "Amounts cannot be negative.")
    slip.allowances, slip.other_deductions = allowances, other_deductions
    slip.adjustment_note = note.strip()[:200]
    _set_net(slip)
    slip.save(update_fields=["allowances", "other_deductions", "adjustment_note", "net_pay"])
    return slip


@transaction.atomic
def approve_payslip(slip, user):
    slip = _locked(slip.pk)
    _require(slip.status == Payslip.Status.DRAFT, "Only a draft payslip can be approved.")
    _require(timezone.localdate() > month_bounds(slip.period)[1], "Payroll can be approved only after the month has ended.")
    slip.status = Payslip.Status.APPROVED
    slip.approved_by = user
    slip.approved_at = timezone.now()
    slip.save(update_fields=["status", "approved_by", "approved_at"])
    return slip


@transaction.atomic
def reopen_payslip(slip):
    """Send an approved payslip back to draft, for example to fix attendance and recalculate."""
    slip = _locked(slip.pk)
    _require(slip.status == Payslip.Status.APPROVED, "Only an approved payslip can be reopened.")
    slip.status = Payslip.Status.DRAFT
    slip.approved_by = None
    slip.approved_at = None
    slip.save(update_fields=["status", "approved_by", "approved_at"])
    return slip


@transaction.atomic
def pay_payslip(slip, user, method, reference=""):
    slip = _locked(slip.pk)
    _require(slip.status == Payslip.Status.APPROVED, "Only an approved payslip can be paid.")
    _require(method in Payslip.Method.values, "Choose how the salary was paid.")
    _require(method == Payslip.Method.CASH or reference.strip(), "Enter the transaction / cheque number.")
    slip.status = Payslip.Status.PAID
    slip.method = method
    slip.payment_reference = reference.strip()[:80]
    slip.paid_on = timezone.localdate()
    slip.paid_by = user
    slip.save(update_fields=["status", "method", "payment_reference", "paid_on", "paid_by"])
    _ledger("salary_paid", slip)
    return slip


@transaction.atomic
def approve_all(period, user):
    start, end = month_bounds(period)
    _require(timezone.localdate() > end, "Payroll can be approved only after the month has ended.")
    drafts = list(Payslip.objects.filter(period=start, status=Payslip.Status.DRAFT))
    for slip in drafts:
        approve_payslip(slip, user)
    return len(drafts)


@transaction.atomic
def pay_all(period, user, method):
    _require(method in (Payslip.Method.CASH, Payslip.Method.BANK), "Paying everyone at once supports cash or bank transfer.")
    start, _ = month_bounds(period)
    approved = list(Payslip.objects.filter(period=start, status=Payslip.Status.APPROVED))
    for slip in approved:
        pay_payslip(slip, user, method, f"Payroll {slip.month_label}")
    return len(approved)