from django.db import models
from django.db.models import Q

from society.models import ScopedManager


class Notification(models.Model):
    class Channel(models.TextChoices):
        WHATSAPP = "whatsapp", "WhatsApp"
        EMAIL = "email", "Email"
        SMS = "sms", "SMS"

    class Kind(models.TextChoices):
        REMINDER = "reminder", "Installment reminder"
        OVERDUE = "overdue", "Overdue notice"
        PAYMENT = "payment", "Payment received"
        BOOKING = "booking", "Booking confirmed"
        HOT_LEAD = "hot_lead", "Hot lead alert"
        FOLLOWUP = "followup", "Follow-up reminder"
        VISIT = "visit", "Site visit"
        GENERAL = "general", "General"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    customer = models.ForeignKey("sales.Customer", null=True, blank=True, on_delete=models.SET_NULL, related_name="notifications")
    lead = models.ForeignKey("crm.Lead", null=True, blank=True, on_delete=models.SET_NULL, related_name="notifications")
    channel = models.CharField(max_length=10, choices=Channel.choices)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.GENERAL)
    recipient = models.CharField(max_length=120)
    subject = models.CharField(max_length=150, blank=True)
    body = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(max_length=255, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    dedupe_key = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    objects = ScopedManager("customer__society", "lead__society", allow_empty=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["dedupe_key", "channel"],
                condition=~Q(dedupe_key=""),
                name="unique_notification_per_key_and_channel",
            )
        ]

    def __str__(self):
        return f"{self.get_channel_display()} to {self.recipient} ({self.status})"