"""Is everything the CRM needs set up and reachable? Used by `check_integrations` and the Integrations page."""
import os

import requests
from django.conf import settings

from .models import Lead, LeadActivity
from .whatsapp import GRAPH_VERSION

OK, MISSING, FAIL, WARN = "ok", "missing", "fail", "warn"
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
GEMINI_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"

# (group, .env name, required, what it is for)
SETTINGS = [
    ("AI assistant", "GEMINI_API_KEY", True, "Gemini answers WhatsApp enquiries"),
    ("WhatsApp", "WHATSAPP_TOKEN", True, "Permanent System User access token (a temporary token stops working after 24 hours)"),
    ("WhatsApp", "WHATSAPP_PHONE_NUMBER_ID", True, "Phone number ID of the WhatsApp Business number"),
    ("WhatsApp", "WHATSAPP_BUSINESS_ACCOUNT_ID", True, "WhatsApp Business Account ID (used to register the webhook)"),
    ("WhatsApp", "WHATSAPP_VERIFY_TOKEN", True, "A secret word you choose; Meta sends it back when verifying the webhook"),
    ("WhatsApp", "WHATSAPP_APP_SECRET", False, "Meta app secret: lets the server reject fake webhook calls (recommended)"),
    ("WhatsApp", "WHATSAPP_TEMPLATE_NAME", False, "Approved message template for reminders (needed to message customers after 24 hours)"),
    ("Facebook / Instagram lead ads", "META_VERIFY_TOKEN", False, "Secret word for the lead ads webhook"),
    ("Facebook / Instagram lead ads", "META_PAGE_TOKEN", False, "Page access token with lead retrieval permission"),
    ("Facebook / Instagram lead ads", "META_APP_SECRET", False, "Meta app secret for the lead ads webhook"),
    ("SMS", "SMS_GATEWAY_URL", False, "Your SMS provider's API address (required once NOTIFY_SMS=1)"),
    ("Email", "EMAIL_HOST", False, "SMTP server (without it emails only print to the console)"),
    ("Public address", "PUBLIC_BASE_URL", True, "https:// address of the live server, for example https://erp.yourdomain.com"),
]


def _env(name):
    return os.environ.get(name, "").strip()


def config_status():
    """Which settings are filled in (no network, no secrets shown)."""
    sms_on = bool(getattr(settings, "NOTIFY_SMS", False))
    items = []
    for group, name, required, purpose in SETTINGS:
        items.append({"group": group, "name": name, "purpose": purpose,
                      "required": sms_on if name == "SMS_GATEWAY_URL" else required,
                      "status": OK if _env(name) else MISSING})
    return items


def webhook_urls():
    base = _env("PUBLIC_BASE_URL").rstrip("/") or "https://YOUR-DOMAIN"
    return {"WhatsApp": f"{base}/webhooks/whatsapp/", "Facebook / Instagram lead ads": f"{base}/webhooks/meta/"}


def _get(url, **kwargs):
    """A GET that never raises and never puts the URL (which may hold a key) into an error."""
    try:
        return requests.get(url, timeout=10, **kwargs), ""
    except requests.RequestException as exc:
        return None, type(exc).__name__


def _meta_problem(response):
    try:
        error = response.json().get("error", {})
    except ValueError:
        error = {}
    if error.get("code") == 190:
        return "The access token is invalid or has expired. Create a permanent System User token."
    return f"Meta answered HTTP {response.status_code}: {str(error.get('message', ''))[:150]}"


def live_checks():
    """Ask Google, Meta and your own server whether the settings really work. Returns [{name, status, message}]."""
    results = []

    def add(name, status, message):
        results.append({"name": name, "status": status, "message": message})

    key = _env("GEMINI_API_KEY")
    if not key:
        add("Gemini AI", MISSING, "GEMINI_API_KEY is not set.")
    else:
        r, error = _get(GEMINI_MODELS, headers={"x-goog-api-key": key})
        if r is None:
            add("Gemini AI", FAIL, f"Could not reach Google ({error}).")
        elif r.ok:
            add("Gemini AI", OK, "Google accepted the API key.")
        else:
            add("Gemini AI", FAIL, f"Google rejected the key (HTTP {r.status_code}).")

    token, phone_id, waba = _env("WHATSAPP_TOKEN"), _env("WHATSAPP_PHONE_NUMBER_ID"), _env("WHATSAPP_BUSINESS_ACCOUNT_ID")
    bearer = {"Authorization": f"Bearer {token}"}
    if not (token and phone_id):
        add("WhatsApp number", MISSING, "WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID are needed.")
    else:
        r, error = _get(f"{GRAPH}/{phone_id}", params={"fields": "display_phone_number,verified_name"}, headers=bearer)
        if r is None:
            add("WhatsApp number", FAIL, f"Could not reach Meta ({error}).")
        elif r.ok:
            data = r.json()
            add("WhatsApp number", OK, f"{data.get('display_phone_number', '?')} ({data.get('verified_name', '')})")
        else:
            add("WhatsApp number", FAIL, _meta_problem(r))
    if not (token and waba):
        add("WhatsApp webhook subscription", MISSING, "WHATSAPP_TOKEN and WHATSAPP_BUSINESS_ACCOUNT_ID are needed.")
    else:
        r, error = _get(f"{GRAPH}/{waba}/subscribed_apps", headers=bearer)
        if r is None:
            add("WhatsApp webhook subscription", FAIL, f"Could not reach Meta ({error}).")
        elif not r.ok:
            add("WhatsApp webhook subscription", FAIL, _meta_problem(r))
        elif r.json().get("data"):
            add("WhatsApp webhook subscription", OK, "Your app is subscribed to this WhatsApp account.")
        else:
            add("WhatsApp webhook subscription", WARN, "No app is subscribed yet. Run: python manage.py whatsapp_webhook --url <your webhook address>")

    page = _env("META_PAGE_TOKEN")
    if not page:
        add("Facebook page (lead ads)", MISSING, "META_PAGE_TOKEN is not set (only needed for Facebook / Instagram lead ads).")
    else:
        r, error = _get(f"{GRAPH}/me", params={"fields": "id,name"}, headers={"Authorization": f"Bearer {page}"})
        if r is None:
            add("Facebook page (lead ads)", FAIL, f"Could not reach Meta ({error}).")
        elif r.ok:
            add("Facebook page (lead ads)", OK, f"Page: {r.json().get('name', '?')}")
        else:
            add("Facebook page (lead ads)", FAIL, _meta_problem(r))

    base = _env("PUBLIC_BASE_URL").rstrip("/")
    if not base:
        add("Public HTTPS address", MISSING, "PUBLIC_BASE_URL is not set.")
    elif not base.startswith("https://"):
        add("Public HTTPS address", FAIL, "Meta only accepts https:// addresses.")
    else:
        r, error = _get(f"{base}/webhooks/whatsapp/", params={
            "hub.mode": "subscribe", "hub.verify_token": _env("WHATSAPP_VERIFY_TOKEN"), "hub.challenge": "424242"})
        if r is None:
            add("Public HTTPS address", FAIL, f"Cannot reach {base} ({error}). Check the domain, the HTTPS certificate and that the server is running.")
        elif r.ok and r.text.strip() == "424242":
            add("Public HTTPS address", OK, "The server answers Meta's verification request.")
        elif r.status_code == 403:
            add("Public HTTPS address", FAIL, "The server answered, but the verify token does not match (check WHATSAPP_VERIFY_TOKEN and restart the server).")
        else:
            add("Public HTTPS address", FAIL, f"Unexpected answer from the server (HTTP {r.status_code}).")

    sms_on, sms_url = bool(getattr(settings, "NOTIFY_SMS", False)), _env("SMS_GATEWAY_URL")
    if sms_on and sms_url:
        add("SMS gateway", OK, "SMS is on and the gateway address is set. Send a test with: check_integrations --send-sms-to 03XXXXXXXXX")
    elif sms_url:
        add("SMS gateway", WARN, "The gateway is set but NOTIFY_SMS is off, so no SMS is sent.")
    elif sms_on:
        add("SMS gateway", FAIL, "NOTIFY_SMS is on but SMS_GATEWAY_URL is missing.")
    else:
        add("SMS gateway", MISSING, "SMS is off (optional).")

    if "smtp" in settings.EMAIL_BACKEND and _env("EMAIL_HOST"):
        add("Email", OK, "SMTP is configured. Send a test with: check_integrations --send-email-to you@example.com")
    else:
        add("Email", WARN, "No SMTP server is configured, so emails only print to the console.")
    return results


def last_activity():
    """When did each integration last do something real? A quick sign that the webhooks reach the server."""
    from notifications.models import Notification

    inbound = LeadActivity.objects.filter(kind="note", text__startswith="WhatsApp in:").first()
    meta = Lead.objects.filter(external_id__startswith="meta:").order_by("-created_at").first()
    return {
        "whatsapp_in": inbound.created_at if inbound else None,
        "meta_lead": meta.created_at if meta else None,
        "sent": {channel: (note.sent_at if note else None) for channel, note in (
            (label, Notification.objects.filter(channel=channel, status="sent").order_by("-sent_at").first())
            for channel, label in Notification.Channel.choices)},
    }