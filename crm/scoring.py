import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import Lead, LeadActivity, SiteVisit

log = logging.getLogger(__name__)

BASE_SCORE = 30
STATUS_POINTS = {"new": 0, "contacted": 5, "site_visit": 20, "negotiation": 35}
SOURCE_POINTS = {"walk_in": 8, "referral": 5}
AI_POINTS = {"high": 20, "medium": 8, "low": -12}
UNREACHED = [LeadActivity.Outcome.NO_ANSWER, LeadActivity.Outcome.BUSY, LeadActivity.Outcome.WRONG_NUMBER]
RECENT = timedelta(days=14)
TOUCH_KINDS = [LeadActivity.Kind.NOTE, LeadActivity.Kind.CALL, LeadActivity.Kind.VISIT, LeadActivity.Kind.FOLLOWUP]


def temperature_for(score):
    if score >= settings.LEAD_HOT_SCORE:
        return Lead.Temperature.HOT
    if score >= settings.LEAD_WARM_SCORE:
        return Lead.Temperature.WARM
    return Lead.Temperature.COLD


def calculate(lead, now=None):
    """Return (score 0-100, list of human-readable reasons)."""
    now = now or timezone.now()
    score = BASE_SCORE
    reasons = []

    def add(points, why):
        nonlocal score
        score += points
        reasons.append(f"{points:+d}  {why}")

    if STATUS_POINTS.get(lead.status):
        add(STATUS_POINTS[lead.status], f"Stage: {lead.get_status_display()}")
    if lead.budget:
        add(8, "Shared a budget")
    if lead.interested_plot_id or lead.interested_size:
        add(7, "Knows which plot or size it wants")
    if lead.budget and lead.interested_plot_id and lead.budget >= lead.interested_plot.price * 0.8:
        add(7, "Budget covers the plot price")
    if SOURCE_POINTS.get(lead.source):
        add(SOURCE_POINTS[lead.source], f"Came via {lead.get_source_display()}")

    since = now - RECENT
    calls = (lead.activities.filter(kind=LeadActivity.Kind.CALL, created_at__gte=since)
             .exclude(outcome__in=UNREACHED).count())
    if calls >= 3:
        add(8, f"{calls} calls in the last 14 days")
    elif calls >= 1:
        add(3, "Spoken to in the last 14 days")

    last_response = (lead.activities.filter(kind=LeadActivity.Kind.CALL).exclude(response="")
                     .values_list("response", flat=True).first())
    if last_response == LeadActivity.Response.INTERESTED:
        add(8, "Said they are interested on a call")
    elif last_response == LeadActivity.Response.NOT_INTERESTED:
        add(-15, "Said they are not interested on a call")

    inbound = lead.activities.filter(kind=LeadActivity.Kind.NOTE, text__startswith="WhatsApp in:",
                                     created_at__gte=since).count()
    if inbound >= 3:
        add(8, f"{inbound} WhatsApp messages from the customer")

    if lead.visits.filter(status=SiteVisit.Status.DONE).exists():
        add(20, "Has visited the site")
    if lead.visits.filter(status=SiteVisit.Status.SCHEDULED, scheduled_at__gte=now).exists():
        add(10, "Site visit coming up")
    if lead.visits.filter(status=SiteVisit.Status.NO_SHOW).exists():
        add(-10, "Missed a site visit")

    if lead.ai_intent in AI_POINTS:
        add(AI_POINTS[lead.ai_intent], f"AI read the WhatsApp chat as {lead.ai_intent} buying intent")

    last = lead.activities.filter(kind__in=TOUCH_KINDS).values_list("created_at", flat=True).first() or lead.created_at
    idle = (now - last).days
    if idle <= 3:
        add(5, "Active in the last 3 days")
    elif idle > 30:
        add(-25, f"No contact for {idle} days")
    elif idle > 14:
        add(-15, f"No contact for {idle} days")

    return max(0, min(100, score)), reasons


def rescore(lead):
    """Recalculate score and (unless set by hand) temperature. Closed leads are left alone."""
    if not lead.is_open:
        return lead
    score, reasons = calculate(lead)
    old_temp = lead.temperature
    if not lead.temperature_locked:
        lead.temperature = temperature_for(score)
    lead.score = score
    lead.score_reasons = "\n".join(reasons)
    lead.scored_at = timezone.now()
    lead.save(update_fields=["score", "score_reasons", "scored_at", "temperature"])
    if lead.temperature != old_temp:
        LeadActivity.objects.create(lead=lead, user=None, kind=LeadActivity.Kind.SYSTEM,
                                    text=f"Auto-scored {lead.get_temperature_display()} ({score}/100).")
        if lead.temperature == Lead.Temperature.HOT:
            try:
                _alert_hot(lead)
            except Exception:
                log.exception("Hot lead alert failed")
    return lead


def _alert_hot(lead):
    from notifications import services as notify
    from notifications.models import Notification

    if lead.assigned_to_id:
        owners = [lead.assigned_to]
    else:
        owners = list(get_user_model().objects.filter(role="sales_manager", is_active=True))
    body = f"Hot lead: {lead.name} ({lead.reference}), phone {lead.phone}. Score {lead.score}/100. Please follow up today."
    for owner in owners:
        notify.queue_staff(owner, Notification.Kind.HOT_LEAD, f"Hot lead {lead.reference}", body,
                           dedupe_key=f"hot:{lead.pk}:{owner.pk}:{timezone.localdate()}")