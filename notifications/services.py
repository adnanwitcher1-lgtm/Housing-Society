import re

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from . import channels
from .models import Notification

MAX_ATTEMPTS = 3


def normalize_phone(raw):
    """'0300-1234567' / '+92 300 1234567' -> '923001234567' (WhatsApp format)."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0") and len(digits) == 11:
        digits = "92" + digits[1:]
    elif len(digits) == 10 and digits.startswith("3"):
        digits = "92" + digits
    return digits


def channels_enabled():
    return {
        Notification.Channel.WHATSAPP: getattr(settings, "NOTIFY_WHATSAPP", True),
        Notification.Channel.SMS: getattr(settings, "NOTIFY_SMS", False),
        Notification.Channel.EMAIL: getattr(settings, "NOTIFY_EMAIL", True),
    }


def queue_contact(*, kind, subject, body, phone="", email="", customer=None, lead=None, dedupe_key=""):
    """Create one Notification per enabled channel for a person's phone and email. Returns only the new ones."""
    enabled = channels_enabled()
    number = normalize_phone(phone)
    targets = []
    if len(number) >= 11:
        for channel in (Notification.Channel.WHATSAPP, Notification.Channel.SMS):
            if enabled[channel]:
                targets.append((channel, number))
    if email and enabled[Notification.Channel.EMAIL]:
        targets.append((Notification.Channel.EMAIL, email))

    created = []
    for channel, recipient in targets:
        fields = {"customer": customer, "lead": lead, "kind": kind, "recipient": recipient,
                  "subject": subject[:150], "body": body}
        if dedupe_key:
            note, is_new = Notification.objects.get_or_create(dedupe_key=dedupe_key, channel=channel, defaults=fields)
            if is_new:
                created.append(note)
        else:
            created.append(Notification.objects.create(channel=channel, **fields))
    return created


def queue(customer, kind, subject, body, dedupe_key=""):
    """Message a customer on every enabled channel."""
    return queue_contact(customer=customer, phone=customer.phone, email=customer.email, kind=kind,
                         subject=subject, body=body, dedupe_key=dedupe_key)


def queue_staff(user, kind, subject, body, dedupe_key=""):
    """Email a staff member (no customer attached). Silently does nothing if the user has no email."""
    if not user or not user.email:
        return []
    fields = {"kind": kind, "recipient": user.email, "subject": subject[:150], "body": body}
    if dedupe_key:
        note, is_new = Notification.objects.get_or_create(
            dedupe_key=dedupe_key, channel=Notification.Channel.EMAIL, defaults=fields)
        return [note] if is_new else []
    return [Notification.objects.create(channel=Notification.Channel.EMAIL, **fields)]


def dispatch(note):
    """Send one notification and record the outcome. Returns the final status string."""
    note.attempts += 1
    try:
        if note.channel == Notification.Channel.EMAIL:
            channels.send_email(note)
        elif note.channel == Notification.Channel.SMS:
            channels.send_sms(note)
        else:
            channels.send_whatsapp(note)
    except channels.NotConfigured as exc:
        note.status = Notification.Status.SKIPPED
        note.error = str(exc)[:255]
    except Exception as exc:
        note.status = Notification.Status.FAILED
        note.error = str(exc)[:255]
    else:
        note.status = Notification.Status.SENT
        note.error = ""
        note.sent_at = timezone.now()
    note.save(update_fields=["status", "error", "attempts", "sent_at"])
    return note.status


def dispatch_pending(limit=100):
    stats = {"sent": 0, "failed": 0, "skipped": 0}
    due = (Notification.objects
           .filter(Q(status=Notification.Status.PENDING) | Q(status=Notification.Status.FAILED, attempts__lt=MAX_ATTEMPTS))
           .order_by("created_at", "id")[:limit])
    for note in list(due):
        stats[dispatch(note)] += 1
    return stats