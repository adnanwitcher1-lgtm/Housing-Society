from django.contrib import admin

from .models import Booking, Customer, Installment, Payment


class InstallmentInline(admin.TabularInline):
    model = Installment
    extra = 0


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("full_name", "cnic", "phone")
    search_fields = ("full_name", "cnic", "phone")


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "plot", "status", "total_price", "booking_date")
    list_filter = ("status", "plan_type")
    inlines = [InstallmentInline]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "booking", "amount", "method", "status", "paid_on")
    list_filter = ("status", "method")
