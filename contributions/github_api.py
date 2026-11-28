import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import httpx

GRAPHQL_URL = "https://api.github.com/graphql"
REST_URL = "https://api.github.com"
PAGE_SIZE = 100

_REPOSITORY_FIELDS = """
  id
  name
  nameWithOwner
  description
  url
  homepageUrl
  stargazerCount
  isFork
  isArchived
  defaultBranchRef { name }
  primaryLanguage { name }
  owner { __typename login avatarUrl(size: 80) }
  languages(first: 100) { edges { size node { name } } }
"""

_FEEDS = {
    "pull_requests": """
      pullRequestContributions(first: 100, after: $cursor) {
        nodes {
          occurredAt
          pullRequest {
            id title number url state createdAt mergedAt
            repository { REPOSITORY_FIELDS }
          }
        }
        pageInfo { hasNextPage endCursor }
        totalCount
      }
    """,
    "issues": """
      issueContributions(first: 100, after: $cursor) {
        nodes {
          occurredAt
          issue {
            id title number url state createdAt
            repository { REPOSITORY_FIELDS }
          }
        }
        pageInfo { hasNextPage endCursor }
        totalCount
      }
    """,
    "reviews": """
      pullRequestReviewContributions(first: 100, after: $cursor) {
        nodes {
          occurredAt
          repository { REPOSITORY_FIELDS }
          pullRequest {
            id title number url state createdAt mergedAt
          }
          pullRequestReview {
            id url body state submittedAt author { login }
          }
        }
        pageInfo { hasNextPage endCursor }
        totalCount
      }
    """,
    "commits": """
      commitContributions(first: 100, after: $cursor) {
        nodes {
          occurredAt
          commitCount
          repository { REPOSITORY_FIELDS }
        }
        pageInfo { hasNextPage endCursor }
        totalCount
      }
    """,
}
_FEED_FIELDS = {
    "pull_requests": "pullRequestContributions",
    "issues": "issueContributions",
    "reviews": "pullRequestReviewContributions",
    "commits": "commitContributions",
}


class GitHubAPIError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class GitHubRateLimitError(GitHubAPIError):
    def __init__(self, retry_at: datetime | None):
        super().__init__("GitHub API rate limit reached.")
        self.retry_at = retry_at


class GitHubClient:
    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ):
        self._client = httpx.Client(
            timeout=httpx.Timeout(20.0),
            transport=transport,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def _request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        for attempt in range(3):
            try:
                response = self._client.request(
                    method,
                    url,
                    json=json,
                    params=params,
                )
            except httpx.TimeoutException as exc:
                if attempt < 2:
                    time.sleep(0.25 * (attempt + 1))
                    continue
                raise GitHubAPIError("GitHub API request timed out.") from exc
            except httpx.RequestError as exc:
                if attempt < 2:
                    time.sleep(0.25 * (attempt + 1))
                    continue
                raise GitHubAPIError("Could not reach the GitHub API.") from exc

            if self._is_rate_limited(response):
                raise GitHubRateLimitError(self._retry_at(response))
            if 500 <= response.status_code < 600 and attempt < 2:
                time.sleep(0.25 * (attempt + 1))
                continue
            if response.is_error:
                raise GitHubAPIError(
                    f"GitHub API returned HTTP {response.status_code}.",
                    status_code=response.status_code,
                )
            return response

        raise GitHubAPIError("GitHub API request failed after retries.")

    @staticmethod
    def _is_rate_limited(response: httpx.Response) -> bool:
        if response.status_code == 429:
            return True
        if response.status_code != 403:
            return False
        body = response.text.lower()
        return (
            response.headers.get("X-RateLimit-Remaining") == "0"
            or "rate limit" in body
            or "secondary rate limit" in body
        )

    @staticmethod
    def _retry_at(response: httpx.Response) -> datetime | None:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return datetime.now(timezone.utc) + timedelta(
                    seconds=max(0, int(retry_after))
                )
            except ValueError:
                pass

        reset_at = response.headers.get("X-RateLimit-Reset")
        if reset_at:
            try:
                return datetime.fromtimestamp(int(reset_at), tz=timezone.utc)
            except (OSError, ValueError):
                pass
        return None

    def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        response = self._request(
            "POST",
            GRAPHQL_URL,
            json={"query": query, "variables": variables},
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise GitHubAPIError(
                "GitHub returned an invalid GraphQL response."
            ) from exc

        errors = payload.get("errors", [])
        if errors:
            if any(
                error.get("type") == "RATE_LIMITED"
                or "rate limit" in error.get("message", "").lower()
                for error in errors
            ):
                raise GitHubRateLimitError(self._retry_at(response))
            message = errors[0].get("message", "Unknown GraphQL error")
            raise GitHubAPIError(f"GitHub GraphQL request failed: {message[:400]}")

        return payload.get("data") or {}

    def viewer(self) -> dict[str, Any]:
        data = self._graphql(
            """
            query ContribTrackViewer {
              viewer { id login createdAt }
            }
            """,
            {},
        )
        viewer = data.get("viewer")
        if not viewer or not viewer.get("login") or not viewer.get("id"):
            raise GitHubAPIError("GitHub did not return the authenticated user.")
        return viewer

    def contribution_page(
        self,
        login: str,
        year: int,
        feed: str,
        cursor: str,
    ) -> dict[str, Any]:
        feed_query = _FEEDS.get(feed)
        if feed_query is None:
            raise ValueError(f"Unsupported GitHub contribution feed: {feed}")

        start = datetime(year, 1, 1, tzinfo=timezone.utc)
        end = datetime(year + 1, 1, 1, tzinfo=timezone.utc) - timedelta(seconds=1)
        query = """
        query ContribTrackContributions(
          $login: String!,
          $from: DateTime!,
          $to: DateTime!,
          $cursor: String
        ) {
          user(login: $login) {
            contributionsCollection(
              from: $from,
              to: $to,
              includePrivateContributions: false
            ) {
              FEED_QUERY
            }
          }
          rateLimit { remaining resetAt }
        }
        """.replace(
            "FEED_QUERY", feed_query.replace("REPOSITORY_FIELDS", _REPOSITORY_FIELDS)
        )
        data = self._graphql(
            query,
            {
                "login": login,
                "from": start.isoformat(),
                "to": end.isoformat(),
                "cursor": cursor or None,
            },
        )
        user = data.get("user")
        if not user:
            raise GitHubAPIError("GitHub could not find the connected user.")
        collection = user.get("contributionsCollection") or {}
        connection = collection.get(_FEED_FIELDS[feed])
        if connection is None:
            raise GitHubAPIError(f"GitHub omitted the {feed} contribution feed.")
        page_info = connection.get("pageInfo") or {}
        return {
            "nodes": connection.get("nodes") or [],
            "has_next_page": bool(page_info.get("hasNextPage")),
            "end_cursor": page_info.get("endCursor") or "",
            "total_count": connection.get("totalCount"),
        }

    def commit_page(
        self,
        *,
        owner: str,
        repository: str,
        default_branch: str,
        year: int,
        user_node_id: str,
        cursor: str,
    ) -> dict[str, Any]:
        start = datetime(year, 1, 1, tzinfo=timezone.utc)
        end = datetime(year + 1, 1, 1, tzinfo=timezone.utc) - timedelta(seconds=1)
        data = self._graphql(
            """
            query ContribTrackCommits(
              $owner: String!,
              $repository: String!,
              $ref: String!,
              $author: CommitAuthor!,
              $since: GitTimestamp!,
              $until: GitTimestamp!,
              $cursor: String
            ) {
              repository(owner: $owner, name: $repository) {
                ref(qualifiedName: $ref) {
                  target {
                    ... on Commit {
                      history(
                        first: 100,
                        after: $cursor,
                        author: $author,
                        since: $since,
                        until: $until
                      ) {
                        nodes {
                          oid
                          messageHeadline
                          url
                          committedDate
                        }
                        pageInfo { hasNextPage endCursor }
                      }
                    }
                  }
                }
              }
              rateLimit { remaining resetAt }
            }
            """,
            {
                "owner": owner,
                "repository": repository,
                "ref": f"refs/heads/{default_branch}",
                "author": {"id": user_node_id},
                "since": start.isoformat(),
                "until": end.isoformat(),
                "cursor": cursor or None,
            },
        )
        repo_data = data.get("repository") or {}
        target = (repo_data.get("ref") or {}).get("target") or {}
        connection = target.get("history") or {}
        page_info = connection.get("pageInfo") or {}
        return {
            "nodes": connection.get("nodes") or [],
            "has_next_page": bool(page_info.get("hasNextPage")),
            "end_cursor": page_info.get("endCursor") or "",
        }

    def pull_request_reviews(
        self,
        *,
        owner: str,
        repository: str,
        pull_request_number: int,
        page: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        path = (
            f"/repos/{quote(owner, safe='')}/{quote(repository, safe='')}"
            f"/pulls/{pull_request_number}/reviews"
        )
        response = self._request(
            "GET",
            f"{REST_URL}{path}",
            params={"per_page": PAGE_SIZE, "page": page},
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise GitHubAPIError(
                "GitHub returned an invalid reviews response."
            ) from exc
        if not isinstance(payload, list):
            raise GitHubAPIError("GitHub returned an unexpected reviews response.")
        return payload, "next" in response.links
