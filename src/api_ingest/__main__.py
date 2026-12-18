"""Entry point: ``python -m api_ingest``.

Runs a single uvicorn worker. In Kubernetes we scale with pod replicas (HPA) rather than worker
processes: each pod stays small, probes reflect a single process, and the scheduler sees real usage.
"""

from __future__ import annotations

import uvicorn

from api_ingest.core.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "api_ingest.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        proxy_headers=True,
        forwarded_allow_ips="*",  # Behind the GKE load balancer; client IPs come from X-Forwarded-For.
        access_log=False,  # Access logs come from RequestContextMiddleware.
        log_config=None,  # Keep our logging configuration.
        timeout_graceful_shutdown=20,  # Must stay below the pod's terminationGracePeriodSeconds.
    )


if __name__ == "__main__":
    main()
