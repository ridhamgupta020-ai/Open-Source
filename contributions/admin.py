from django.contrib import admin

from contributions.models import (
    Contribution,
    GitHubSyncState,
    ManualContribution,
    Repository,
    SyncRepositoryCursor,
    SyncReviewCursor,
    SyncRun,
    UserRepository,
)


@admin.register(Repository)
class RepositoryAdmin(admin.ModelAdmin):
    list_display = ("full_name", "owner_login", "primary_language", "stargazers_count")
    search_fields = ("name", "full_name", "owner_login")


@admin.register(UserRepository)
class UserRepositoryAdmin(admin.ModelAdmin):
    list_display = ("user", "repository", "is_owned_by_user", "is_hidden")
    list_select_related = ("user", "repository")
    search_fields = ("user__username", "repository__full_name")


@admin.register(Contribution)
class ContributionAdmin(admin.ModelAdmin):
    list_display = ("user", "kind", "repository", "occurred_at", "state")
    list_filter = ("kind", "state")
    list_select_related = ("user", "repository")
    search_fields = ("user__username", "repository__full_name", "title")


@admin.register(ManualContribution)
class ManualContributionAdmin(admin.ModelAdmin):
    list_display = ("user", "platform", "project", "contribution_date", "status")
    list_filter = ("platform", "status")
    list_select_related = ("user",)
    search_fields = ("user__username", "project", "title")


@admin.register(GitHubSyncState)
class GitHubSyncStateAdmin(admin.ModelAdmin):
    list_display = ("user", "github_login", "last_synced_at")
    list_select_related = ("user",)
    search_fields = ("user__username", "github_login")


@admin.register(SyncRun)
class SyncRunAdmin(admin.ModelAdmin):
    list_display = ("user", "status", "mode", "current_feed", "updated_at")
    list_filter = ("status", "mode", "current_feed")
    list_select_related = ("user",)


admin.site.register((SyncReviewCursor, SyncRepositoryCursor))
