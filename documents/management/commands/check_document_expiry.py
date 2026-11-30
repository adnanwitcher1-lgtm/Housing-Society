from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from documents.models import SocietyDocument
from notifications import services as notify
from notifications.models import Notification


class Command(BaseCommand):
    help = "Email the society admins about legal documents that have expired or expire soon (once a month per document)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only count them; send nothing.")

    def handle(self, *args, **options):
        today = timezone.localdate()
        warn = getattr(settings, "DOCUMENT_EXPIRY_WARNING_DAYS", 60)
        docs = list(SocietyDocument.objects.filter(is_archived=False, expires_on__lte=today + timedelta(days=warn))
                    .order_by("expires_on"))
        admins = list(get_user_model().objects.filter(role="society_admin", is_active=True).exclude(email=""))
        queued = 0
        if not options["dry_run"]:
            for doc in docs:
                when = (f"expired on {doc.expires_on:%d %b %Y}" if doc.days_left < 0
                        else f"expires on {doc.expires_on:%d %b %Y} ({doc.days_left} day(s) left)")
                body = (f'Society document "{doc.title}" ({doc.get_category_display()}) {when}. '
                        "Please renew it and upload the new copy.")
                for admin in admins:
                    queued += len(notify.queue_staff(
                        admin, Notification.Kind.GENERAL, f"Renew: {doc.title}", body,
                        dedupe_key=f"docexp:{doc.pk}:{admin.pk}:{today:%Y-%m}"))
        note = "Nothing was sent." if options["dry_run"] else f"Queued {queued} email(s)."
        self.stdout.write(f"{len(docs)} document(s) need attention. {note}")