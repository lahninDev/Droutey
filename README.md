# Droutey

**Route your tokens. Survive the drought.**

> **Status: 1.0.1** — performance, reliability and security update. See [CHANGELOG.md](CHANGELOG.md) for release notes.

Droutey is a small, self-hosted API router for people running several AI agents on a limited API budget. You give Droutey
your upstream credential once. Each agent or container gets its **own local key**. Then you can switch any agent off, cap what it
spends, or stop everything at once, without touching the agent's configuration or restarting its container.


<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/design/screenshots/v1.0.0/dashboard-dark.webp">
  <img alt="Droutey 1.0 dashboard: live Traffic Flow map with keys streaming to their providers, KPI sparklines, spend limits and active requests" src="docs/design/screenshots/v1.0.0/dashboard-light.webp">
</picture>

## Why

Copying one upstream API key into every container means:

- rotating the key means editing every environment,
- you can't cut off one agent without cutting off all of them,
- a forgotten background agent can keep spending your balance overnight,
- every container holds a credential worth real money.

Droutey sits in between. Agents only hold local `drt_…` keys, and the real credential stays in Droutey, encrypted at rest.

## Who it's for

Individual developers and small teams who self-host agents (Hermes, OpenCode, Claude Code, custom bots) on a personal server
or VPS. It is **not** an enterprise LLM gateway: there are no teams, no RBAC, no multi-provider load balancing.

## Features

- **OpenAI-compatible and Anthropic-compatible** providers (OpenAI, Anthropic, OpenRouter, DeepSeek, … anything that speaks either API with an API key).
- **Local keys**: one per agent, shown once, can be disabled, re-enabled or revoked for good. Optional expiry and model allowlist.
  Revoked keys can be deleted (one by one or all at once) and are cleaned up automatically after 30 days.
- **Immediate revocation**: every request is checked against the database. A disabled key fails on its next request, and its running streams are cut off.
- **Kill switch** for all traffic, plus per-provider and per-key switches.
- **Resource protection**: requests per minute, concurrent requests, daily request caps, daily/monthly **estimated** spend caps per key and per provider, maximum request duration.
- **Streaming** proxied event by event, with nothing buffered.
- **Traffic Flow map**: a live view of which key is talking to which provider right now, with "N live" chips, moving pulses,
  on/off switches on every node and a detail drawer.
- **Usage dashboard**: 24 h KPI cards with sparklines, spend vs limits, live in-flight requests, recent activity. Spend below a
  cent shows as `<$0.01`, so cheap models never look free.
- **Activity and audit log**: every request (filterable, linkable) and every admin change, side by side.
- **Admin UI** in light and dark themes (follows your OS), usable on a phone; fonts and icons are bundled, so the UI makes no
  third-party requests.
- **Privacy**: prompts and responses are never stored.

## How it works

```mermaid
flowchart LR
  A[agent containers] -- "drt_ local key" --> D[Droutey]
  D -- "kill switch → provider → key → model/limits" --> D
  D -- "real credential" --> U[OpenAI / Anthropic-compatible API]
  D --> P[(PostgreSQL)]
```

Requests are forwarded in the provider's own format. Droutey adds authorization and accounting, and does not translate
between providers.

## Installation

```bash
git clone https://github.com/lahninDev/Droutey.git droutey && cd droutey
cp .env.example .env
# fill in: DROUTEY_ENCRYPTION_KEY (docker compose run --rm droutey droutey generate-encryption-key),
#          POSTGRES_PASSWORD, DROUTEY_ADMIN_PASSWORD (first start only)
chmod 600 .env
docker compose up -d
# admin UI: http://127.0.0.1:8000
```

Connect an agent container by joining the `droutey_net` network and pointing it at Droutey:

```bash
# OpenAI-style clients
OPENAI_BASE_URL=http://droutey:8000/v1
OPENAI_API_KEY=drt_…
# Anthropic-style clients (SDKs, Claude Code)
ANTHROPIC_BASE_URL=http://droutey:8000
ANTHROPIC_API_KEY=drt_…
```

## Configuration

All configuration is done through environment variables prefixed `DROUTEY_`. Providers, keys, limits and prices are managed
in the admin UI.

## Provider and model templates

Creating a provider or adding a model price in the UI offers editable templates for popular providers and models, sourced
from a bundled snapshot of [OpenCode's models.dev catalog](https://models.dev/api.json) (snapshot date: 2026-12-20). They
cover OpenAI, Anthropic, DeepSeek, OpenRouter, Google Gemini, xAI, Groq and Mistral.

Templates are starting points, not authoritative pricing: model IDs and prices change, and the bundled catalog will go
stale. Prices come from OpenCode's models.dev catalog and may differ from official provider pricing (OpenCode's plans can
offer promotional usage multipliers such as 5-6x); verify current official model IDs and prices before relying on them for
budgets.

Refresh the live catalog stored in the database from OpenCode using any of:

- the **Refresh templates** button on the Providers page,
- `droutey update-templates` (CLI, using the current `DROUTEY_DATABASE_URL`), or
- `POST /api/templates/refresh` (admin API).

Use `make update-templates` to refresh only the bundled offline fallback in the repository before a release. A
scheduled/live refresh service remains post-0.1.0 work.

## Performance

One Python process with a small footprint (measured on a developer machine against a zero-latency fake upstream):

- ~94–101 MB RAM idle, 0 % CPU idle; image 314 MB.
- ~5 ms added per request; ~400 requests/s on one core (~200 with spend limits on the key).
- 1000 concurrent streams without errors; tokens are forwarded as they arrive.
- Request limits stay exact under bursts.

## Current limitations

- Chat Completions and Messages APIs only. No Responses API, embeddings, files or batches yet.
- Costs are **estimates** based on prices you enter. Request limits are exact, even under bursts. Cost limits are soft:
  they block the *next* request, so requests already in progress can go past the limit.
- Upstream requests ignore `HTTP(S)_PROXY` environment variables (no egress proxy support yet).
- Budget periods use UTC.
- One admin account and one Droutey instance, with no horizontal scaling.
- Only officially documented API-key authentication. No subscription or session-token reuse, ever.
- Provider quirks are passed through unchanged. Example: DeepSeek's Anthropic-compatible endpoint has no `/v1/models`,
  so model listing through such a key returns the upstream 404 (chat and `/v1/messages` work).

## Development

```bash
make test-unit   # backend unit tests
make lint        # ruff + mypy + frontend lint/typecheck
make check       # lint + tests + frontend tests + generated API types
```

The test suite covers backend proxy/admin behavior, security, and frontend component flows.

Requires Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 22 LTS and npm. Development database:

```bash
make dev-db      # start PostgreSQL via docker-compose.dev.yml
make dev-db-down # stop it
```

Run the backend and frontend dev servers in separate terminals:

```bash
make run
cd frontend && npm ci && npm run dev
```

## License

[MIT](LICENSE). Bundled fonts (Inter, JetBrains Mono) are under the SIL Open Font License 1.1.
