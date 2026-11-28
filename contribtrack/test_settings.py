from contribtrack.settings import *  # noqa: F403
from contribtrack.settings import ALLOWED_HOSTS as BASE_ALLOWED_HOSTS
from contribtrack.settings import STORAGES as BASE_STORAGES

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}
ALLOWED_HOSTS = [*BASE_ALLOWED_HOSTS, "testserver"]
SECURE_SSL_REDIRECT = False
STORAGES = {
    **BASE_STORAGES,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
