from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import services
from .forms import FollowUpForm, LeadForm, VisitForm
from .models import FollowUp, Lead, LeadActivity, SiteVisit


def _err(error):
    return " ".join(error.messages)


def visible_leads(user):
    qs = Lead.objects.select_related("assigned_to", "interested_plot")
    if user.has_module("crm_all"):
        return qs
    return qs.filter(assigned_to=user)


def _lead_for(request, pk):
    return get_object_or_404(visible_leads(request.user), pk=pk)


def _need_manage(request):
    if not request.user.has_module("crm_manage"):
        raise PermissionDenied


# ---------------------------------------------------------------- list / pipeline

@module_required("crm_view")
def lead_list(request):
    qs = visible_leads(request.user)
    status = request.GET.get("status", "")
    source = request.GET.get("source", "")
    temp = request.GET.get("temp", "")
    owner = request.GET.get("owner", "")
    query = request.GET.get("q", "").strip()
    sort = request.GET.get("sort", "")

    counts = {r["status"]: r["n"] for r in qs.values("status").annotate(n=Count("id"))}
    base_count = sum(counts.values())
    if status in Lead.Status.values:
        qs = qs.filter(status=status)
    if source in Lead.Source.values:
        qs = qs.filter(source=source)
    if temp in Lead.Temperature.values:
        qs = qs.filter(temperature=temp)
    if owner == "none":
        qs = qs.filter(assigned_to__isnull=True)
    elif owner.isdigit() and request.user.has_module("crm_all"):
        qs = qs.filter(assigned_to_id=owner)
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(phone__icontains=query) | Q(email__icontains=query))

    if sort == "score":
        qs = qs.order_by("-score", "-created_at")

    return render(request, "crm/lead_list.html", {
        "leads": qs[:300], "counts": counts, "total": base_count,
        "open_count": sum(counts.get(s, 0) for s in Lead.OPEN_STATUSES),
        "statuses": Lead.Status.choices, "sources": Lead.Source.choices, "temps": Lead.Temperature.choices,
        "team": services.sales_team(), "selected_status": status, "selected_source": source,
        "selected_temp": temp, "selected_owner": owner, "q": query, "sort": sort,
        "can_all": request.user.has_module("crm_all"),
    })


@module_required("crm_view")
def pipeline(request):
    leads = list(visible_leads(request.user).filter(status__in=Lead.PIPELINE))
    columns = []
    for value, label in Lead.Status.choices:
        if value == "lost":
            continue
        items = [l for l in leads if l.status == value]
        columns.append({"value": value, "label": label, "leads": items, "count": len(items)})
    return render(request, "crm/pipeline.html", {"columns": columns})


# ---------------------------------------------------------------- create / edit

@module_required("crm_manage")
def lead_create(request):
    can_assign = request.user.has_module("crm_assign")
    form = LeadForm(request.POST or None, team=services.sales_team(), can_assign=can_assign)
    if request.method == "POST" and form.is_valid():
        data = {k: v for k, v in form.cleaned_data.items() if k != "assigned_to"}
        owner = form.cleaned_data.get("assigned_to")
        if not owner and request.user.role == "sales_executive":
            owner = request.user  # an executive who enters a lead keeps it
        try:
            lead = services.create_lead(request.user, assign_to=owner, **data)
        except services.DuplicateLead as dup:
            messages.warning(request, f"{_err(dup)} The repeat enquiry was added to its history instead.")
            return redirect("crm:lead_detail", pk=dup.lead.pk) if visible_leads(request.user).filter(pk=dup.lead.pk).exists() else redirect("crm:lead_list")
        messages.success(request, f"Lead {lead.reference} created" + (f" and assigned to {lead.assigned_to.get_full_name() or lead.assigned_to.username}." if lead.assigned_to else "."))
        return redirect("crm:lead_detail", pk=lead.pk)
    return render(request, "crm/lead_form.html", {"form": form, "title": "New lead"})


@module_required("crm_manage")
def lead_edit(request, pk):
    lead = _lead_for(request, pk)
    form = LeadForm(request.POST or None, instance=lead)
    if request.method == "POST" and form.is_valid():
        dup = services.find_duplicate(form.cleaned_data["phone"], exclude_pk=lead.pk)
        if dup:
            form.add_error("phone", f"Another lead already uses this number: {dup.reference} ({dup.name}).")
        else:
            form.save()
            services.log(lead, request.user, "note", "Lead details edited.")
            messages.success(request, "Lead updated.")
            return redirect("crm:lead_detail", pk=lead.pk)
    return render(request, "crm/lead_form.html", {"form": form, "title": f"Edit {lead.reference}", "lead": lead})


# ---------------------------------------------------------------- detail + actions

@module_required("crm_view")
def lead_detail(request, pk):
    lead = _lead_for(request, pk)
    user = request.user
    return render(request, "crm/lead_detail.html", {
        "lead": lead,
        "activities": lead.activities.select_related("user")[:60],
        "followups": lead.followups.select_related("assigned_to"),
        "visits": lead.visits.select_related("plot"),
        "followup_form": FollowUpForm(initial={"due_at": (timezone.localtime() + timedelta(days=1)).replace(hour=11, minute=0).strftime("%Y-%m-%dT%H:%M")}),
        "visit_form": VisitForm(),
        "statuses": [(v, l) for v, l in Lead.Status.choices if v != lead.status],
        "temps": Lead.Temperature.choices,
        "outcomes": LeadActivity.Outcome.choices,
        "responses": LeadActivity.Response.choices,
        "team": services.sales_team(),
        "can_manage": user.has_module("crm_manage"),
        "can_assign": user.has_module("crm_assign"),
        "stage_range": range(1, 6),
        "pipeline_labels": [dict(Lead.Status.choices)[s] for s in Lead.PIPELINE],
    })


def _run(request, lead, func, ok_message):
    try:
        func()
        messages.success(request, ok_message)
    except ValidationError as error:
        messages.error(request, _err(error))
    return redirect("crm:lead_detail", pk=lead.pk)


@require_POST
@module_required("crm_manage")
def lead_status(request, pk):
    lead = _lead_for(request, pk)
    return _run(request, lead, lambda: services.change_status(
        lead, request.user, request.POST.get("status", ""), request.POST.get("lost_reason", ""),
        can_reopen=request.user.has_module("crm_assign")), "Status updated.")


@require_POST
@module_required("crm_manage")
def lead_temperature(request, pk):
    lead = _lead_for(request, pk)
    return _run(request, lead, lambda: services.set_temperature(lead, request.user, request.POST.get("temperature", "")), "Updated.")


@require_POST
@module_required("crm_assign")
def lead_assign(request, pk):
    lead = _lead_for(request, pk)
    uid = request.POST.get("assigned_to", "")
    target = services.sales_team().filter(pk=uid).first() if uid.isdigit() else None
    if request.POST.get("auto") == "1":
        target = services.next_in_rotation()
    if not target:
        messages.error(request, "Choose a sales executive.")
        return redirect("crm:lead_detail", pk=lead.pk)
    changed = services.assign_lead(lead, target, request.user, automatic=request.POST.get("auto") == "1")
    messages.success(request, "Lead assigned." if changed else "That executive already owns this lead.")
    return redirect("crm:lead_detail", pk=lead.pk)


@require_POST
@module_required("crm_manage")
def lead_note(request, pk):
    lead = _lead_for(request, pk)
    return _run(request, lead, lambda: services.add_note(
        lead, request.user, request.POST.get("text", ""), call=request.POST.get("kind") == "call",
        outcome=request.POST.get("outcome", ""), response=request.POST.get("response", "")), "Saved.")


@require_POST
@module_required("crm_manage")
def followup_add(request, pk):
    lead = _lead_for(request, pk)
    form = FollowUpForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid follow-up date and time.")
        return redirect("crm:lead_detail", pk=lead.pk)
    due = timezone.make_aware(form.cleaned_data["due_at"]) if timezone.is_naive(form.cleaned_data["due_at"]) else form.cleaned_data["due_at"]
    return _run(request, lead, lambda: services.add_followup(lead, request.user, due, form.cleaned_data["note"]), "Follow-up added.")


@require_POST
@module_required("crm_manage")
def followup_done(request, pk):
    fu = get_object_or_404(FollowUp.objects.filter(lead__in=visible_leads(request.user)), pk=pk)
    return _run(request, fu.lead, lambda: services.complete_followup(fu, request.user), "Follow-up marked done.")


@require_POST
@module_required("crm_manage")
def visit_add(request, pk):
    lead = _lead_for(request, pk)
    form = VisitForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid visit date and time.")
        return redirect("crm:lead_detail", pk=lead.pk)
    when = timezone.make_aware(form.cleaned_data["scheduled_at"]) if timezone.is_naive(form.cleaned_data["scheduled_at"]) else form.cleaned_data["scheduled_at"]
    return _run(request, lead, lambda: services.schedule_visit(lead, request.user, when, form.cleaned_data["plot"]), "Site visit scheduled.")


@require_POST
@module_required("crm_manage")
def visit_update(request, pk):
    visit = get_object_or_404(SiteVisit.objects.filter(lead__in=visible_leads(request.user)), pk=pk)
    return _run(request, visit.lead, lambda: services.update_visit(visit, request.user, request.POST.get("status", ""), request.POST.get("feedback", "")), "Visit updated.")


# ---------------------------------------------------------------- follow-up desk

@module_required("crm_view")
def followup_list(request):
    now = timezone.now()
    end_today = timezone.localtime().replace(hour=23, minute=59, second=59)
    qs = FollowUp.objects.filter(done=False, lead__in=visible_leads(request.user)).select_related("lead", "assigned_to")
    if not request.user.has_module("crm_all"):
        qs = qs.filter(assigned_to=request.user)
    visits = SiteVisit.objects.filter(status="scheduled", scheduled_at__gte=now - timedelta(hours=12),
                                      lead__in=visible_leads(request.user)).select_related("lead", "plot").order_by("scheduled_at")[:20]
    return render(request, "crm/followups.html", {
        "overdue": qs.filter(due_at__lt=now), "today": qs.filter(due_at__gte=now, due_at__lte=end_today),
        "later": qs.filter(due_at__gt=end_today)[:30], "visits": visits,
    })

@module_required("crm_manage")
@require_POST
def lead_delete(request, pk):
    lead = get_object_or_404(Lead, pk=pk)
    user = request.user
    if not (user.has_module("crm_all") or lead.assigned_to_id == user.pk or lead.created_by_id == user.pk):
        raise PermissionDenied
    if lead.customer_id:
        messages.error(request, "This lead was converted into a customer, so it cannot be deleted.")
        return redirect("crm:lead_detail", pk=pk)
    name = lead.name
    lead.delete()
    messages.success(request, f"Lead {name} deleted.")
    return redirect("crm:lead_list")
