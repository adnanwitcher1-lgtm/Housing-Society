from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Sum
from django.utils import timezone

from .uploads import cnic_path, photo_path, validate_customer_file, validate_photo
from society.models import SocietyOwned, ScopedManager

cnic_validator = RegexValidator(r"^\d{5}-\d{7}-\d$", "CNIC format: 33100-1234567-1")
MONEY = [MinValueValidator(0)]


class Customer(SocietyOwned):
    """Module 5: full buyer profile."""

    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=20)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    cnic = models.CharField("CNIC", max_length=15, validators=[cnic_validator], help_text="e.g. 33100-1234567-1")
    cnic_document = models.FileField("CNIC document", upload_to=cnic_path, blank=True, validators=[validate_customer_file])
    photo = models.ImageField("Photograph", upload_to=photo_path, blank=True, validators=[validate_photo])
    father_name = models.CharField("Son / daughter / wife of", max_length=150, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)

    nominee_name = models.CharField(max_length=150, blank=True)
    nominee_cnic = models.CharField(max_length=15, blank=True, validators=[cnic_validator])
    nominee_relation = models.CharField(max_length=60, blank=True)
    nominee_phone = models.CharField(max_length=20, blank=True)
    nominee_cnic_document = models.FileField("Nominee CNIC document", upload_to=cnic_path, blank=True,
                                             validators=[validate_customer_file])
    nominee_photo = models.ImageField("Nominee photograph", upload_to=photo_path, blank=True, validators=[validate_photo])

    emergency_name = models.CharField("Emergency contact name", max_length=150, blank=True)
    emergency_phone = models.CharField("Emergency contact phone", max_length=20, blank=True)

    # Used by the resident portal (Day 3).
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="customer_profile"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["full_name"]
        constraints = [models.UniqueConstraint(fields=["society", "cnic"], name="one_customer_cnic_per_society")]

    def __str__(self):
        return f"{self.full_name} ({self.cnic})"


class Booking(models.Model):
    """Module 4: a plot booked by a customer, with its payment plan (Module 6)."""

    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"

    class PlanType(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        QUARTERLY = "quarterly", "Quarterly"
        HALF_YEARLY = "half_yearly", "Half-yearly"
        CUSTOM = "custom", "Custom (set gap in months)"

    PLAN_INTERVALS = {"monthly": 1, "quarterly": 3, "half_yearly": 6}

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="bookings")
    plot = models.ForeignKey("society.Plot", on_delete=models.PROTECT, related_name="bookings")
    booking_date = models.DateField(default=timezone.localdate)
    total_price = models.BigIntegerField(validators=MONEY, help_text="Price in PKR (filled from the plot)")
    discount = models.BigIntegerField(default=0, validators=MONEY)
    booking_amount = models.BigIntegerField("Booking amount (token)", default=0, validators=MONEY)
    down_payment = models.BigIntegerField(default=0, validators=MONEY, help_text="Paid at confirmation, in addition to the booking amount")

    plan_type = models.CharField(max_length=12, choices=PlanType.choices, default=PlanType.MONTHLY)
    interval_months = models.PositiveSmallIntegerField("Gap between installments (months)", default=1)
    num_installments = models.PositiveSmallIntegerField(default=12)
    first_due_date = models.DateField()

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CONFIRMED)
    booked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings_made")
    notes = models.TextField(blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    note_number = models.CharField(
        "Currency note number (CODE #)", max_length=20, blank=True,
        help_text="Serial number of the currency note attached to this file, e.g. CLN5652212")
    objects = ScopedManager("plot__block__phase__society")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} - {self.plot.plot_number} / {self.customer.full_name}"

    @property
    def reference(self) -> str:
        return f"BK-{self.pk:04d}" if self.pk else "BK-NEW"

    @property
    def net_price(self) -> int:
        return self.total_price - self.discount

    @property
    def initial_paid(self) -> int:
        return self.booking_amount + self.down_payment

    @property
    def financed_amount(self) -> int:
        """Amount that goes into installments."""
        return self.net_price - self.initial_paid

    @property
    def installments_paid(self) -> int:
        return self.installments.aggregate(t=Sum("paid_amount"))["t"] or 0

    @property
    def total_paid(self) -> int:
        return self.initial_paid + self.installments_paid

    @property
    def balance(self) -> int:
        return self.net_price - self.total_paid

    @property
    def paid_percent(self) -> int:
        if not self.net_price:
            return 0
        return min(100, round(self.total_paid * 100 / self.net_price))


class Installment(models.Model):
    """Module 6: one due date in a booking's payment plan."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="installments")
    number = models.PositiveSmallIntegerField()
    due_date = models.DateField()
    amount = models.BigIntegerField()
    paid_amount = models.BigIntegerField(default=0)
    paid_on = models.DateField(null=True, blank=True)
    late_fee_charged = models.BigIntegerField(default=0, help_text="Late fee actually collected")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)

    objects = ScopedManager("booking__plot__block__phase__society")

    class Meta:
        ordering = ["booking", "number"]
        unique_together = ("booking", "number")

    def __str__(self):
        return f"{self.booking.reference} #{self.number}"

    @property
    def invoice_no(self) -> str:
        return f"INV-{9000 + self.pk}" if self.pk else "-"

    @property
    def is_overdue(self) -> bool:
        return self.status == self.Status.PENDING and self.due_date < timezone.localdate()

    @property
    def late_fee(self) -> int:
        """Flat late fee (settings.LATE_FEE_FLAT) while overdue, less what was already collected;
        the collected amount afterwards."""
        if self.is_overdue:
            return max(getattr(settings, "LATE_FEE_FLAT", 5000) - self.late_fee_charged, 0)
        return self.late_fee_charged

    @property
    def display_status(self) -> str:
        if self.is_overdue:
            return "Overdue"
        return self.get_status_display()

    @property
    def css_class(self) -> str:
        return self.display_status.lower()

    @property
    def remaining(self) -> int:
        """Unpaid part of the installment itself (without late fee)."""
        return max(self.amount - self.paid_amount, 0) if self.status == self.Status.PENDING else 0

    @property
    def is_short(self) -> bool:
        """Partly paid: the customer gave less than the installment."""
        return self.status == self.Status.PENDING and 0 < self.paid_amount < self.amount

    @property
    def amount_due(self) -> int:
        if self.status != self.Status.PENDING:
            return 0
        return self.amount - self.paid_amount + self.late_fee


class Payment(models.Model):
    """Module 7: one collected payment against an installment, with a QR receipt."""

    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        BANK = "bank", "Bank transfer"
        CHEQUE = "cheque", "Cheque"
        ONLINE = "online", "Online (JazzCash / Easypaisa / app)"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending verification"
        VERIFIED = "verified", "Verified"
        REFUNDED = "refunded", "Refunded"

    # Cash and bank transfers are verified on entry; cheques and online payments wait for the accountant.
    INSTANT_METHODS = ("cash", "bank")

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="payments")
    installment = models.ForeignKey(Installment, on_delete=models.PROTECT, related_name="payments")
    amount = models.BigIntegerField(help_text="Total collected, including any late fee")
    late_fee = models.BigIntegerField(default=0)
    method = models.CharField(max_length=10, choices=Method.choices, default=Method.CASH)
    reference = models.CharField("Reference / transaction / cheque no.", max_length=80, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    paid_on = models.DateField(default=timezone.localdate)
    voucher_no = models.CharField(max_length=20, blank=True, editable=False,
                                  help_text="Recovery voucher shared by the installments paid together")
    token = models.CharField(max_length=32, unique=True, editable=False)

    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments_received")
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments_verified")
    verified_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)
    refund_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("booking__plot__block__phase__society")

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.token:
            import uuid

            self.token = uuid.uuid4().hex
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.receipt_no} - {self.amount}"

    @property
    def voucher_label(self) -> str:
        return self.voucher_no or self.receipt_no

    @property
    def receipt_no(self) -> str:
        return f"RC-{1000 + self.pk}" if self.pk else "RC-NEW"