from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from contributions.github_api import GitHubAPIError, GitHubClient
from contributions.models import (
    Contribution,
    GitHubSyncState,
    Repository,
    SyncRepositoryCursor,
    SyncReviewCursor,
    SyncRun,
    UserRepository,
)

FEED_ORDER = [
    SyncRun.Feed.PULL_REQUESTS,
    SyncRun.Feed.ISSUES,
    SyncRun.Feed.REVIEWS,
    SyncRun.Feed.COMMITS,
    SyncRun.Feed.COMMIT_DETAILS,
    SyncRun.Feed.REVIEW_DETAILS,
]
GRAPHQL_FEEDS = {
    SyncRun.Feed.PULL_REQUESTS,
    SyncRun.Feed.ISSUES,
    SyncRun.Feed.REVIEWS,
    SyncRun.Feed.COMMITS,
}


def _parse_timestamp(value: str | None, *, required: bool = True):
    if not value:
        if required:
            raise GitHubAPIError("GitHub omitted a required contribution timestamp.")
        return None

    parsed = parse_datetime(value)
    if parsed is None:
        raise GitHubAPIError("GitHub returned an invalid contribution timestamp.")
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, datetime.UTC)
    return parsed


def _required_field(data: dict, field: str, record_type: str):
    value = data.get(field)
    if value is None or value == "":
        raise GitHubAPIError(f"GitHub omitted {field} for a {record_type}.")
    return value


def start_or_resume_run(user, client: GitHubClient) -> tuple[GitHubSyncState, SyncRun]:
    state, _ = GitHubSyncState.objects.get_or_create(user=user)
    if not state.github_login or not state.github_user_node_id:
        viewer = client.viewer()
        state.github_login = viewer["login"]
        state.github_user_node_id = viewer["id"]
        state.github_created_at = _parse_timestamp(viewer.get("createdAt"))
        state.save(
            update_fields=[
                "github_login",
                "github_user_node_id",
                "github_created_at",
                "updated_at",
            ]
        )

    with transaction.atomic():
        state = GitHubSyncState.objects.select_for_update().get(pk=state.pk)
        run = (
            SyncRun.objects.select_for_update()
            .filter(
                user=user,
                status__in=[
                    SyncRun.Status.RUNNING,
                    SyncRun.Status.WAITING,
                    SyncRun.Status.FAILED,
                ],
            )
            .first()
        )
        if run:
            if (
                run.status == SyncRun.Status.WAITING
                and run.retry_at
                and run.retry_at > timezone.now()
            ):
                return state, run
            run.status = SyncRun.Status.RUNNING
            run.retry_at = None
            run.error_message = ""
            run.save(
                update_fields=["status", "retry_at", "error_message", "updated_at"]
            )
            return state, run

        current_year = timezone.now().year
        account_year = (
            state.github_created_at.year if state.github_created_at else current_year
        )
        initial_sync = state.last_synced_at is None
        oldest_year = (
            account_year if initial_sync else max(account_year, current_year - 1)
        )
        run = SyncRun.objects.create(
            user=user,
            mode=(SyncRun.Mode.INITIAL if initial_sync else SyncRun.Mode.INCREMENTAL),
            current_year=current_year,
            oldest_year=oldest_year,
            current_feed=SyncRun.Feed.PULL_REQUESTS,
        )
        return state, run


def run_one_batch(
    state: GitHubSyncState,
    run: SyncRun,
    client: GitHubClient,
) -> SyncRun:
    if run.status != SyncRun.Status.RUNNING:
        return run

    if run.current_feed in GRAPHQL_FEEDS:
        _process_contribution_feed(state, run, client)
    elif run.current_feed == SyncRun.Feed.COMMIT_DETAILS:
        _process_commit_batch(state, run, client)
    elif run.current_feed == SyncRun.Feed.REVIEW_DETAILS:
        _process_review_batch(state, run, client)
    else:
        raise ValueError(f"Unsupported sync feed: {run.current_feed}")
    run.refresh_from_db()
    return run


def _process_contribution_feed(
    state: GitHubSyncState,
    run: SyncRun,
    client: GitHubClient,
) -> None:
    feed = run.current_feed
    page = client.contribution_page(
        state.github_login,
        run.current_year,
        feed,
        run.cursor,
    )
    with transaction.atomic():
        for node in page["nodes"]:
            if feed == SyncRun.Feed.PULL_REQUESTS:
                _save_pull_request(state, run, node)
            elif feed == SyncRun.Feed.ISSUES:
                _save_issue(state, node)
            elif feed == SyncRun.Feed.REVIEWS:
                _save_review_contribution(state, run, node)
            elif feed == SyncRun.Feed.COMMITS:
                _queue_commit_history(state, run, node)

        run.processed_count += len(page["nodes"])
        if page["has_next_page"]:
            run.cursor = page["end_cursor"]
        else:
            run.cursor = ""
            _advance_feed(run)
        run.save(
            update_fields=[
                "cursor",
                "current_feed",
                "current_year",
                "processed_count",
                "status",
                "completed_at",
                "updated_at",
            ]
        )


def _advance_feed(run: SyncRun) -> None:
    current_index = FEED_ORDER.index(run.current_feed)
    if current_index < len(FEED_ORDER) - 1:
        run.current_feed = FEED_ORDER[current_index + 1]
        return

    if run.current_year > run.oldest_year:
        run.current_year -= 1
        run.current_feed = SyncRun.Feed.PULL_REQUESTS
        return

    run.status = SyncRun.Status.COMPLETED
    run.completed_at = timezone.now()
    state = GitHubSyncState.objects.get(user=run.user)
    state.last_synced_at = run.completed_at
    state.save(update_fields=["last_synced_at", "updated_at"])


def _process_commit_batch(
    state: GitHubSyncState,
    run: SyncRun,
    client: GitHubClient,
) -> None:
    task = (
        SyncRepositoryCursor.objects.filter(run=run, is_complete=False)
        .select_related("repository")
        .order_by("pk")
        .first()
    )
    if task is None:
        with transaction.atomic():
            run.current_feed = SyncRun.Feed.REVIEW_DETAILS
            run.cursor = ""
            run.save(update_fields=["current_feed", "cursor", "updated_at"])
        return

    repository = task.repository
    if not task.branch_name:
        task.is_complete = True
        task.save(update_fields=["is_complete"])
        return

    page = client.commit_page(
        owner=repository.owner_login,
        repository=repository.name,
        default_branch=task.branch_name,
        year=task.year,
        user_node_id=state.github_user_node_id,
        cursor=task.cursor,
    )
    with transaction.atomic():
        for item in page["nodes"]:
            committed_at = _parse_timestamp(item.get("committedDate"))
            _save_contribution(
                user=run.user,
                state=state,
                repository=repository,
                kind=Contribution.Kind.COMMIT,
                external_id=_required_field(item, "oid", "commit"),
                title=item.get("messageHeadline") or "Commit",
                url=_required_field(item, "url", "commit"),
                occurred_at=committed_at,
                created_at=committed_at,
            )
        run.processed_count += len(page["nodes"])
        task.cursor = page["end_cursor"] if page["has_next_page"] else ""
        task.is_complete = not page["has_next_page"]
        task.save(update_fields=["cursor", "is_complete"])
        run.save(update_fields=["processed_count", "updated_at"])


def _process_review_batch(
    state: GitHubSyncState,
    run: SyncRun,
    client: GitHubClient,
) -> None:
    task = (
        SyncReviewCursor.objects.filter(run=run, is_complete=False)
        .select_related("repository")
        .order_by("pk")
        .first()
    )
    if task is None:
        with transaction.atomic():
            _advance_feed(run)
            run.save(
                update_fields=[
                    "current_feed",
                    "current_year",
                    "status",
                    "completed_at",
                    "updated_at",
                ]
            )
        return

    repository = task.repository
    reviews, has_next_page = client.pull_request_reviews(
        owner=repository.owner_login,
        repository=repository.name,
        pull_request_number=task.pull_request_number,
        page=task.page,
    )
    with transaction.atomic():
        for review in reviews:
            author = (review.get("user") or {}).get("login", "")
            if author.casefold() != state.github_login.casefold():
                continue
            submitted_at = _parse_timestamp(
                review.get("submitted_at"),
                required=False,
            )
            if not submitted_at:
                continue
            _save_contribution(
                user=run.user,
                state=state,
                repository=repository,
                kind=Contribution.Kind.REVIEW,
                external_id=str(_required_field(review, "id", "review")),
                title=f"Review for pull request #{task.pull_request_number}",
                url=_required_field(review, "html_url", "review"),
                state_value=review.get("state", ""),
                occurred_at=submitted_at,
                created_at=submitted_at,
            )
        run.processed_count += len(reviews)
        task.page += 1 if has_next_page else 0
        task.is_complete = not has_next_page
        task.save(update_fields=["page", "is_complete"])
        run.save(update_fields=["processed_count", "updated_at"])


def _save_pull_request(
    state: GitHubSyncState,
    run: SyncRun,
    node: dict,
) -> None:
    item = node.get("pullRequest")
    if not item:
        raise GitHubAPIError("GitHub omitted a pull request contribution.")
    repository = _save_repository(item.get("repository"))
    occurred_at = _parse_timestamp(node.get("occurredAt"))
    _save_contribution(
        user=run.user,
        state=state,
        repository=repository,
        kind=Contribution.Kind.PULL_REQUEST,
        external_id=_required_field(item, "id", "pull request"),
        number=_required_field(item, "number", "pull request"),
        title=item.get("title") or "Pull request",
        url=_required_field(item, "url", "pull request"),
        state_value=item.get("state", ""),
        occurred_at=occurred_at,
        created_at=_parse_timestamp(_required_field(item, "createdAt", "pull request")),
        merged_at=_parse_timestamp(item.get("mergedAt"), required=False),
    )
    _queue_review_history(run, repository, item.get("number"))


def _save_issue(state: GitHubSyncState, node: dict) -> None:
    item = node.get("issue")
    if not item:
        raise GitHubAPIError("GitHub omitted an issue contribution.")
    repository = _save_repository(item.get("repository"))
    occurred_at = _parse_timestamp(node.get("occurredAt"))
    _save_contribution(
        user=state.user,
        state=state,
        repository=repository,
        kind=Contribution.Kind.ISSUE,
        external_id=_required_field(item, "id", "issue"),
        number=_required_field(item, "number", "issue"),
        title=item.get("title") or "Issue",
        url=_required_field(item, "url", "issue"),
        state_value=item.get("state", ""),
        occurred_at=occurred_at,
        created_at=_parse_timestamp(_required_field(item, "createdAt", "issue")),
    )


def _save_review_contribution(
    state: GitHubSyncState,
    run: SyncRun,
    node: dict,
) -> None:
    item = node.get("pullRequestReview")
    pull_request = node.get("pullRequest") or {}
    repository = _save_repository(node.get("repository"))
    if not item:
        raise GitHubAPIError("GitHub omitted a review contribution.")
    occurred_at = _parse_timestamp(node.get("occurredAt"))
    submitted_at = _parse_timestamp(item.get("submittedAt"), required=False)
    submitted_at = submitted_at or occurred_at
    _save_contribution(
        user=run.user,
        state=state,
        repository=repository,
        kind=Contribution.Kind.REVIEW,
        external_id=_required_field(item, "id", "review"),
        number=pull_request.get("number"),
        title=f"Review for pull request #{pull_request.get('number', '')}",
        url=_required_field(item, "url", "review"),
        state_value=item.get("state", ""),
        occurred_at=occurred_at,
        created_at=submitted_at,
    )
    _queue_review_history(run, repository, pull_request.get("number"))


def _queue_commit_history(
    state: GitHubSyncState,
    run: SyncRun,
    node: dict,
) -> None:
    repository = _save_repository(node.get("repository"))
    occurred_at = _parse_timestamp(node.get("occurredAt"))
    _update_user_repository(state, repository, occurred_at)
    branches = {repository.default_branch, "gh-pages"} - {""}
    for branch in branches:
        SyncRepositoryCursor.objects.get_or_create(
            run=run,
            repository=repository,
            year=run.current_year,
            branch_name=branch,
        )


def _queue_review_history(
    run: SyncRun,
    repository: Repository,
    pull_request_number: int | None,
) -> None:
    if not pull_request_number:
        return
    SyncReviewCursor.objects.get_or_create(
        run=run,
        repository=repository,
        pull_request_number=pull_request_number,
    )


def _save_repository(data: dict | None) -> Repository:
    if not isinstance(data, dict):
        raise GitHubAPIError("GitHub omitted repository metadata for a contribution.")
    owner = data.get("owner")
    if not isinstance(owner, dict):
        raise GitHubAPIError("GitHub omitted repository ownership metadata.")
    languages = {
        edge["node"]["name"]: edge["size"]
        for edge in (data.get("languages") or {}).get("edges", [])
        if edge.get("node") and edge["node"].get("name")
    }
    primary_language = (data.get("primaryLanguage") or {}).get("name") or ""
    default_branch = (data.get("defaultBranchRef") or {}).get("name") or ""
    repository, _ = Repository.objects.update_or_create(
        node_id=_required_field(data, "id", "repository"),
        defaults={
            "name": _required_field(data, "name", "repository"),
            "full_name": _required_field(data, "nameWithOwner", "repository"),
            "owner_login": _required_field(owner, "login", "repository owner"),
            "owner_avatar_url": owner.get("avatarUrl") or "",
            "owner_type": owner.get("__typename") or "",
            "description": data.get("description") or "",
            "html_url": _required_field(data, "url", "repository"),
            "website_url": data.get("homepageUrl") or "",
            "primary_language": primary_language,
            "languages": languages,
            "stargazers_count": data.get("stargazerCount") or 0,
            "default_branch": default_branch,
            "is_fork": bool(data.get("isFork")),
            "is_archived": bool(data.get("isArchived")),
        },
    )
    return repository


def _save_contribution(
    *,
    user,
    state: GitHubSyncState,
    repository: Repository,
    kind: str,
    external_id: str,
    title: str,
    url: str,
    occurred_at: datetime,
    created_at: datetime,
    number: int | None = None,
    state_value: str = "",
    merged_at: datetime | None = None,
) -> None:
    Contribution.objects.update_or_create(
        user=user,
        repository=repository,
        kind=kind,
        external_id=str(external_id),
        defaults={
            "number": number,
            "title": title[:500],
            "url": url,
            "state": state_value,
            "created_at": created_at,
            "occurred_at": occurred_at,
            "merged_at": merged_at,
        },
    )
    _update_user_repository(state, repository, occurred_at)


def _update_user_repository(
    state: GitHubSyncState,
    repository: Repository,
    occurred_at: datetime,
) -> None:
    summary, created = UserRepository.objects.get_or_create(
        user=state.user,
        repository=repository,
        defaults={
            "is_owned_by_user": (
                repository.owner_login.casefold() == state.github_login.casefold()
            ),
            "first_contribution_at": occurred_at,
            "latest_contribution_at": occurred_at,
        },
    )
    if created:
        return

    update_fields = []
    if (
        summary.first_contribution_at is None
        or occurred_at < summary.first_contribution_at
    ):
        summary.first_contribution_at = occurred_at
        update_fields.append("first_contribution_at")
    if (
        summary.latest_contribution_at is None
        or occurred_at > summary.latest_contribution_at
    ):
        summary.latest_contribution_at = occurred_at
        update_fields.append("latest_contribution_at")
    is_owned = repository.owner_login.casefold() == state.github_login.casefold()
    if summary.is_owned_by_user != is_owned:
        summary.is_owned_by_user = is_owned
        update_fields.append("is_owned_by_user")
    if update_fields:
        summary.save(update_fields=update_fields)
