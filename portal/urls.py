from django.urls import path

from . import views

app_name = "portal"

urlpatterns = [
    path("portal/", views.home, name="home"),
    path("portal/pay/<int:installment_id>/", views.pay, name="pay"),
    path("portal/complaint/", views.complaint_create, name="complaint_create"),
    path("portal/gate-pass/", views.gate_pass_create, name="gate_pass_create"),
]
