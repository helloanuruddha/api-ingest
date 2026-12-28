# Adding a plugin

A plugin connects one third-party product. Adding a plugin needs **no changes to the core
service**: you add a package, and discovery, routing, validation, caching, metrics, retries and API
docs all come from the framework.

## Concepts in one minute

| Term | What it is | Example |
|---|---|---|
| **Plugin** | One third-party product. Owns its settings and a pooled HTTP client. | `open_meteo` |
| **Module** | One data set the product offers. A class with typed input and output. | `current`, `daily-summary` |
| **fetch** | The module's I/O step: call the provider and return its validated payload. | GET `/v1/forecast` |
| **process** | The module's pure step: normalise the payload and apply business rules. | comfort level, alerts |

Every request runs the same pipeline. Your code is only the two steps in **bold**:

```
validate params → cache lookup → single-flight → **fetch** → **process** → cache store → response
```

## 1. Copy the template

```sh
cp -r src/api_ingest/plugins/_template src/api_ingest/plugins/my_product
```

The template is real, tested code (`tests/plugins/test_template.py`), so you start from something
that works. Discovery skips packages that start with `_`, so the template itself is never served.

| File | Put here |
|---|---|
| `plugin.py` | Identity (`name`, `title`, ...), settings, the module list, auth headers |
| `upstream.py` | Pydantic models of the provider's payloads: only the fields you use |
| `models.py` | Public parameter and result models, plus product-specific errors |
| `rules.py` | Business rules as pure functions |
| `modules.py` | One `Module` subclass per data set |

Then search for `TODO` and replace each placeholder. Update the imports from `_template` to your package.

## 2. Declare the plugin

```python
@register_plugin
class MyProductPlugin(Plugin):
    name = "my_product"  # snake_case: URLs, env vars, logs, metrics
    title = "My Product"
    description = "..."
    settings_model = MyProductSettings
    modules = (WidgetsModule,)
```

The registry checks the declaration **at import time**, so mistakes fail startup with a clear
message, not when the first request arrives. It checks the naming rules, that there's at least one
module, that module names are unique, and that the models are Pydantic classes.

## 3. Settings and secrets

Settings come from environment variables named `APP_<PLUGIN_NAME>_<FIELD>`:

```python
class MyProductSettings(PluginSettings):
    base_url: str = "https://api.my-product.com/v2"
    api_key: SecretStr | None = None  # → APP_MY_PRODUCT_API_KEY
```

Every plugin also inherits `timeout_seconds`, `max_retries`, `max_concurrency`,
`rate_limit_per_second` and `cache_ttl_seconds`, so operators can tune each product without a code change.

- **Never give a secret a default value.** Secrets come from the environment at runtime (for example,
  a Kubernetes `Secret` or your platform's secret manager), never from code or committed config.
- Send credentials by overriding `Plugin.http_headers(settings)`. They are attached to every outbound request.

## 4. Write a module

```python
class WidgetsModule(Module[WidgetsParams, RawWidgets, WidgetsResult]):
    name = "widgets"  # → GET /v1/plugins/my_product/modules/widgets
    summary = "Widgets with a health score"
    params_model = WidgetsParams
    result_model = WidgetsResult
    cache_ttl_seconds = 300

    async def fetch(self, params: WidgetsParams) -> RawWidgets:
        return await self.http.get_model("/widgets", RawWidgets, params={"q": params.query})

    def process(self, raw: RawWidgets, params: WidgetsParams) -> WidgetsResult:
        return WidgetsResult(widgets=[rules.score(w) for w in raw.widgets])
```

Rules of thumb:

- **Keep `fetch` free of business logic and `process` free of I/O.** Then `process` can be tested on
  recorded payloads with no mocking at all.
- **Validate at the boundary.** Use `self.http.get_model(path, Model)` rather than `get_json`, so a
  change in the provider's response becomes a clean `502 upstream_bad_response`.
- **Don't write retries, timeouts, rate limiting or HTTP error mapping yourself.** `ApiClient` already
  handles them: 429 and 5xx are retried with backoff, `Retry-After` is respected, 401/403 become
  `upstream_auth_error`, and 404 becomes `upstream_not_found`.
- **Raise errors, never build responses.** Subclass an `AppError` (for example `NotFoundError`) with a
  specific `code`, and it's rendered as `application/problem+json` with the right status.
- **Pass time in rather than calling `now()` inside rules.** See the Hacker News plugin's injectable
  `clock`; it keeps tests deterministic.
- **Fan-out:** for many small requests, use `asyncio.gather`. `ApiClient` bounds the concurrency. Decide
  whether partial results are acceptable; see `HackerNewsApi.get_items`. If they are, override
  `Module.is_partial` so that results with gaps are cached only briefly.
- **Bump `cache_version`** when a result model changes shape, so stale cache entries are never served.

## 5. Choose cache lifetimes

The TTL is resolved in this order: `APP_<PLUGIN>_CACHE_TTL_SECONDS` (operator), then the module's
`cache_ttl_seconds` (author), then `APP_CACHE_DEFAULT_TTL_SECONDS` (service). Pick the module default
from how often the provider's data really changes. Use `0` for data that must always be live.

For lookups that are reused across modules (geocoding, single items), cache them inside the plugin
with `self.cache`, as `open_meteo` does for city names.

## 6. Test it

Record real responses once, trim them to the fields you use, and replay them with `respx`, so the test
suite never touches the network:

```
tests/plugins/my_product/
├── fixtures/          # recorded payloads + a README saying when and how they were recorded
├── test_rules.py      # pure business rules: table-driven, no mocks
└── test_my_product.py # through the HTTP API with respx: happy path, not found, bad payload, 422s
```

Serve only your plugin in API tests with `tests.plugins.conftest.serve_plugin`. CI enforces at least
90% coverage.

## 7. Enable and ship

Plugins are discovered automatically. In production, enable them explicitly so new code is never
served by accident:

```sh
APP_ENABLED_PLUGINS=open_meteo,hacker_news,my_product
```

A plugin can also be shipped as a **separate Python package**. Expose it in the `api_ingest.plugins`
entry-point group and install it next to the service:

```toml
[project.entry-points."api_ingest.plugins"]
my_product = "my_company_plugins.my_product"
```

## Checklist

- [ ] `name` is snake_case and unique; every module has a `summary`
- [ ] `fetch` does only I/O; `process` is pure
- [ ] Upstream payloads are validated with `get_model`
- [ ] Product errors subclass `AppError` with a specific `code`
- [ ] No secret has a default value; credentials go through `http_headers`
- [ ] Cache TTLs match how often the data really changes
- [ ] Tests use recorded fixtures, cover errors, and keep coverage ≥ 90%
- [ ] The plugin is added to `APP_ENABLED_PLUGINS` in each environment's configuration
