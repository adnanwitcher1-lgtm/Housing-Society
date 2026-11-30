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
    path("post-missing/", views.post_missing, name="post_missing"),
]