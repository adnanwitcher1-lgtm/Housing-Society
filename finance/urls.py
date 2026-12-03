from django.urls import path

from . import views

app_name = "finance"

urlpatterns = [
    path("", views.home, name="home"),
    path("voucher/new/", views.voucher_new, name="voucher_new"),
    path("entries/", views.entries, name="entries"),
    path("entries/<int:pk>/", views.entry_detail, name="entry"),
    path("entries/<int:pk>/reverse/", views.entry_reverse, name="entry_reverse"),
    path("accounts/", views.accounts, name="accounts"),
    path("accounts/<int:pk>/toggle/", views.account_toggle, name="account_toggle"),
    path("ledger/", views.ledger, name="ledger"),
    path("monthly/", views.monthly, name="monthly"),
    path("monthly/report.pdf", views.monthly_pdf, name="monthly_pdf"),
    path("monthly/close/", views.month_close, name="month_close"),
    path("monthly/<int:pk>/reopen/", views.month_reopen, name="month_reopen"),
    path("archive/", views.archive, name="archive"),
    path("post-missing/", views.post_missing, name="post_missing"),
]