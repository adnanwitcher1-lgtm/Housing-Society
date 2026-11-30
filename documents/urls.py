from django.urls import path

from . import file_views, views

app_name = "documents"

urlpatterns = [
    path("", views.home, name="home"),
    path("booking/<int:pk>/", views.booking_documents, name="booking"),
    path("booking/<int:pk>/issue/<str:doc_type>/", views.issue, name="issue"),
    path("<int:pk>/revoke/", views.revoke, name="revoke"),
    path("<int:pk>/document.pdf", views.pdf, name="pdf"),
    path("verify/<str:token>/", views.verify, name="verify"),
    path("files/customer/<int:pk>/<str:kind>/", file_views.customer_file, name="customer_file"),
    path("legal/", file_views.legal_list, name="legal"),
    path("legal/new/", file_views.legal_new, name="legal_new"),
    path("legal/<int:pk>/download/", file_views.legal_download, name="legal_download"),
    path("legal/<int:pk>/archive/", file_views.legal_archive, name="legal_archive"),
]