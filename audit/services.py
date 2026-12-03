"""Writing to the audit log. Recording must never be the reason a real action fails."""
import contextvars
import logging
import re

from django.conf import settings
from django.db import transaction

from .models import AuditEvent

log = logging.getLogger(__name__)
_current = contextvars.ContextVar("audit_request", default=None)

CNIC_RE = re.compile(r"(?<!\d)\d{5}-\d{7}-\d(?!\d)")


def set_request(request):
    return _current.set(request)


def reset_request(token):
    _current.reset(token)


def current_request():
    return _current.get()


def client_ip(request):
    if getattr(settings, "AUDIT_TRUST_PROXY", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()[:45]
    return (request.META.get("REMOTE_ADDR") or "")[:45]


def _mask_cnic(text):
    """CNIC numbers never go into the log, wherever they appear in the text."""
    return CNIC_RE.sub("*****-*******-*", text)


def _text(obj):
    try:
        return _mask_cnic(str(obj))[:200]
    except Exception:
        return f"{obj._meta.label} #{obj.pk}"


def record(action, *, user=None, request=None, obj=None, username="", details="", changes=None):
    """Add one event. The user and IP come from the current request when it is not given."""
    request = request or current_request()
    if user is None and request is not None:
        candidate = getattr(request, "user", None)
        if candidate is not None and candidate.is_authenticated:
            user = candidate
    try:
        with transaction.atomic():
            AuditEvent.objects.create(
                user=user, username=(user.username if user else username)[:150],
                role=(getattr(user, "role", "") if user else "")[:20], action=action,
                object_type=obj._meta.label[:60] if obj is not None else "",
                object_id=str(obj.pk)[:40] if obj is not None and obj.pk is not None else "",
                object_repr=_text(obj) if obj is not None else "",
                details=_mask_cnic(details or "")[:1000],
                changes=[{k: _mask_cnic(str(v))[:80] for k, v in c.items()} for c in (changes or [])][:40],
                ip=client_ip(request) if request is not None else "",
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:200] if request is not None else "")
    except Exception:
        log.exception("Could not write the audit log")