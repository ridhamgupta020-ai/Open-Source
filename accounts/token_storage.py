from allauth.socialaccount.models import SocialLogin

from accounts.models import GitHubCredential


def store_github_credential(sociallogin: SocialLogin) -> None:
    if sociallogin.account.provider != "github" or sociallogin.token is None:
        return

    credential = GitHubCredential(account=sociallogin.account)
    credential.set_access_token(sociallogin.token.token)
    GitHubCredential.objects.update_or_create(
        account=sociallogin.account,
        defaults={"encrypted_access_token": credential.encrypted_access_token},
    )
