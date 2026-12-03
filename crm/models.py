from django.conf import settings
from django.db import models
from django.utils import timezone
from society.models import SocietyOwned, ScopedManager


def phone_digits(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def phone_key(value: str) -> str:
    """Last 10 digits: 0300-1234567, +92 300 1234567 and 923001234567 all give the same key."""
    return phone_digits(value)[-10:]


class Lead(SocietyOwned):
    """Layer 2: a sales enquiry before it becomes a customer."""

    class Source(models.TextChoices):
        FACEBOOK = "facebook", "Facebook"
        INSTAGRAM = "instagram", "Instagram"
        WHATSAPP = "whatsapp", "WhatsApp"
        WALK_IN = "walk_in", "Walk-in"
        WEBSITE = "website", "Website"
        REFERRAL = "referral", "Referral"
        MANUAL = "manual", "Manual entry"

    class Status(models.TextChoices):
        NEW = "new", "New"
        CONTACTED = "contacted", "Contacted"
        SITE_VISIT = "site_visit", "Site visit"
        NEGOTIATION = "negotiation", "Negotiation"
        WON = "won", "Won"
        LOST = "lost", "Lost"

    class Temperature(models.TextChoices):
        HOT = "hot", "Hot"
        WARM = "warm", "Warm"
        COLD = "cold", "Cold"

    OPEN_STATUSES = ["new", "contacted", "site_visit", "negotiation"]
    PIPELINE = ["new", "contacted", "site_visit", "negotiation", "won"]

    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=20)
    phone_key = models.CharField(max_length=10, db_index=True, editable=False)
    email = models.EmailField(blank=True)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.MANUAL)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    temperature = models.CharField(max_length=5, choices=Temperature.choices, default=Temperature.WARM)
    wa_handover = models.BooleanField("WhatsApp handled by a person", default=False,
                                      help_text="When on, the AI assistant stays silent on WhatsApp")
    wa_unread = models.PositiveSmallIntegerField(default=0)
    wa_last_message_at = models.DateTimeField(null=True, blank=True, db_index=True)
    temperature_locked = models.BooleanField(default=False, help_text="Set by hand; automatic scoring will not change it")
    score = models.PositiveSmallIntegerField(default=0)
    score_reasons = models.TextField(blank=True, editable=False)
    scored_at = models.DateTimeField(null=True, blank=True, editable=False)
    ai_intent = models.CharField(max_length=6, blank=True, editable=False)

    interested_plot = models.ForeignKey("society.Plot", null=True, blank=True, on_delete=models.SET_NULL, related_name="leads")
    interested_size = models.CharField("Interested size", max_length=60, blank=True, help_text="e.g. 5 Marla or 1 Kanal")
    budget = models.BigIntegerField(null=True, blank=True, help_text="Budget in PKR")
    notes = models.TextField(blank=True)
    external_id = models.CharField(max_length=60, blank=True, db_index=True, editable=False)
    lost_reason = models.CharField(max_length=200, blank=True)

    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="leads")
    assigned_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    customer = models.ForeignKey("sales.Customer", null=True, blank=True, on_delete=models.SET_NULL, related_name="leads")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} - {self.name}"

    def save(self, *args, **kwargs):
        self.phone_key = phone_key(self.phone)
        super().save(*args, **kwargs)

    @property
    def reference(self) -> str:
        return f"LD-{1000 + self.pk}" if self.pk else "LD-NEW"

    @property
    def is_open(self) -> bool:
        return self.status in self.OPEN_STATUSES

    @property
    def stage_number(self) -> int:
        return self.PIPELINE.index(self.status) + 1 if self.status in self.PIPELINE else 0


class LeadActivity(models.Model):
    """One line in the lead's history (notes, calls, status changes, assignments)."""

    class Kind(models.TextChoices):
        NOTE = "note", "Note"
        CALL = "call", "Call"
        STATUS = "status", "Status"
        ASSIGN = "assign", "Assignment"
        FOLLOWUP = "followup", "Follow-up"
        VISIT = "visit", "Site visit"
        SYSTEM = "system", "System"

    class Outcome(models.TextChoices):
        CONNECTED = "connected", "Connected"
        NO_ANSWER = "no_answer", "No answer"
        BUSY = "busy", "Busy / switched off"
        WRONG_NUMBER = "wrong_number", "Wrong number"

    class Response(models.TextChoices):
        INTERESTED = "interested", "Interested"
        CALL_BACK = "call_back", "Asked to call back"
        NOT_INTERESTED = "not_interested", "Not interested"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="activities")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.NOTE)
    text = models.CharField(max_length=400)
    outcome = models.CharField(max_length=12, choices=Outcome.choices, blank=True)
    response = models.CharField(max_length=14, choices=Response.choices, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("lead__society")

    class Meta:
        ordering = ["-created_at", "-pk"]

    @property
    def author_name(self) -> str:
        if not self.user:
            return "System"
        return self.user.get_full_name() or self.user.username


class FollowUp(models.Model):
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="followups")
    due_at = models.DateTimeField()
    note = models.CharField(max_length=200, blank=True)
    done = models.BooleanField(default=False)
    done_at = models.DateTimeField(null=True, blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="followups")
    escalated_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    objects = ScopedManager("lead__society")

    class Meta:
        ordering = ["done", "due_at"]

    @property
    def is_overdue(self) -> bool:
        return not self.done and self.due_at < timezone.now()


class SiteVisit(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        DONE = "done", "Done"
        NO_SHOW = "no_show", "No-show"
        CANCELLED = "cancelled", "Cancelled"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="visits")
    plot = models.ForeignKey("society.Plot", null=True, blank=True, on_delete=models.SET_NULL, related_name="site_visits")
    scheduled_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED)
    feedback = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    objects = ScopedManager("lead__society")

    class Meta:
        ordering = ["-scheduled_at"]