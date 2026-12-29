from django.urls import path

from . import views

app_name = "sales"

urlpatterns = [
    path("customers/", views.customer_list, name="customer_list"),
    path("customers/new/", views.customer_create, name="customer_create"),
    path("customers/<int:pk>/", views.customer_detail, name="customer_detail"),
    path("customers/<int:pk>/edit/", views.customer_update, name="customer_update"),
    path("customers/<int:pk>/delete/", views.customer_delete, name="customer_delete"),
    path("customers/<int:pk>/ledger/", views.customer_ledger, name="customer_ledger"),
    path("bookings/", views.booking_list, name="booking_list"),
    path("bookings/<int:pk>/change-plot/", views.booking_change_plot, name="booking_change_plot"),
    path("bookings/<int:pk>/note-number/", views.booking_note_number, name="booking_note_number"),
    path("bookings/new/", views.booking_create, name="booking_create"),
    path("bookings/<int:pk>/", views.booking_detail, name="booking_detail"),
    path("bookings/<int:pk>/cancel/", views.booking_cancel, name="booking_cancel"),
    path("bookings/<int:pk>/print/", views.booking_print, name="booking_print"),
    path("bookings/<int:pk>/statement/", views.installment_statement, name="installment_statement"),
    path("payments/", views.payment_list, name="payment_list"),
    path("recovery/", views.recovery_voucher, name="recovery"),
    path("vouchers/<int:pk>/", views.voucher_print, name="voucher_print"),
    path("bookings/<int:pk>/receipt/", views.booking_receipt, name="booking_receipt"),
    path("payments/record/<int:installment_id>/", views.payment_record, name="payment_record"),
    path("payments/<int:pk>/verify/", views.payment_verify, name="payment_verify"),
    path("payments/<int:pk>/reject/", views.payment_reject, name="payment_reject"),
    path("payments/<int:pk>/refund/", views.payment_refund, name="payment_refund"),
    path("receipts/<int:pk>.pdf", views.receipt_pdf, name="receipt_pdf"),
    path("verify/<str:token>/", views.receipt_verify, name="receipt_verify"),
]
