from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.index, name="index"),
    path("<str:key>/", views.report, name="report"),
    path("<str:key>/export.xlsx", views.export, name="export"),
]