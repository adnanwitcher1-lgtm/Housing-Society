from django.core.management.base import BaseCommand

from crm import ai, scoring
from crm.models import Lead


class Command(BaseCommand):
    help = "Re-score every open lead. Add --ai to refresh buying intent from WhatsApp chats with Gemini."

    def add_arguments(self, parser):
        parser.add_argument("--ai", action="store_true", help="Also ask Gemini to read each lead's WhatsApp messages.")

    def handle(self, *args, **options):
        scored = changed = ai_updated = 0
        for lead in Lead.objects.filter(status__in=Lead.OPEN_STATUSES).select_related("interested_plot"):
            if options["ai"]:
                intent = ai.classify_intent(lead)
                if intent and intent != lead.ai_intent:
                    lead.ai_intent = intent
                    lead.save(update_fields=["ai_intent"])
                    ai_updated += 1
            before = lead.temperature
            scoring.rescore(lead)
            scored += 1
            if lead.temperature != before:
                changed += 1
        self.stdout.write(f"Scored {scored} open lead(s); {changed} changed temperature; AI intent updated for {ai_updated}.")