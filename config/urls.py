from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("", include("sales.urls")),
    path("", include("operations.urls")),
    path("", include("crm.urls")),
    path("", include("portal.urls")),
    path("society-setup/", include("society.setup_urls")),
    path("", include("society.urls")),
    path("reports/", include("reports.urls")),
    path("notifications/", include("notifications.urls")),
    path("finance/", include("finance.urls")),
    path("staff/", include("staff.urls")),
    path("documents/", include("documents.urls")),
    path("audit/", include("audit.urls")),
    path("system/", include("backup.urls")),
]
