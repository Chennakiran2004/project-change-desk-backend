# Project Change Desk: backend

Django REST API that tracks changes to a real-estate project brief from upload
to approval. A Designer uploads versions of a brief, an AI comparison lists
what changed, a Reviewer approves or rejects each change, and only approved
changes reach Marketing and Sales as a feed and in-app alerts.

One deployment serves several client organisations (Alpha and Beta in the
demo). All data is synthetic sample data.

The API reference for the React app is in [docs/API.md](docs/API.md).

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

With `DATABASE_URL` empty the app uses a local SQLite file, so it runs with no
database setup. Set `DATABASE_URL` to a PostgreSQL URL to use Postgres.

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

The texts in `sample_data/` were written to match the expected result in the
PRD. Replace them with the sample files from the assessment brief if those differ.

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

## Deployment (Railway)

1. Create a Railway project with a PostgreSQL database and a service from this repository.
2. Set the environment variables above on the service. `DATABASE_URL` comes from the database.
3. Railway runs the `Procfile`, which applies migrations, collects static
   files, seeds the demo accounts if `SEED_PASSWORD` is set, and starts gunicorn.

Share the test account password outside the repository.

## Known limitations

- The AI call runs inside the request, so the comparison request can take up to
  the timeout (30 seconds by default). A larger system would use a background job.
- If the server process is killed in the middle of a comparison, that
  comparison stays in `pending` and cannot be retried through the API.
- Each pair of versions can be compared once. A failed comparison is retried,
  not duplicated.
- Alert read state is per department, not per user.
- Scanned or image-only PDFs are rejected; there is no OCR.
- Lists are not paginated.
- No sign-up, password reset or user management screens. Accounts are created
  with the management commands.
- The tests run on SQLite. Row locking (`select_for_update`) only takes effect
  on PostgreSQL and has not been exercised by an automated test.

## Submission notes

To be filled in before submitting: hours spent, incomplete features, AI
assistance used, third-party code, approximate OpenAI cost.
