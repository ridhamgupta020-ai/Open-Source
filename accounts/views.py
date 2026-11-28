from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from contributions.models import GitHubSyncState, SyncRun


@login_required
def dashboard(request):
    return render(
        request,
        "accounts/dashboard.html",
        {
            "sync_state": GitHubSyncState.objects.filter(user=request.user).first(),
            "sync_run": (
                SyncRun.objects.filter(user=request.user)
                .order_by("-created_at")
                .first()
            ),
        },
    )


# Create your views here.
