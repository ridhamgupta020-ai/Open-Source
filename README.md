# ContribTrack

ContribTrack is an open-source Django application for tracking public GitHub
contributions and a personal Google Summer of Code journey.

## Requirements

- Python 3.12+
- A GitHub OAuth App for sign-in
- PostgreSQL for production; SQLite is used by default locally

## Local setup

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set `DJANGO_SECRET_KEY`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and
`GITHUB_TOKEN_ENCRYPTION_KEY` in `.env`. Generate the encryption key with:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Then run:

```sh
python manage.py migrate
python manage.py runserver
```

Open <http://localhost:8000/>. Create a GitHub OAuth App at
<https://github.com/settings/developers> with homepage URL
`http://localhost:8000/` and callback URL
`http://localhost:8000/accounts/github/login/callback/`.
ContribTrack requests no GitHub scopes by default; it only needs public data.
OAuth access tokens are stored server-side using Fernet encryption and are not
stored in allauth's plaintext token table. Keep the encryption key stable and
back it up securely; changing it prevents decrypting previously stored tokens.

## Production configuration

Set `DJANGO_DEBUG=false`, a strong `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`,
`DATABASE_URL`, the GitHub OAuth credentials, and
`GITHUB_TOKEN_ENCRYPTION_KEY` in the deployment environment. Do not commit
secrets. `DATABASE_URL` can be a Neon PostgreSQL connection string. Run
`python manage.py collectstatic --noinput` and `python manage.py migrate` during
deployment.

## Development

```sh
pytest
ruff check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines.
