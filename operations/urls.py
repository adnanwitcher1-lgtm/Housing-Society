from django.urls import path

from . import maintenance_views, possession_views, views

app_name = "operations"

urlpatterns = [
    # Complaints & maintenance
    path("complaints/", views.complaint_list, name="complaint_list"),
    path("complaints/<int:pk>/", views.complaint_detail, name="complaint_detail"),
    path("complaints/<int:pk>/update/", views.complaint_update, name="complaint_update"),
    path("complaints/<int:pk>/delete/", views.complaint_delete, name="complaint_delete"),
    # Security & visitors
    path("gate/", views.gate_log, name="gate_log"),
    path("gate/pass/<int:pk>/<str:action>/", views.pass_action, name="pass_action"),
    path("gate/visitor/<int:pk>/<str:action>/", views.visitor_action, name="visitor_action"),
    # Property transfer
    path("transfers/", views.transfer_list, name="transfer_list"),
    path("transfers/new/", views.transfer_create, name="transfer_create"),
    path("transfers/<int:pk>/", views.transfer_detail, name="transfer_detail"),
    path("transfers/<int:pk>/delete/", views.transfer_delete, name="transfer_delete"),
    path("transfers/<int:pk>/<str:action>/", views.transfer_action, name="transfer_action"),
    path("transfers/<int:pk>/letter.pdf", views.transfer_letter, name="transfer_letter"),
    # Possession
    path("possession/", possession_views.possession_list, name="possession_list"),
    path("possession/new/", possession_views.possession_create, name="possession_create"),
    path("possession/<int:pk>/", possession_views.possession_detail, name="possession_detail"),
    path("possession/<int:pk>/delete/", possession_views.possession_delete, name="possession_delete"),
    path("possession/<int:pk>/<str:action>/", possession_views.possession_action, name="possession_action"),
    path("possession/<int:pk>/letter.pdf", possession_views.possession_letter, name="possession_letter"),
    # Maintenance billing
    path("maintenance/", maintenance_views.bill_list, name="maintenance_list"),
    path("maintenance/generate/", maintenance_views.generate, name="maintenance_generate"),
    path("maintenance/expenses/", maintenance_views.expense_list, name="maintenance_expenses"),
    path("maintenance/bills/<int:pk>/", maintenance_views.bill_detail, name="maintenance_bill"),
    path("maintenance/bills/<int:pk>/<str:action>/", maintenance_views.bill_action, name="maintenance_bill_action"),
]