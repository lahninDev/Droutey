# Changelog

All notable changes to Droutey are documented here.

## [2.0.0] — 2026-12-25

Security fixes, SQLite support and a versioned admin API. Upgrading is recommended: the kill switch and key revocation
problems below affect 1.0.1 and earlier. Rebuild the Docker image and reload open browser tabs. Existing PostgreSQL
deployments need no manual database steps and no new environment variables. Scripts that call the admin API must switch to
`/api/v1`.

### Added

- **SQLite as an alternative to PostgreSQL.** Set `DROUTEY_DATABASE_URL=sqlite+aiosqlite:////data/droutey.db`, or use
  `docker-compose.sqlite.yml` to run one container with one data file. Costs and budgets are exact, a second instance on the
  same file is refused, and the README covers the data volume and backups. PostgreSQL stays the default, and existing
  deployments need no changes. There is no tool to move data between the two.

- **Full Swagger docs for the admin API.** Every endpoint, field and error is described, with the login shown. Set
  `DROUTEY_ENABLE_API_DOCS=true` and open `/api/docs`. It stays off by default.

### Changed

- **The admin API moved from `/api/...` to `/api/v1/...`.** The old paths return 404. The UI is updated and sessions stay
  valid, but browser tabs opened before the upgrade need a reload. Scripts that call the admin API must use the new paths.
  The `/v1` proxy, `/healthz` and `/readyz` are unchanged.

### Security

- The kill switch, and disabling or revoking a key or provider, now also stop requests that were just being authorized.
  Under load a few could start right after the stop and keep streaming.
- A revoked key can no longer become active again. When an enable and a revoke reached the same disabled key at the same
  moment, the enable could win and the key kept working. The database now refuses every change to a revoked key.

### Fixed

- Requests whose model name contains a NUL character are logged and count towards limits. On PostgreSQL they were not.
- Malformed text or dates, and editing a provider or price while it is being deleted, now return a clear error instead of a
  500.
- Requests that finish just after their key or provider was deleted stay in the request history. Their log entries were lost.
- Deleting a provider that has request history no longer fails with a 500 error. Its request logs are kept, without the
  provider.
- Requests that race each other now get the right error instead of a 500: a duplicate price returns `409`, and a key or
  price for a provider that was just deleted returns `404`.

## [1.0.1] — 2026-12-22

Performance, reliability and security update. Drop-in upgrade for v1.0.0: no database migration or new environment
variables; rebuild the Docker image.

### Security

- Hardened request parsing and validation: deeply nested JSON bodies now return a clean `400` instead of a `500` with a
  traceback; integer limit fields above int32 maximum return `422` instead of `500`; provider `base_url` rejects
  link-local / cloud-metadata addresses such as `169.254.169.254` while still allowing a local LLM server on loopback/LAN.
- Bounded the stored `model` value to 128 characters: a forwarded request with an over-long model can no longer be served
  while silently missing from `request_logs` and `usage_counters` (which let a local key evade its audit log and limits).
  Forwarding of valid models is unchanged.
- The upstream client refuses cookies and maps malformed upstream responses to fixed `upstream_unreachable` errors without
  logging upstream bytes.

### Fixed

- **Request limits are enforced under bursts**: admitted requests count immediately via an in-memory overlay, and cost
  limits include finished-but-unwritten usage, so a key with a 500/day limit can no longer serve thousands of requests in
  seconds because the background writer had not persisted counters yet.
- More than 100 concurrent streams no longer queue for an upstream connection or fail with `504`.
- Droutey raises its open-file limit at startup (Docker's default 1024 capped it near 500 concurrent streams).
- Graceful shutdown is bounded: streams still open 10 seconds after `SIGTERM` are cut and recorded, and usage is drained
  before exit (compose `stop_grace_period: 20s`).

### Changed

- Upstream HTTP uses an aiohttp-backed httpx transport (`httpx-aiohttp`): 1000 concurrent streams without errors.
  `HTTP(S)_PROXY` environment variables are no longer used for upstream calls.
- The UI loads ~4× fewer bytes: precompressed assets, year-long caching of hashed files, and pages loaded on first visit.
- Dashboard under heavy live traffic: browser main-thread use drops from ~26% to ~3% via compositor-animated pulses,
  memoized map nodes/sections, and showing the first 20 active requests; monthly usage summary is polled every 30 s.
- Usage records are written in batches; database pool is 10 + 20 with no connection pre-ping. Benchmark throughput rises
  from ~265 to ~400 req/s.

## [1.0.0] — 2026-12-20

First stable release: Traffic Flow (Phase 7, M7 signed off) and revoked-key cleanup.

### Added

- **Delete revoked keys** (ADR-030): a trash button on each revoked key (Keys list and key page) and **Delete revoked keys**
  on the Keys page, both with confirmation; `DELETE /api/keys/{id}` (revoked keys only) and
  `POST /api/keys/purge-revoked`. Keys revoked longer than `DROUTEY_REVOKED_KEY_RETENTION_DAYS` (default 30, `0` = keep)
  are deleted automatically by the maintenance task. Migration 0003 keeps request history (key reference set to NULL)
  and removes the key's usage counters.
- Dashboard "Spend & limits": "Set a key limit" / "Set a provider limit" buttons when no limits exist, and an "Add limit"
  menu in the card header, pointing to where limits are configured.
- Licensed under **MIT** (ADR-031).
- **Traffic Flow** map at the top of the Dashboard: provider clusters with their local keys, live edges with "N live"
  chips and moving pulses (static under reduced motion), switches on every node (confirm on disable, aborted-count toast),
  a detail drawer for keys and providers (in-flight requests, usage vs limits, connectivity test), a suspended overlay with
  Resume, "Show revoked", collapsible clusters, and a stacked layout on small screens.
- `/providers?new=1` and `/keys?new=1&provider_id=…` deep links open the create modals (provider preselected).

### Changed

- Unchecked switches have a visible track in both themes.

## [0.2.0] — 2026-12-20

UI redesign (Phase 6, M6 signed off).

### Added

- **UI redesign (v0.2.0 scope):** calm design system (cool neutrals, teal accent) with light and dark
  themes (follows the OS, persisted toggle, no flash on load), self-hosted Inter / JetBrains Mono, Tabler icons, placeholder logo and
  favicon; new app shell with the kill switch and proxy status in the top bar on every page and a suspended banner; restyled
  Dashboard (24 h KPI cards with sparklines, spend & limits, live active requests), Providers (cards), Keys (table with
  live in-flight counts, model chips, relative last-used), Activity (requests + audit log tabs, URL filters, request
  detail drawer), Settings (password, instance, templates) and Login.
- `GET /api/usage/timeseries?range=24h|7d|30d` for sparklines (zero-filled UTC buckets plus previous-window totals).

- Provider presets and model price templates in the admin UI and `GET /api/templates`, sourced from a static snapshot of
  OpenCode's models.dev catalog (2026-12-20). Templates are editable prefills and explicitly documented as staleable.
- Live catalog refresh from OpenCode models.dev via the Providers page **Refresh templates** button,
  `POST /api/templates/refresh`, and `droutey update-templates`; the refreshed catalog is persisted in the new
  `template_catalog` table (`0002_template_catalog` migration) with an audit event, and falls back to the bundled snapshot.
- Pricing disclaimer in API/UI: OpenCode's models.dev pricing may differ from official provider pricing (OpenCode plans can
  offer competitive usage multipliers such as 5-6x); verify official rates before relying on budgets.
- `make update-templates` / `scripts/update_model_templates.py` refreshes the bundled snapshot from models.dev, filtering
  deprecated, beta, non-chat and non-text models and keeping the newest models per provider.
- DeepSeek templates now match `/v1/models` (`deepseek-flash`, `deepseek-v4-pro`); retired legacy aliases such as
  `deepseek-chat`, `deepseek-reasoner`, and `deepseek-v4-flash` are excluded.

### Changed

- Estimated spend shows `<$0.01` (or `<$0.0001` in 4-digit columns) for positive amounts below display precision
  instead of `$0.00`, so cheap models don't look free.

### Fixed

- Oversized `/api/*` request bodies are now rejected with `413 request_too_large` before FastAPI parses them, including
  invalid JSON and chunked bodies.

## [0.1.0] — 2026-12-20

First working release.

### Added

- Self-hosted proxy for OpenAI-compatible and Anthropic-compatible providers, forwarding native formats without
  cross-provider translation.
- Local `drt_…` keys bound to one provider, with one-time secret reveal, expiry, model allowlists, disable/enable, and
  terminal revocation.
- Fresh database authorization on every proxy request: global kill switch → provider → key → endpoint/model validation.
- In-flight request abort after commit when a key or provider is disabled/revoked or the kill switch is suspended.
- Per-key rate, concurrency, daily request count, daily/monthly estimated cost, and request deadline limits; provider
  daily/monthly estimated cost limits.
- SSE streaming with event-by-event passthrough, terminal native error events, per-chunk abort/deadline checks, and
  cleanup on every exit path.
- Admin API for authentication/sessions, router settings, providers, keys, prices, usage summaries, request logs,
  active requests, audit events, and metadata, with OpenAPI type generation.
- React admin UI for login, dashboard/kill switch, activity, providers/prices, keys/secret reveal, and settings/audit.
- PostgreSQL schema and Alembic migration for all tables, single-instance advisory lock, and usage accounting worker
  with retention maintenance.
- Production multi-stage Docker image and Compose stack with read-only container filesystem, non-root uid 10001,
  healthchecks, and private database networking.
- Offline-friendly test suite covering adapters, security primitives, schema/constraints, admin API, proxy
  non-streaming/streaming paths, SDK compatibility, frontend components/client, and concurrent failure scenarios.

### Security

- Fernet credential encryption at rest, SHA-256 local key/session token hashing, argon2id admin passwords.
- Strict log redaction backstop, allowlisted upstream/response headers, no request/response bodies in storage or logs.
- Admin CSRF origin/content-type checks, login throttling, and fail-closed behavior on database outage.
