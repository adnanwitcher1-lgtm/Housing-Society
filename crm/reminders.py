"""CRM reminders: follow-ups due soon, overdue follow-ups escalated to the managers, site visit messages."""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from notifications import services as notify
from notifications.models import Notification
from society.models import Society

from . import services
from .models import FollowUp, Lead, LeadActivity, SiteVisit


def _society_name(lead=None):
    from society.scope import current_society

    society = getattr(lead, "society", None) or current_society()
    return society.name if society else "Malik Lal Din Azafi Abadi"


def _local(moment, fmt):
    return f"{timezone.localtime(moment):{fmt}}"


def followup_reminders(now=None):
    """Tell the owner of a follow-up that it is due within the hour. Returns the notifications queued."""
    now = now or timezone.now()
    window = timedelta(minutes=getattr(settings, "FOLLOWUP_REMINDER_MINUTES", 60))
    due = (FollowUp.objects.filter(done=False, due_at__gt=now, due_at__lte=now + window, assigned_to__isnull=False,
                                   lead__status__in=Lead.OPEN_STATUSES).select_related("lead", "assigned_to"))
    queued = 0
    for fu in due:
        lead = fu.lead
        body = (f"Follow-up due at {_local(fu.due_at, '%H:%M')}: {lead.name} ({lead.reference}), {lead.phone}."
                + (f" Note: {fu.note}" if fu.note else ""))
        queued += len(notify.queue_staff(fu.assigned_to, Notification.Kind.FOLLOWUP, f"Follow-up due: {lead.name}",
                                         body, dedupe_key=f"fu-soon:{fu.pk}"))
    return queued


def escalate_overdue_followups(now=None):
    """Tell the sales managers about a follow-up that is badly overdue, once. Returns follow-ups escalated."""
    now = now or timezone.now()
    cutoff = now - timedelta(hours=getattr(settings, "FOLLOWUP_ESCALATE_HOURS", 24))
    overdue = (FollowUp.objects.filter(done=False, escalated_at__isnull=True, due_at__lt=cutoff,
                                       lead__status__in=Lead.OPEN_STATUSES).select_related("lead", "assigned_to"))
    managers = list(get_user_model().objects.filter(role="sales_manager", is_active=True))
    count = 0
    for fu in overdue:
        lead, owner = fu.lead, fu.assigned_to
        hours = int((now - fu.due_at).total_seconds() // 3600)
        who = (owner.get_full_name() or owner.username) if owner else "nobody"
        body = (f"OVERDUE follow-up ({hours} hours late): {lead.name} ({lead.reference}), {lead.phone}. "
                f"Assigned to {who}. It was due {_local(fu.due_at, '%d %b %H:%M')}.")
        for manager in managers:
            notify.queue_staff(manager, Notification.Kind.FOLLOWUP, f"Overdue follow-up: {lead.name}", body,
                               dedupe_key=f"fu-late:{fu.pk}:{manager.pk}")
        FollowUp.objects.filter(pk=fu.pk).update(escalated_at=now)
        services.log(lead, None, LeadActivity.Kind.SYSTEM, "Follow-up is overdue: the sales managers were alerted.")
        count += 1
    return count


def visit_confirmation(visit):
    """Message the lead as soon as a site visit is booked."""
    lead = visit.lead
    where = f" for plot {visit.plot.plot_number}" if visit.plot_id else ""
    owner = lead.assigned_to
    who = f" {owner.get_full_name() or owner.username} will meet you." if owner else ""
    body = (f"Dear {lead.name}, your site visit to {_society_name(lead)}{where} is confirmed for "
            f"{_local(visit.scheduled_at, '%A %d %b %Y at %H:%M')}.{who} Please reply here if you need to change the time.")
    return notify.queue_contact(lead=lead, phone=lead.phone, email=lead.email, kind=Notification.Kind.VISIT,
                                subject="Site visit confirmed", body=body, dedupe_key=f"visit-confirm:{visit.pk}")


def visit_reminders(now=None):
    """Remind the lead (and the executive) shortly before a site visit. Returns the notifications queued."""
    now = now or timezone.now()
    window = timedelta(hours=getattr(settings, "VISIT_REMINDER_HOURS", 2))
    visits = (SiteVisit.objects.filter(status=SiteVisit.Status.SCHEDULED, scheduled_at__gt=now,
                                       scheduled_at__lte=now + window, lead__status__in=Lead.OPEN_STATUSES)
              .select_related("lead__assigned_to", "plot"))
    queued = 0
    for visit in visits:
        lead, when = visit.lead, _local(visit.scheduled_at, "%H:%M")
        queued += len(notify.queue_contact(
            lead=lead, phone=lead.phone, email=lead.email, kind=Notification.Kind.VISIT, subject="Site visit reminder",
            body=f"Dear {lead.name}, a reminder that your site visit to {_society_name(lead)} is today at {when}. "
                 "We look forward to seeing you.", dedupe_key=f"visit-2h:{visit.pk}"))
        if lead.assigned_to_id:
            queued += len(notify.queue_staff(
                lead.assigned_to, Notification.Kind.VISIT, f"Site visit at {when}: {lead.name}",
                f"Site visit today at {when} with {lead.name} ({lead.reference}), {lead.phone}.",
                dedupe_key=f"visit-staff:{visit.pk}"))
    return queued