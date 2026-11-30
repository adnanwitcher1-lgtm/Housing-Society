from django.core.management.base import BaseCommand
from django.utils import timezone

from crm import reminders


class Command(BaseCommand):
    help = "Queue follow-up reminders, escalate overdue follow-ups to the managers and remind leads about site visits."

    def handle(self, *args, **options):
        now = timezone.now()
        soon = reminders.followup_reminders(now)
        late = reminders.escalate_overdue_followups(now)
        visits = reminders.visit_reminders(now)
        self.stdout.write(f"Follow-up reminders queued: {soon}. Overdue follow-ups escalated: {late}. "
                          f"Site visit reminders queued: {visits}.")
