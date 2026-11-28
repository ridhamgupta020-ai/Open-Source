from allauth.socialaccount.models import SocialAccount, SocialLogin, SocialToken
from allauth.socialaccount.signals import social_account_added
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings

from accounts.adapters import EncryptedTokenSocialAccountAdapter
from accounts.models import GitHubCredential


class DashboardTests(TestCase):
    def test_landing_page_offers_github_login(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Continue with GitHub")

    def test_github_confirmation_uses_contribtrack_layout(self):
        response = self.client.get("/accounts/github/login/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Continue with GitHub")
        self.assertContains(response, "ContribTrack")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_dashboard_redirects_anonymous_users_to_login(self):
        response = self.client.get("/dashboard/")

        self.assertRedirects(
            response,
            "/accounts/login/?next=/dashboard/",
            fetch_redirect_response=False,
        )

    def test_authenticated_user_can_open_dashboard_and_logout(self):
        user = get_user_model().objects.create_user(
            username="octo", first_name="Octavia"
        )
        self.client.force_login(user)

        response = self.client.get("/dashboard/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Welcome, Octavia.")
        self.assertContains(response, 'action="/accounts/logout/"')


class GitHubCredentialTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="octo")
        self.account = SocialAccount.objects.create(
            user=user,
            provider="github",
            uid="12345",
        )
        self.token_value = "gho_secret-access-token"
        self.sociallogin = SocialLogin(
            account=self.account,
            token=SocialToken(account=self.account, token=self.token_value),
        )
        self.encryption_key = Fernet.generate_key().decode("ascii")

    def test_github_login_stores_token_encrypted(self):
        with override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=self.encryption_key):
            social_account_added.send(
                sender=SocialLogin,
                request=None,
                sociallogin=self.sociallogin,
            )

            credential = GitHubCredential.objects.get(account=self.account)
            self.assertNotIn(
                self.token_value.encode(),
                credential.encrypted_access_token.encode(),
            )
            self.assertEqual(credential.get_access_token(), self.token_value)
            self.assertFalse(SocialToken.objects.filter(account=self.account).exists())

    def test_token_storage_fails_without_encryption_key(self):
        with (
            override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=""),
            self.assertRaisesMessage(
                ImproperlyConfigured, "GITHUB_TOKEN_ENCRYPTION_KEY is required"
            ),
        ):
            social_account_added.send(
                sender=SocialLogin,
                request=None,
                sociallogin=self.sociallogin,
            )

    def test_first_social_signup_stores_token_encrypted(self):
        user = get_user_model()(username="new-octo")
        account = SocialAccount(provider="github", uid="new-12345")
        sociallogin = SocialLogin(
            user=user,
            account=account,
            token=SocialToken(account=account, token=self.token_value),
        )

        with override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=self.encryption_key):
            request = self.client.get("/").wsgi_request
            EncryptedTokenSocialAccountAdapter().save_user(
                request,
                sociallogin,
            )

            credential = GitHubCredential.objects.get(account=sociallogin.account)
            self.assertEqual(credential.get_access_token(), self.token_value)
            self.assertFalse(SocialToken.objects.filter(account=account).exists())
