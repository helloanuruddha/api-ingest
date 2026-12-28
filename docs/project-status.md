# Project status

_Last updated: 2026-12-20_

This page records what has been built in `api-ingest`, how it was checked, and what is still to do.

## Summary

| Area                     | Status                                   |
| ------------------------ | ---------------------------------------- |
| Core service (FastAPI)   | ✅ Done                                  |
| Plugin framework         | ✅ Done                                  |
| Plugins (2 public APIs)  | ✅ Done: Open-Meteo, Hacker News         |
| Tests                    | ✅ 224 tests, ~99.7% branch coverage     |
| Docker image             | ✅ Done (multi-stage, non-root)          |
| Documentation            | ✅ Done                                  |
| CI workflow              | ✅ Done (GitHub Actions)                 |
| Release workflow (CD)    | ⏳ Planned (removed from current scope)  |
| Deployment to GKE        | ⏳ Planned (removed from current scope)  |

> **Scope.** This repository currently covers the backend service design and CI. The release workflow,
> Helm chart and GKE deployment were removed to keep the scope focused. They remain in the git
> history and will be added back later.

## What was done

The service was built step by step, one or two commits per step on `main`.

### 1. Project scaffold
- Python **3.15** project managed with **uv** (`src/` layout, hatchling, `uv.lock`).
- Quality tooling: **ruff** (lint + format), **mypy --strict**, **pytest** with a 90% coverage gate.
- `.editorconfig`, `.gitattributes` (LF line endings), `.gitignore`.

### 2. Core layer (`src/api_ingest/core/`)
- **Settings** with `pydantic-settings` (`APP_` env prefix), validated at startup.
- **Structured JSON logging** for Cloud Logging, with the request ID, plugin and module added to every log line.
- **Errors** as one `AppError` hierarchy, returned to clients as RFC 9457 `application/problem+json`.
- **Prometheus metrics** for HTTP requests, module runs, upstream calls and retries.

### 3. HTTP client, cache and concurrency (`framework/http.py`, `cache.py`, `concurrency.py`)
- One pooled `httpx` client per plugin, with timeouts, a concurrency limit and a rate limiter.
- Retries with exponential backoff and full jitter. `Retry-After` is honoured, and very long waits fail fast.
- Upstream failures are mapped to clear errors (502/503/504/404). Upstream bodies are never leaked to callers.
- Cache backends: in-memory LRU+TTL, or Redis (fails open if Redis is down).
- `SingleFlight` stops many identical requests from all hitting the upstream at once.

### 4. Plugin framework (`framework/plugin.py`, `registry.py`, `manager.py`, `executor.py`)
- **Registry + factory method:** plugins register with `@register_plugin` and are checked at import time.
- **Discovery:** built-in plugins are found automatically; external packages can add plugins through entry points.
- **Template method:** every module splits `fetch` (I/O only) from `process` (pure business rules), so the rules are easy to test.
- **PluginManager** handles startup and shutdown. **ModuleExecutor** handles parameter validation, caching with versioned keys and TTL precedence, and metrics.

### 5. API layer (`src/api_ingest/api/`)
- `/v1/plugins` catalogue, plus one **typed route per module** with its own OpenAPI schema.
- Shared response envelope `ModuleResponse[T]` and an `X-Cache: HIT|MISS` header.
- `/healthz`, `/readyz` (with readiness checks) and `/metrics`.
- Optional `X-API-Key` authentication (several keys, constant-time compare).
- Request-ID middleware and access logging.

### 6. Plugin: Open-Meteo (weather)
- `current`: current weather with comfort level, alerts and an outdoor score.
- `daily-summary`: forecast for 1–16 days with statistics.
- City lookup through the geocoding API (cached for 24 h). Metric or imperial units.

### 7. Plugin: Hacker News
- `top-stories`: top/best/new/ask/show feeds with filtering and sorting (including a "trending" score).
- `user-activity`: a user's profile and recent activity.
- Items are fetched concurrently and cached individually. Missing items are counted, not fatal.

### 8. Plugin template and guide
- `plugins/_template/`: a complete plugin to copy (it is not loaded by discovery).
- `docs/adding-a-plugin.md`: step-by-step guide.

### 9. Docker image
- Multi-stage build with uv. The runtime image runs as a non-root user (uid 10001) and has a `HEALTHCHECK`.
- Works with a read-only root file system.

### 10. Documentation
- `README.md`, `docs/architecture.md`, `docs/adding-a-plugin.md`, `LICENSE` (MIT).

## How it was verified

- **Locally:** 224 tests pass, ~99.7% coverage, ruff and `mypy --strict` clean.
- **Against the real APIs:** both plugins were called live (weather for several cities, Hacker News feeds and users), including cache hits and 404 cases.

## What remains

### 1. CI/CD (release planned)
- [x] CI workflow: ruff, `mypy --strict`, pytest with the coverage gate, container build and smoke test, image CVE scan.
- [ ] Release workflow: build and push the image on a version tag, then deploy.

### 2. Deploy to Google Cloud (planned)
- [ ] Helm chart (Deployment, Service, HPA, PodDisruptionBudget, optional Redis and Ingress).
- [ ] GKE cluster, Artifact Registry and keyless authentication from CI (Workload Identity Federation).
- [ ] Production values: `APP_ENABLED_PLUGINS`, Redis cache, API key secret, HTTPS.

### 3. Optional improvements
- [ ] A third plugin, to show again how little code a new source needs.
- [ ] Tracing with OpenTelemetry.
- [ ] A small dashboard for the Prometheus metrics.
