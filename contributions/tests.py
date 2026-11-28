import json
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase

from contribtrack.settings import _vercel_hostname
from contributions.github_api import (
    GitHubAPIError,
    GitHubClient,
    GitHubRateLimitError,
)
from contributions.models import (
    Contribution,
    GitHubSyncState,
    Repository,
    SyncRepositoryCursor,
    SyncReviewCursor,
    SyncRun,
    UserRepository,
)
from contributions.sync_service import run_one_batch, start_or_resume_run


class VercelHostSettingsTests(SimpleTestCase):
    def test_vercel_host_is_added_from_host_only_system_value(self):
        with patch.dict(
            os.environ,
            {"VERCEL_URL": "contribtrack-git-main.vercel.app"},
        ):
            host = _vercel_hostname("VERCEL_URL")

        self.assertEqual(host, "contribtrack-git-main.vercel.app")

    def test_invalid_vercel_host_is_rejected(self):
        with patch.dict(os.environ, {"VERCEL_URL": "*.vercel.app"}):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "without a scheme, port, or wildcard",
            ):
                _vercel_hostname("VERCEL_URL")


class GitHubClientTests(SimpleTestCase):
    def test_contribution_page_uses_year_bound_and_graphql_feed_mapping(self):
        observed_request = {}

        def handler(request):
            payload = json.loads(request.content)
            observed_request.update(payload)
            return httpx.Response(
                200,
                json={
                    "data": {
                        "user": {
                            "contributionsCollection": {
                                "pullRequestContributions": {
                                    "nodes": [],
                                    "pageInfo": {
                                        "hasNextPage": False,
                                        "endCursor": None,
                                    },
                                    "totalCount": 0,
                                }
                            }
                        }
                    }
                },
            )

        with GitHubClient(
            "test-token", transport=httpx.MockTransport(handler)
        ) as client:
            page = client.contribution_page(
                "octo",
                2024,
                SyncRun.Feed.PULL_REQUESTS,
                "",
            )

        self.assertEqual(page["nodes"], [])
        self.assertFalse(page["has_next_page"])
        self.assertIn("pullRequestContributions", observed_request["query"])
        self.assertNotIn("_FEED_FIELDS", observed_request["query"])
        self.assertEqual(
            observed_request["variables"]["from"], "2024-01-01T00:00:00+00:00"
        )
        self.assertEqual(
            observed_request["variables"]["to"], "2024-12-31T23:59:59+00:00"
        )

    def test_primary_rate_limit_is_reported_with_reset_time(self):
        reset_at = int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp())

        def handler(request):
            return httpx.Response(
                403,
                headers={
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(reset_at),
                },
                json={"message": "API rate limit exceeded"},
            )

        with GitHubClient(
            "test-token", transport=httpx.MockTransport(handler)
        ) as client:
            with self.assertRaises(GitHubRateLimitError) as raised:
                client.viewer()

        self.assertIsNotNone(raised.exception.retry_at)
        self.assertGreater(raised.exception.retry_at, datetime.now(timezone.utc))

    def test_commit_page_uses_year_and_author_filters(self):
        observed_request = {}

        def handler(request):
            payload = json.loads(request.content)
            observed_request.update(payload)
            return httpx.Response(
                200,
                json={
                    "data": {
                        "repository": {
                            "ref": {
                                "target": {
                                    "history": {
                                        "nodes": [],
                                        "pageInfo": {
                                            "hasNextPage": False,
                                            "endCursor": None,
                                        },
                                    }
                                }
                            }
                        }
                    }
                },
            )

        with GitHubClient(
            "test-token", transport=httpx.MockTransport(handler)
        ) as client:
            page = client.commit_page(
                owner="contrib",
                repository="project",
                default_branch="main",
                year=2023,
                user_node_id="U_123",
                cursor="cursor-1",
            )

        self.assertEqual(page["nodes"], [])
        self.assertEqual(observed_request["variables"]["author"], {"id": "U_123"})
        self.assertEqual(
            observed_request["variables"]["since"], "2023-01-01T00:00:00+00:00"
        )
        self.assertEqual(observed_request["variables"]["cursor"], "cursor-1")

    def test_reviews_rest_pagination_detects_next_link(self):
        def handler(request):
            self.assertEqual(request.url.params["per_page"], "100")
            self.assertEqual(request.url.params["page"], "2")
            return httpx.Response(
                200,
                headers={
                    "Link": (
                        "<https://api.github.com/repos/contrib/project/pulls/7/reviews"
                        '?per_page=100&page=3>; rel="next"'
                    )
                },
                json=[{"id": 12}],
            )

        with GitHubClient(
            "test-token", transport=httpx.MockTransport(handler)
        ) as client:
            reviews, has_next_page = client.pull_request_reviews(
                owner="contrib",
                repository="project",
                pull_request_number=7,
                page=2,
            )

        self.assertEqual(reviews, [{"id": 12}])
        self.assertTrue(has_next_page)


class SyncServiceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="octo")
        self.state = GitHubSyncState.objects.create(
            user=self.user,
            github_login="octo",
            github_user_node_id="U_123",
            github_created_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        )
        self.repo_data = {
            "id": "R_123",
            "name": "project",
            "nameWithOwner": "contrib/project",
            "description": "Open source project",
            "url": "https://github.com/contrib/project",
            "homepageUrl": "https://example.test",
            "stargazerCount": 42,
            "isFork": False,
            "isArchived": False,
            "defaultBranchRef": {"name": "main"},
            "primaryLanguage": {"name": "Python"},
            "owner": {
                "__typename": "Organization",
                "login": "contrib",
                "avatarUrl": "https://avatars.githubusercontent.com/u/123",
            },
            "languages": {"edges": [{"size": 200, "node": {"name": "Python"}}]},
        }

    def test_start_creates_year_bounded_initial_run_from_github_account_date(self):
        self.state.delete()

        class FakeClient:
            def viewer(self):
                return {
                    "login": "octo",
                    "id": "U_123",
                    "createdAt": "2022-03-04T00:00:00Z",
                }

        state, run = start_or_resume_run(self.user, FakeClient())

        self.assertEqual(state.github_login, "octo")
        self.assertEqual(run.mode, SyncRun.Mode.INITIAL)
        self.assertEqual(run.oldest_year, 2022)
        self.assertEqual(run.current_year, datetime.now(timezone.utc).year)

    def test_pull_request_page_persists_records_and_review_cursor(self):
        run = SyncRun.objects.create(
            user=self.user,
            mode=SyncRun.Mode.INITIAL,
            current_year=2024,
            oldest_year=2024,
            current_feed=SyncRun.Feed.PULL_REQUESTS,
        )

        class FakeClient:
            def contribution_page(self, login, year, feed, cursor):
                return {
                    "nodes": [
                        {
                            "occurredAt": "2024-06-01T12:00:00Z",
                            "pullRequest": {
                                "id": "PR_123",
                                "number": 7,
                                "title": "Add feature",
                                "url": "https://github.com/contrib/project/pull/7",
                                "state": "MERGED",
                                "createdAt": "2024-05-30T12:00:00Z",
                                "mergedAt": "2024-06-01T12:00:00Z",
                                "repository": self_repo_data,
                            },
                        }
                    ],
                    "has_next_page": False,
                    "end_cursor": "",
                }

        self_repo_data = self.repo_data
        run = run_one_batch(self.state, run, FakeClient())

        contribution = Contribution.objects.get(user=self.user)
        summary = UserRepository.objects.get(user=self.user)
        self.assertEqual(contribution.kind, Contribution.Kind.PULL_REQUEST)
        self.assertEqual(contribution.number, 7)
        self.assertEqual(summary.repository.full_name, "contrib/project")
        self.assertFalse(summary.is_owned_by_user)
        self.assertEqual(run.current_feed, SyncRun.Feed.ISSUES)
        self.assertTrue(
            SyncReviewCursor.objects.filter(
                run=run,
                repository=summary.repository,
                pull_request_number=7,
            ).exists()
        )

    def test_commit_batch_persists_commit_and_completes_cursor(self):
        repository = Repository.objects.create(
            node_id="R_commit",
            name="project",
            full_name="contrib/project",
            owner_login="contrib",
            html_url="https://github.com/contrib/project",
            default_branch="main",
        )
        run = SyncRun.objects.create(
            user=self.user,
            mode=SyncRun.Mode.INITIAL,
            current_year=2024,
            oldest_year=2024,
            current_feed=SyncRun.Feed.COMMIT_DETAILS,
        )
        cursor = SyncRepositoryCursor.objects.create(
            run=run,
            repository=repository,
            year=2024,
            branch_name="main",
        )

        class FakeClient:
            def commit_page(self, **kwargs):
                return {
                    "nodes": [
                        {
                            "oid": "abc123",
                            "url": "https://github.com/contrib/project/commit/abc123",
                            "messageHeadline": "Add feature",
                            "committedDate": "2024-06-01T12:00:00Z",
                        }
                    ],
                    "has_next_page": False,
                    "end_cursor": "",
                }

        run_one_batch(self.state, run, FakeClient())

        contribution = Contribution.objects.get(user=self.user)
        cursor.refresh_from_db()
        self.assertEqual(contribution.kind, Contribution.Kind.COMMIT)
        self.assertEqual(contribution.external_id, "abc123")
        self.assertTrue(cursor.is_complete)

    def test_review_batch_only_saves_reviews_by_connected_user(self):
        repository = Repository.objects.create(
            node_id="R_review",
            name="project",
            full_name="contrib/project",
            owner_login="contrib",
            html_url="https://github.com/contrib/project",
        )
        run = SyncRun.objects.create(
            user=self.user,
            mode=SyncRun.Mode.INITIAL,
            current_year=2024,
            oldest_year=2024,
            current_feed=SyncRun.Feed.REVIEW_DETAILS,
        )
        cursor = SyncReviewCursor.objects.create(
            run=run,
            repository=repository,
            pull_request_number=7,
        )

        class FakeClient:
            def pull_request_reviews(self, **kwargs):
                return (
                    [
                        {
                            "id": 1,
                            "user": {"login": "octo"},
                            "submitted_at": "2024-06-01T12:00:00Z",
                            "html_url": "https://github.com/contrib/project/pull/7#review-1",
                            "state": "APPROVED",
                        },
                        {
                            "id": 2,
                            "user": {"login": "another-user"},
                            "submitted_at": "2024-06-02T12:00:00Z",
                            "html_url": "https://github.com/contrib/project/pull/7#review-2",
                            "state": "COMMENTED",
                        },
                    ],
                    False,
                )

        run_one_batch(self.state, run, FakeClient())

        contributions = Contribution.objects.filter(user=self.user)
        cursor.refresh_from_db()
        self.assertEqual(contributions.count(), 1)
        self.assertEqual(contributions.get().external_id, "1")
        self.assertTrue(cursor.is_complete)

    def test_missing_repository_metadata_fails_the_batch_explicitly(self):
        run = SyncRun.objects.create(
            user=self.user,
            mode=SyncRun.Mode.INITIAL,
            current_year=2024,
            oldest_year=2024,
            current_feed=SyncRun.Feed.PULL_REQUESTS,
        )

        class FakeClient:
            def contribution_page(self, login, year, feed, cursor):
                return {
                    "nodes": [
                        {
                            "occurredAt": "2024-06-01T12:00:00Z",
                            "pullRequest": {"id": "PR_123"},
                        }
                    ],
                    "has_next_page": False,
                    "end_cursor": "",
                }

        with self.assertRaises(GitHubAPIError):
            run_one_batch(self.state, run, FakeClient())

        run.refresh_from_db()
        self.assertEqual(run.current_feed, SyncRun.Feed.PULL_REQUESTS)


class SyncEndpointTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="octo")

    def test_dashboard_offers_csrf_protected_resumable_batch_poll(self):
        self.client.force_login(self.user)
        GitHubSyncState.objects.create(
            user=self.user,
            github_login="octo",
            github_user_node_id="U_123",
        )
        SyncRun.objects.create(
            user=self.user,
            mode=SyncRun.Mode.INITIAL,
            current_year=2024,
            oldest_year=2024,
            current_feed=SyncRun.Feed.PULL_REQUESTS,
        )

        response = self.client.get("/dashboard/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'action="/dashboard/sync/batch/"')
        self.assertContains(response, 'hx-post="/dashboard/sync/batch/"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_sync_start_requires_authentication_and_post(self):
        response = self.client.post("/dashboard/sync/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response["Location"])

        self.client.force_login(self.user)
        response = self.client.get("/dashboard/sync/")

        self.assertEqual(response.status_code, 405)

    def test_sync_start_shows_actionable_missing_github_account_error(self):
        self.client.force_login(self.user)

        response = self.client.post(
            "/dashboard/sync/",
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Connect a GitHub account")
        self.assertContains(response, "Try again")
