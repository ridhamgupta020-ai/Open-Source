from allauth.socialaccount.models import SocialLogin
from allauth.socialaccount.signals import social_account_added, social_account_updated
from django.dispatch import receiver

from accounts.models import GitHubCredential


@receiver([social_account_added, social_account_updated], sender=SocialLogin)
def persist_github_token(sender, request, sociallogin, **kwargs):
    if sociallogin.account.provider != "github" or sociallogin.token is None:
        return

    credential = GitHubCredential(account=sociallogin.account)
    credential.set_access_token(sociallogin.token.token)
    GitHubCredential.objects.update_or_create(
        account=sociallogin.account,
        defaults={"encrypted_access_token": credential.encrypted_access_token},
    )
