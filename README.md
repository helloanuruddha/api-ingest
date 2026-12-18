# api-ingest

[![CI](https://github.com/helloanuruddha/api-ingest/actions/workflows/ci.yml/badge.svg)](https://github.com/helloanuruddha/api-ingest/actions/workflows/ci.yml)
![Python 3.15](https://img.shields.io/badge/python-3.15-blue)
![Coverage ≥ 90%](https://img.shields.io/badge/coverage-%E2%89%A590%25-brightgreen)
![mypy strict](https://img.shields.io/badge/mypy-strict-blue)

A **pluggable backend service** that fetches data from third-party APIs, validates and normalises it,
applies business rules, and serves the results through a typed, documented HTTP API. It is built to
run on **Google Kubernetes Engine**.

Each third-party product is a **plugin**, and each data set it offers is a **module**. Plugins are
discovered and built by a **registry and factory**, so adding a product means adding one package. The
core never changes.

## Highlights

- **Plugin framework**: registry/factory with import-time validation, auto-discovery (including
  plugins from separately installed packages), and per-plugin settings, HTTP client and lifecycle
- **A typed route per module**, generated from the module's declaration, with full OpenAPI docs at `/docs`
- **Resilient outbound HTTP**: connection pooling, timeouts, retries with backoff and jitter, `Retry-After`
  handling, rate limiting, concurrency limits, and mapping of upstream errors
- **Caching**: in-memory or Redis, TTL per module, versioned keys, and **single-flight** de-duplication
  against cache stampedes; fails open if Redis is down
- **Operations**: structured JSON logs with request IDs, Prometheus metrics, liveness and readiness
  probes, and RFC 9457 error responses
- **Delivery**: hardened non-root image, production Helm chart (HPA, PDB, zone spreading), blocking CI
  (lint, strict types, tests with ≥ 90% coverage, container smoke test, CVE scan, Helm schema
  validation), and keyless deployment to GKE via Workload Identity Federation

## Plugins

| Plugin | Module | Business rules |
|---|---|---|
| **Open-Meteo** (weather) | `current` | Comfort level from feels-like temperature and humidity; alerts for heat, freezing, wind, heavy rain and storms |
| | `daily-summary` | Daily outdoor score (0–100), period averages, rain totals, rainy days, hottest, coldest and best day |
| **Hacker News** | `top-stories` | Concurrent fan-out, time-decayed trending score, story kind and domain, feed statistics, partial results |
| | `user-activity` | Account age, karma per year, stories versus comments, points, active days, busiest hour |

Both APIs are public and need no key, so you can run everything locally with no setup.

## Quick start

Requires [uv](https://docs.astral.sh/uv/). It installs Python 3.15 for you.

```sh
uv sync
uv run python -m api_ingest          # http://localhost:8000/docs
```

```sh
curl "localhost:8000/v1/plugins"
curl "localhost:8000/v1/plugins/open_meteo/modules/current?city=Colombo"
curl "localhost:8000/v1/plugins/open_meteo/modules/daily-summary?latitude=51.5&longitude=-0.12&days=5&units=imperial"
curl "localhost:8000/v1/plugins/hacker_news/modules/top-stories?limit=20&sort=trending"
curl "localhost:8000/v1/plugins/hacker_news/modules/user-activity?username=pg"
```

Every module response has the same envelope:

```json
{
  "plugin": "open_meteo",
  "module": "current",
  "params": { "city": "Colombo", "latitude": null, "longitude": null, "units": "metric" },
  "data": {
    "location": { "name": "Colombo", "country": "Sri Lanka", "latitude": 6.924429, "longitude": 79.90725, "...": "..." },
    "condition": "Overcast", "temperature": 28.2, "feels_like": 33.4, "comfort": "hot", "alerts": [], "...": "..."
  },
  "meta": { "cached": false, "fetched_at": "2026-12-18T04:36:44Z", "duration_ms": 41.2, "request_id": "79ae..." }
}
```

Errors are `application/problem+json`, with a stable `code` and the request ID:

```json
{ "title": "Location not found", "status": 404, "code": "location_not_found",
  "detail": "No place called 'Atlantis' was found.", "request_id": "16ea...", "extra": { "city": "Atlantis" } }
```

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /v1/plugins` | Catalogue: plugins, modules, endpoints, cache TTLs, parameter JSON Schemas |
| `GET /v1/plugins/{plugin}` | One plugin |
| `GET /v1/plugins/{plugin}/modules/{module}` | Run a module (typed parameters, documented in `/docs`) |
| `GET /healthz` · `GET /readyz` | Liveness · readiness (checks plugins and cache) |
| `GET /metrics` | Prometheus metrics (not exposed through the Ingress) |

## Architecture

```mermaid
flowchart LR
    C([Client]) --> MW[Middleware<br/>request ID · logs · metrics]
    MW --> RT[Typed module routes]
    RT --> EX[ModuleExecutor<br/>validate · cache · single-flight]
    EX --> PM[PluginManager]
    PM --> P1[open_meteo] --> H1[ApiClient] --> A1[(Open-Meteo)]
    PM --> P2[hacker_news] --> H2[ApiClient] --> A2[(Hacker News)]
    EX <--> K[(Cache)]
```

A module splits its work into **`fetch`** (I/O only) and **`process`** (pure business rules). The
framework wraps them with validation, caching, de-duplication, metrics and logging. See
[docs/architecture.md](docs/architecture.md) for the request lifecycle, design patterns and trade-offs.

## Configuration

All settings are environment variables. The defaults are sensible for local runs.

| Variable | Default | Description |
|---|---|---|
| `APP_ENABLED_PLUGINS` | `*` | Comma-separated plugin names, or `*` for all discovered |
| `APP_API_KEYS` | *(empty)* | Comma-separated accepted `X-API-Key` values; empty disables auth |
| `APP_CACHE_BACKEND` | `memory` | `memory` or `redis` |
| `APP_REDIS_URL` | | `redis://host:6379/0`, when the backend is `redis` |
| `APP_CACHE_DEFAULT_TTL_SECONDS` | `300` | Used when a module sets no TTL |
| `APP_HTTP_TIMEOUT_SECONDS` / `APP_HTTP_MAX_RETRIES` | `10` / `3` | Outbound defaults |
| `APP_LOG_LEVEL` / `APP_LOG_FORMAT` | `INFO` / `json` | `console` is easier to read locally |
| `APP_DOCS_ENABLED` | `true` | Serve `/docs` and `/openapi.json` |
| `APP_<PLUGIN>_<SETTING>` | | Per plugin, e.g. `APP_OPEN_METEO_RATE_LIMIT_PER_SECOND=2` |

## Development

```sh
uv run pytest                 # tests, with a 90% coverage gate
uv run ruff check .           # lint
uv run ruff format .          # format
uv run mypy                   # strict type checking
```

Tests never touch the network: plugin tests replay responses recorded from the real APIs.

To add a product, follow [docs/adding-a-plugin.md](docs/adding-a-plugin.md), starting from the tested
template in `src/api_ingest/plugins/_template`.

## Deployment

| Piece | Where |
|---|---|
| Container image | [`Dockerfile`](Dockerfile): multi-stage, non-root, read-only-ready |
| Kubernetes | [`charts/api-ingest`](charts/api-ingest): Helm chart; production values in [`deploy/values-gke.yaml`](deploy/values-gke.yaml) |
| CI | [`.github/workflows/ci.yml`](.github/workflows/ci.yml): quality, container and Helm jobs |
| CD | [`.github/workflows/release.yml`](.github/workflows/release.yml): tag → Artifact Registry → GKE, rolls back on failure |
| GKE setup | [docs/deployment-gke.md](docs/deployment-gke.md): one-time `gcloud` setup, no Terraform and no keys |

## Project layout

```
src/api_ingest/
├── api/          HTTP layer: routes, middleware, auth, problem+json, schemas
├── core/         settings, logging, request context, errors, metrics
├── framework/    plugin contracts, registry/factory, manager, executor, HTTP client, cache
└── plugins/      open_meteo/, hacker_news/, _template/
tests/            mirrors src/; plugin tests use recorded fixtures
charts/           Helm chart
deploy/           environment values
docs/             architecture, adding a plugin, GKE deployment
```

## License

[MIT](LICENSE)
