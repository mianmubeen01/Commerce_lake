# API reference

Interactive docs (every field, try it out): **http://localhost:8000/docs**.
Log in with `POST /auth/login`, click **Authorize**, paste the `access_token`.

Roles: **viewer** (read) < **operator** (+ run, retry, configure, acknowledge) < **admin**
(+ register sources, users, raw quarantine payloads). Enforced by the backend on every request.
Lists take `?limit=` (≤ 500) and `?offset=`, newest first. Errors: `{"detail": "readable message"}`.

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/health` | public | database + schemas OK |
| POST | `/auth/login` · `/auth/refresh` · `/auth/logout` | public | session (access token + httpOnly refresh cookie) |
| GET / POST | `/auth/me` · `/auth/change-password` | logged in | own account |
| GET / POST | `/users` | admin | list / create (temporary password shown once) |
| PATCH | `/users/{id}` | admin | role and/or active |
| POST | `/users/{id}/reset-password` | admin | new temporary password |
| GET | `/audit-log` | admin | who changed what |
| GET | `/overview` | viewer | platform health summary (home page) |
| GET / POST | `/sources` | viewer / admin | list (secrets hidden) / register (UC-01) |
| GET | `/sources/{name}` | viewer | one source |
| POST | `/sources/{name}/test` | operator | connection test, reads no data (UC-02) |
| GET | `/sources/{name}/datasets` | operator | datasets the source offers now |
| PUT | `/sources/{name}/ingestion` | operator | datasets, default mode, schedule (UC-03) |
| POST | `/pipeline/run` | operator | load (+ validate + build) in the background → 202 (UC-04/05) |
| POST | `/pipeline/reprocess` | operator | re-validate quarantined runs + build (Workflow D) |
| GET | `/runs` · `/runs/{id}` | viewer | history; detail = failed step, checkpoint, attempts, failed rules, retryability (UC-09/18) |
| POST | `/runs/{id}/retry` | operator | retry a failed run, then rebuild if everything is good (UC-10) |
| GET | `/checkpoints` · `/freshness` | viewer | incremental bookmarks, data age (UC-16) |
| GET | `/validation-runs` · `/quality/results` · `/quarantine` | viewer | data quality (UC-17); raw payload admin-only |
| POST · GET | `/transform` · `/transform-runs` | operator · viewer | dbt build (atomic) and its history (UC-08) |
| GET | `/alerts` | viewer | alert events (`?open_only=true`) |
| POST | `/alerts/{id}/ack` | operator | acknowledge |
| POST | `/alerts/check-freshness` | operator | raise stale-data alerts now |
| GET | `/analytics/options` | viewer | segments, categories, date range with data |
| GET | `/analytics/sales` | viewer | Sales dashboard (UC-11): `start`, `end`, `segment`, `grain` |
| GET | `/analytics/customers` | viewer | Customer analytics (UC-12): `start`, `end`, `segment` |
| GET | `/analytics/reports` · `/analytics/export/{report}.csv` | viewer | report list / CSV with the same filters (UC-14) |
| GET | `/warehouse/tables` | viewer | staging + warehouse tables and columns (UC-13) |
| POST | `/warehouse/query` | viewer | one read-only SELECT, JSON or CSV |
| GET | `/warehouse/export/{schema}/{table}.csv` | viewer | table download (≤ 100,000 rows) |

Status codes: 401 not logged in · 403 role too low · 404 not found · 409 duplicate /
warehouse not built · 422 invalid input (with the field) · 503 auth or reader not configured.
