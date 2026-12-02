from urllib.parse import urlparse

from app.api.accounts import _default_worker_url, _parse_worker_public_host


def test_urlparse_bug_without_scheme():
    assert urlparse("example.com:9101").hostname is None


def test_parse_bare_host():
    assert _parse_worker_public_host("203.0.113.50") == "203.0.113.50"


def test_parse_host_with_port_no_scheme():
    assert _parse_worker_public_host("example.com:9101") == "example.com"


def test_parse_url_with_port():
    assert _parse_worker_public_host("http://example.com:9101/worker") == "example.com"


def test_parse_empty_defaults_loopback():
    assert _parse_worker_public_host("") == "127.0.0.1"
    assert _parse_worker_public_host("   ") == "127.0.0.1"


def test_default_worker_url_no_double_port(monkeypatch):
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("DT_WORKER_PUBLIC_HOST", "example.com:9101")
    monkeypatch.setenv("DT_WORKERS_ON_APP_HOST", "false")
    get_settings.cache_clear()
    assert _default_worker_url(9101) == "http://example.com:9101"