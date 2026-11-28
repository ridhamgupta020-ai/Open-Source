from django.urls import path

from contributions import views

app_name = "contributions"

urlpatterns = [
    path("", views.start_sync, name="sync_start"),
    path("batch/", views.sync_batch, name="sync_batch"),
]
