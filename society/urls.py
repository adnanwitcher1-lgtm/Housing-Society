from django.urls import path

from . import views

app_name = "society"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("switch-society/", views.switch_society, name="switch"),
    path("plots/", views.plot_map, name="plot_map"),
    path("plots/new/", views.plot_create, name="plot_create"),
    path("plots/<int:pk>/", views.plot_detail, name="plot_detail"),
    path("plots/<int:pk>/edit/", views.plot_update, name="plot_update"),
    path("plots/<int:pk>/delete/", views.plot_delete, name="plot_delete"),
]
