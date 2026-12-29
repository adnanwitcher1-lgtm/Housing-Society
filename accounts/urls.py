from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="registration/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("permissions/", views.permission_editor, name="permissions"),
    path("permissions/plot-change/", views.plot_change_users, name="plot_change_users"),
    path("permissions/save/", views.permission_save, name="permission_save"),
    path("permissions/reset/", views.permission_reset, name="permission_reset"),
]
