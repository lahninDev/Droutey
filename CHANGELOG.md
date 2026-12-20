# Changelog

All notable changes to Droutey are documented here.

## [Unreleased]

### Documentation

- Logged a post-1.0 performance audit plan and future optimization tasks (draft lightweight budgets, baseline harness,
  hotspot hypotheses and guardrails).

### Fixed

- Updated the README dashboard screenshots (light/dark) to fix a visual bug in the v1.0.0 capture.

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
