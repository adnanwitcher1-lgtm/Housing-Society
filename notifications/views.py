from django.db.models import Count
from django.shortcuts import render

from accounts.permissions import module_required

from .models import Notification


@module_required("payments_view")
def log(request):
    status = request.GET.get("status", "")
    items = Notification.objects.select_related("customer")
    if status in Notification.Status.values:
        items = items.filter(status=status)
    counts = dict(Notification.objects.values_list("status").annotate(n=Count("id")))
    return render(request, "notifications/log.html", {"items": items[:200], "counts": counts, "status": status})