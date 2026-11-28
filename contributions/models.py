from django.conf import settings
from django.db import models
from django.db.models import Q


class Repository(models.Model):
    node_id = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=255)
    full_name = models.CharField(max_length=512, db_index=True)
    owner_login = models.CharField(max_length=255, db_index=True)
    owner_avatar_url = models.URLField(max_length=1000, blank=True)
    owner_type = models.CharField(max_length=32, blank=True)
    description = models.TextField(blank=True)
    html_url = models.URLField(max_length=1000)
    website_url = models.URLField(max_length=1000, blank=True)
    primary_language = models.CharField(max_length=100, blank=True)
    languages = models.JSONField(default=dict, blank=True)
    stargazers_count = models.PositiveIntegerField(default=0)
    default_branch = models.CharField(max_length=255, blank=True)
    is_fork = models.BooleanField(default=False)
    is_archived = models.BooleanField(default=False)
    synced_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.full_name


class UserRepository(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contributed_repositories",
    )
    repository = models.ForeignKey(
        Repository,
        on_delete=models.CASCADE,
        related_name="contributors",
    )
    is_owned_by_user = models.BooleanField(default=False)
    is_hidden = models.BooleanField(default=False)
    first_contribution_at = models.DateTimeField(null=True, blank=True)
    latest_contribution_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "repository"],
                name="unique_user_contributed_repository",
            )
        ]


class Contribution(models.Model):
    class Kind(models.TextChoices):
        PULL_REQUEST = "pull_request", "Pull request"
        ISSUE = "issue", "Issue"
        COMMIT = "commit", "Commit"
        REVIEW = "review", "Code review"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contributions",
    )
    repository = models.ForeignKey(
        Repository,
        on_delete=models.CASCADE,
        related_name="contributions",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    external_id = models.CharField(max_length=255)
    number = models.PositiveIntegerField(null=True, blank=True)
    title = models.CharField(max_length=500)
    url = models.URLField(max_length=1000)
    state = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField()
    occurred_at = models.DateTimeField(db_index=True)
    merged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-occurred_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "repository", "kind", "external_id"],
                name="unique_user_repository_contribution",
            )
        ]
        indexes = [
            models.Index(fields=["user", "kind", "occurred_at"]),
            models.Index(fields=["user", "repository", "occurred_at"]),
        ]


class ManualContribution(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        COMPLETED = "completed", "Completed"
        IN_PROGRESS = "in_progress", "In progress"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="manual_contributions",
    )
    platform = models.CharField(max_length=100)
    project = models.CharField(max_length=255)
    title = models.CharField(max_length=500)
    url = models.URLField(max_length=1000)
    contribution_date = models.DateField()
    status = models.CharField(max_length=20, choices=Status.choices)

    class Meta:
        ordering = ["-contribution_date", "-pk"]
        indexes = [models.Index(fields=["user", "contribution_date"])]


class GitHubSyncState(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="github_sync_state",
    )
    github_login = models.CharField(max_length=255, blank=True)
    github_user_node_id = models.CharField(max_length=100, blank=True)
    github_created_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class SyncRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        WAITING = "waiting", "Waiting for rate limit"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    class Mode(models.TextChoices):
        INITIAL = "initial", "Initial history"
        INCREMENTAL = "incremental", "Recent history"

    class Feed(models.TextChoices):
        PULL_REQUESTS = "pull_requests", "Pull requests"
        ISSUES = "issues", "Issues"
        REVIEWS = "reviews", "Code reviews"
        COMMITS = "commits", "Commit contributions"
        COMMIT_DETAILS = "commit_details", "Commit details"
        REVIEW_DETAILS = "review_details", "Review details"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="github_sync_runs",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.RUNNING,
        db_index=True,
    )
    mode = models.CharField(max_length=16, choices=Mode.choices)
    current_year = models.PositiveSmallIntegerField()
    oldest_year = models.PositiveSmallIntegerField()
    current_feed = models.CharField(max_length=20, choices=Feed.choices)
    cursor = models.TextField(blank=True)
    processed_count = models.PositiveIntegerField(default=0)
    retry_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(status__in=["running", "waiting"]),
                name="one_active_github_sync_per_user",
            )
        ]


class SyncRepositoryCursor(models.Model):
    run = models.ForeignKey(
        SyncRun,
        on_delete=models.CASCADE,
        related_name="repository_cursors",
    )
    repository = models.ForeignKey(Repository, on_delete=models.CASCADE)
    year = models.PositiveSmallIntegerField()
    branch_name = models.CharField(max_length=255)
    cursor = models.TextField(blank=True)
    is_complete = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["run", "repository", "year", "branch_name"],
                name="unique_sync_repository_branch_year",
            )
        ]
        indexes = [models.Index(fields=["run", "is_complete", "id"])]


class SyncReviewCursor(models.Model):
    run = models.ForeignKey(
        SyncRun,
        on_delete=models.CASCADE,
        related_name="review_cursors",
    )
    repository = models.ForeignKey(Repository, on_delete=models.CASCADE)
    pull_request_number = models.PositiveIntegerField()
    page = models.PositiveIntegerField(default=1)
    is_complete = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["run", "repository", "pull_request_number"],
                name="unique_sync_pull_request_reviews",
            )
        ]
        indexes = [models.Index(fields=["run", "is_complete", "id"])]
