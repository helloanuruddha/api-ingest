from __future__ import annotations

import pytest

from api_ingest.core.context import resolve_request_id


def test_well_formed_request_id_is_reused() -> None:
    assert resolve_request_id("abc-123_x.y") == "abc-123_x.y"


@pytest.mark.parametrize("incoming", [None, "", "has space", "new\nline", "x" * 129, "<script>"])
def test_missing_or_unsafe_request_id_is_replaced(incoming: str | None) -> None:
    generated = resolve_request_id(incoming)
    assert generated != incoming
    assert len(generated) == 32
