# api-ingest

A pluggable backend service that fetches data from third-party APIs, normalizes it, applies
business rules, and serves the result over a typed HTTP API.

Each third-party product is a **plugin**. Plugins are discovered and built by a **registry/factory**,
so adding a new product means adding one package. The core service doesn't change.

> 🚧 Work in progress. Architecture, setup and deployment docs will be completed as the build progresses.

## Tech stack

- **Python 3.15**, **FastAPI**, **Pydantic v2**, **httpx** (async)
- **uv** for dependency management
- **pytest** + **respx** for tests, **ruff** + **mypy (strict)** for quality gates
- **Docker** + **Helm** for deployment to **Google Kubernetes Engine**
- **GitHub Actions** for CI/CD

## Quick start

```sh
uv sync
uv run pytest
```
