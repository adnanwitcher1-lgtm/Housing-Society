"""Society-wise data separation.

The active society of the current request lives in a context variable (set by CurrentSocietyMiddleware).
Every ScopedManager narrows its model to that society automatically, so a view that asks for
`Plot.objects.all()` only ever sees the plots of the society the user is working in.
Outside a request (management commands, cron jobs, tests) no society is active and nothing is narrowed.
"""
import contextvars

from django.db import models
from django.db.models import Q

_current = contextvars.ContextVar("current_society_id", default=None)


def set_current(society_id):
    return _current.set(society_id)


def reset_current(token):
    _current.reset(token)


def current_society_id():
    return _current.get()


def current_society():
    """The active Society object; outside a request, the first society (single-society behaviour)."""
    from .models import Society

    sid = _current.get()
    if sid:
        found = Society.objects.filter(pk=sid).first()
        if found:
            return found
    return Society.objects.order_by("pk").first()


class ScopedManager(models.Manager):
    """Filter by the active society through one or more lookup paths (several paths = any of them matches).

    allow_empty=True also keeps rows where every path is empty (e.g. a notification with no customer or lead)."""

    def __init__(self, *paths, allow_empty=False):
        super().__init__()
        self.paths = paths
        self.allow_empty = allow_empty

    def get_queryset(self):
        queryset = super().get_queryset()
        sid = _current.get()
        if not sid:
            return queryset
        condition = Q()
        for path in self.paths:
            condition |= Q(**{path: sid})
        if self.allow_empty:
            empty = Q()
            for path in self.paths:
                empty &= Q(**{f"{path}__isnull": True})
            condition |= empty
        return queryset.filter(condition)
