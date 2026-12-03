from django.conf import settings
from django.db import models
from django.utils import timezone

from sales.models import cnic_validator
from society.models import SocietyOwned, ScopedManager


class Complaint(models.Model):
    """Modules 10 & 11: resident complaints / maintenance tickets."""

    class Category(models.TextChoices):
        WATER = "water", "Water Supply"
        ELECTRICITY = "electricity", "Electricity"
        STREET_LIGHTS = "street_lights", "Street Lights"
        ROADS = "roads", "Roads & Drainage"
        CLEANING = "cleaning", "Cleaning & Waste"
        SECURITY = "security", "Security"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        IN_PROGRESS = "in_progress", "In-Progress"
        RESOLVED = "resolved", "Resolved"

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    customer = models.ForeignKey("sales.Customer", on_delete=models.CASCADE, related_name="complaints")
    plot = models.ForeignKey("society.Plot", null=True, blank=True, on_delete=models.SET_NULL, related_name="complaints")
    category = models.CharField(max_length=15, choices=Category.choices, default=Category.OTHER)
    description = models.TextField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.MEDIUM)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_complaints")
    remarks = models.TextField("Resolution remarks", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    objects = ScopedManager("customer__society")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.ticket_no} - {self.get_category_display()}"

    @property
    def ticket_no(self) -> str:
        return f"CMP-{300 + self.pk}" if self.pk else "CMP-NEW"


class ComplaintUpdate(models.Model):
    """One line of a ticket's history (Module 11: complaint history)."""

    complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, related_name="updates")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("complaint__customer__society")

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.complaint.ticket_no}: {self.note}"

    @property
    def author_name(self) -> str:
        if not self.user:
            return "System"
        return self.user.get_full_name() or self.user.username


class GatePass(models.Model):
    """Module 12: visitor pre-approved by a resident; the guard logs entry/exit."""

    class Status(models.TextChoices):
        EXPECTED = "expected", "Expected"
        INSIDE = "inside", "Inside"
        EXITED = "exited", "Exited"
        CANCELLED = "cancelled", "Cancelled"

    customer = models.ForeignKey("sales.Customer", on_delete=models.CASCADE, related_name="gate_passes")
    guest_name = models.CharField(max_length=150)
    vehicle_no = models.CharField(max_length=20, blank=True)
    visit_date = models.DateField(default=timezone.localdate)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.EXPECTED)
    entered_at = models.DateTimeField(null=True, blank=True)
    exited_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("customer__society")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.guest_name} -> {self.customer.full_name}"


class Visitor(SocietyOwned):
    """Module 12: walk-in visitor registered by the security guard."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for approval"
        APPROVED = "approved", "Approved"
        DENIED = "denied", "Denied"
        INSIDE = "inside", "Inside"
        EXITED = "exited", "Exited"

    visitor_name = models.CharField(max_length=150)
    cnic = models.CharField("CNIC", max_length=15, blank=True, validators=[cnic_validator], help_text="e.g. 33100-1234567-1")
    phone = models.CharField(max_length=20, blank=True)
    vehicle_no = models.CharField("Vehicle number", max_length=20, blank=True)
    purpose = models.CharField(max_length=200)
    host = models.ForeignKey("sales.Customer", null=True, blank=True, on_delete=models.SET_NULL, related_name="visitors",
                             help_text="Resident being visited (leave empty for office / delivery visits)")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING)
    entered_at = models.DateTimeField(null=True, blank=True)
    exited_at = models.DateTimeField(null=True, blank=True)
    logged_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="visitors_logged")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.visitor_name} ({self.get_status_display()})"


class PropertyTransfer(models.Model):
    """Module 8: ownership change of a booked plot, in 5 stages."""

    class Stage(models.TextChoices):
        REQUESTED = "requested", "Transfer requested"
        DUES_CLEARED = "dues_cleared", "Dues cleared"
        FEE_PAID = "fee_paid", "Fee paid"
        APPROVED = "approved", "Approved"
        COMPLETED = "completed", "Completed"
        REJECTED = "rejected", "Rejected"

    STAGE_ORDER = ["requested", "dues_cleared", "fee_paid", "approved", "completed"]

    class FeeMethod(models.TextChoices):
        CASH = "cash", "Cash"
        BANK = "bank", "Bank transfer"
        CHEQUE = "cheque", "Cheque"

    booking = models.ForeignKey("sales.Booking", on_delete=models.PROTECT, related_name="transfers")
    from_customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, related_name="transfers_out")
    to_customer = models.ForeignKey("sales.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="transfers_in")

    new_owner_name = models.CharField(max_length=150)
    new_owner_cnic = models.CharField("New owner CNIC", max_length=15, validators=[cnic_validator])
    new_owner_phone = models.CharField(max_length=20)
    new_owner_address = models.TextField(blank=True)
    reason = models.CharField(max_length=200, blank=True)

    status = models.CharField(max_length=14, choices=Stage.choices, default=Stage.REQUESTED)
    fee_amount = models.BigIntegerField(default=0)
    fee_method = models.CharField(max_length=10, choices=FeeMethod.choices, blank=True)
    fee_reference = models.CharField(max_length=80, blank=True)
    fee_paid_on = models.DateField(null=True, blank=True)

    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="transfers_requested")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="transfers_approved")
    created_at = models.DateTimeField(auto_now_add=True)
    dues_cleared_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    reject_reason = models.CharField(max_length=255, blank=True)

    objects = ScopedManager("booking__plot__block__phase__society")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} - {self.booking.plot.plot_number}"

    @property
    def reference(self) -> str:
        return f"TRF-{self.pk:04d}" if self.pk else "TRF-NEW"

    @property
    def letter_no(self) -> str:
        return f"TL-{self.pk:04d}" if self.pk else "TL-NEW"

    @property
    def stage_number(self) -> int:
        """1..5 for the live stages, 0 when rejected."""
        if self.status in self.STAGE_ORDER:
            return self.STAGE_ORDER.index(self.status) + 1
        return 0

    @property
    def is_open(self) -> bool:
        return self.status not in (self.Stage.COMPLETED, self.Stage.REJECTED)


class PossessionRequest(models.Model):
    """Module 9: handing a fully paid plot over to its owner, in 6 stages."""

    class Stage(models.TextChoices):
        REQUESTED = "requested", "Possession requested"
        DUES_CLEARED = "dues_cleared", "Dues cleared"
        INSPECTED = "inspected", "Site inspected"
        CHARGES_PAID = "charges_paid", "Charges paid"
        APPROVED = "approved", "Approved"
        HANDED_OVER = "handed_over", "Handed over"
        REJECTED = "rejected", "Rejected"

    STAGE_ORDER = ["requested", "dues_cleared", "inspected", "charges_paid", "approved", "handed_over"]

    class ChargeMethod(models.TextChoices):
        CASH = "cash", "Cash"
        BANK = "bank", "Bank transfer"
        CHEQUE = "cheque", "Cheque"

    booking = models.ForeignKey("sales.Booking", on_delete=models.PROTECT, related_name="possession_requests")
    status = models.CharField(max_length=14, choices=Stage.choices, default=Stage.REQUESTED)

    charges_amount = models.BigIntegerField(default=0)
    charges_method = models.CharField(max_length=10, choices=ChargeMethod.choices, blank=True)
    charges_reference = models.CharField(max_length=80, blank=True)
    charges_paid_on = models.DateField(null=True, blank=True)

    inspected_on = models.DateField(null=True, blank=True)
    inspected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    inspection_remarks = models.CharField(max_length=320, blank=True)

    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="possessions_requested")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="possessions_approved")
    handed_over_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    possession_date = models.DateField(null=True, blank=True)
    received_by_name = models.CharField(max_length=150, blank=True)
    received_by_cnic = models.CharField("Receiver CNIC", max_length=15, blank=True, validators=[cnic_validator])
    handover_notes = models.CharField(max_length=300, blank=True)
    reject_reason = models.CharField(max_length=255, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    dues_cleared_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    handed_over_at = models.DateTimeField(null=True, blank=True)

    objects = ScopedManager("booking__plot__block__phase__society")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} - {self.booking.plot.plot_number}"

    @property
    def reference(self) -> str:
        return f"PSN-{self.pk:04d}" if self.pk else "PSN-NEW"

    @property
    def letter_no(self) -> str:
        return f"PL-{self.pk:04d}" if self.pk else "PL-NEW"

    @property
    def stage_number(self) -> int:
        """1..6 for the live stages, 0 when rejected."""
        if self.status in self.STAGE_ORDER:
            return self.STAGE_ORDER.index(self.status) + 1
        return 0

    @property
    def is_open(self) -> bool:
        return self.status not in (self.Stage.HANDED_OVER, self.Stage.REJECTED)


class MaintenanceBill(models.Model):
    """Module 10: one monthly maintenance bill for one plot."""

    class Status(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PAID = "paid", "Paid"
        WAIVED = "waived", "Waived"

    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        BANK = "bank", "Bank transfer"
        CHEQUE = "cheque", "Cheque"
        ONLINE = "online", "Online"

    plot = models.ForeignKey("society.Plot", on_delete=models.PROTECT, related_name="maintenance_bills")
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, related_name="maintenance_bills")
    period = models.DateField(help_text="First day of the billed month")
    amount = models.BigIntegerField()
    due_date = models.DateField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.UNPAID)
    paid_on = models.DateField(null=True, blank=True)
    method = models.CharField(max_length=10, choices=Method.choices, blank=True)
    payment_reference = models.CharField(max_length=80, blank=True)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    waive_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("plot__block__phase__society")

    class Meta:
        ordering = ["-period", "plot__plot_number"]
        constraints = [models.UniqueConstraint(fields=["plot", "period"], name="one_maintenance_bill_per_plot_per_month")]

    def __str__(self):
        return f"{self.reference} - {self.plot.plot_number} ({self.month_label})"

    @property
    def reference(self) -> str:
        return f"MB-{self.pk:05d}" if self.pk else "MB-NEW"

    @property
    def month_label(self) -> str:
        return self.period.strftime("%B %Y")

    @property
    def is_overdue(self) -> bool:
        return self.status == self.Status.UNPAID and self.due_date < timezone.localdate()

    @property
    def days_overdue(self) -> int:
        return (timezone.localdate() - self.due_date).days if self.is_overdue else 0


class MaintenanceExpense(SocietyOwned):
    """Module 10: what the society spends on utilities and upkeep."""

    class Category(models.TextChoices):
        ELECTRICITY = "electricity", "Electricity"
        WATER = "water", "Water supply"
        SEWERAGE = "sewerage", "Sewerage"
        STREET_LIGHTS = "street_lights", "Street lights"
        PARKS = "parks", "Parks & gardens"
        GARBAGE = "garbage", "Garbage collection"
        REPAIRS = "repairs", "Repairs"
        OTHER = "other", "Other"

    category = models.CharField(max_length=15, choices=Category.choices)
    description = models.CharField(max_length=200)
    amount = models.BigIntegerField()
    spent_on = models.DateField(default=timezone.localdate)
    vendor = models.CharField(max_length=120, blank=True)
    reference = models.CharField("Invoice / reference", max_length=60, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-spent_on", "-id"]

    def __str__(self):
        return f"{self.get_category_display()}: {self.description}"