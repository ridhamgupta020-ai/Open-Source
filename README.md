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

### Vercel

The repository root contains `manage.py` and the Python dependency manifests.
Set the Vercel project's Root Directory to the repository root and redeploy
after changes to `pyproject.toml` or `requirements.txt`. Runtime dependencies
are declared in both manifests so Vercel's Python framework detection and
Render/GitHub Actions installs can resolve Django.

Configure these Vercel environment variables for each deployment environment:
`DJANGO_DEBUG=false`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` (include the
Vercel hostname), `DATABASE_URL`, `GITHUB_CLIENT_ID`,
`GITHUB_CLIENT_SECRET`, and `GITHUB_TOKEN_ENCRYPTION_KEY`. Set the GitHub OAuth
app's callback URL to
`https://<your-vercel-domain>/accounts/github/login/callback/`; the localhost
callback is only for local development.

## Development

```sh
pytest
ruff check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines.

## GitHub contribution sync

The dashboard's **Sync GitHub activity** action processes one API page per
request and automatically polls for the next batch. Progress and cursors are
stored in the database, so a sync can resume after a rate limit or deployment.
The sync reads public contribution history only; it does not request private
repository scopes. Initial syncs query `contributionsCollection` one calendar
year at a time, then fetch the corresponding public commit and review details.

For a manual or scheduled sync, run:

```sh
python manage.py sync_github --max-batches 100
```

The included `.github/workflows/daily-github-sync.yml` runs daily and can also
be started with **Run workflow**. Add the following repository Actions secrets:

- `DATABASE_URL`: the production PostgreSQL connection string.
- `DJANGO_SECRET_KEY`: the same Django secret key used by the deployment.
- `GITHUB_TOKEN_ENCRYPTION_KEY`: the same Fernet key used to encrypt stored
  OAuth tokens. Changing this key makes existing tokens unreadable.

The OAuth app's client secret is not needed by the scheduled sync; the command
decrypts each user's server-side token only when making GitHub API requests.
