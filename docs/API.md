# Project Change Desk API

Reference for the React app. Every path below is relative to the backend URL
(`VITE_API_URL`), for example `http://localhost:8000`.

## Basics

- **No trailing slashes.** Call `/api/projects`, not `/api/projects/`.
- **Auth.** Log in once, then send the token on every other request:
  `Authorization: Token <token>`
- **Bodies.** JSON (`Content-Type: application/json`), except file upload, which is `multipart/form-data`.
- **Errors.** Every error has the same shape. Show `detail` to the user as it is.

  ```json
  { "detail": "A comment is required when rejecting a change." }
  ```

| Status | Meaning | What the UI should do |
| --- | --- | --- |
| 400 | The request was wrong (bad file, missing field) | Show `detail` next to the form |
| 401 | Missing or invalid token | Send the user to the login screen |
| 403 | This role is not allowed to do this | Hide the screen or button for this role |
| 404 | Not found, or it belongs to another organisation | Show "not found" |
| 409 | Conflict (already decided, already compared) | Show `detail` and refresh the list |
| 429 | Too many login attempts | Ask the user to wait a minute |

The organisation is never sent by the client. The server reads it from the token.

## Who can call what

| Endpoint | Designer | Reviewer | Marketing | Sales |
| --- | --- | --- | --- | --- |
| `GET /api/projects`, `GET /api/projects/:id` | Yes | Yes | Yes | Yes |
| `POST /api/projects` | Yes | 403 | 403 | 403 |
| `GET /api/projects/:id/versions`, `GET .../versions/:number` | Yes | Yes | Yes | Yes |
| `POST /api/projects/:id/versions` | Yes | 403 | 403 | 403 |
| `GET /api/projects/:id/comparisons`, `GET /api/comparisons/:id` | Yes | Yes | 403 | 403 |
| `POST /api/projects/:id/comparisons`, `POST /api/comparisons/:id/retry` | Yes | 403 | 403 | 403 |
| `GET /api/changes`, `GET /api/changes/:id/history` | Yes | Yes | 403 | 403 |
| `POST /api/changes/:id/decision` | 403 | Yes | 403 | 403 |
| `GET /api/feed` | Yes | Yes | Yes (own department) | Yes (own department) |
| `GET /api/alerts`, `POST /api/alerts/:id/read` | 403 | 403 | Yes | Yes |

Use `role` from the login response to decide which screens and buttons to show.
The server enforces the same rules, so hiding a button is only for convenience.

## Auth

### `POST /api/auth/login`

No token needed.

```json
{ "username": "alpha_designer", "password": "..." }
```

`email` can be sent in place of `username`.

Response `200`:

```json
{
  "token": "a4e3c5a4762320ec74d149ef51ebe688ce723aa2",
  "role": "designer",
  "user": { "id": 1, "username": "alpha_designer", "email": "", "role": "designer" },
  "organisation": {
    "id": 1,
    "name": "Alpha",
    "slug": "alpha",
    "brand_color": "#1f4e79",
    "require_reject_comment": true
  }
}
```

- `role` is one of `designer`, `reviewer`, `marketing`, `sales`.
- Use `organisation.name` and `organisation.brand_color` for the header.
- If `organisation.require_reject_comment` is true, make the comment box required when rejecting.
- Wrong username or password returns `400`.

### `GET /api/auth/me`

Returns the same `user`, `role` and `organisation` as login, without the token.
Call it on page reload to restore the session from a stored token.

### `POST /api/auth/logout`

Deletes the token on the server. Returns `204` with no body.

## Projects and versions

### `GET /api/projects`

```json
[
  { "id": 1, "name": "Cedar Heights", "created_at": "2026-12-04T11:21:13Z", "version_count": 2, "latest_version": 2 }
]
```

`latest_version` is `null` when nothing has been uploaded yet.

### `GET /api/projects/:id`

One project, same shape as above.

### `POST /api/projects` (Designer)

Creates a project in the caller's own organisation. The organisation is taken
from the token; anything sent for it in the body is ignored.

```json
{ "name": "Oak Park" }
```

Returns `201` with the project in the same shape as the list.

| Status | When |
| --- | --- |
| 400 | Name missing, blank or longer than 200 characters |
| 403 | Caller is not a Designer |
| 409 | A project with this name already exists in the organisation |

### `GET /api/projects/:id/versions`

Version history, oldest first. The full text is not included here.

```json
[
  { "id": 1, "version_number": 1, "file_name": "cedar_heights_v1.txt", "uploaded_by": "alpha_designer", "created_at": "2026-12-04T11:21:23Z" }
]
```

### `GET /api/projects/:id/versions/:number`

One version, with an extra `content` field holding the full text. `:number` is
the version number (1, 2, ...), not the `id`.

### `POST /api/projects/:id/versions` (Designer)

`multipart/form-data` with one field named `file`: a `.txt` file or a text-based `.pdf`.
Do not set the `Content-Type` header yourself; let the browser add it.

```js
const form = new FormData();
form.append("file", fileInput.files[0]);
await fetch(`${API}/api/projects/${id}/versions`, {
  method: "POST",
  headers: { Authorization: `Token ${token}` },
  body: form,
});
```

Response `201`: the new version, same shape as a row in the history. The server
picks the next version number.

`400` with a readable `detail` for: wrong file type, empty file, file over 1 MB,
text that is not UTF-8, a damaged or password-protected PDF, or a PDF with no
extractable text (a scan).

## Comparisons

### `POST /api/projects/:id/comparisons` (Designer)

```json
{ "from_version": 1, "to_version": 2 }
```

Both are **version numbers** of this project. `from_version` must be the earlier one.

This request waits for the AI and can take up to about 30 seconds. Show a
loading state and disable the button while it runs.

Response `201`: a comparison (shape below). **Check `status` in the body**:

- `"complete"`: `changes` holds the pending changes that were saved.
- `"failed"`: the AI timed out or answered badly. Show `error_message` and a
  Retry button. The uploaded versions are untouched.

Errors: `400` if a version number does not exist, both are the same, or the
order is wrong. `409` if this pair of versions was already compared (if that
earlier attempt failed, use retry on it).

### `POST /api/comparisons/:id/retry` (Designer)

No body. Runs a failed comparison again and returns it (`200`). As above, check
`status` in the body. Returns `409` if the comparison is not in the `failed` state.

### `GET /api/projects/:id/comparisons` (Designer, Reviewer)

All comparisons for the project, newest first. Use it on the project detail
screen to show past runs and the Retry button.

### `GET /api/comparisons/:id` (Designer, Reviewer)

One comparison.

### Comparison shape

```json
{
  "id": 1,
  "project": 1,
  "from_version": 1,
  "to_version": 2,
  "status": "complete",
  "error_message": "",
  "discarded_count": 0,
  "can_retry": false,
  "created_by": "alpha_designer",
  "created_at": "2026-12-04T11:21:23Z",
  "updated_at": "2026-12-04T11:21:31Z",
  "changes": [ /* change objects, see below */ ]
}
```

- `status` is `pending`, `complete` or `failed`.
- `can_retry` is true only when `status` is `failed`.
- `discarded_count` is how many AI-reported changes the server threw away
  because their evidence quote was not found in the document. If it is above
  zero, show a note such as "1 unverified change was discarded".

## Changes and review

### Change shape

```json
{
  "id": 1,
  "project": { "id": 1, "name": "Cedar Heights" },
  "comparison": 1,
  "from_version": 1,
  "to_version": 2,
  "field": "Entrance facade",
  "old_value": "limestone",
  "new_value": "terracotta",
  "evidence_old": "The entrance facade is finished in limestone with bronze trim.",
  "evidence_new": "The entrance facade is finished in terracotta with bronze trim.",
  "department": "marketing",
  "suggested_action": "Update renders and brochure copy to show terracotta.",
  "is_inferred": true,
  "status": "pending",
  "created_at": "2026-12-04T11:21:31Z",
  "decision": null
}
```

- `department` is `marketing`, `sales` or `both`.
- When `is_inferred` is true, show an "inferred" label next to the department.
- `status` is `pending`, `approved` or `rejected`.
- `decision` is `null` while pending. After review it is:

  ```json
  { "id": 1, "decision": "approved", "comment": "Confirmed with design", "reviewer": "alpha_reviewer", "created_at": "2026-12-04T11:30:02Z" }
  ```

### `GET /api/changes` (Designer, Reviewer)

A list of changes. Optional query parameters:

- `status=pending` (or `approved`, `rejected`). The pending-review screen uses `?status=pending`.
- `project=<project id>` to limit the list to one project.

### `POST /api/changes/:id/decision` (Reviewer)

```json
{ "decision": "approved", "comment": "Confirmed with design" }
```

`decision` is `approved` or `rejected`. `comment` is optional, except when
rejecting in an organisation where `require_reject_comment` is true.

Response `200`: the updated change, with `decision` filled in.

Errors: `400` for a missing required comment or an invalid `decision` value;
`409` if the change was already decided (refresh the list).

### `GET /api/changes/:id/history` (Designer, Reviewer)

```json
{
  "change": { /* change object */ },
  "history": [
    { "id": 1, "decision": "rejected", "comment": "Not signed off", "reviewer": "alpha_reviewer", "created_at": "2026-12-04T11:30:02Z" }
  ]
}
```

## Feed and alerts

### `GET /api/feed` (all roles)

A list of approved change objects, newest first. Designers and Reviewers see
every approved change in their organisation. Marketing and Sales see only the
ones tagged for their department or for `both`.

### `GET /api/alerts` (Marketing, Sales)

Alerts for the user's own department, newest first.

```json
{
  "unread_count": 1,
  "alerts": [
    { "id": 1, "department": "marketing", "is_read": false, "created_at": "2026-12-04T11:30:02Z", "change": { /* change object */ } }
  ]
}
```

Use `unread_count` for a badge in the header.

### `POST /api/alerts/:id/read` (Marketing, Sales)

No body. Marks the alert as read and returns `{ "id": 1, "is_read": true }`.
Read state is shared by the department, not kept per user.

## Screen to endpoint map

| Screen | Calls |
| --- | --- |
| Login | `POST /api/auth/login` |
| Project list | `GET /api/projects`, `POST /api/projects` |
| Project detail | `GET /api/projects/:id`, `GET .../versions`, `POST .../versions`, `GET .../comparisons`, `POST .../comparisons`, `POST /api/comparisons/:id/retry` |
| Pending review | `GET /api/changes?status=pending`, `POST /api/changes/:id/decision`, `GET /api/changes/:id/history` |
| Approved feed | `GET /api/feed` |
| Alerts | `GET /api/alerts`, `POST /api/alerts/:id/read` |
