"""Business rules for the CRM (Layer 2)."""
import logging

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .models import FollowUp, Lead, LeadActivity, SiteVisit, phone_key
from . import scoring


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def _rescore(lead):
    try:
        scoring.rescore(lead)
    except Exception:
        logging.getLogger(__name__).exception("Lead scoring failed")


def log(lead, user, kind, text, outcome="", response=""):
    activity = LeadActivity.objects.create(lead=lead, user=user, kind=kind, text=text[:400],
                                           outcome=outcome, response=response)
    if kind not in (LeadActivity.Kind.SYSTEM, LeadActivity.Kind.ASSIGN):
        _rescore(lead)
    return activity


def sales_team():
    return get_user_model().objects.filter(is_active=True, role="sales_executive").order_by("first_name", "username")


def find_duplicate(phone, exclude_pk=None):
    key = phone_key(phone)
    if len(key) < 7:
        return None
    qs = Lead.objects.filter(phone_key=key)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.order_by("-created_at").first()


def next_in_rotation():
    """Round-robin: the sales executive who was given a lead the longest time ago (never = first)."""
    team = list(sales_team().annotate(last=Max("leads__assigned_at")))
    if not team:
        return None
    team.sort(key=lambda m: (m.last is not None, m.last or timezone.now(), m.pk))
    return team[0]


def create_lead(user, *, assign_to=None, **fields):
    """Create a lead. Refuses a second lead with the same phone number (duplicate detection)."""
    duplicate = find_duplicate(fields.get("phone", ""))
    if duplicate:
        # written outside the transaction so the note survives the refusal
        log(duplicate, user, LeadActivity.Kind.SYSTEM,
            f"Repeat enquiry from {fields.get('name', 'the same person')} via {dict(Lead.Source.choices).get(fields.get('source'), 'another source')}.")
        raise DuplicateLead(duplicate)
    with transaction.atomic():
        lead = Lead.objects.create(created_by=user, **fields)
        log(lead, user, LeadActivity.Kind.SYSTEM, f"Lead created from {lead.get_source_display()}.")
        owner = assign_to or next_in_rotation()
        if owner:
            assign_lead(lead, owner, user, automatic=assign_to is None)
    _rescore(lead)
    return lead


class DuplicateLead(ValidationError):
    def __init__(self, lead):
        self.lead = lead
        super().__init__(f"A lead with this phone number already exists: {lead.reference} ({lead.name}).")


def assign_lead(lead, to_user, by_user, automatic=False):
    old = lead.assigned_to
    if old == to_user and lead.assigned_at:
        return False
    lead.assigned_to = to_user
    lead.assigned_at = timezone.now()
    lead.save(update_fields=["assigned_to", "assigned_at", "updated_at"])
    who = (to_user.get_full_name() or to_user.username) if to_user else "nobody"
    prefix = "Auto-assigned (round-robin) to" if automatic else "Assigned to"
    log(lead, by_user, LeadActivity.Kind.ASSIGN, f"{prefix} {who}.")
    return True


def change_status(lead, user, status, lost_reason="", can_reopen=False):
    _require(status in Lead.Status.values, "Unknown status.")
    _require(status != lead.status, "The lead is already in this stage.")
    _require(lead.is_open or can_reopen, "This lead is closed. Only a manager can reopen it.")
    if status == Lead.Status.LOST:
        _require(lost_reason.strip(), "Please enter why the lead was lost.")
    old = lead.get_status_display()
    lead.status = status
    lead.lost_reason = lost_reason.strip()[:200] if status == Lead.Status.LOST else ""
    lead.save(update_fields=["status", "lost_reason", "updated_at"])
    text = f"Status: {old} -> {lead.get_status_display()}"
    if lead.lost_reason:
        text += f" ({lead.lost_reason})"
    log(lead, user, LeadActivity.Kind.STATUS, text)


def set_temperature(lead, user, temperature):
    """Set by hand (locks it), or pass 'auto' to hand control back to the AI score."""
    if temperature == "auto":
        lead.temperature_locked = False
        lead.save(update_fields=["temperature_locked"])
        log(lead, user, LeadActivity.Kind.SYSTEM, "Temperature set back to automatic scoring.")
        _rescore(lead)
        return
    _require(temperature in Lead.Temperature.values, "Unknown temperature.")
    changed = temperature != lead.temperature
    lead.temperature = temperature
    lead.temperature_locked = True
    lead.save(update_fields=["temperature", "temperature_locked", "updated_at"])
    if changed:
        log(lead, user, LeadActivity.Kind.SYSTEM, f"Marked {lead.get_temperature_display()} by hand.")


def add_note(lead, user, text, call=False, outcome="", response=""):
    text = text.strip()
    if call:
        _require(outcome in LeadActivity.Outcome.values, "Choose how the call went.")
        if outcome == LeadActivity.Outcome.CONNECTED:
            _require(response in ("", *LeadActivity.Response.values), "Unknown customer response.")
        else:
            response = ""
        text = text or f"Call: {LeadActivity.Outcome(outcome).label}"
        log(lead, user, LeadActivity.Kind.CALL, text, outcome=outcome, response=response)
        if outcome == LeadActivity.Outcome.CONNECTED and lead.status == Lead.Status.NEW:
            lead.status = Lead.Status.CONTACTED
            lead.save(update_fields=["status", "updated_at"])
            log(lead, user, LeadActivity.Kind.STATUS, "Status: New -> Contacted")
            return
    else:
        _require(text, "Write something first.")
        log(lead, user, LeadActivity.Kind.NOTE, text)
    lead.save(update_fields=["updated_at"])


def add_followup(lead, user, due_at, note=""):
    _require(lead.is_open, "This lead is closed.")
    fu = FollowUp.objects.create(lead=lead, due_at=due_at, note=note.strip(), assigned_to=lead.assigned_to or user, created_by=user)
    log(lead, user, LeadActivity.Kind.FOLLOWUP, f"Follow-up set for {timezone.localtime(due_at):%d %b %Y, %H:%M}. {note.strip()}")
    return fu


def complete_followup(followup, user):
    _require(not followup.done, "Already done.")
    followup.done = True
    followup.done_at = timezone.now()
    followup.save(update_fields=["done", "done_at"])
    log(followup.lead, user, LeadActivity.Kind.FOLLOWUP, "Follow-up completed.")


def _confirm_visit(visit):
    """A messaging problem must never stop a site visit from being booked."""
    try:
        from . import reminders

        with transaction.atomic():
            reminders.visit_confirmation(visit)
    except Exception:
        logging.getLogger(__name__).exception("Could not queue the site visit confirmation")


def schedule_visit(lead, user, scheduled_at, plot=None):
    _require(lead.is_open, "This lead is closed.")
    visit = SiteVisit.objects.create(lead=lead, plot=plot, scheduled_at=scheduled_at, created_by=user)
    where = f" (plot {plot.plot_number})" if plot else ""
    log(lead, user, LeadActivity.Kind.VISIT, f"Site visit scheduled for {timezone.localtime(scheduled_at):%d %b %Y, %H:%M}{where}.")
    if lead.status in (Lead.Status.NEW, Lead.Status.CONTACTED):
        lead.status = Lead.Status.SITE_VISIT
        lead.save(update_fields=["status", "updated_at"])
        log(lead, user, LeadActivity.Kind.STATUS, "Status moved to Site visit.")
    _confirm_visit(visit)
    return visit


def update_visit(visit, user, status, feedback=""):
    _require(visit.status == SiteVisit.Status.SCHEDULED, "This visit is already closed.")
    _require(status in (SiteVisit.Status.DONE, SiteVisit.Status.NO_SHOW, SiteVisit.Status.CANCELLED), "Unknown visit result.")
    visit.status = status
    visit.feedback = feedback.strip()[:300]
    visit.save(update_fields=["status", "feedback"])
    log(visit.lead, user, LeadActivity.Kind.VISIT, f"Site visit {visit.get_status_display().lower()}. {visit.feedback}")