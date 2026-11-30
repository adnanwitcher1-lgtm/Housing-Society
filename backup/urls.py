from django.urls import path

from . import views

app_name = "backup"

urlpatterns = [
    path("", views.status, name="status"),
    path("backup/", views.backup_now, name="backup_now"),
    path("integrations/", views.integrations_page, name="integrations"),
]