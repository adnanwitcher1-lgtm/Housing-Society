from datetime import date

from django.db.models import Q
from django.shortcuts import render

from accounts.permissions import module_required

from .models import AuditEvent


def _day(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@module_required("audit_view")
def log_list(request):
    q = request.GET.get("q", "").strip()
    username = request.GET.get("user", "").strip()
    action = request.GET.get("action", "")
    object_type = request.GET.get("type", "")
    d_from, d_to = _day(request.GET.get("from")), _day(request.GET.get("to"))
    events = AuditEvent.objects.all()
    if action in AuditEvent.Action.values:
        events = events.filter(action=action)
    if object_type:
        events = events.filter(object_type=object_type)
    if username:
        events = events.filter(username__iexact=username)
    if q:
        events = events.filter(Q(details__icontains=q) | Q(object_repr__icontains=q) | Q(username__icontains=q))
    if d_from:
        events = events.filter(created_at__date__gte=d_from)
    if d_to:
        events = events.filter(created_at__date__lte=d_to)
    return render(request, "audit/log.html", {
        "events": events[:300], "total": events.count(), "q": q, "username": username, "selected_action": action,
        "selected_type": object_type, "d_from": d_from, "d_to": d_to, "actions": AuditEvent.Action.choices,
        "types": AuditEvent.objects.exclude(object_type="").values_list("object_type", flat=True).distinct().order_by("object_type"),
    })