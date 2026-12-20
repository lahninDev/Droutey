# Droutey

**Route your tokens. Survive the drought.**

> **Status: early development.** The setup below describes the intended 0.1.0 experience.

Droutey is a small, self-hosted API router for people running several AI agents on a limited API budget. You give Droutey
your upstream credential once. Each agent or container gets its **own local key**. Then you can switch any agent off, cap what it
spends, or stop everything at once, without touching the agent's configuration or restarting its container.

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

## Features (0.1.0 scope)

- **OpenAI-compatible and Anthropic-compatible** providers (OpenAI, Anthropic, OpenRouter, DeepSeek, … anything that speaks either API with an API key).
- **Local keys**: one per agent, shown once, can be disabled, re-enabled or revoked for good. Optional expiry and model allowlist.
- **Immediate revocation**: every request is checked against the database. A disabled key fails on its next request, and its running streams are cut off.
- **Kill switch** for all traffic, plus per-provider and per-key switches.
- **Resource protection**: requests per minute, concurrent requests, daily request caps, daily/monthly **estimated** spend caps per key and per provider, maximum request duration.
- **Streaming** proxied event by event, with nothing buffered.
- **Usage dashboard**: requests, tokens and estimated cost per key and provider, recent activity, rejected and failed requests.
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

## Current limitations (by design for 0.1.0)

- Chat Completions and Messages APIs only. No Responses API, embeddings, files or batches yet.
- Costs are **estimates** based on prices you enter. Budgets are soft: they block the *next* request, so a request already in progress can go past the limit.
- Budget periods use UTC.
- One admin account and one Droutey instance, with no horizontal scaling.
- Only officially documented API-key authentication. No subscription or session-token reuse, ever.

## Development

```bash
make test-unit   # backend unit tests
make lint        # ruff + mypy
make check       # lint + tests + generated API types
```

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/). Development database:

```bash
make dev-db      # start PostgreSQL via docker-compose.dev.yml
make dev-db-down # stop it
```

## License

See [LICENSE](LICENSE).
