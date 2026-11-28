from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.models import GitHubCredential
from contributions.github_api import GitHubAPIError, GitHubClient, GitHubRateLimitError
from contributions.models import SyncRun
from contributions.sync_service import run_one_batch, start_or_resume_run


class Command(BaseCommand):
    help = "Synchronize connected users' public GitHub contribution history."

    def add_arguments(self, parser):
        parser.add_argument(
            "--max-batches",
            type=int,
            default=100,
            help="Maximum API batches to process for each user in this invocation.",
        )

    def handle(self, *args, **options):
        max_batches = options["max_batches"]
        if max_batches < 1:
            raise CommandError("--max-batches must be at least 1")

        credentials = GitHubCredential.objects.select_related("account__user")
        if not credentials.exists():
            self.stdout.write("No connected GitHub accounts to synchronize.")
            return

        failures = []
        for credential in credentials.iterator():
            user = credential.account.user
            run = None
            with GitHubClient(credential.get_access_token()) as client:
                try:
                    state, run = start_or_resume_run(user, client)
                    if (
                        run.status == SyncRun.Status.WAITING
                        and run.retry_at
                        and run.retry_at > timezone.now()
                    ):
                        self.stderr.write(f"User {user.pk}: rate limit continues until")
                        self.stderr.write(str(run.retry_at))
                        continue

                    batches = 0
                    while (
                        run.status == SyncRun.Status.RUNNING and batches < max_batches
                    ):
                        run = run_one_batch(state, run, client)
                        batches += 1
                except GitHubAPIError as error:
                    if run:
                        run.status = (
                            SyncRun.Status.WAITING
                            if isinstance(error, GitHubRateLimitError)
                            else SyncRun.Status.FAILED
                        )
                        run.retry_at = (
                            error.retry_at
                            if isinstance(error, GitHubRateLimitError)
                            else None
                        )
                        run.error_message = str(error)
                        run.save(
                            update_fields=[
                                "status",
                                "retry_at",
                                "error_message",
                                "updated_at",
                            ]
                        )
                    self.stderr.write(self.style.WARNING(f"User {user.pk}: {error}"))
                    failures.append(user.pk)
                    continue

            if run.status == SyncRun.Status.COMPLETED:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"User {user.pk}: synchronized {run.processed_count} records."
                    )
                )
            elif run.status == SyncRun.Status.RUNNING:
                self.stdout.write(
                    f"User {user.pk}: paused after {max_batches} batches; "
                    "the next run will resume."
                )

        if failures:
            raise CommandError(
                f"GitHub sync failed for {len(failures)} user(s): "
                + ", ".join(str(user_id) for user_id in failures)
            )
