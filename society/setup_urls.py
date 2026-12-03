from django.urls import path

from . import setup_views as v

app_name = "setup"

urlpatterns = [
    path("", v.overview, name="overview"),
    path("profile/", v.edit_profile, name="edit_profile"),
    path("societies/", v.society_list, name="societies"),
    path("societies/new/", v.society_create, name="society_create"),
    path("societies/<int:pk>/edit/", v.society_edit, name="society_edit"),
    path("societies/<int:pk>/delete/", v.society_delete, name="society_delete"),
    path("phase/new/", v.phase_create, name="phase_create"),
    path("phase/<int:pk>/edit/", v.phase_edit, name="phase_edit"),
    path("phase/<int:pk>/delete/", v.phase_delete, name="phase_delete"),
    path("block/new/", v.block_create, name="block_create"),
    path("block/<int:pk>/edit/", v.block_edit, name="block_edit"),
    path("block/<int:pk>/delete/", v.block_delete, name="block_delete"),
]
