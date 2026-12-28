# Architecture

## Components

```mermaid
flowchart LR
    client([API client]) -->|HTTP| mw

    subgraph app["api-ingest service (FastAPI, one process per replica)"]
        direction TB
        mw[RequestContextMiddleware<br/>request ID · access log · metrics · safe 500s]
        mw --> routes[Typed module routes<br/>generated per module]
        routes --> exec[ModuleExecutor<br/>validate · cache · single-flight]
        exec --> pm[PluginManager<br/>live plugin instances]
        pm --> om[open_meteo plugin]
        pm --> hn[hacker_news plugin]
        om --> http1[ApiClient<br/>pool · retries · rate limit]
        hn --> http2[ApiClient<br/>pool · retries · concurrency]
    end

    exec <--> cache[(Redis<br/>shared cache)]
    http1 -->|HTTPS| omapi[(Open-Meteo API)]
    http2 -->|HTTPS| hnapi[(Hacker News API)]
    prom[Prometheus] -. scrapes /metrics .-> mw
```

| Layer | Package | Responsibility |
|---|---|---|
| HTTP | `api_ingest.api` | Routing, auth, request context, error rendering (problem+json), probes, metrics endpoint |
| Framework | `api_ingest.framework` | Plugin contracts, registry/factory, discovery, lifecycle, execution pipeline, HTTP client, cache |
| Plugins | `api_ingest.plugins.*` | Product-specific: upstream models, fetch (I/O) and process (business rules) |
| Core | `api_ingest.core` | Settings, logging, request context, error hierarchy, metric definitions |

Dependencies point inwards: plugins depend on the framework, never the other way round, and the core
depends on nothing else in the service.

## Request lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant M as Middleware
    participant R as Module route
    participant E as ModuleExecutor
    participant K as Cache
    participant P as Module (plugin)
    participant U as Third-party API

    C->>M: GET /v1/plugins/open_meteo/modules/current?city=Colombo
    M->>M: resolve X-Request-ID, start timer
    M->>R: dispatch
    R->>R: validate query against the module's params model (422 on failure)
    R->>E: execute(plugin, module, params)
    E->>K: get(open_meteo:current:v1:<sha256(params)>)
    alt cache hit
        K-->>E: result + original fetched_at
    else cache miss (concurrent identical requests share one call)
        E->>P: run(params)
        P->>U: fetch (pooled client, retries, Retry-After, rate limit)
        U-->>P: payload, validated into upstream models
        P->>P: process: normalise + business rules (pure)
        P-->>E: typed result
        E->>K: set(key, result, ttl)
    end
    E-->>R: Execution(data, cached, fetched_at, duration)
    R-->>M: 200 envelope + X-Cache header
    M->>M: access log, metrics, X-Request-ID header
    M-->>C: response
```

## Design patterns

| Pattern | Where | Why |
|---|---|---|
| **Plugin architecture** | `framework/plugin.py`, `plugins/*` | A new product is one package; the core never changes |
| **Registry + Factory Method** | `PluginRegistry.register` / `.create` | Classes register at import time; the factory builds configured instances (settings + HTTP client) |
| **Template Method** | `Module.run` → `fetch` + `process` | The framework owns the pipeline; plugins fill in the I/O step and the business-rule step |
| **Gateway** | `HackerNewsApi` | Hides fan-out, per-item caching and partial failure behind simple methods |
| **Strategy** | `Cache` protocol: `MemoryCache` / `RedisCache` | Backend chosen by config; callers never know which one |
| **Single-flight** | `framework/concurrency.py` | Prevents cache stampedes on expiry |
| **Dependency injection** | `create_app(settings, registry, plugin_settings)` | No global state; tests build isolated apps |

## Decisions and trade-offs

**One typed route per module, rather than one generic route.** Each module's route is generated from
its declaration, so OpenAPI shows its real parameters and response schema. A generic fallback route
still returns precise `plugin_not_found` / `module_not_found` errors.

**Fetch and process are separate steps.** All I/O is in `fetch` and all business logic in `process`.
Business rules are then pure functions, tested exhaustively with table-driven tests and no mocks,
while `fetch` is tested by replaying recorded payloads.

**Validate at the boundary.** Upstream payloads are parsed into Pydantic models as they arrive. If a
provider changes its response, callers get a clear `502 upstream_bad_response`, not a `KeyError` from
deep in a rule.

**The cache fails open.** The cache is an optimisation. If Redis is down, requests still succeed by
calling the provider. `/readyz` reports `degraded` but still returns `200`: failing readiness would take
every replica out of service at once, turning a cache outage into a full outage.

**Partial results for fan-out.** Losing 1 of 30 Hacker News items returns 29 with `unavailable: 1`
rather than an error. Only upstream errors are tolerated; programming errors always propagate.
Results with failed items are cached for at most 10 s, so gaps don't outlive the failure while the provider
is still shielded from repeated calls. Items that no longer exist don't count: retrying can't bring them back.

**Retries respect the caller.** 429 and 5xx responses are retried with exponential backoff and full
jitter, honouring `Retry-After`. If the provider asks for a wait longer than 30 s, the service fails
fast with 503 and `Retry-After`, instead of holding the caller's connection open.

**Errors follow RFC 9457.** Every error is `application/problem+json` with a stable `code` and the
`request_id`. Upstream response bodies are logged but never returned, since they can contain anything.

**One process per replica.** Uvicorn runs a single worker, and the service scales by adding replicas
rather than worker processes. Health probes then reflect exactly one process, CPU-based autoscaling
sees real load, and Prometheus metrics need no multi-process handling. The service is stateless (shared
state lives in Redis), so replicas can be added or removed freely.

**Plugins are enabled explicitly in production.** Discovery finds every plugin, but
`APP_ENABLED_PLUGINS` decides what is served, so new code is never exposed by accident. A typo in
the list fails startup.

**Metric labels are bounded.** Labels use route templates, plugin and module names, and status codes,
never raw paths or parameters, so no caller can create unbounded time series.

## Common pitfalls this design avoids

Integration services built around plugins often run into the same problems. This one avoids them:

| Common pitfall | Here |
|---|---|
| Modules selected with `if module == ...` chains | One class per module, routed by the registry |
| Work done at import time, with global mutable state | `create_app()` factory and lifespan-managed instances |
| Errors returned as HTTP 200 | Correct status codes and problem+json |
| Blocking `time.sleep` inside async code | Non-blocking backoff and rate limiting |
| A new HTTP client for every request | One pooled client per plugin, closed on shutdown |
| A health endpoint that dumps configuration | Separate liveness and readiness probes that expose nothing |
| Lint and type checks that are optional | `ruff`, `mypy --strict` and a 90% coverage gate |
| Credentials in code or config files | Secrets only from the environment (`SecretStr`, never defaulted or logged) |
