# api-ingest

[![CI](https://github.com/helloanuruddha/api-ingest/actions/workflows/ci.yml/badge.svg)](https://github.com/helloanuruddha/api-ingest/actions/workflows/ci.yml)
![Python 3.15](https://img.shields.io/badge/python-3.15-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)
![Coverage ≥ 90%](https://img.shields.io/badge/coverage-%E2%89%A590%25-brightgreen)
![mypy strict](https://img.shields.io/badge/mypy-strict-blue)

A **pluggable backend API service** for fetching and processing data from third-party APIs. It
fetches upstream data concurrently and reliably, validates and normalises it, applies business rules,
caches the results, and serves them through a typed, documented HTTP API.

Two public APIs, **Open-Meteo** (weather) and **Hacker News**, show the workflow end to end. They
need no API keys, so the whole service runs locally with no setup.

> **Scope.** This repository covers the **backend service design** and its CI pipeline. Continuous
> delivery and cloud deployment (Kubernetes on Google Cloud) are planned for later; see the [Roadmap](#roadmap).

---

## Design goals

| Goal | How the design meets it |
|---|---|
| **Add data sources without touching the core** | Each third-party product is a **plugin**; each data set it offers is a **module**. A registry discovers and builds them. |
| **Heavy, concurrent fetching** | Async I/O end to end, pooled HTTP clients, bounded fan-out (concurrency limits), per-plugin rate limiting |
| **Resilience against unreliable upstreams** | Timeouts, retries with exponential backoff and jitter, `Retry-After` handling, partial results, clear error mapping |
| **Low upstream load and latency** | TTL cache (in-memory or Redis), versioned keys, **single-flight** de-duplication against cache stampedes |
| **Testable business logic** | Each module separates **`fetch`** (I/O only) from **`process`** (pure business rules) |
| **Production-ready operations** | Structured JSON logs with request IDs, Prometheus metrics, liveness and readiness probes, RFC 9457 errors |
| **Stateless and horizontally scalable** | No in-process shared state is needed (Redis for a shared cache), one process per replica, container image included |

---

## Architecture

```mermaid
flowchart LR
    C([Client]) --> MW

    subgraph SVC["api-ingest (FastAPI)"]
        direction LR
        MW[Middleware<br/>request ID · access log · metrics] --> RT[Typed module routes<br/>generated per module]
        RT --> EX[ModuleExecutor<br/>validate · cache · single-flight]
        EX --> PM[PluginManager<br/>lifecycle]
        PM --> P1[open_meteo plugin] --> H1[ApiClient<br/>pool · retry · rate limit]
        PM --> P2[hacker_news plugin] --> H2[ApiClient<br/>pool · retry · concurrency]
    end

    EX <--> K[(Cache<br/>memory / Redis)]
    H1 --> A1[(Open-Meteo API)]
    H2 --> A2[(Hacker News API)]
    PR[Prometheus] -. scrapes /metrics .-> MW
```

### Layers

Dependencies point inwards: plugins depend on the framework, never the other way round, and the core
depends on nothing else in the service.

| Layer | Package | Responsibility |
|---|---|---|
| **HTTP** | `api_ingest.api` | Routing, API-key auth, request context, problem+json errors, probes, metrics endpoint |
| **Framework** | `api_ingest.framework` | Plugin contracts, registry/factory, discovery, lifecycle, execution pipeline, HTTP client, cache, single-flight |
| **Plugins** | `api_ingest.plugins.*` | Product-specific code: upstream models, `fetch` (I/O) and `process` (business rules) |
| **Core** | `api_ingest.core` | Settings, structured logging, request context, error hierarchy, metric definitions |

### Request pipeline

Every module request runs through the same framework pipeline. A plugin author writes only the two
steps in bold:

```
validate params → cache lookup → single-flight → **fetch** → **process** → cache store → response envelope
```

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Module route
    participant E as ModuleExecutor
    participant K as Cache
    participant P as Module (plugin)
    participant U as Third-party API

    C->>R: GET /v1/plugins/open_meteo/modules/current?city=Colombo
    R->>R: validate query against the module's params model (422 on failure)
    R->>E: execute(plugin, module, params)
    E->>K: get(open_meteo:current:v1:<sha256(params)>)
    alt cache hit
        K-->>E: cached result
    else cache miss (identical concurrent requests share one upstream call)
        E->>P: fetch(params)
        P->>U: pooled HTTP call with retries, backoff, rate limit
        U-->>P: payload, validated into upstream models
        E->>P: process(raw, params): pure business rules
        E->>K: set(key, result, ttl)
    end
    E-->>R: data + meta (cached, fetched_at, duration)
    R-->>C: 200 envelope + X-Cache: HIT|MISS + X-Request-ID
```

### Design patterns

| Pattern | Where | Why |
|---|---|---|
| **Plugin architecture** | `framework/plugin.py`, `plugins/*` | A new product is one package; the core never changes |
| **Registry + Factory Method** | `PluginRegistry.register` / `.create` | Plugins register at import time and are validated there; the factory builds configured instances |
| **Template Method** | `Module.run` → `fetch` + `process` | The framework owns the pipeline; plugins fill in the I/O step and the business-rule step |
| **Strategy** | `Cache` protocol: `MemoryCache` / `RedisCache` | Backend chosen by config; callers never know which one |
| **Gateway** | `HackerNewsApi` | Hides fan-out, per-item caching and partial failure behind simple methods |
| **Single-flight** | `framework/concurrency.py` | Collapses identical concurrent requests into one upstream call |
| **Dependency injection** | `create_app(settings, registry, plugin_settings)` | No global state; every test builds an isolated app |

### Handling heavy data workloads

- **Concurrent fan-out with limits.** The Hacker News API needs one request per item, so a single
  call can fan out to up to 100 upstream requests. They run in parallel, bounded per plugin by
  `max_concurrency` (default 16), so the service never floods a provider.
- **Rate limiting per plugin.** Each plugin has its own limiter (`rate_limit_per_second`), so one
  heavy source never uses up another source's limits.
- **Two-level caching.** Module results are cached by a hash of their parameters, and individual
  upstream items (such as HN stories) are cached separately, so overlapping requests reuse work.
- **Cache-stampede protection.** When a popular key expires, only one request calls the upstream;
  the others wait for that result.
- **Partial results.** If 1 of 30 items fails, the response returns 29 with `unavailable: 1`
  instead of failing the whole request. Results with failed items are cached for at most 10 s, so the
  full result returns soon after the provider recovers.
- **Fail fast, not hang.** Timeouts on every call. If a provider asks for a wait of more than 30 s
  in `Retry-After`, the service returns `503` with `Retry-After` instead of holding the connection open.
- **The cache fails open.** If Redis goes down, requests still succeed by calling the provider, and
  `/readyz` reports `degraded` but still returns `200`, so replicas stay in service.

More detail, including trade-offs, is in [docs/architecture.md](docs/architecture.md).

---

## Plugins

| Plugin | Module | Business rules |
|---|---|---|
| **Open-Meteo** (weather) | `current` | Comfort level from feels-like temperature and humidity; alerts for heat, freezing, wind, heavy rain and storms |
| | `daily-summary` | Daily outdoor score (0–100), period averages, rain totals, rainy days, hottest, coldest and best day |
| **Hacker News** | `top-stories` | Concurrent fan-out, time-decayed trending score, story kind and domain, feed statistics, partial results |
| | `user-activity` | Account age, karma per year, stories versus comments, points, active days, busiest hour |

### What a module looks like

```python
class ItemsModule(Module[ItemsParams, RawItemList, ItemsResult]):
    name = "items"  # → GET /v1/plugins/<plugin>/modules/items
    params_model = ItemsParams  # typed query parameters, shown in OpenAPI
    result_model = ItemsResult  # typed response, shown in OpenAPI
    cache_ttl_seconds = 300

    async def fetch(self, params: ItemsParams) -> RawItemList:
        # I/O only. Retries, timeouts, rate limiting and error mapping come from self.http.
        return await self.http.get_model("/items", RawItemList, params={"q": params.query})

    def process(self, raw: RawItemList, params: ItemsParams) -> ItemsResult:
        # Pure business rules: no I/O, easy to test with plain tables of inputs and outputs.
        ...
```

To add a data source, copy the tested template in `src/api_ingest/plugins/_template` and follow
[docs/adding-a-plugin.md](docs/adding-a-plugin.md). External packages can also add plugins through
Python entry points.

---

## Quick start

Requires [uv](https://docs.astral.sh/uv/). It installs Python 3.15 for you.

```sh
uv sync
uv run python -m api_ingest          # interactive API docs: http://localhost:8000/docs
```

```sh
curl "localhost:8000/v1/plugins"
curl "localhost:8000/v1/plugins/open_meteo/modules/current?city=Colombo"
curl "localhost:8000/v1/plugins/open_meteo/modules/daily-summary?latitude=51.5&longitude=-0.12&days=5&units=imperial"
curl "localhost:8000/v1/plugins/hacker_news/modules/top-stories?limit=20&sort=trending"
curl "localhost:8000/v1/plugins/hacker_news/modules/user-activity?username=pg"
```

Or run it as a container:

```sh
docker build -t api-ingest .
docker run --rm -p 8000:8000 --read-only --tmpfs /tmp api-ingest
```

The image is multi-stage, runs as a non-root user, and works with a read-only file system.

### Response format

Every module response uses the same envelope:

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

Errors are `application/problem+json` ([RFC 9457](https://www.rfc-editor.org/rfc/rfc9457)), with a
stable `code` and the request ID. Upstream response bodies are logged but never returned to clients.

```json
{ "title": "Location not found", "status": 404, "code": "location_not_found",
  "detail": "No place called 'Atlantis' was found.", "request_id": "16ea...", "extra": { "city": "Atlantis" } }
```

---

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /v1/plugins` | Catalogue: plugins, modules, endpoints, cache TTLs, parameter JSON Schemas |
| `GET /v1/plugins/{plugin}` | One plugin |
| `GET /v1/plugins/{plugin}/modules/{module}` | Run a module (typed parameters, documented in `/docs`) |
| `GET /healthz` · `GET /readyz` | Liveness · readiness (checks plugins and cache) |
| `GET /metrics` | Prometheus metrics (keep internal; do not expose publicly) |

## Configuration

All settings are environment variables and are validated at startup. The defaults suit local runs.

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

---

## Quality

```sh
uv run pytest                 # 224 tests, ~99.7% branch coverage, 90% gate
uv run ruff check .           # lint (including security rules)
uv run ruff format .          # format
uv run mypy                   # strict type checking
```

- **Tests never touch the network.** Plugin tests replay responses recorded from the real APIs.
- **Business rules are pure functions**, covered by table-driven tests with no mocks.
- **The framework is tested separately**: retries, backoff, `Retry-After`, rate limiting,
  single-flight, both cache backends, and plugin discovery and validation.

## Project layout

```
src/api_ingest/
├── api/          HTTP layer: routes, middleware, auth, problem+json, schemas
├── core/         settings, logging, request context, errors, metrics
├── framework/    plugin contracts, registry/factory, manager, executor, HTTP client, cache
└── plugins/      open_meteo/, hacker_news/, _template/
tests/            mirrors src/; plugin tests use recorded fixtures
docs/             architecture, adding a plugin, project status
Dockerfile        multi-stage, non-root container image
```

## Tech stack

Python 3.15 · FastAPI · Pydantic v2 · httpx (async) · Redis · Prometheus client · uvicorn ·
pytest + respx · ruff · mypy (strict) · uv · Docker

## Roadmap

- [x] **CI pipeline**: lint, type checks, tests, container build, image vulnerability scan
- [ ] **CD pipeline**: build and push images, deploy on release tags
- [ ] **Cloud deployment**: Kubernetes on Google Cloud (GKE), with Helm, autoscaling and managed Prometheus
- [ ] More plugins, OpenTelemetry tracing, a metrics dashboard

## License

[MIT](LICENSE)
