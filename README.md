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

For local development, `DJANGO_SECRET_KEY` may be left blank; Django generates
a temporary random key when `DJANGO_DEBUG=true`. To keep local sessions across
restarts, generate and set a key with:

```sh
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Set `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and
`GITHUB_TOKEN_ENCRYPTION_KEY` in `.env`. Generate the Fernet key with:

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

Production requires `DJANGO_DEBUG=false`, `DJANGO_SECRET_KEY`,
`DJANGO_ALLOWED_HOSTS`, and a PostgreSQL `DATABASE_URL`. The GitHub OAuth
credentials and Fernet encryption key are required at runtime for sign-in and
sync. Never commit secrets or use a wildcard host.

### Environment variables

| Name | Required | When | Source / purpose |
| --- | --- | --- | --- |
| `DJANGO_SETTINGS_MODULE` | No | Build and runtime | `manage.py`, `wsgi.py`, and `asgi.py` default this to `contribtrack.settings`; normally leave it unchanged. |
| `DJANGO_DEBUG` | No; must be `false` on Vercel | Build and runtime | Set in Vercel. Defaults to `false`; local `.env.example` uses `true`. |
| `DJANGO_SECRET_KEY` | Required when `DJANGO_DEBUG=false` | Build and runtime | Generate with `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`. Use a different value for Preview and Production. |
| `DJANGO_ALLOWED_HOSTS` | Required in production unless Vercel system hosts are available | Build and runtime | Exact hostnames from Vercel **Settings → Domains**, comma-separated; do not include a scheme or `*`. Vercel deployment/branch/production hostnames are also added from its system variables. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Optional for same-origin Vercel URLs; set for custom domains | Build and runtime | Exact origins including scheme, e.g. `https://contribtrack.example.com`, comma-separated. Vercel host origins are added automatically. |
| `DATABASE_URL` | Optional locally; required in production and must be PostgreSQL | Build and runtime | Neon **Dashboard → Connect**. Use the SSL-enabled PostgreSQL URL; configure a separate Neon branch/database for Preview. |
| `GITHUB_CLIENT_ID` | Required for GitHub sign-in | Runtime | GitHub OAuth App settings. |
| `GITHUB_CLIENT_SECRET` | Required for GitHub sign-in | Runtime | GitHub OAuth App settings; keep it secret. |
| `GITHUB_TOKEN_ENCRYPTION_KEY` | Required to save/read OAuth tokens and run sync | Runtime | Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep it stable for each database; changing it makes stored tokens unreadable. |
| `VERCEL_URL` | Vercel-managed; optional locally | Build and runtime | Exact hostname for this deployment; Vercel supplies it when system environment variables are enabled. |
| `VERCEL_BRANCH_URL` | Vercel-managed; optional locally | Build and runtime | Exact stable branch hostname from Vercel. |
| `VERCEL_PROJECT_PRODUCTION_URL` | Vercel-managed; optional locally | Build and runtime | Exact production hostname from Vercel. |
| `VERCEL_ENV` | Vercel-managed; optional locally | Build and runtime | Vercel sets `production`, `preview`, or `development`; settings reject `DJANGO_DEBUG=true` for production and preview. |

These are all environment variables read by the Django settings. `.env.example`
contains the local values and the Vercel-managed variable names. Enable Vercel's
**Access to System Environment Variables** option so exact deployment hosts can
be added to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`. No `*` host or origin is
used. Add custom domains explicitly to the corresponding variables.

### Vercel

Vercel detects `manage.py`, reads `ASGI_APPLICATION`, and deploys the ASGI app
as a Function. Because both WSGI and ASGI are configured, Vercel uses
`contribtrack/asgi.py`. No `vercel.json` or custom Build Command is needed.
Vercel automatically runs `collectstatic` and serves `STATIC_ROOT` through its
CDN. The production static backend is Django's supported
`CompressedManifestStaticFilesStorage`; the existing stylesheet and favicon
are collected from `static/`. This repository currently has no Tailwind
dependency, Tailwind configuration, or Tailwind build step—the site uses
`static/css/site.css` directly. See Vercel's
[Django deployment guide](https://vercel.com/docs/frameworks/full-stack/django)
for the platform behavior.

Set the Vercel Root Directory to the repository root (the directory containing
`manage.py`, `pyproject.toml`, and `requirements.txt`). Configure
`DJANGO_DEBUG=false`, `DJANGO_SECRET_KEY`, `DATABASE_URL`, and an exact
`DJANGO_ALLOWED_HOSTS` value for **both Preview and Production**, so Vercel can
load Django settings during its build. Add `DJANGO_CSRF_TRUSTED_ORIGINS` for
custom domains. Use separate secrets and a separate Neon database branch for
Preview; do not give Preview deployments Production database credentials.
Configure GitHub OAuth variables in the environments where sign-in is enabled.

The production GitHub OAuth callback URL is:

```text
https://<your-production-domain>/accounts/github/login/callback/
```

For example, replace the domain with the production hostname shown in Vercel
**Settings → Domains**. The localhost callback is only for local development.
GitHub OAuth Apps have a single callback URL; create a separate OAuth App if
you need Preview sign-in.

#### Production database migrations

Do not run migrations as part of the Vercel build. Before a production schema
change, create a Neon restore point/branch and review the migration plan using
the production environment, without copying credentials into source control:

```sh
vercel link
vercel env run -e production -- python manage.py migrate --plan
vercel env run -e production -- python manage.py migrate
```

Review the plan and confirm the Neon target before applying it. The same
`DATABASE_URL` must be present in Vercel's Production environment and should
point to the production Neon database.

#### Dashboard checklist

**Vercel**

1. Import this GitHub repository. Set **Root Directory** to the repository
   root; leave the Build Command unset so Vercel detects Django and runs its
   documented `collectstatic` step.
2. Under **Settings → Environment Variables**, enable **Access to System
   Environment Variables**.
3. Add `DJANGO_DEBUG=false`, `DJANGO_SECRET_KEY`, `DATABASE_URL`, and an exact
   `DJANGO_ALLOWED_HOSTS` hostname to both **Production** and **Preview**.
   Use separate secret keys and separate Neon databases/branches for these
   environments. Do not include `*`.
4. Add exact custom-domain origins to `DJANGO_CSRF_TRUSTED_ORIGINS` (for
   example, `https://contribtrack.example.com`). Vercel deployment, branch,
   and production hosts are added from the system variables.
5. Add `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and
   `GITHUB_TOKEN_ENCRYPTION_KEY` to Production. If enabling OAuth in Preview,
   use a separate GitHub OAuth App and a Preview-specific Fernet key.
6. Under **Settings → Domains**, attach the production domain and use that
   exact hostname in `DJANGO_ALLOWED_HOSTS`.
7. Redeploy after setting environment variables. Vercel reads Django settings
   during build, so `DJANGO_SECRET_KEY` and `DATABASE_URL` must exist before
   the build starts.

### Render

The repository includes `render.yaml` for a Python web service. It installs
`requirements.txt` and starts Django with `gunicorn contribtrack.wsgi:application`.
For an existing Render service that is currently running `npm run start`, open
**Settings → Build & Deploy** and set **Runtime** to **Python 3** and **Start
Command** to `gunicorn contribtrack.wsgi:application`, then save and redeploy.
Set `DJANGO_DEBUG=false`, `DJANGO_SECRET_KEY`, `DATABASE_URL`, and
`DJANGO_ALLOWED_HOSTS` in that service's environment. The allowed-hosts value
must include the exact `*.onrender.com` hostname assigned to the service (without
the scheme or wildcard). Configure the same variables before deploying a
Blueprint from `render.yaml`.

**GitHub**

1. In **Settings → Developer settings → OAuth Apps**, set the production
   callback to
   `https://<your-production-domain>/accounts/github/login/callback/`.
   Replace the placeholder with the exact Vercel production domain.
2. In the repository's **Settings → Secrets and variables → Actions**, add
   `DATABASE_URL`, `DJANGO_SECRET_KEY`, and `GITHUB_TOKEN_ENCRYPTION_KEY` for
   the daily workflow. These must match the Production database and encryption
   key. Do not add the OAuth client secret; the sync job uses each user's
   encrypted token.
3. Run **Actions → Daily GitHub contribution sync → Run workflow** once to
   verify the scheduled sync. It is also scheduled daily and capped at 20
   resumable API batches per run.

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
python manage.py sync_github --max-batches 20
```

The included `.github/workflows/daily-github-sync.yml` runs daily and can also
be started with **Run workflow**. Add the following repository Actions secrets:

- `DATABASE_URL`: the production PostgreSQL connection string.
- `DJANGO_SECRET_KEY`: the same Django secret key used by the deployment.
- `GITHUB_TOKEN_ENCRYPTION_KEY`: the same Fernet key used to encrypt stored
  OAuth tokens. Changing this key makes existing tokens unreadable.

The OAuth app's client secret is not needed by the scheduled sync; the command
decrypts each user's server-side token only when making GitHub API requests.
