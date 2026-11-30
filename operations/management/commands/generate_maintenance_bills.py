from datetime import date

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from operations import services


class Command(BaseCommand):
    help = "Create the maintenance bills of a month for every plot that has been handed over (safe to run twice)."

    def add_arguments(self, parser):
        parser.add_argument("--month", help="YYYY-MM (default: the current month)")

    def handle(self, *args, **options):
        if options["month"]:
            try:
                year, month = options["month"].split("-")
                period = date(int(year), int(month), 1)
            except ValueError:
                raise CommandError("Use --month YYYY-MM, for example 2026-12.")
        else:
            period = timezone.localdate().replace(day=1)
        try:
            result = services.generate_maintenance_bills(period)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages))
        self.stdout.write(f"Created {result['created']} bill(s), {result['existing']} already existed, "
                          f"{result['skipped']} plot(s) skipped.")