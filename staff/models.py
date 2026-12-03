from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from sales.models import cnic_validator
from society.models import SocietyOwned, ScopedManager


class Department(models.Model):
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Designation(models.Model):
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="designations")
    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["department__name", "name"]
        constraints = [models.UniqueConstraint(fields=["department", "name"], name="one_designation_name_per_department")]

    def __str__(self):
        return f"{self.name} ({self.department.name})"


class Employee(SocietyOwned):
    """Module 14: one member of the society's staff."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        LEFT = "left", "Left"

    full_name = models.CharField(max_length=150)
    cnic = models.CharField("CNIC", max_length=15, unique=True, validators=[cnic_validator])
    phone = models.CharField(max_length=20)
    email = models.EmailField(blank=True)
    address = models.CharField(max_length=200, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    emergency_name = models.CharField("Emergency contact", max_length=100, blank=True)
    emergency_phone = models.CharField("Emergency phone", max_length=20, blank=True)

    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="employees")
    designation = models.ForeignKey(Designation, on_delete=models.PROTECT, related_name="employees")
    join_date = models.DateField()
    leave_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=6, choices=Status.choices, default=Status.ACTIVE)
    basic_salary = models.BigIntegerField(default=0)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="employee_profile")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["full_name"]

    def __str__(self):
        return f"{self.code} {self.full_name}"

    @property
    def code(self) -> str:
        return f"EMP-{self.pk:04d}" if self.pk else "EMP-NEW"

    def clean(self):
        errors = {}
        today = timezone.localdate()
        if self.department_id and self.designation_id and self.designation.department_id != self.department_id:
            errors["designation"] = "This designation belongs to another department."
        if self.join_date and self.join_date > today:
            errors["join_date"] = "The joining date cannot be in the future."
        if self.date_of_birth and self.join_date and self.date_of_birth > self.join_date - timedelta(days=16 * 365):
            errors["date_of_birth"] = "An employee must be at least 16 years old."
        if self.basic_salary is not None and self.basic_salary < 0:
            errors["basic_salary"] = "The salary cannot be negative."
        if self.leave_date and self.join_date and self.leave_date < self.join_date:
            errors["leave_date"] = "The leaving date cannot be before the joining date."
        if errors:
            raise ValidationError(errors)


class Attendance(models.Model):
    class Status(models.TextChoices):
        PRESENT = "present", "Present"
        LATE = "late", "Late"
        HALF_DAY = "half_day", "Half day"
        ABSENT = "absent", "Absent"
        LEAVE = "leave", "On leave"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="attendance")
    date = models.DateField(db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices)
    note = models.CharField(max_length=200, blank=True)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    objects = ScopedManager("employee__society")

    class Meta:
        ordering = ["-date", "employee__full_name"]
        constraints = [models.UniqueConstraint(fields=["employee", "date"], name="one_attendance_per_employee_per_day")]

    def __str__(self):
        return f"{self.employee.full_name} {self.date} {self.status}"


class LeaveRequest(models.Model):
    class Kind(models.TextChoices):
        ANNUAL = "annual", "Annual"
        SICK = "sick", "Sick"
        CASUAL = "casual", "Casual"
        UNPAID = "unpaid", "Unpaid"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leaves")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    days = models.PositiveSmallIntegerField(help_text="Working days in the range")
    reason = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("employee__society")

    class Meta:
        ordering = ["-start_date", "-id"]

    def __str__(self):
        return f"{self.reference} {self.employee.full_name}"

    @property
    def reference(self) -> str:
        return f"LV-{self.pk:04d}" if self.pk else "LV-NEW"


class Payslip(models.Model):
    """Module 14: one employee's salary for one month, built from attendance and leave."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        PAID = "paid", "Paid"

    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        BANK = "bank", "Bank transfer"
        CHEQUE = "cheque", "Cheque"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslips")
    period = models.DateField(help_text="First day of the salary month")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.DRAFT)

    basic_salary = models.BigIntegerField()
    month_days = models.PositiveSmallIntegerField(help_text="Working days in the whole month")
    scheduled_days = models.PositiveSmallIntegerField(help_text="Working days the employee was employed")
    present_days = models.PositiveSmallIntegerField(default=0)
    late_days = models.PositiveSmallIntegerField(default=0)
    half_days = models.PositiveSmallIntegerField(default=0)
    absent_days = models.PositiveSmallIntegerField(default=0)
    paid_leave_days = models.PositiveSmallIntegerField(default=0)
    unpaid_leave_days = models.PositiveSmallIntegerField(default=0)
    unmarked_days = models.PositiveSmallIntegerField(default=0)

    earned = models.BigIntegerField(help_text="Basic salary for the days employed")
    deduction = models.BigIntegerField(default=0, help_text="Absences, half days and unpaid leave")
    allowances = models.BigIntegerField(default=0)
    other_deductions = models.BigIntegerField(default=0)
    adjustment_note = models.CharField(max_length=200, blank=True)
    net_pay = models.BigIntegerField()

    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_on = models.DateField(null=True, blank=True)
    method = models.CharField(max_length=6, choices=Method.choices, blank=True)
    payment_reference = models.CharField(max_length=80, blank=True)
    paid_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("employee__society")

    class Meta:
        ordering = ["-period", "employee__full_name"]
        constraints = [models.UniqueConstraint(fields=["employee", "period"], name="one_payslip_per_employee_per_month")]

    def __str__(self):
        return f"{self.reference} {self.employee.full_name} {self.month_label}"

    @property
    def reference(self) -> str:
        return f"PS-{self.pk:04d}" if self.pk else "PS-NEW"

    @property
    def month_label(self) -> str:
        return self.period.strftime("%B %Y")


class EmployeeRecord(models.Model):
    """Module 14: the performance and activity history of one employee."""

    class Kind(models.TextChoices):
        JOINED = "joined", "Joined"
        REVIEW = "review", "Performance review"
        AWARD = "award", "Award"
        WARNING = "warning", "Warning"
        PROMOTION = "promotion", "Promotion / transfer"
        SALARY = "salary", "Salary change"
        LEFT = "left", "Left"
        NOTE = "note", "Note"

    MANUAL_KINDS = ("review", "award", "warning", "note")

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="records")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    date = models.DateField(default=timezone.localdate)
    title = models.CharField(max_length=120)
    details = models.CharField(max_length=500, blank=True)
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    period_label = models.CharField("Review period", max_length=40, blank=True)
    auto = models.BooleanField(default=False, help_text="Created by an action (joining, salary change, ...)")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("employee__society")

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__isnull=True) | models.Q(rating__gte=1, rating__lte=5),
                name="employee_record_rating_1_to_5",
            ),
        ]

    def __str__(self):
        return f"{self.employee.full_name}: {self.get_kind_display()} {self.date}"