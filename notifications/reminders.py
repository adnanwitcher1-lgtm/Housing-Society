from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from sales.models import Booking, Installment

from . import events


def queue_due_reminders(today=None):
    """Queue reminders for every pending installment that matches a REMINDER_OFFSETS day. Returns rows created."""
    today = today or timezone.localdate()
    created = 0
    for offset in settings.REMINDER_OFFSETS:
        items = (Installment.objects
                 .filter(status=Installment.Status.PENDING, booking__status=Booking.Status.CONFIRMED,
                         due_date=today - timedelta(days=offset))
                 .select_related("booking__customer", "booking__plot"))
        for inst in items:
            created += len(events.installment_reminder(inst, offset))
    return created