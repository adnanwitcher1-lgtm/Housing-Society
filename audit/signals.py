"""Automatic audit events: logins and changes to the important models."""
from django.apps import apps
from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .services import record

EXCLUDED = {"updated_at", "created_at", "last_login"}
SENSITIVE = {"cnic", "nominee_cnic"}          # the fact of a change is logged, never the numbers


def _show(value):
    return "empty" if value in (None, "") else str(value)[:60]


def _changes(instance, old):
    lines, structured = [], []
    for field in instance._meta.concrete_fields:
        if field.primary_key or field.name in EXCLUDED:
            continue
        before, after = old.get(field.attname), getattr(instance, field.attname)
        if before == after:
            continue
        if field.name == "password":
            lines.append("password changed")
            structured.append({"field": "password", "old": "", "new": "changed"})
        elif field.name in SENSITIVE:
            lines.append(f"{field.name} changed")
            structured.append({"field": field.name, "old": "", "new": "changed"})
        else:
            lines.append(f"{field.name}: {_show(before)} -> {_show(after)}")
            structured.append({"field": field.name, "old": _show(before), "new": _show(after)})
    return lines, structured


def _pre_save(sender, instance, raw=False, **kwargs):
    instance._audit_old = None
    if raw or instance.pk is None:
        return
    instance._audit_old = sender._default_manager.filter(pk=instance.pk).values().first()


def _post_save(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    if created:
        record("create", obj=instance, details="Created")
        return
    old = getattr(instance, "_audit_old", None)
    if not old:
        return
    lines, structured = _changes(instance, old)
    if lines:                                      # a save that changed nothing (or only last_login) is not an event
        record("update", obj=instance, details="; ".join(lines), changes=structured)


def _post_delete(sender, instance, **kwargs):
    record("delete", obj=instance, details="Deleted")


def connect():
    for label in getattr(settings, "AUDIT_MODELS", []):
        model = apps.get_model(label)
        uid = model._meta.label
        pre_save.connect(_pre_save, sender=model, dispatch_uid=f"audit-pre-{uid}")
        post_save.connect(_post_save, sender=model, dispatch_uid=f"audit-post-{uid}")
        post_delete.connect(_post_delete, sender=model, dispatch_uid=f"audit-del-{uid}")


@receiver(user_logged_in)
def _logged_in(sender, request, user, **kwargs):
    record("login", user=user, request=request)


@receiver(user_logged_out)
def _logged_out(sender, request, user, **kwargs):
    if user is not None:
        record("logout", user=user, request=request)


@receiver(user_login_failed)
def _login_failed(sender, credentials, request=None, **kwargs):
    # only the username is kept: the password that was tried is never stored
    record("login_failed", request=request, username=str(credentials.get("username", "")))