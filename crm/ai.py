import logging
import os

import requests

from .models import LeadActivity
from .whatsapp import GEMINI_URL

log = logging.getLogger(__name__)

PROMPT = (
    "Classify the buying intent of a property buyer from their WhatsApp messages. "
    "Answer with exactly one word: high, medium or low. "
    "high = wants to visit, book, or asks about token, down payment or installments; "
    "medium = asking about prices, sizes or details; "
    "low = vague, just browsing, or not interested.\n\nMessages:\n"
)


def classify_intent(lead):
    """Return 'high', 'medium' or 'low', or '' when AI is unavailable or there is nothing to read."""
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        return ""
    rows = list(lead.activities.filter(kind=LeadActivity.Kind.NOTE, text__startswith="WhatsApp in:").order_by("-id")[:6])
    if not rows:
        return ""
    messages = "\n".join(r.text.split(": ", 1)[1] for r in reversed(rows))
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    try:
        r = requests.post(GEMINI_URL.format(model=model),
                          json={"contents": [{"role": "user", "parts": [{"text": PROMPT + messages}]}]},
                          headers={"x-goog-api-key": key}, timeout=20)
        r.raise_for_status()
        answer = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    except Exception:
        log.exception("Gemini intent request failed")
        return ""
    words = answer.strip().lower().split()
    word = words[0].strip(".,!:;") if words else ""
    return word if word in ("high", "medium", "low") else ""