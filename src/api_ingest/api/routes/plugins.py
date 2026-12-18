"""Plugin catalogue and module execution endpoints.

Each module gets its **own typed route**, generated from its declaration, so ``/docs`` shows its real
query parameters and response schema. A generic fallback route after them returns precise
``plugin_not_found`` / ``module_not_found`` errors for unknown names.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel

from api_ingest.api.schemas import ModuleInfo, ModuleResponse, PluginInfo, ResponseMeta
from api_ingest.api.security import require_api_key
from api_ingest.core.config import Settings
from api_ingest.core.context import request_id_var
from api_ingest.framework.executor import ModuleExecutor
from api_ingest.framework.manager import PluginManager
from api_ingest.framework.plugin import AnyModule, Plugin
from api_ingest.framework.registry import PluginRegistry

API_PREFIX = "/v1"


def module_path(plugin: str, module: str) -> str:
    return f"{API_PREFIX}/plugins/{plugin}/modules/{module}"


def _manager(request: Request) -> PluginManager:
    manager: PluginManager = request.app.state.plugins
    return manager


def _describe(plugin: Plugin, executor: ModuleExecutor) -> PluginInfo:
    def module_info(module: AnyModule) -> ModuleInfo:
        return ModuleInfo(
            name=module.name,
            summary=module.summary,
            description=module.description,
            path=module_path(plugin.name, module.name),
            cache_ttl_seconds=executor.ttl_for(plugin, module),
            params_schema=module.params_model.model_json_schema(),
        )

    return PluginInfo(
        name=plugin.name,
        title=plugin.title,
        description=plugin.description,
        homepage=plugin.homepage,
        modules=[module_info(m) for m in plugin.iter_modules()],
    )


async def _execute(
    request: Request, response: Response, plugin_name: str, module_name: str, raw_params: dict[str, Any]
) -> ModuleResponse[Any]:
    plugin = _manager(request).get(plugin_name)
    executor: ModuleExecutor = request.app.state.executor
    execution = await executor.execute(plugin, module_name, raw_params)
    response.headers["X-Cache"] = "HIT" if execution.cached else "MISS"
    return ModuleResponse(
        plugin=execution.plugin,
        module=execution.module,
        params=execution.params.model_dump(mode="json"),
        data=execution.data,
        meta=ResponseMeta(
            cached=execution.cached,
            fetched_at=execution.fetched_at,
            duration_ms=execution.duration_ms,
            request_id=request_id_var.get(),
        ),
    )


def _typed_endpoint(plugin_name: str, module_cls: type[AnyModule]) -> Callable[..., Awaitable[ModuleResponse[Any]]]:
    """Build an endpoint whose signature declares this module's query parameters model.

    FastAPI reads ``__signature__``, so the parameters are validated and documented for each module, while
    the body stays generic.
    """

    async def endpoint(request: Request, response: Response, params: BaseModel) -> ModuleResponse[Any]:
        return await _execute(request, response, plugin_name, module_cls.name, params.model_dump())

    endpoint.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [
            inspect.Parameter("request", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=Request),
            inspect.Parameter("response", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=Response),
            inspect.Parameter(
                "params",
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=Annotated[module_cls.params_model, Query()],
            ),
        ]
    )
    endpoint.__name__ = f"{plugin_name}_{module_cls.name.replace('-', '_')}"
    return endpoint


def build_router(registry: PluginRegistry, settings: Settings) -> APIRouter:
    router = APIRouter(prefix=API_PREFIX, dependencies=[Depends(require_api_key)])

    @router.get("/plugins", tags=["catalogue"], summary="List plugins and their modules")
    async def list_plugins(request: Request) -> list[PluginInfo]:
        executor: ModuleExecutor = request.app.state.executor
        return [_describe(p, executor) for p in _manager(request)]

    @router.get("/plugins/{plugin_name}", tags=["catalogue"], summary="Describe one plugin")
    async def get_plugin(request: Request, plugin_name: str) -> PluginInfo:
        return _describe(_manager(request).get(plugin_name), request.app.state.executor)

    for plugin_cls in registry:
        if not settings.plugin_enabled(plugin_cls.name):
            continue
        for module_cls in plugin_cls.modules:
            router.add_api_route(
                module_path(plugin_cls.name, module_cls.name).removeprefix(API_PREFIX),
                _typed_endpoint(plugin_cls.name, module_cls),
                methods=["GET"],
                response_model=ModuleResponse[module_cls.result_model],  # type: ignore[name-defined]
                summary=module_cls.summary,
                description=module_cls.description or module_cls.summary,
                tags=[plugin_cls.title],
                operation_id=f"{plugin_cls.name}__{module_cls.name.replace('-', '_')}",
            )

    @router.get("/plugins/{plugin_name}/modules/{module_name}", include_in_schema=False)
    async def unknown_module(
        request: Request, response: Response, plugin_name: str, module_name: str
    ) -> ModuleResponse[Any]:
        # Typed routes above match every known module, so this raises the right 404 for unknown names.
        return await _execute(request, response, plugin_name, module_name, dict(request.query_params))

    return router
