from django.core.management.base import BaseCommand

from crm import leads_ads


class Command(BaseCommand):
    help = "Import one Meta lead by its leadgen id (use it for a lead that was missed, e.g. after fixing an expired token)."

    def add_arguments(self, parser):
        parser.add_argument("leadgen_id")

    def handle(self, *args, **options):
        lead = leads_ads.process_leadgen(options["leadgen_id"])
        if lead:
            self.stdout.write(f"Imported {lead.reference} - {lead.name}")
        else:
            self.stdout.write("Nothing imported (duplicate phone, already imported, no phone number, or Meta refused: see the log).")