from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .models import RolePermission, User
from .permissions import (ACTION_LABELS, ACTIONS, EDITABLE_ROLES, MODULES, default_actions, role_overrides)


def _super_only(request):
    """The permission editor is for Super Admins only (checked on every request, never just hidden)."""
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login

        return redirect_to_login(request.get_full_path())
    if not request.user.is_all_powerful:
        raise PermissionDenied
    return None


def _role(value):
    return value if value in EDITABLE_ROLES else EDITABLE_ROLES[0]


def permission_editor(request):
    denied = _super_only(request)
    if denied:
        return denied
    role = _role(request.GET.get("role", ""))
    overrides = role_overrides(role)
    rows = []
    for slug, label in MODULES.items():
        current = overrides.get(slug, default_actions(role, slug))
        rows.append({"slug": slug, "label": label, "customised": slug in overrides,
                     "cells": [(a, a in current) for a in ACTIONS]})
    return render(request, "accounts/permissions.html", {
        "role": role, "role_label": dict(User.Role.choices)[role],
        "roles": [(r, dict(User.Role.choices)[r]) for r in EDITABLE_ROLES],
        "rows": rows, "actions": [(a, ACTION_LABELS[a]) for a in ACTIONS]})


@require_POST
def permission_save(request):
    denied = _super_only(request)
    if denied:
        return denied
    role = request.POST.get("role", "")
    if role not in EDITABLE_ROLES:
        raise PermissionDenied
    existing = {row.module: row for row in RolePermission.objects.filter(role=role)}
    for slug in MODULES:
        chosen = {a for a in ACTIONS if request.POST.get(f"{slug}__{a}") == "on"}
        if chosen - {"view"}:
            chosen.add("view")          # you cannot create/edit/delete what you are not allowed to see
        row = existing.get(slug)
        if chosen == default_actions(role, slug):
            if row:
                row.delete()            # back to the built-in default: no override needed
            continue
        if row is None:
            row = RolePermission(role=role, module=slug)
        for action in ACTIONS:
            setattr(row, f"can_{action}", action in chosen)
        row.updated_by = request.user
        row.save()
    messages.success(request, f"Permissions saved for {dict(User.Role.choices)[role]}.")
    return redirect(f"{request.path.rsplit('save/', 1)[0]}?role={role}")


@require_POST
def permission_reset(request):
    denied = _super_only(request)
    if denied:
        return denied
    role = request.POST.get("role", "")
    if role not in EDITABLE_ROLES:
        raise PermissionDenied
    for row in RolePermission.objects.filter(role=role):
        row.delete()
    messages.success(request, f"{dict(User.Role.choices)[role]} is back to the default permissions.")
    return redirect(f"{request.path.rsplit('reset/', 1)[0]}?role={role}")
