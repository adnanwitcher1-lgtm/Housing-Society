from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import module_required

from . import inbox
from .views import visible_leads


def _chat_lead(request, pk):
    return get_object_or_404(visible_leads(request.user), pk=pk, wa_last_message_at__isnull=False)


@module_required("crm_view")
def inbox_list(request):
    leads = visible_leads(request.user).filter(wa_last_message_at__isnull=False).order_by("-wa_last_message_at")[:200]
    return render(request, "crm/inbox.html", {"leads": leads})


@module_required("crm_view")
def chat(request, pk):
    lead = _chat_lead(request, pk)
    inbox.mark_read(lead)
    return render(request, "crm/chat.html", {
        "lead": lead, "thread": inbox.thread(lead), "window_open": inbox.window_open(lead),
        "can_manage": request.user.has_module("crm_manage"),
    })


@require_POST
@module_required("crm_manage")
def chat_reply(request, pk):
    lead = _chat_lead(request, pk)
    try:
        inbox.send_reply(lead, request.user, request.POST.get("text", ""))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect("crm:chat", pk=lead.pk)


@require_POST
@module_required("crm_manage")
def chat_mode(request, pk):
    lead = _chat_lead(request, pk)
    if request.POST.get("mode") == "ai":
        inbox.give_back_to_ai(lead, request.user)
    else:
        inbox.hand_over(lead, request.user, f"Chat taken over by {request.user.get_full_name() or request.user.username}.")
    return redirect("crm:chat", pk=lead.pk)