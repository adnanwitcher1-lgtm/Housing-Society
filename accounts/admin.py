from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class EstateUserAdmin(UserAdmin):
    list_display = ("username", "get_full_name", "role", "phone", "is_active")
    list_filter = ("role", "is_active")
    fieldsets = UserAdmin.fieldsets + (("Society access", {"fields": ("role", "phone", "societies")}),)
    filter_horizontal = ("societies", "groups", "user_permissions")
    add_fieldsets = UserAdmin.add_fieldsets + (("Society access", {"fields": ("role", "phone", "societies")}),)
