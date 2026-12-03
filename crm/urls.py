from django.urls import path

from . import inbox_views, meta_webhook, views, webhook

app_name = "crm"

urlpatterns = [
    path("crm/", views.lead_list, name="lead_list"),
    path("crm/pipeline/", views.pipeline, name="pipeline"),
    path("crm/followups/", views.followup_list, name="followups"),
    path("crm/leads/new/", views.lead_create, name="lead_create"),
    path("crm/leads/<int:pk>/", views.lead_detail, name="lead_detail"),
    path("crm/leads/<int:pk>/edit/", views.lead_edit, name="lead_edit"),
    path("crm/leads/<int:pk>/delete/", views.lead_delete, name="lead_delete"),
    path("crm/leads/<int:pk>/status/", views.lead_status, name="lead_status"),
    path("crm/leads/<int:pk>/temperature/", views.lead_temperature, name="lead_temperature"),
    path("crm/leads/<int:pk>/assign/", views.lead_assign, name="lead_assign"),
    path("crm/leads/<int:pk>/note/", views.lead_note, name="lead_note"),
    path("crm/leads/<int:pk>/followup/", views.followup_add, name="followup_add"),
    path("crm/followups/<int:pk>/done/", views.followup_done, name="followup_done"),
    path("crm/leads/<int:pk>/visit/", views.visit_add, name="visit_add"),
    path("crm/visits/<int:pk>/update/", views.visit_update, name="visit_update"),
    path("crm/inbox/", inbox_views.inbox_list, name="inbox"),
    path("crm/inbox/<int:pk>/", inbox_views.chat, name="chat"),
    path("crm/inbox/<int:pk>/reply/", inbox_views.chat_reply, name="chat_reply"),
    path("crm/inbox/<int:pk>/mode/", inbox_views.chat_mode, name="chat_mode"),
    path("webhooks/meta/", meta_webhook.meta_webhook, name="meta_webhook"),
    path("webhooks/whatsapp/", webhook.whatsapp_webhook, name="whatsapp_webhook"),
]