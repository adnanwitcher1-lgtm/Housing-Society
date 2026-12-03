import uuid
from django.core.exceptions import ValidationError
from sales.uploads import society_path, validate_society_file
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from society.models import SocietyOwned, ScopedManager


class IssuedDocument(models.Model):
    """Module 15: a letter, agreement or certificate issued by the society, verifiable through a QR code."""

    class Type(models.TextChoices):
        ALLOTMENT = "allotment", "Allotment letter"
        AGREEMENT = "agreement", "Sale agreement"
        NOC = "noc", "No Objection Certificate"

    class Status(models.TextChoices):
        VALID = "valid", "Valid"
        REVOKED = "revoked", "Revoked"

    PREFIX = {"allotment": "ALT", "agreement": "AGR", "noc": "NOC"}
    SINGLE = ("allotment", "agreement")          # only one valid copy of these per booking

    booking = models.ForeignKey("sales.Booking", on_delete=models.PROTECT, related_name="issued_documents")
    doc_type = models.CharField(max_length=10, choices=Type.choices)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.VALID)
    purpose = models.CharField(max_length=120, blank=True)
    holder_name = models.CharField(max_length=150)
    plot_label = models.CharField(max_length=150)
    valid_until = models.DateField(null=True, blank=True)
    token = models.CharField(max_length=32, unique=True, editable=False)

    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    issued_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    revoke_reason = models.CharField(max_length=255, blank=True)

    objects = ScopedManager("booking__plot__block__phase__society")

    class Meta:
        ordering = ["-issued_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "doc_type"],
                condition=Q(status="valid", doc_type__in=["allotment", "agreement"]),
                name="one_valid_allotment_or_agreement_per_booking",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = uuid.uuid4().hex
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.number} {self.get_doc_type_display()}"

    @property
    def number(self) -> str:
        return f"{self.PREFIX[self.doc_type]}-{self.pk:04d}" if self.pk else f"{self.PREFIX[self.doc_type]}-NEW"

    @property
    def state(self) -> str:
        if self.status == self.Status.REVOKED:
            return "revoked"
        if self.valid_until and self.valid_until < timezone.localdate():
            return "expired"
        return "valid"


class SocietyDocument(SocietyOwned):
    """Module 15: the society's own legal paperwork (registration, approvals, layout plan, ...)."""

    class Category(models.TextChoices):
        REGISTRATION = "registration", "Society registration"
        AUTHORITY = "authority", "Authority approval / NOC"
        LAYOUT = "layout", "Layout plan / map"
        LEGAL = "legal", "Legal / court"
        TAX = "tax", "Tax / bank"
        OTHER = "other", "Other"

    title = models.CharField(max_length=150)
    category = models.CharField(max_length=14, choices=Category.choices)
    file = models.FileField(upload_to=society_path, validators=[validate_society_file])
    original_name = models.CharField(max_length=150, blank=True, editable=False)
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return self.title

    def clean(self):
        if self.issued_on and self.expires_on and self.expires_on < self.issued_on:
            raise ValidationError({"expires_on": "The expiry date cannot be before the issue date."})

    @property
    def days_left(self):
        return None if self.expires_on is None else (self.expires_on - timezone.localdate()).days

    @property
    def expiry_state(self) -> str:
        days = self.days_left
        if days is None:
            return "none"
        if days < 0:
            return "expired"
        if days <= getattr(settings, "DOCUMENT_EXPIRY_WARNING_DAYS", 60):
            return "expiring"
        return "ok"