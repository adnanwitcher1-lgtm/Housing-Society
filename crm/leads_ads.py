import logging
import os
import re

import requests
from django.core.cache import cache

from . import services
from .models import Lead
from .whatsapp import GRAPH_VERSION

log = logging.getLogger(__name__)

FIELDS = "field_data,platform,form_id,ad_name,campaign_name,created_time"
NAME_KEYS = ("full_name", "name")
PHONE_KEYS = ("phone_number", "phone", "mobile_number", "mobile")


def fetch_lead(leadgen_id):
    token = os.environ.get("META_PAGE_TOKEN", "")
    if not token:
        raise RuntimeError("META_PAGE_TOKEN is not set in .env")
    # The token goes in a header (not the URL) so it can never end up in an error message or log.
    r = requests.get(f"https://graph.facebook.com/{GRAPH_VERSION}/{leadgen_id}",
                     params={"fields": FIELDS}, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    r.raise_for_status()
    return r.json()


def parse(data):
    """Turn Meta's lead object into keyword arguments for services.create_lead."""
    answers = {}
    for item in data.get("field_data", []):
        value = (item.get("values") or [""])[0].strip()
        if value:
            answers[item.get("name", "").lower()] = value

    name = next((answers.pop(k) for k in NAME_KEYS if k in answers), "")
    first, last = answers.pop("first_name", ""), answers.pop("last_name", "")
    name = name or f"{first} {last}".strip()
    phone = next((answers.pop(k) for k in PHONE_KEYS if k in answers), "")
    email = answers.pop("email", "")
    size = next((answers.pop(k) for k in list(answers) if any(w in k for w in ("size", "marla", "kanal"))), "")

    budget = None
    for key in list(answers):
        if "budget" in key and re.fullmatch(r"[\d,\s]+", answers[key]):
            budget = int(re.sub(r"\D", "", answers.pop(key)))
            break

    lines = [f"{key.replace('_', ' ').strip().capitalize()}: {value}" for key, value in answers.items()]
    for label, key in (("Campaign", "campaign_name"), ("Ad", "ad_name"), ("Form", "form_id")):
        if data.get(key):
            lines.append(f"{label}: {data[key]}")

    source = Lead.Source.INSTAGRAM if data.get("platform") == "ig" else Lead.Source.FACEBOOK
    return {
        "name": (name or f"{source.label} lead")[:150],
        "phone": phone[:20],
        "email": email[:254],
        "source": source,
        "interested_size": size[:60],
        "budget": budget,
        "notes": "\n".join(lines),
    }


def process_leadgen(leadgen_id):
    """Fetch one lead from Meta and create it. Returns the new Lead, or None if nothing was created."""
    leadgen_id = str(leadgen_id)
    if not re.fullmatch(r"\d{5,30}", leadgen_id):
        return None
    external_id = f"meta:{leadgen_id}"
    if Lead.objects.filter(external_id=external_id).exists():
        return None
    if not cache.add(f"meta-lead:{leadgen_id}", 1, 86400):    # Meta retries; also guards a double delivery
        return None
    try:
        fields = parse(fetch_lead(leadgen_id))
        if not fields["phone"]:
            log.warning("Meta lead %s has no phone number, so it was not imported", leadgen_id)
            return None
        try:
            lead = services.create_lead(None, external_id=external_id, **fields)
        except services.DuplicateLead:
            return None            # create_lead already noted the repeat enquiry on the existing lead
    except Exception:
        cache.delete(f"meta-lead:{leadgen_id}")                 # allow a manual retry
        log.exception("Could not import Meta lead %s", leadgen_id)
        return None
    _alert(lead)
    return lead


def _alert(lead):
    from django.contrib.auth import get_user_model
    from notifications import services as notify
    from notifications.models import Notification

    try:
        if lead.assigned_to_id:
            owners = [lead.assigned_to]
        else:
            owners = list(get_user_model().objects.filter(role="sales_manager", is_active=True))
        body = (f"New {lead.get_source_display()} lead: {lead.name} ({lead.reference}), {lead.phone}. "
                "Please call as soon as possible.")
        for owner in owners:
            notify.queue_staff(owner, Notification.Kind.GENERAL, f"New lead {lead.reference}", body,
                               dedupe_key=f"newlead:{lead.pk}:{owner.pk}")
    except Exception:
        log.exception("Could not queue the new-lead alert")


def handle_payload(payload):
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "leadgen":
                continue
            leadgen_id = (change.get("value") or {}).get("leadgen_id")
            if leadgen_id:
                process_leadgen(leadgen_id)