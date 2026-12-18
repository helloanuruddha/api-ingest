import api_ingest


def test_version_is_exposed() -> None:
    assert api_ingest.__version__ == "0.1.0"
