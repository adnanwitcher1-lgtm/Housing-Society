"""Business rules for staff, attendance and leave (Module 14)."""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import Attendance, Department, Designation, Employee, EmployeeRecord, LeaveRequest

MARKED = (Attendance.Status.PRESENT, Attendance.Status.LATE, Attendance.Status.HALF_DAY)


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def working_days(start, end):
    """Every date from start to end that is not a weekly off (STAFF_WEEKLY_OFF)."""
    off = set(getattr(settings, "STAFF_WEEKLY_OFF", (6,)))
    days, day = [], start
    while day <= end:
        if day.weekday() not in off:
            days.append(day)
        day += timedelta(days=1)
    return days


# ---------- Departments and designations ----------

def create_department(name):
    name = (name or "").strip()
    _require(name, "Enter a department name.")
    _require(not Department.objects.filter(name__iexact=name).exists(), "That department already exists.")
    return Department.objects.create(name=name[:80])


def create_designation(department, name):
    name = (name or "").strip()
    _require(name, "Enter a designation name.")
    _require(not Designation.objects.filter(department=department, name__iexact=name).exists(),
             "That designation already exists in this department.")
    return Designation.objects.create(department=department, name=name[:80])


def set_org_active(obj, active):
    if not active:
        field = "department" if isinstance(obj, Department) else "designation"
        _require(not Employee.objects.filter(**{field: obj, "status": Employee.Status.ACTIVE}).exists(),
                 "Move or release its active employees first.")
    obj.is_active = active
    obj.save(update_fields=["is_active"])


# ---------- Employees ----------

def _cancel(leave):
    Attendance.objects.filter(employee_id=leave.employee_id, status=Attendance.Status.LEAVE,
                              date__gte=leave.start_date, date__lte=leave.end_date).delete()
    leave.status = LeaveRequest.Status.CANCELLED
    leave.save(update_fields=["status"])


@transaction.atomic
def mark_left(employee, leave_date, reason=""):
    employee = Employee.objects.select_for_update().select_related("user").get(pk=employee.pk)
    _require(employee.status == Employee.Status.ACTIVE, "This employee has already left.")
    _require(leave_date >= employee.join_date, "The leaving date cannot be before the joining date.")
    _require(leave_date <= timezone.localdate(), "The leaving date cannot be in the future.")
    employee.status = Employee.Status.LEFT
    employee.leave_date = leave_date
    if reason.strip():
        employee.notes = f"{employee.notes}\nLeft on {leave_date:%d %b %Y}: {reason.strip()}".strip()
    employee.save(update_fields=["status", "leave_date", "notes"])
    EmployeeRecord.objects.create(employee=employee, kind=EmployeeRecord.Kind.LEFT, title="Left the society",
                                  details=reason.strip()[:500], date=leave_date, auto=True)
    for leave in employee.leaves.filter(status=LeaveRequest.Status.PENDING):
        leave.status = LeaveRequest.Status.CANCELLED
        leave.decision_note = "Employee left"
        leave.save(update_fields=["status", "decision_note"])
    for leave in employee.leaves.filter(status=LeaveRequest.Status.APPROVED, start_date__gt=leave_date):
        _cancel(leave)
    if employee.user_id and employee.user.is_active:
        employee.user.is_active = False                   # a person who left must not keep a working login
        employee.user.save(update_fields=["is_active"])
    return employee


# ---------- Attendance ----------

def sheet_employees(day):
    """Everyone who was employed on that day."""
    return (Employee.objects.filter(join_date__lte=day)
            .filter(Q(status=Employee.Status.ACTIVE) | Q(leave_date__gte=day))
            .select_related("department", "designation").order_by("department__name", "full_name"))


@transaction.atomic
def save_sheet(day, rows, user):
    """rows = {employee_id: (status, note)}. A blank status leaves that person as it is. Returns rows saved."""
    _require(day <= timezone.localdate(), "You cannot mark attendance for a future date.")
    employed = {e.pk: e for e in sheet_employees(day)}
    existing = {a.employee_id: a for a in Attendance.objects.filter(date=day, employee_id__in=employed)}
    saved = 0
    for employee_id, (status, note) in rows.items():
        employee = employed.get(employee_id)
        if not employee or not status:
            continue
        _require(status in Attendance.Status.values, "Unknown attendance status.")
        current = existing.get(employee_id)
        if current and current.status == Attendance.Status.LEAVE:
            raise ValidationError(f"{employee.full_name} is on approved leave on this day. Cancel the leave first.")
        _require(status != Attendance.Status.LEAVE,
                 f"Leave is recorded through a leave request, not the attendance sheet ({employee.full_name}).")
        Attendance.objects.update_or_create(employee=employee, date=day,
                                            defaults={"status": status, "note": note.strip()[:200], "marked_by": user})
        saved += 1
    return saved


def attendance_summary(start, end):
    """{employee_id: {status: days}} for the period."""
    rows = (Attendance.objects.filter(date__gte=start, date__lte=end)
            .values("employee", "status").order_by().annotate(n=Count("id")))
    summary = {}
    for row in rows:
        summary.setdefault(row["employee"], {})[row["status"]] = row["n"]
    return summary


# ---------- Leave ----------

def leave_allowance(kind):
    """Days per year, or None when the kind is not limited."""
    return getattr(settings, "LEAVE_ALLOWANCE", {}).get(kind)


def leave_balance(employee, year):
    taken = dict(employee.leaves.filter(status=LeaveRequest.Status.APPROVED, start_date__year=year)
                 .values_list("kind").order_by().annotate(total=Sum("days")))
    rows = []
    for kind, label in LeaveRequest.Kind.choices:
        allowance = leave_allowance(kind)
        used = taken.get(kind, 0)
        rows.append({"kind": kind, "label": label, "allowance": allowance, "used": used,
                     "remaining": None if allowance is None else allowance - used})
    return rows


@transaction.atomic
def request_leave(employee, *, kind, start_date, end_date, reason="", user=None):
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    _require(employee.status == Employee.Status.ACTIVE, "Only an active employee can take leave.")
    _require(kind in LeaveRequest.Kind.values, "Choose the kind of leave.")
    _require(end_date >= start_date, "The end date cannot be before the start date.")
    _require((end_date - start_date).days <= 90, "A single request cannot be longer than 90 days.")
    _require(start_date >= employee.join_date, "Leave cannot start before the joining date.")
    days = len(working_days(start_date, end_date))
    _require(days >= 1, "That range has no working days (only the weekly off).")
    clash = employee.leaves.filter(status__in=[LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED],
                                   start_date__lte=end_date, end_date__gte=start_date).exists()
    _require(not clash, "This employee already has leave in those dates.")
    return LeaveRequest.objects.create(employee=employee, kind=kind, start_date=start_date, end_date=end_date,
                                       days=days, reason=reason.strip()[:255], requested_by=user)


@transaction.atomic
def decide_leave(leave, user, approve, note=""):
    leave = LeaveRequest.objects.select_for_update().select_related("employee").get(pk=leave.pk)
    _require(leave.status == LeaveRequest.Status.PENDING, "This request has already been decided.")
    if approve:
        employee = leave.employee
        _require(employee.status == Employee.Status.ACTIVE, "Only an active employee can take leave.")
        allowance = leave_allowance(leave.kind)
        if allowance is not None:
            used = (employee.leaves.filter(status=LeaveRequest.Status.APPROVED, kind=leave.kind,
                                           start_date__year=leave.start_date.year)
                    .aggregate(total=Sum("days"))["total"] or 0)
            if used + leave.days > allowance:
                raise ValidationError(f"Only {max(allowance - used, 0)} day(s) of {leave.get_kind_display().lower()} "
                                      f"leave left this year; this request needs {leave.days}.")
        days = working_days(leave.start_date, leave.end_date)
        clash = Attendance.objects.filter(employee=employee, date__in=days, status__in=MARKED).order_by("date").first()
        if clash:
            raise ValidationError(f"Attendance is already marked '{clash.get_status_display()}' on "
                                  f"{clash.date:%d %b %Y}. Fix the attendance first.")
        for day in days:                                   # an absence on those days is excused by the leave
            Attendance.objects.update_or_create(
                employee=employee, date=day,
                defaults={"status": Attendance.Status.LEAVE, "note": f"Leave {leave.reference}", "marked_by": user})
        leave.status = LeaveRequest.Status.APPROVED
    else:
        leave.status = LeaveRequest.Status.REJECTED
    leave.decided_by = user
    leave.decided_at = timezone.now()
    leave.decision_note = note.strip()[:255]
    leave.save()
    return leave


@transaction.atomic
def cancel_leave(leave):
    leave = LeaveRequest.objects.select_for_update().get(pk=leave.pk)
    if leave.status == LeaveRequest.Status.PENDING:
        leave.status = LeaveRequest.Status.CANCELLED
        leave.save(update_fields=["status"])
    elif leave.status == LeaveRequest.Status.APPROVED:
        _require(leave.start_date > timezone.localdate(), "Leave that has already started cannot be cancelled.")
        _cancel(leave)
    else:
        raise ValidationError("Only a pending or upcoming approved leave can be cancelled.")