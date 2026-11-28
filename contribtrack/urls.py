from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("allauth.urls")),
    path("dashboard/sync/", include("contributions.urls")),
    path("dashboard/", include("accounts.urls")),
    path("", include("core.urls")),
]
