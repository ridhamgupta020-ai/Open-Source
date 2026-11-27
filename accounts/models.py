from allauth.socialaccount.models import SocialAccount
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


def _fernet() -> Fernet:
    key = settings.GITHUB_TOKEN_ENCRYPTION_KEY
    if not key:
        raise ImproperlyConfigured(
            "GITHUB_TOKEN_ENCRYPTION_KEY is required to store GitHub credentials."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (UnicodeEncodeError, ValueError) as exc:
        raise ImproperlyConfigured(
            "GITHUB_TOKEN_ENCRYPTION_KEY must be a valid Fernet key."
        ) from exc


class GitHubCredential(models.Model):
    account = models.OneToOneField(
        SocialAccount,
        on_delete=models.CASCADE,
        related_name="contribtrack_credential",
    )
    encrypted_access_token = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)

    def set_access_token(self, access_token: str) -> None:
        self.encrypted_access_token = (
            _fernet().encrypt(access_token.encode("utf-8")).decode("ascii")
        )

    def get_access_token(self) -> str:
        try:
            return (
                _fernet()
                .decrypt(self.encrypted_access_token.encode("ascii"))
                .decode("utf-8")
            )
        except InvalidToken as exc:
            raise ImproperlyConfigured(
                "Unable to decrypt the stored GitHub token. Check the encryption key."
            ) from exc
