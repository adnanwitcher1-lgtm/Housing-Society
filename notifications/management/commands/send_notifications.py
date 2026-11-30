from django.core.management.base import BaseCommand
from django.db import transaction

from notifications import reminders, services


class _Rollback(Exception):
    pass


class Command(BaseCommand):
    help = "Queue installment reminders, then send every pending notification. Run it daily (or every 10 minutes)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only count the reminders; send and save nothing.")

    def handle(self, *args, **options):
        if options["dry_run"]:
            try:
                with transaction.atomic():
                    n = reminders.queue_due_reminders()
                    self.stdout.write(f"Would queue {n} reminder(s). Nothing was saved or sent.")
                    raise _Rollback
            except _Rollback:
                pass
            return
        queued = reminders.queue_due_reminders()
        stats = services.dispatch_pending()
        self.stdout.write(f"Queued {queued} reminder(s). Sent {stats['sent']}, failed {stats['failed']}, skipped {stats['skipped']}.")