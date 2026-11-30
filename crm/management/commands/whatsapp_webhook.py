"""Set or check the WhatsApp webhook through Meta's Graph API (no dashboard menu needed).

  python manage.py whatsapp_webhook --url https://xxxx.ngrok-free.app/webhooks/whatsapp/
  python manage.py whatsapp_webhook --check

Uses WHATSAPP_TOKEN, WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_VERIFY_TOKEN from your .env.
Meta calls your URL once while this runs, so the server and ngrok must already be running."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from django.core.management.base import BaseCommand, CommandError

from crm.whatsapp import GRAPH_VERSION


def graph(method, path, token, data=None):
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{path}"
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, method=method, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read().decode()).get("error", {}).get("message", "")
        except Exception:
            detail = ""
        raise CommandError(f"Meta answered {error.code}: {detail}")
    except OSError as error:
        raise CommandError(f"Could not reach Meta: {error}")


class Command(BaseCommand):
    help = "Register (or check) the WhatsApp webhook callback URL with Meta."

    def add_arguments(self, parser):
        parser.add_argument("--url", help="Public https address ending in /webhooks/whatsapp/")
        parser.add_argument("--check", action="store_true", help="Only show what Meta currently has")

    def handle(self, *args, **options):
        token = os.environ.get("WHATSAPP_TOKEN", "")
        waba = os.environ.get("WHATSAPP_BUSINESS_ACCOUNT_ID", "")
        verify = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
        missing = [name for name, value in (("WHATSAPP_TOKEN", token), ("WHATSAPP_BUSINESS_ACCOUNT_ID", waba)) if not value]
        if missing:
            raise CommandError("Missing in .env: " + ", ".join(missing))
        if options["check"] or not options["url"]:
            result = graph("GET", f"{waba}/subscribed_apps", token)
            self.stdout.write(json.dumps(result, indent=2))
            return
        url = options["url"].strip()
        if not url.startswith("https://") or not url.rstrip("/").endswith("/webhooks/whatsapp"):
            raise CommandError("The URL must start with https:// and end with /webhooks/whatsapp/")
        if not verify:
            raise CommandError("Set WHATSAPP_VERIFY_TOKEN in .env first (and restart the server).")
        result = graph("POST", f"{waba}/subscribed_apps", token, {"override_callback_uri": url, "verify_token": verify})
        self.stdout.write(self.style.SUCCESS(f"Meta accepted the webhook: {json.dumps(result)}"))
        self.stdout.write("Now send a WhatsApp message from your phone to the test number and open the CRM inbox.")
