"""Performance and activity records of employees (Module 14)."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.utils import timezone

from .models import Employee, EmployeeRecord

Kind = EmployeeRecord.Kind


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def _add(employee, kind, title, *, details="", rating=None, period_label="", day=None, user=None, auto=False):
    return EmployeeRecord.objects.create(
        employee=employee, kind=kind, date=day or timezone.localdate(), title=title[:120],
        details=details.strip()[:500], rating=rating, period_label=period_label.strip()[:40],
        created_by=user, auto=auto)


def onboard(employee, user=None):
    """The 'Joined' record of a new employee (created once)."""
    if employee.records.filter(kind=Kind.JOINED).exists():
        return None
    return _add(employee, Kind.JOINED, "Joined the society", day=employee.join_date, user=user, auto=True,
                details=f"{employee.designation.name}, {employee.department.name}. "
                        f"Basic salary PKR {employee.basic_salary:,}.")


def add_record(employee, user, *, kind, title, details="", rating=None, period_label="", day=None):
    """A review, award, warning or note written by hand."""
    _require(kind in EmployeeRecord.MANUAL_KINDS, "Choose a record type.")
    title = (title or "").strip()
    _require(title, "Enter a title.")
    today = timezone.localdate()
    day = day or today
    _require(day <= today, "The date cannot be in the future.")
    _require(day >= employee.join_date, "The date cannot be before the joining date.")
    if kind == Kind.REVIEW:
        _require(rating is not None and 1 <= rating <= 5, "A review needs a rating from 1 to 5.")
    else:
        _require(rating is None, "Only a performance review has a rating.")
    return _add(employee, kind, title, details=details, rating=rating, period_label=period_label, day=day, user=user)


@transaction.atomic
def change_salary(employee, user, new_salary, effective, reason):
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    _require(employee.status == Employee.Status.ACTIVE, "Only an active employee's salary can be changed.")
    _require(new_salary > 0, "The new salary must be more than zero.")
    _require(new_salary != employee.basic_salary, "That is already the current salary.")
    _require(employee.join_date <= effective <= timezone.localdate(),
             "The effective date must be between the joining date and today.")
    _require((reason or "").strip(), "Give a reason for the change.")
    old = employee.basic_salary
    employee.basic_salary = new_salary
    employee.save(update_fields=["basic_salary"])
    word = "increased" if new_salary > old else "decreased"
    return _add(employee, Kind.SALARY, f"Salary {word}", day=effective, user=user, auto=True,
                details=f"PKR {old:,} to PKR {new_salary:,} from {effective:%d %b %Y}. {reason.strip()}")


@transaction.atomic
def change_designation(employee, user, designation, reason=""):
    employee = Employee.objects.select_for_update().select_related("designation", "department").get(pk=employee.pk)
    _require(employee.status == Employee.Status.ACTIVE, "Only an active employee can be promoted or transferred.")
    _require(designation.is_active, "That designation is not active.")
    _require(designation.pk != employee.designation_id, "The employee already has that designation.")
    old_designation, old_department = employee.designation, employee.department
    employee.designation = designation
    employee.department = designation.department
    employee.save(update_fields=["designation", "department"])
    return _add(employee, Kind.PROMOTION, "Promotion / transfer", user=user, auto=True,
                details=f"{old_designation.name} ({old_department.name}) to {designation.name} "
                        f"({designation.department.name}). {reason.strip()}")


def log_form_changes(employee, old_salary, old_designation, user):
    """Editing the employee form must not be a way around the history."""
    if employee.basic_salary != old_salary:
        _add(employee, Kind.SALARY, "Salary changed (employee form)", user=user, auto=True,
             details=f"PKR {old_salary:,} to PKR {employee.basic_salary:,}.")
    if employee.designation_id != old_designation.pk:
        _add(employee, Kind.PROMOTION, "Designation changed (employee form)", user=user, auto=True,
             details=f"{old_designation.name} to {employee.designation.name}.")


def summary(employee):
    totals = employee.records.aggregate(
        avg=Avg("rating"), reviews=Count("id", filter=Q(kind=Kind.REVIEW)),
        awards=Count("id", filter=Q(kind=Kind.AWARD)), warnings=Count("id", filter=Q(kind=Kind.WARNING)))
    return {"avg_rating": round(totals["avg"], 1) if totals["avg"] is not None else None,
            "reviews": totals["reviews"], "awards": totals["awards"], "warnings": totals["warnings"]}