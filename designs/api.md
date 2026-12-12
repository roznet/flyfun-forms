# API

> FastAPI backend for generating customs/immigration forms — stateless, PII-transient

## Intent

Central form-generation service that multiple clients (iOS app, CLI) call. Receives flight + people data, returns a filled form file, discards all PII immediately. Same infrastructure pattern as flyfun-weather: FastAPI + Docker + Caddy on the shared DigitalOcean droplet.

**Privacy principle:** PII is never stored server-side. No request body logging. The only persistence is usage metrics (which airport, which form, when).

**Keeping request data out of logs and memory** (`api/middleware.py`):
- `RedactedErrorMiddleware` turns any unhandled exception into a bare 500 and logs only its type, route and stack frames, never the message. Messages routinely quote the failing value (`strptime`, `int()`, `KeyError`), which for this API is passport data.
- Person `dob`/`id_expiry` are validated in `PersonData` (blank allowed). A malformed one is a 422 to the caller instead of a filler exception.
- `BodySizeLimitMiddleware` caps bodies at 1 MB (413), counting chunked bodies too, because FastAPI parses the body before auth runs. Caddy enforces the same cap. The container port is published on loopback only.

## Architecture

```
src/flightforms/
├── api/
│   ├── app.py          # FastAPI factory, lifespan, router mounting
│   ├── generate.py     # POST /generate — fills and returns form file
│   ├── prefill.py      # POST /prefill — fill plan for an official web form
│   ├── validate.py     # POST /validate — dry-run validation
│   ├── airports.py     # GET /airports, GET /airports/{icao}
│   ├── email_text.py   # POST /email-text — localized email subject/body
│   ├── account_export.py # GET /account/export (GDPR Art. 20, server half)
│   ├── privacy.py      # GET /privacy — PRIVACY.md rendered as the public notice
│   ├── rate_limit.py   # Per-user limits: fills (/generate + /prefill), lookups
│   └── models.py       # Pydantic request/response schemas (with date/time/ICAO validation)
├── db/
│   ├── models.py       # Usage table (app-specific)
│   ├── engine.py       # Shim → flyfun-common.db
│   └── deps.py         # Shim → flyfun-common.db deps
├── registry.py         # MappingRegistry: discovers form configs
├── airport_resolver.py # ICAO → airport name/country (via rzflight)
├── validation.py       # Shared validation logic
├── cli.py              # CLI client
└── manage.py           # Admin commands (create-token, list-tokens)
```

### Auth

Uses [flyfun-common auth](../../flyfun-common/designs/auth.md):
- **Browser/iOS:** Google/Apple OAuth → JWT cookie on `.flyfun.aero` (SSO with flyfun-weather)
- **iOS native:** `ASWebAuthenticationSession` → server redirects to `flyfunforms://auth/callback?token=<JWT>`
- **CLI:** API token (`ff_<random>`, SHA256-hashed in DB) via `Authorization: Bearer` header
- **Dev mode:** `ENVIRONMENT=development` bypasses auth, uses SQLite

Auth priority: dev-mode → cookie JWT → Bearer JWT → Bearer API token (`ff_` prefix) → 401.

Hardening from flyfun-common 0.6.18 (`app.py`):
- **First-party session only** on `GET /account/export` and (library) `DELETE /auth/account`: `require_first_party_session` accepts the cookie or a Bearer session JWT (the apps), never an `ff_` token (403).
- **`mcp` is not a broad scope here** (`unregister_broad_scope("mcp")`): forms has no MCP connector and registers no scope paths, so a token weather issued with scope `mcp` (shared `api_tokens`) gets 403 everywhere. Unscoped `ff_` tokens (the CLI's, from `manage.py create-token`) keep full API access.
- **Origin check** (`OriginCheckMiddleware`, enforcing): a POST/PUT/PATCH/DELETE carrying the `.flyfun.aero` cookie must come from this host, `PUBLIC_BASE_URL` or `ALLOWED_ORIGINS`. Bearer clients carry no cookie and aren't checked. `/auth/callback/*` is exempt (Apple's web sign-in POSTs it from appleid.apple.com; the Lax cookie wouldn't be sent anyway). Forms has no browser page that posts with the cookie.
- **`PUBLIC_BASE_URL`** (`https://forms.flyfun.aero`): OAuth redirect URIs are built from it rather than from `Host`; `create_app()` fails at startup if it is malformed or not https in production.
- **`TrustedHostMiddleware`**, outermost: `ALLOWED_HOSTS` (comma-separated) or the defaults `forms.flyfun.aero, localhost, 127.0.0.1` (`localhost` is the container health check), plus `localhost.ro-z.me` and `10.0.2.2` in dev. Tests set `ALLOWED_HOSTS=testserver` (session fixture in `tests/conftest.py`).

See [flyfun-common auth design](link) for full OAuth flow details.

### Database

Shared MySQL (prod) / SQLite (dev) with flyfun-common:
- **Shared tables:** `users`, `api_tokens`, `user_preferences`, `oauth_*`, `cost_ledger` (from flyfun-common)
- **App-specific:** `usage` table (user_id, endpoint, airport_icao, form_id, timestamp)

## Endpoints

### `GET /airports`
Returns all airports with available forms, grouped by exact ICAO match, prefix fallback, and default forms (catch-all for unmatched airports).

### `GET /airports/{icao}`
Returns form details for a specific airport: required fields, extra fields, max crew/pax, version, send_to email. Falls back to default forms (e.g., ICAO GenDec) for airports without specific mappings.
- Each form carries `kind` (`"document"` or `"web"`) and `direction` (`"departure"` / `"arrival"` when it only applies one way).
- **Web forms only with `?include_web=true`:** older app builds would offer a web form as a file to share, so they're hidden unless the client asks. `GET /airports` never lists them.

### `POST /generate`
Accepts `GenerateRequest`, returns binary file (PDF/DOCX/XLSX).
- `?flatten=true` flattens editable PDF fields (for sharing/printing)
- **Direction derived automatically:** form airport == destination → arrival; form airport == origin → departure
- **Connecting flight:** optional, for forms at intermediate stops that reference both arrival and departure
- **Return flight:** optional `return_flight` (connecting-flight fields + `people_on_board`) — the flight coming back to the airport, for forms with `has_return_flight` (book-outs). Dropped, like the connecting flight, when its times are empty
- Web forms return 400 (use `/prefill`)
- **Rate limited:** 100 fills per user per rolling hour, shared with `/prefill`, counted over `usage` rows; 429 + `Retry-After` when over (skipped in dev mode)
- `Cache-Control: no-store` (the body is passenger data); `/prefill` sets it too

### `POST /prefill`
Same body as `/generate`, for `web_form` mappings (book-out, PPR, out-of-hours). Returns a `FillPlan` — `{form, label, url, scope, note, fields: [{name, value, type}]}` — which the app applies to the airport's official page. Validates like `/generate`, plus the form's `direction`. Documents return 400. See [Form system — Web Forms](./form-system.md#web-forms-web_form).

### Lookup rate limit
`/validate`, `/email-text`, `/airports` and `/airports/{icao}` share a per-user in-memory sliding window (`rate_limit.LookupRateLimiter`, 600 per 10 minutes): 429 + `Retry-After` when over, skipped in dev mode. In memory because these endpoints write nothing to count over; it is per process, which is exact with the single uvicorn worker the image runs, and resets on restart.

### `POST /email-text`
Returns localized email subject and body text for a form submission. Used by the iOS app to pre-populate the mail composer. Returns both English and local-language versions (based on the airport's country). Templates are defined per-language in `registry.py` (DEFAULT_EMAIL_TEMPLATES) and can be overridden per-mapping.

### `POST /validate`
Same body as `/generate`, returns validation errors without generating. Each `ValidationError` includes `field`, `error`, and optional `value` (the submitted value that failed). The 422 response body is `{"detail": [ValidationError, ...]}` — the iOS app parses this into structured UI.

### `DELETE /auth/account`
Deletes the authenticated user's account and all associated data (usage records, API tokens, user record). Returns 204 No Content on success. Used by the iOS app's Settings screen for Apple App Store guideline 5.1.1(v) compliance.

### `GET /account/export`
GDPR Art. 20, server half: everything the server holds about the signed-in user as a JSON download (signed-in session only: cookie or the apps' Bearer JWT; `ff_` tokens get 403) (`flightforms-account-export.json`, `Cache-Control: no-store`). Shape: `{format: "flightforms/account-export", version: 1, exportedAt, note, user, preferences, usage, apiTokens, oauthGrants, oauthPendingCodes, formCosts, signupEvents}`. Top-level keys are camelCase (as the issue specified); each row keeps its column names (snake_case), like weather's export. 401 without auth or when the user row is gone; 403 for an `ff_` token. How a user reaches it is in `PRIVACY.md` → *Getting a Copy of Your Data*.

- **Coverage mirrors deletion.** Every table `DELETE /auth/account` empties (forms' `_on_delete_user` + flyfun-common's own deletes) must be in `EXPORTED_TABLES`. `test_account_export.py` runs the real deletion against SQLite and fails on a gap; it also fails if any table with a `user_id` column is in neither `EXPORTED_TABLES` nor `NOT_EXPORTED`.
- **Exclude list, pinned columns.** Like weather, every column is exported except `_EXCLUDE` (token hashes, encrypted credentials, `provider_sub`, `tokens_valid_after`, OAuth code/PKCE values, row ids). Because an exclude list leaks new columns by default, the test pins each table's full column set: a flyfun-common upgrade that adds a column fails CI until someone decides.
- **`cost_ledger` is exported but not deleted** (kept unlinked for accounting, see `PRIVACY.md`). Only `service = "flyfun-forms"` rows: the ledger is shared with weather, and weather's rows are weather's to export. `donation_ledger` and `magic_link_tokens` are in `NOT_EXPORTED` with the reason.
- **`signup_events` is exported but not deleted** (flyfun-common ≥ 0.6.17): the user's own account-creation row (email, IP, provider, outcome, time). Deletion blanks the email and keeps the row unlinked for the library's 90-day retention.
- **Lives in forms, not flyfun-common, for now.** The serializer and the users / preferences / tokens sections are generic and could move to the library with an app hook (like `on_delete_user`); that needs a flyfun-common release, so it was left as a follow-up.
- Never log the body or anything about its contents.

### `GET /privacy`
Public (no auth) HTML privacy notice rendered from the repo's `PRIVACY.md`, which the Dockerfile copies into the image. The apps' Settings link here, and the passenger note links `/privacy#passengers` — renaming the `## Passengers` heading breaks that anchor (a test guards it). Repo-relative links are rewritten to GitHub.

### `GET /health`
Returns `{"status": "ok"}`.

## Usage Examples

```python
# GenerateRequest body
{
    "airport": "LSGS",
    "form": "immigration",
    "flight": {
        "origin": "LFPG", "destination": "LSGS",
        "departure_date": "2024-03-15", "departure_time_utc": "10:00",
        "arrival_date": "2024-03-15", "arrival_time_utc": "11:30",
        "nature": "Private"
    },
    "aircraft": {"registration": "ZZ-TEST", "type": "S22T", "owner": "..."},
    "crew": [{"first_name": "John", "last_name": "Doe", "dob": "1980-01-01", ...}],
    "passengers": [...]
}
```

```python
# App startup (lifespan)
from flyfun_common.db import init_shared_db
from flightforms.db.models import AppBase
init_shared_db()
AppBase.metadata.create_all(get_engine())
```

## Key Choices

- **Stateless form generation:** No server-side storage of flight/people data. Each request is self-contained. This simplifies GDPR compliance and means the server can't leak PII.
- **Direction derived, not specified:** Avoids user confusion and errors. The server compares the form's airport against origin/destination.
- **Multiple forms per airport:** An airport can have customs + immigration. Each is a separate form ID.
- **Exact match over prefix match:** LFQA uses its specific PDF form; other LF* airports fall back to the generic French customs PDF.
- **Localized email templates:** `POST /email-text` returns subject/body in English + local language (fr/de/es/it/nl/pt based on airport country). iOS app lets user choose language preference.
- **Input validation at boundary:** Date (`YYYY-MM-DD`, a real calendar date), time (`HH:MM`, 00:00–23:59), and ICAO format (whole-string, ASCII) validated by Pydantic validators on request models — malformed values return 422 instead of causing 500s in fillers.
- **JWT secret fail-fast:** Production JWT secret check runs in `create_app()` before middleware setup, not in async lifespan.

## Deployment

- **URL:** `forms.flyfun.aero` (port 8030)
- **Stack:** Docker (python:3.13-slim) + Caddy reverse proxy + shared MySQL
- **Docker network:** `shared-services` (same as flyfun-weather)
- **Container hardening** (`docker-compose.yml`): read-only root filesystem with a 64 MB tmpfs `/tmp`, `no-new-privileges`, all capabilities dropped, non-root UID 2000, port published on loopback only. The app writes only to the `/app/data` volume (fills are built in memory; euro-aip opens `AIRPORTS_DB` read-only). Anything new that writes outside `/app/data` or `/tmp` fails in production only
- **Config:** See `.env.sample` for required env vars
- **Dependencies are locked.** `pyproject.toml` states ranges (lower bound for the feature needed, upper bound at the next major); `requirements.lock` pins the exact set with PyPI hashes, generated by `scripts/lock.sh` (`uv pip compile` for Python 3.13 / Linux). The Dockerfile installs the lock with `--require-hashes`, then the project `--no-deps`, then `pip check` — so a build fails if `pyproject.toml` was bumped without regenerating the lock. CI (`.github/workflows/python-tests.yml`) installs the same lock, and `/deploy` runs the suite before building. Why: an unlocked `>=` pin plus an unreliable Docker layer cache meant a deploy could silently pick up whatever was newest on PyPI. Upgrading: `scripts/lock.sh --upgrade-package <name>` (or `--upgrade` for everything), run the tests, commit both files.
- **euro-aip stays a core dependency** although it is heavy (it pulls langchain, pandas, fastmcp): production sets `AIRPORTS_DB`, and `AirportResolver` imports it for airport names/countries at runtime.

## Gotchas

- `SessionMiddleware` required for OAuth state (added in `app.py`). Its key is flyfun-common's `session_middleware_secret()` (HKDF of `JWT_SECRET`, purpose `starlette-session`), never the JWT signing key itself. The previous release derived the identical key locally, so the switch invalidated nothing
- **Orphaned usage purge at startup**: deleting the shared account from another FlyFun app runs only that app's cleanup, so forms' `usage` rows would stay. The lifespan calls flyfun-common's `purge_orphans(session, Usage)`, which logs only a count and refuses when `users` is empty (fresh/wrong DB); a failure never blocks startup
- `/docs` and `/openapi.json` exist only in dev mode
- `/privacy` is rendered once per process (`lru_cache`) — a `PRIVACY.md` change needs a redeploy, which it gets anyway since the file is baked into the image
- Airport names resolved via `rzflight` euro-aip library — requires airport DB
- PDF flattening uses pypdf and removes form field editability
- XLSX formulas (crew/pax counts) are preserved — openpyxl doesn't recalculate them but Excel does on open

## References

- [flyfun-common auth](../../flyfun-common/designs/auth.md) — OAuth, JWT, SSO
- [flyfun-common db](../../flyfun-common/designs/db.md) — UserRow, ApiTokenRow, shared DB
- [Form system](./form-system.md) — template/mapping/filler architecture
- [iOS app](./ios-app.md) — native client
