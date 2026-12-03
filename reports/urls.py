from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.index, name="index"),
    path("list/<str:kind>.pdf", views.list_pdf, name="list_pdf"),
    path("<str:key>/report.pdf", views.report_pdf, name="report_pdf"),
    path("<str:key>/", views.report, name="report"),
    path("<str:key>/export.xlsx", views.export, name="export"),
]