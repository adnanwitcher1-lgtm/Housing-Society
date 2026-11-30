from django.contrib import admin

from .models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "channel", "recipient", "status", "attempts")
    list_filter = ("status", "channel", "kind")
    search_fields = ("recipient", "body")