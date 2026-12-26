"""Module 2: Society management (profile, phases, blocks). Kept separate from society/views.py."""
from django.contrib import messages
from django.db.models import Count, Q
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from .middleware import SESSION_KEY
from .models import Block, Phase, Plot, Society
from .setup_forms import BlockForm, PhaseForm, SocietyForm

HOME = "setup:overview"


def _society():
    from .scope import current_society

    return current_society()


def _owner(user):
    """Only a super admin may create or delete whole societies."""
    return user.is_superuser or user.role == "super_admin"


@module_required("society_view")
def overview(request):
    society = _society()
    phases = []
    totals = {"phases": 0, "blocks": 0, "plots": 0, "available": 0}
    if society:
        counts = Plot.objects.filter(block__phase__society=society).values("block_id").annotate(
            total=Count("id"),
            available=Count("id", filter=Q(status=Plot.Status.AVAILABLE)),
            sold=Count("id", filter=Q(status=Plot.Status.SOLD)),
        )
        by_block = {row["block_id"]: row for row in counts}
        for phase in society.phases.prefetch_related("blocks"):
            blocks = []
            for block in phase.blocks.all():
                row = by_block.get(block.pk, {"total": 0, "available": 0, "sold": 0})
                blocks.append({"obj": block, "total": row["total"], "available": row["available"], "sold": row["sold"]})
                totals["plots"] += row["total"]
                totals["available"] += row["available"]
            totals["blocks"] += len(blocks)
            phases.append({"obj": phase, "blocks": blocks, "plots": sum(b["total"] for b in blocks)})
        totals["phases"] = len(phases)
    return render(request, "society/setup_overview.html", {
        "soc": society, "phases": phases, "totals": totals, "can_manage": request.user.has_module("society_manage"),
    })


def _form_page(request, form, title, subtitle="", back=HOME):
    return render(request, "society/setup_form.html", {"form": form, "title": title, "subtitle": subtitle, "back": back})


@module_required("society_manage")
def edit_profile(request):
    society = _society()
    form = SocietyForm(request.POST or None, request.FILES or None, instance=society)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Society profile saved.")
        return redirect(HOME)
    return _form_page(request, form, "Society profile", "Name, contact details and rules shown across the system.")


@module_required("society_manage")
def phase_create(request):
    society = _society()
    if not society:
        messages.error(request, "Create the society profile first.")
        return redirect("setup:edit_profile")
    form = PhaseForm(request.POST or None, instance=Phase(society=society))
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Phase '{form.instance.name}' added.")
        return redirect(HOME)
    return _form_page(request, form, "Add phase")


@module_required("society_manage")
def phase_edit(request, pk):
    phase = get_object_or_404(Phase, pk=pk)
    form = PhaseForm(request.POST or None, instance=phase)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Phase renamed.")
        return redirect(HOME)
    return _form_page(request, form, f"Rename {phase.name}")


@module_required("society_manage")
@require_POST
def phase_delete(request, pk):
    phase = get_object_or_404(Phase, pk=pk)
    if phase.blocks.exists():
        messages.error(request, "Remove or move the blocks of this phase first.")
    else:
        phase.delete()
        messages.success(request, "Phase deleted.")
    return redirect(HOME)


@module_required("society_manage")
def block_create(request):
    society = _society()
    initial = {}
    if request.GET.get("phase", "").isdigit():
        initial["phase"] = request.GET["phase"]
    form = BlockForm(request.POST or None, society=society, initial=initial)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Block '{form.instance.name}' added.")
        return redirect(HOME)
    return _form_page(request, form, "Add block", "Plots are created inside a block.")


@module_required("society_manage")
def block_edit(request, pk):
    block = get_object_or_404(Block, pk=pk)
    form = BlockForm(request.POST or None, instance=block, society=_society())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Block updated.")
        return redirect(HOME)
    return _form_page(request, form, f"Edit {block.name}")


@module_required("society_manage")
@require_POST
def block_delete(request, pk):
    block = get_object_or_404(Block, pk=pk)
    if block.plots.exists():
        messages.error(request, f"{block.name} still has {block.plots.count()} plot(s). A block with plots cannot be deleted.")
    else:
        block.delete()
        messages.success(request, "Block deleted.")
    return redirect(HOME)


def _usage(society):
    """How much data a society holds (counted without the society filter)."""
    from crm.models import Lead
    from documents.models import SocietyDocument
    from finance.models import JournalEntry
    from operations.models import MaintenanceExpense, Visitor
    from portal.models import Announcement
    from sales.models import Customer
    from staff.models import Employee

    return {
        "phases": Phase._base_manager.filter(society=society).count(),
        "plots": Plot._base_manager.filter(block__phase__society=society).count(),
        "members": Customer._base_manager.filter(society=society).count(),
        "leads": Lead._base_manager.filter(society=society).count(),
        "staff": Employee._base_manager.filter(society=society).count(),
        "vouchers": JournalEntry._base_manager.filter(society=society).count(),
        "other": (Visitor._base_manager.filter(society=society).count()
                  + MaintenanceExpense._base_manager.filter(society=society).count()
                  + SocietyDocument._base_manager.filter(society=society).count()
                  + Announcement._base_manager.filter(society=society).count()),
    }


@module_required("society_view")
def society_list(request):
    rows = []
    for item in request.societies:
        usage = _usage(item)
        rows.append({"obj": item, "usage": usage, "active": request.society and item.pk == request.society.pk,
                     "empty": not any(usage.values())})
    return render(request, "society/societies.html", {
        "rows": rows, "can_manage": request.user.has_module("society_manage"), "owner": _owner(request.user)})


@module_required("society_manage")
def society_create(request):
    if not _owner(request.user):
        raise PermissionDenied
    form = SocietyForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        society = form.save()
        request.session[SESSION_KEY] = society.pk
        messages.success(request, f"{society.name} created and selected. Add its phases and blocks next.")
        return redirect(HOME)
    return _form_page(request, form, "Add a society", "Each society has its own plots, members, payments, staff and accounts.",
                      back="setup:societies")


@module_required("society_manage")
def society_edit(request, pk):
    society = get_object_or_404(Society, pk=pk)
    if society not in request.societies:
        raise PermissionDenied
    form = SocietyForm(request.POST or None, request.FILES or None, instance=society)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{society.name} saved.")
        return redirect("setup:societies")
    return _form_page(request, form, f"Edit {society.name}", back="setup:societies")


@module_required("society_manage")
@require_POST
def society_delete(request, pk):
    if not _owner(request.user):
        raise PermissionDenied
    society = get_object_or_404(Society, pk=pk)
    if request.society and society.pk == request.society.pk:
        messages.error(request, "Switch to another society first. The active society cannot be deleted.")
    elif any(_usage(society).values()):
        messages.error(request, f"{society.name} still holds data (phases, plots, members, staff or records), so it cannot be deleted.")
    else:
        name = society.name
        society.delete()
        messages.success(request, f"Society {name} deleted.")
    return redirect("setup:societies")
