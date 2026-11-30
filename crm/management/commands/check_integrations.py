from types import SimpleNamespace

from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError

from crm import integrations, whatsapp
from notifications import channels
from notifications.services import normalize_phone

MARK = {"ok": "[OK]     ", "missing": "[MISSING]", "fail": "[FAIL]   ", "warn": "[WARN]   "}


class Command(BaseCommand):
    help = "Check that the AI assistant, WhatsApp, lead ads, SMS and email are configured and reachable."

    def add_arguments(self, parser):
        parser.add_argument("--offline", action="store_true", help="Only check .env, make no network calls.")
        parser.add_argument("--strict", action="store_true", help="Fail if a required setting is missing or a check fails.")
        parser.add_argument("--send-whatsapp-to", help="Send one test WhatsApp message to this number.")
        parser.add_argument("--send-sms-to", help="Send one test SMS to this number.")
        parser.add_argument("--send-email-to", help="Send one test email to this address.")

    def handle(self, *args, **options):
        problems = 0
        self.stdout.write("Settings in .env")
        for item in integrations.config_status():
            if item["status"] == "ok":
                mark = MARK["ok"]
            elif item["required"]:
                mark, problems = MARK["missing"], problems + 1
            else:
                mark = "[optional]"
            self.stdout.write(f"  {mark} {item['name']:<30} {item['purpose']}")
        if not options["offline"]:
            self.stdout.write("\nLive checks")
            for result in integrations.live_checks():
                self.stdout.write(f"  {MARK[result['status']]} {result['name']:<32} {result['message']}")
                if result["status"] == "fail":
                    problems += 1
        self.stdout.write("\nAddresses to register with Meta")
        for name, url in integrations.webhook_urls().items():
            self.stdout.write(f"  {name:<32} {url}")

        if options["send_whatsapp_to"]:
            ok, why = whatsapp.send_text(normalize_phone(options["send_whatsapp_to"]), "Azan Villas test message.")
            if ok:
                self.stdout.write(self.style.SUCCESS("Test WhatsApp message sent."))
            else:
                self.stdout.write(self.style.ERROR(f"Test WhatsApp message failed: {why}"))
                problems += 1
        if options["send_sms_to"]:
            note = SimpleNamespace(recipient=normalize_phone(options["send_sms_to"]), body="Azan Villas test message.")
            try:
                channels.send_sms(note)
                self.stdout.write(self.style.SUCCESS("Test SMS sent."))
            except Exception as error:
                self.stdout.write(self.style.ERROR(f"Test SMS failed: {error}"))
                problems += 1
        if options["send_email_to"]:
            try:
                send_mail("Azan Villas test", "This is a test email.", None, [options["send_email_to"]])
                self.stdout.write(self.style.SUCCESS("Test email sent."))
            except Exception as error:
                self.stdout.write(self.style.ERROR(f"Test email failed: {error}"))
                problems += 1
        if options["strict"] and problems:
            raise CommandError(f"{problems} problem(s) found.")