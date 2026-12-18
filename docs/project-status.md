# Project status

_Last updated: 2026-12-18_

This page records what has been built in `api-ingest`, how it was checked, and what is still to do.

## Summary

| Area                     | Status                                   |
| ------------------------ | ---------------------------------------- |
| Core service (FastAPI)   | ✅ Done                                  |
| Plugin framework         | ✅ Done                                  |
| Plugins (2 public APIs)  | ✅ Done: Open-Meteo, Hacker News         |
| Tests                    | ✅ 219 tests, ~99.7% branch coverage     |
| Docker image             | ✅ Built and tested in CI                |
| Helm chart               | ✅ Linted and schema-validated in CI     |
| CI workflow              | ✅ Green on `main`                       |
| Release (CD) workflow    | ✅ Written, inactive until GCP is set up |
| Documentation            | ✅ Done                                  |
| Deployment to GKE        | ⏳ Not started (next step)               |

## What was done

The work followed a 13-step plan. Each step is one or two commits on `main`.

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
- Built and tested only in CI (Docker is not installed locally).

### 10. Helm chart (`charts/api-ingest/`)
- Deployment, Service, ServiceAccount, ConfigMap, HPA, PodDisruptionBudget.
- Hardened security contexts, topology spread and graceful shutdown.
- Optional: Redis, Google Managed Prometheus (`PodMonitoring`), GCE Ingress.
- `helm test` connection check.

### 11. CI workflow (`.github/workflows/ci.yml`)
- **quality:** ruff, mypy, pytest with coverage.
- **container:** hadolint, image build, run the image hardened (read-only, non-root), smoke-test the endpoints, Trivy scan.
- **helm:** `helm lint --strict` and kubeconform validation for the default, GKE and all-features values.
- Dependabot for uv, GitHub Actions and Docker.

### 12. Release / CD workflow (`.github/workflows/release.yml`)
- Runs on a `v*.*.*` tag or manually.
- Signs in to Google Cloud with **Workload Identity Federation** (no stored keys).
- Pushes the image to **Artifact Registry** and deploys to **GKE** with `helm upgrade --install`, with automatic rollback and `helm test`.
- Production values: `deploy/values-gke.yaml`.
- Skips itself until the GCP repository variables are set.

### 13. Documentation
- `README.md`, `docs/architecture.md`, `docs/deployment-gke.md`, `docs/adding-a-plugin.md`, `LICENSE` (MIT).

## How it was verified

- **Locally:** 219 tests pass, ~99.7% coverage, ruff and `mypy --strict` clean.
- **Against the real APIs:** both plugins were called live (weather for several cities, Hacker News feeds and users), including cache hits and 404 cases.
- **In CI:** all three jobs pass on the latest commit. The container starts healthy, both plugins load, the image runs as non-root, and the Kubernetes manifests are valid.

## What remains

### 1. Deploy to Google Cloud (GKE)
Follow [`deployment-gke.md`](deployment-gke.md). In short:

- [ ] Enable the needed Google Cloud APIs.
- [ ] Create an Artifact Registry repository.
- [ ] Create a GKE Autopilot cluster.
- [ ] Create the deployer service account and the Workload Identity Federation pool/provider.
- [ ] Set the GitHub repository variables: `GCP_PROJECT_ID`, `GCP_REGION`, `GKE_CLUSTER`, `ARTIFACT_REPO`, `WIF_PROVIDER`, `WIF_SERVICE_ACCOUNT`.
- [ ] Create the `production` environment in GitHub (optionally with required approval).
- [ ] Push a tag (for example `v0.1.0`) to run the release workflow.
- [ ] Check the deployment: pods ready, `/readyz`, a plugin request through the load balancer.
- [ ] Optional: API key secret, static IP, HTTPS.
- [ ] After the demo, delete the cluster and load balancer to stop billing (commands are in the guide).

> These steps create billable resources, so each one should be run deliberately.

### 2. Repository housekeeping
- [ ] Review and merge the Dependabot PRs that update GitHub Actions (they also clear the "Node.js 20 is deprecated" warnings).

### 3. Optional improvements (not required)
- [ ] A third plugin, to show again how little code a new source needs.
- [ ] HTTPS with a Google-managed certificate on the Ingress.
- [ ] Tracing with OpenTelemetry (Cloud Trace).
- [ ] A small dashboard for the Prometheus metrics.
