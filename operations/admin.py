from django.contrib import admin

from .models import Complaint, ComplaintUpdate, GatePass, PropertyTransfer, Visitor


class ComplaintUpdateInline(admin.TabularInline):
    model = ComplaintUpdate
    extra = 0
    readonly_fields = ("user", "note", "created_at")
    can_delete = False


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "category", "priority", "status", "assigned_to", "created_at")
    list_filter = ("status", "category", "priority")
    inlines = [ComplaintUpdateInline]


@admin.register(GatePass)
class GatePassAdmin(admin.ModelAdmin):
    list_display = ("guest_name", "customer", "visit_date", "status", "entered_at", "exited_at")
    list_filter = ("status",)


@admin.register(Visitor)
class VisitorAdmin(admin.ModelAdmin):
    list_display = ("visitor_name", "host", "purpose", "status", "entered_at", "exited_at")
    list_filter = ("status",)
    search_fields = ("visitor_name", "cnic", "vehicle_no")


@admin.register(PropertyTransfer)
class PropertyTransferAdmin(admin.ModelAdmin):
    list_display = ("reference", "booking", "from_customer", "new_owner_name", "status", "fee_amount", "created_at")
    list_filter = ("status",)
