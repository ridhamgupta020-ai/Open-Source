from allauth.socialaccount.models import SocialAccount
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import GitHubCredential
from contributions.github_api import (
    GitHubAPIError,
    GitHubClient,
    GitHubRateLimitError,
)
from contributions.models import GitHubSyncState, SyncRun
from contributions.sync_service import run_one_batch, start_or_resume_run


class GitHubConnectionMissing(Exception):
    pass


def _get_github_token(user) -> str:
    account = SocialAccount.objects.filter(user=user, provider="github").first()
    if not account:
        raise GitHubConnectionMissing(
            "Connect a GitHub account before starting a contribution sync."
        )
    credential = GitHubCredential.objects.filter(account=account).first()
    if not credential:
        raise GitHubConnectionMissing(
            "No encrypted GitHub token is available. Sign in with GitHub again."
        )
    return credential.get_access_token()


def _render_status(request, *, run=None, state=None, error_message=""):
    return render(
        request,
        "contributions/partials/sync_status.html",
        {
            "run": run,
            "state": state,
            "error_message": error_message,
        },
    )


def _handle_batch_error(run: SyncRun | None, error: GitHubAPIError) -> None:
    if not run:
        return
    run.status = (
        SyncRun.Status.WAITING
        if isinstance(error, GitHubRateLimitError)
        else SyncRun.Status.FAILED
    )
    run.retry_at = error.retry_at if isinstance(error, GitHubRateLimitError) else None
    run.error_message = str(error)
    run.save(update_fields=["status", "retry_at", "error_message", "updated_at"])


def _post_result(request, *, run=None, state=None, error_message=""):
    if request.headers.get("HX-Request") == "true":
        return _render_status(
            request,
            run=run,
            state=state,
            error_message=error_message,
        )
    if error_message:
        messages.error(request, error_message)
    elif run and run.status == SyncRun.Status.COMPLETED:
        messages.success(request, "GitHub contribution sync completed.")
    else:
        messages.info(request, "GitHub contribution sync is in progress.")
    return redirect("accounts:dashboard")


@login_required
@require_POST
def start_sync(request):
    run = None
    state = None
    try:
        token = _get_github_token(request.user)
        with GitHubClient(token) as client:
            state, run = start_or_resume_run(request.user, client)
            if (
                run.status == SyncRun.Status.WAITING
                and run.retry_at
                and run.retry_at > timezone.now()
            ):
                return _post_result(request, run=run, state=state)
            run = run_one_batch(state, run, client)
    except GitHubConnectionMissing as error:
        return _post_result(request, state=state, error_message=str(error))
    except ImproperlyConfigured as error:
        return _post_result(request, state=state, error_message=str(error))
    except GitHubAPIError as error:
        _handle_batch_error(run, error)
        return _post_result(
            request,
            run=run,
            state=state,
            error_message=str(error),
        )
    return _post_result(request, run=run, state=state)


@login_required
@require_POST
def sync_batch(request):
    run = (
        SyncRun.objects.filter(user=request.user, status=SyncRun.Status.RUNNING)
        .order_by("-created_at")
        .first()
    )
    if not run:
        latest_run = (
            SyncRun.objects.filter(user=request.user).order_by("-created_at").first()
        )
        state = GitHubSyncState.objects.filter(user=request.user).first()
        return _post_result(request, run=latest_run, state=state)

    state = GitHubSyncState.objects.get(user=request.user)
    try:
        token = _get_github_token(request.user)
        with GitHubClient(token) as client:
            run = run_one_batch(state, run, client)
    except GitHubConnectionMissing as error:
        return _post_result(request, run=run, state=state, error_message=str(error))
    except ImproperlyConfigured as error:
        return _post_result(request, run=run, state=state, error_message=str(error))
    except GitHubAPIError as error:
        _handle_batch_error(run, error)
        return _post_result(
            request,
            run=run,
            state=state,
            error_message=str(error),
        )
    return _post_result(request, run=run, state=state)
