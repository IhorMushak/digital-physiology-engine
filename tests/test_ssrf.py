"""Tests for the SSRF guard of the alert webhook dispatcher."""

import pytest

from dpe.alerts.manager import _is_safe_webhook_url, _is_safe_webhook_url_resolved

# Literal IP addresses and host names that must never be reached
BLOCKED = [
    "http://2130706433/",               # decimal notation of 127.0.0.1
    "http://0x7f000001/",               # hexadecimal notation of 127.0.0.1
    "http://127.0.0.1/",
    "http://127.0.0.1:8080/hook",
    "http://[::1]/",
    "http://0.0.0.0/",
    "http://10.0.0.5/",
    "http://192.168.1.1/",
    "http://172.16.0.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://metadata.google.internal./",
    "http://localhost/",
    "file:///etc/passwd",
    "gopher://127.0.0.1:11211/",
]

ALLOWED = [
    "https://hooks.slack.com/services/T000/B000/XXXX",
    "https://discord.com/api/webhooks/123/abc",
    "https://example.com/webhook",
]


@pytest.mark.parametrize("url", BLOCKED)
def test_static_check_blocks_dangerous_urls(url):
    assert _is_safe_webhook_url(url) is False


@pytest.mark.parametrize("url", ALLOWED)
def test_static_check_allows_public_urls(url):
    assert _is_safe_webhook_url(url) is True


@pytest.mark.asyncio
async def test_resolved_check_blocks_loopback_hostname():
    # 127.0.0.1.nip.io resolves to 127.0.0.1 -> must be rejected after resolving
    assert await _is_safe_webhook_url_resolved("http://127.0.0.1.nip.io/") is False


@pytest.mark.asyncio
async def test_resolved_check_blocks_metadata_hostname():
    assert await _is_safe_webhook_url_resolved("http://metadata.google.internal./") is False


@pytest.mark.asyncio
async def test_resolved_check_allows_public_literal_ip():
    assert await _is_safe_webhook_url_resolved("http://93.184.216.34/hook") is True


@pytest.mark.asyncio
async def test_resolved_check_rejects_non_http_scheme():
    assert await _is_safe_webhook_url_resolved("file:///etc/passwd") is False
