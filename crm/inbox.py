from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import F
from django.utils import timezone

from notifications.services import normalize_phone

from . import services, whatsapp
from .models import Lead, LeadActivity

WINDOW = timedelta(hours=24)
MAX_REPLY = 380   # the history row stores "WhatsApp out: " + text in 400 characters


def window_open(lead):
    """WhatsApp allows free-text replies only within 24 hours of the customer's last message."""
    return bool(lead.wa_last_message_at) and timezone.now() - lead.wa_last_message_at < WINDOW


def register_incoming(lead):
    Lead.objects.filter(pk=lead.pk).update(wa_unread=F("wa_unread") + 1, wa_last_message_at=timezone.now())
    lead.refresh_from_db(fields=["wa_unread", "wa_last_message_at"])


def mark_read(lead):
    if lead.wa_unread:
        Lead.objects.filter(pk=lead.pk).update(wa_unread=0)
        lead.wa_unread = 0


def hand_over(lead, user=None, reason="AI handed this chat to a human."):
    if lead.wa_handover:
        return False
    lead.wa_handover = True
    lead.save(update_fields=["wa_handover"])
    services.log(lead, user, LeadActivity.Kind.SYSTEM, reason)
    return True


def give_back_to_ai(lead, user):
    if not lead.wa_handover:
        return False
    lead.wa_handover = False
    lead.save(update_fields=["wa_handover"])
    services.log(lead, user, LeadActivity.Kind.SYSTEM, "Chat given back to the AI assistant.")
    return True


def send_reply(lead, user, text):
    """A person answers on WhatsApp. Pauses the AI for this chat."""
    text = (text or "").strip()
    if not text:
        raise ValidationError("Write a message first.")
    if len(text) > MAX_REPLY:
        raise ValidationError(f"Keep replies under {MAX_REPLY} characters.")
    if not window_open(lead):
        raise ValidationError("WhatsApp only allows free replies within 24 hours of the customer's last message. "
                              "Please call the customer instead.")
    if not whatsapp.send_whatsapp(normalize_phone(lead.phone), text):
        raise ValidationError("WhatsApp could not send this message. Check the WhatsApp settings in .env.")
    services.log(lead, user, LeadActivity.Kind.NOTE, f"WhatsApp out: {text}")
    hand_over(lead, user, f"Chat taken over by {user.get_full_name() or user.username}.")
    mark_read(lead)


def thread(lead):
    """The WhatsApp conversation, oldest first."""
    rows = (lead.activities.filter(kind=LeadActivity.Kind.NOTE, text__startswith="WhatsApp ")
            .select_related("user").order_by("id"))
    messages = []
    for a in rows:
        label, _, body = a.text.partition(": ")
        if label not in ("WhatsApp in", "WhatsApp out"):
            continue
        incoming = label == "WhatsApp in"
        who = lead.name if incoming else (a.author_name if a.user_id else "AI assistant")
        messages.append({"incoming": incoming, "body": body, "who": who, "at": a.created_at})
    return messages


def alert_staff(lead, headline):
    """Email the lead's owner (or the sales managers). At most one email per chat per hour."""
    from notifications import services as notify
    from notifications.models import Notification

    if lead.assigned_to_id:
        owners = [lead.assigned_to]
    else:
        owners = list(get_user_model().objects.filter(role="sales_manager", is_active=True))
    body = f"{headline} Lead: {lead.name} ({lead.reference}), {lead.phone}. Open the WhatsApp inbox to reply."
    stamp = timezone.now().strftime("%Y%m%d%H")
    for owner in owners:
        notify.queue_staff(owner, Notification.Kind.GENERAL, f"WhatsApp: {lead.name}", body,
                           dedupe_key=f"wa:{lead.pk}:{owner.pk}:{stamp}")