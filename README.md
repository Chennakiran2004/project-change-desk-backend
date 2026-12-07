# Project Change Desk: backend

Django REST API that tracks changes to a real-estate project brief from upload
to approval. A Designer uploads versions of a brief, an AI comparison lists
what changed, a Reviewer approves or rejects each change, and only approved
changes reach Marketing and Sales as a feed and in-app alerts.

One deployment serves several client organisations (Alpha and Beta in the
demo). All data is synthetic sample data.

The API reference for the React app is in [docs/API.md](docs/API.md).

| | |
| --- | --- |
| Live app | https://project-change-desk-frontend.vercel.app |
| Live API | https://project-change-desk-backend-production.up.railway.app |
| Frontend repository | https://github.com/Chennakiran2004/project-change-desk-frontend |
| Backend repository | https://github.com/Chennakiran2004/project-change-desk-backend |

Test account passwords are shared separately, not in this repository.

## Setup

Requires Python 3.12 or newer.

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then fill in the values
python manage.py migrate
python manage.py seed_demo --password "choose-a-password"
python manage.py runserver
```

Or run everything, including the frontend if it sits next to this folder as
`../project-desk-frontend`, with one command:

```bash
bash dev.sh
```

### Database

The deployed app runs on PostgreSQL. Locally, with `DATABASE_URL` empty, the
app falls back to a SQLite file so it starts with no database setup. The models
and the migration in `core/migrations/` are the same for both, so moving from
SQLite to PostgreSQL is one setting: put a PostgreSQL URL in `DATABASE_URL` and
run `python manage.py migrate`. Nothing in the code is specific to SQLite.

To use PostgreSQL locally:

```bash
sudo -u postgres psql -c "CREATE USER changedesk WITH PASSWORD 'changedesk-local' CREATEDB;"
sudo -u postgres psql -c "CREATE DATABASE changedesk OWNER changedesk;"
# then in .env:
# DATABASE_URL=postgres://changedesk:changedesk-local@localhost:5432/changedesk
```

`seed_demo` creates the two organisations, their projects and these accounts,
all with the password you pass in:

| Organisation | Project | Accounts |
| --- | --- | --- |
| Alpha | Cedar Heights | `alpha_designer`, `alpha_reviewer`, `alpha_marketing`, `alpha_sales` |
| Beta | Maple Court | `beta_reviewer` |

`alpha_sales` is not in the brief's account list. It is seeded so that Sales
alerts can be shown in the demo.

No passwords are stored in the repository.

## Environment variables

| Name | Purpose |
| --- | --- |
| `SECRET_KEY` | Django secret key. Required when `DEBUG` is off. |
| `DEBUG` | `True` for local development, `False` in production. |
| `ALLOWED_HOSTS` | Comma-separated host names the backend answers to. |
| `DATABASE_URL` | PostgreSQL URL. Empty means local SQLite. |
| `CORS_ALLOWED_ORIGINS` | Comma-separated URLs of the React app. |
| `CSRF_TRUSTED_ORIGINS` | Backend URL with `https://`, needed for the Django admin in production. |
| `OPENAI_API_KEY` | OpenAI key. Used only on the server. |
| `OPENAI_MODEL` | Model name. Default `gpt-4o-mini`. |
| `OPENAI_TIMEOUT_SECONDS` | Timeout for the AI call. Default `30`. |
| `MAX_UPLOAD_BYTES` | Upload size limit. Default 1 MB. |
| `SEED_PASSWORD` | Optional. If set, the demo accounts are seeded on every deploy. |

The frontend needs one variable, `VITE_API_URL`, set to the backend URL.

## Tests

```bash
python manage.py test
```

The OpenAI call is mocked, so the tests need no key and no network.

- `core/tests/test_access.py`: organisation isolation and role checks. A Beta
  Reviewer asking for an Alpha project gets a 404, and an Alpha Designer
  calling the decision endpoint gets a 403.
- `core/tests/test_workflow.py`: upload, comparison, review, feed and alerts.
  Comparing the two Cedar Heights versions saves three pending changes, and a
  change with invented evidence is not saved.

There are 41 tests in total.

### Sample documents

`sample_data/` holds the three documents from the assessment brief, word for word:
`alpha_project_a_v1.txt`, `alpha_project_a_v2.txt` and `beta_project_b_v1.txt`.
Use these for the demo.

`cedar_heights_v1.txt` and `cedar_heights_v2.txt` are longer versions of the
same Alpha brief with the same three differences. The automated tests read
these two files.

## Architecture

```
React app (Vite)
     |  HTTPS, JSON, "Authorization: Token ..."
     v
Django REST Framework
     |-- permissions.py        role checks (403)
     |-- scoping.py            organisation filter on every query (404)
     |-- views.py              endpoints
     |-- services/documents.py     TXT and PDF text extraction
     |-- services/ai_compare.py    OpenAI call, schema check, evidence check
     |-- services/decisions.py     approve or reject, history, alerts
     v
PostgreSQL                         OpenAI API (server side only)
```

### Data model

Eight tables, created by the migration in `core/migrations/`:

`Organisation` → `User`, `Project` → `DocumentVersion` → `Comparison` → `Change` → `Decision`, `Alert`

Every row belongs to exactly one organisation, directly or through its project.

### How the main guarantees are enforced

- **Organisation isolation.** Views fetch records only through `core/scoping.py`,
  which filters by the logged-in user's organisation. The organisation comes
  from the token, never from the URL or request body. A record in another
  organisation returns 404.
- **Role checks.** Each endpoint has a DRF permission class from
  `core/permissions.py`. The wrong role gets a 403.
- **No approval bypass.** A change's status moves only in
  `core/services/decisions.py`, which locks the row and writes the decision,
  the new status and the alerts in one transaction. A decided change cannot be
  decided again (409).
- **Version history.** Uploads only ever add a `DocumentVersion` row. There is
  no endpoint that edits or deletes one.
- **AI output.** The model must answer in a fixed JSON schema, which the server
  validates again. Each evidence quote must appear in the version it claims to
  come from (whitespace differences are ignored, nothing else). A change that
  fails is discarded and counted in `discarded_count`. Every saved change
  starts as pending and needs a human reviewer.
- **Inferred label.** The server, not the model, decides whether a department
  impact is stated. A change is labelled inferred unless the later version
  explicitly names the department as a team that must act (for example
  "Marketing must update the brochure"). The model can only make the label
  stricter, so a "Sales gallery" date is never presented as a stated Sales impact.
- **Failure handling.** A timeout, API error or malformed answer marks the
  comparison `failed` with a readable message. The versions are untouched and
  the Designer can retry. Invalid uploads return 400 and create nothing.
- **Creating projects.** A Designer can add a project to their own organisation
  (`POST /api/projects`). The organisation comes from the logged-in user, never
  from the request, and a project name must be unique within the organisation.

### Adding an organisation

No code changes. One command creates the organisation, its settings, a project
and its users:

```bash
python manage.py onboard_org --name Gamma --project "Oak Park" \
    --brand-color "#7a3e9d" \
    --user gamma_designer:designer --user gamma_reviewer:reviewer \
    --password "choose-a-password"
```

Beta is created through the same function as Alpha. Per-organisation settings
are the name, brand colour and whether a rejection requires a comment.

## Deployment

| Part | Where | Notes |
| --- | --- | --- |
| API | Railway, from this repository's `master` branch | Started by the `Procfile` |
| Database | Railway PostgreSQL | Linked through `DATABASE_URL=${{Postgres.DATABASE_URL}}` |
| React app | Vercel, from the frontend repository | `VITE_API_URL` points at the API |

On every deploy the `Procfile` applies migrations, collects static files, seeds
the demo organisations and accounts if `SEED_PASSWORD` is set, and starts
gunicorn.

To deploy from scratch:

1. Create a Railway project from this repository and add a PostgreSQL database.
2. Set the environment variables listed above on the service.
   `ALLOWED_HOSTS=.up.railway.app`, `CSRF_TRUSTED_ORIGINS=https://*.up.railway.app`
   and `CORS_ALLOWED_ORIGINS` set to the frontend's address.
3. Generate a public domain for the service (Settings, Networking).
4. On Vercel, set `VITE_API_URL` to that domain and redeploy the frontend.

A quick health check: `GET /api/projects` without a token returns 401 with
`{"detail": "Authentication credentials were not provided."}`.

### Diagnosing problems

- **AI timeout or error.** The comparison is saved as `failed` with a short
  message for the user. The cause is written to the service logs on a line
  starting `OpenAI call failed`. A wrong model name or an exhausted key shows
  up there.
- **Service outage.** Railway's deployment logs show whether the migration, the
  seed step or gunicorn failed. The database is a separate Railway service with
  its own status and volume.

## Known limitations

- The AI call runs inside the request, so the comparison request can take up to
  the timeout (30 seconds by default). A larger system would use a background job.
- If the server process is killed in the middle of a comparison, that
  comparison stays in `pending` and cannot be retried through the API.
- Each pair of versions can be compared once. A failed comparison is retried,
  not duplicated.
- Alert read state is per department, not per user.
- Each user has one login token. Logging out in one browser logs that user out
  everywhere, and tokens do not expire on their own.
- The inferred label works on wording ("must", "should", "team", "notify" and
  similar). An impact stated in unusual phrasing is labelled inferred, which
  errs on the cautious side.
- Every organisation sees the same colour theme. The organisation's brand colour
  is stored and returned by the API, but the screens do not use it; the
  organisation is identified by its name.
- Scanned or image-only PDFs are rejected; there is no OCR.
- Lists are not paginated.
- No sign-up, password reset or user management screens. Accounts are created
  with the management commands.
- The tests run on SQLite. Row locking (`select_for_update`) only takes effect
  on PostgreSQL and has not been exercised by an automated test.

## What to improve before an enterprise release

- Run the AI comparison in a background job with a queue, so requests return at once.
- Expiring tokens, per-device sessions and single sign-on.
- Per-organisation usage limits and a monthly budget for AI calls.
- An audit log for logins and failed access attempts, and error monitoring.
- Pagination, search and filters on every list.
- Database-level isolation (row-level security) on top of the query scoping.
- Automated tests against PostgreSQL, and end-to-end browser tests.

## Submission notes

- **Hours spent:** TODO: fill in your actual hours.
- **Incomplete features:** none of the required features is missing. See
  "Known limitations" for what was kept simple.
- **AI assistance:** Claude (Anthropic) was used throughout: planning, writing
  and reviewing backend and frontend code, tests, deployment steps and this
  README. TODO: list any other AI tools you used.
- **Third-party code:** open-source libraries only, listed in
  `requirements.txt` (Django, Django REST Framework, django-cors-headers,
  dj-database-url, psycopg, pypdf, openai, pydantic, gunicorn, WhiteNoise,
  python-dotenv) and in the frontend's `package.json` (React, React Router,
  styled-components, Vite). No code was copied from other projects.

### AI usage and approximate cost

- One OpenAI call per comparison, made only by the server. The key is never
  sent to the browser and is not in either repository.
- Each call sends a fixed instruction, the response schema and both documents.
  For the sample briefs that is roughly 650 input tokens and 250 output tokens.
- At the list price of `gpt-4o-mini` when this was written (about $0.15 per
  million input tokens and $0.60 per million output tokens) one comparison
  costs about $0.0003, so a full demo costs well under one cent. Check the
  current price of the model you use.
- What limits usage: only Designers can start a comparison, each pair of
  versions can be compared once, uploads are capped at 1 MB, the call has a
  30-second timeout with no automatic retries, and login attempts are throttled.
  The provider dashboard shows actual spend.
