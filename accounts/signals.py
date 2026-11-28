from allauth.socialaccount.models import SocialLogin
from allauth.socialaccount.signals import social_account_added, social_account_updated
from django.dispatch import receiver

from accounts.token_storage import store_github_credential


@receiver([social_account_added, social_account_updated], sender=SocialLogin)
def persist_github_token(sender, request, sociallogin, **kwargs):
    store_github_credential(sociallogin)
