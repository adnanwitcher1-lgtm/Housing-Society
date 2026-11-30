from django.core.management.base import BaseCommand

from finance import autopost


class Command(BaseCommand):
    help = "Post to the ledger every collected payment, fee and expense that is not there yet (safe to run twice)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only count them; save nothing.")

    def handle(self, *args, **options):
        result = autopost.post_missing(dry_run=options["dry_run"])
        if options["dry_run"]:
            self.stdout.write(f"Would post {result['pending']} entries. Nothing was saved.")
        elif not result["pending"]:
            self.stdout.write("Nothing to post: the ledger is up to date.")
        else:
            self.stdout.write(f"Posted {result['posted']} of {result['pending']} entries.")
            for key, error in result["failed"]:
                self.stdout.write(f"  FAILED {key}: {error}")