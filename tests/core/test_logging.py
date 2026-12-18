from __future__ import annotations

import json
import logging

import pytest

from api_ingest.core.context import plugin_var, request_id_var
from api_ingest.core.logging import ConsoleFormatter, ContextFilter, JsonFormatter, configure_logging


def _record(msg: str = "hello", **extra: object) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "test", "levelname": "INFO", "msg": msg, **extra})
    ContextFilter().filter(record)
    return record


def test_json_formatter_includes_context_and_extras() -> None:
    token_r, token_p = request_id_var.set("req-1"), plugin_var.set("open_meteo")
    try:
        payload = json.loads(JsonFormatter().format(_record(status=200)))
    finally:
        request_id_var.reset(token_r)
        plugin_var.reset(token_p)

    assert payload["message"] == "hello"
    assert payload["severity"] == "INFO"
    assert payload["request_id"] == "req-1"
    assert payload["plugin"] == "open_meteo"
    assert payload["status"] == 200
    assert "module_name" not in payload  # None values are dropped


def test_json_formatter_serialises_exceptions() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", None, exc_info=True)
        import sys

        record.exc_info = sys.exc_info()
    payload = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in payload["exception"]


def test_console_formatter_appends_extras() -> None:
    line = ConsoleFormatter().format(_record(status=201))
    assert "hello" in line
    assert "'status': 201" in line


@pytest.mark.parametrize("fmt, formatter", [("json", JsonFormatter), ("console", ConsoleFormatter)])
def test_configure_logging_installs_single_handler(fmt: str, formatter: type[logging.Formatter]) -> None:
    configure_logging("WARNING", fmt)
    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0].formatter, formatter)
    assert root.level == logging.WARNING
    assert logging.getLogger("uvicorn.access").disabled
