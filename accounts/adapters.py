from allauth.socialaccount.adapter import DefaultSocialAccountAdapter

from accounts.token_storage import store_github_credential


class EncryptedTokenSocialAccountAdapter(DefaultSocialAccountAdapter):
    def save_user(self, request, sociallogin, form=None):
        user = super().save_user(request, sociallogin, form)
        store_github_credential(sociallogin)
        return user
