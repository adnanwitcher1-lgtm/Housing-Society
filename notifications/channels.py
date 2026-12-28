import json
import os
import re

import requests
from django.conf import settings
from django.core.mail import send_mail

from crm.whatsapp import GRAPH_URL, describe_error


class NotConfigured(Exception):
    """The channel has no credentials / address, so retrying will not help."""


def send_email(n):
    if not n.recipient:
        raise NotConfigured("No email address")
    send_mail(n.subject or "Malik Lal Din Azafi Abadi", n.body, settings.DEFAULT_FROM_EMAIL, [n.recipient], fail_silently=False)


def _sms_number(recipient):
    """Recipients are stored as 923001234567; gateways differ in the format they want (SMS_PHONE_FORMAT)."""
    style = os.environ.get("SMS_PHONE_FORMAT", "92").strip().lower()
    digits = re.sub(r"\D", "", recipient or "")
    if style == "plus":
        return "+" + digits
    if style == "local" and digits.startswith("92") and len(digits) == 12:
        return "0" + digits[2:]
    return digits


def _fill(value, values):
    """Put {to}, {message}, {sender} and {api_key} into every text of a JSON template."""
    if isinstance(value, str):
        for key, replacement in values.items():
            value = value.replace("{" + key + "}", replacement)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, values) for v in value]
    return value


def send_sms(n):
    """Send through any HTTP SMS gateway described in .env (see the SMS_* settings)."""
    url = os.environ.get("SMS_GATEWAY_URL", "").strip()
    if not url:
        raise NotConfigured("SMS gateway is not configured in .env")
    values = {"to": _sms_number(n.recipient), "message": n.body[:600],
              "sender": os.environ.get("SMS_SENDER_ID", ""), "api_key": os.environ.get("SMS_API_KEY", "")}
    try:
        params = _fill(json.loads(os.environ.get("SMS_PARAMS") or '{"to": "{to}", "message": "{message}"}'), values)
        headers = _fill(json.loads(os.environ.get("SMS_HEADERS") or "{}"), values)
    except ValueError:
        raise NotConfigured("SMS_PARAMS or SMS_HEADERS in .env is not valid JSON")
    method = os.environ.get("SMS_METHOD", "POST").strip().upper()
    kwargs = {"headers": headers, "timeout": 20}
    if method == "GET":
        kwargs["params"] = params
    elif os.environ.get("SMS_BODY_FORMAT", "json").strip().lower() == "form":
        kwargs["data"] = params
    else:
        kwargs["json"] = params
    try:
        r = requests.request(method, url, **kwargs)
    except requests.RequestException as exc:
        raise RuntimeError(f"SMS gateway unreachable ({type(exc).__name__})")   # never echo the URL: it may hold the key
    expected = os.environ.get("SMS_SUCCESS_CONTAINS", "").strip().lower()
    if not r.ok or (expected and expected not in r.text.lower()):
        raise RuntimeError(f"SMS gateway answered {r.status_code}: {r.text[:150]}")


def send_whatsapp(n):
    token = os.environ.get("WHATSAPP_TOKEN", "")
    phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
    if not (token and phone_id):
        raise NotConfigured("WhatsApp is not configured in .env")

    template = os.environ.get("WHATSAPP_TEMPLATE_NAME", "").strip()
    if template:
        # Template parameters may not contain line breaks, so flatten the text.
        flat = re.sub(r"\s+", " ", n.body).strip()
        payload = {
            "messaging_product": "whatsapp",
            "to": n.recipient,
            "type": "template",
            "template": {
                "name": template,
                "language": {"code": os.environ.get("WHATSAPP_TEMPLATE_LANG", "en")},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": flat}]}],
            },
        }
    else:
        payload = {"messaging_product": "whatsapp", "to": n.recipient, "type": "text", "text": {"body": n.body[:4000]}}

    r = requests.post(GRAPH_URL.format(phone_id=phone_id), json=payload,
                      headers={"Authorization": f"Bearer {token}"}, timeout=20)
    if not r.ok:
        raise RuntimeError(describe_error(r))