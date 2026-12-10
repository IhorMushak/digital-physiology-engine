"""Tests for the Binance REST poller response handling.

The Binance futures endpoints answer with different shapes than the code
assumed (lists instead of objects, `time` instead of `timestamp`, ...),
which silently broke the ingestion pipeline.
"""

import pytest

from dpe.ingestion.ws_manager import BinanceRESTPoller


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx

            raise httpx.HTTPStatusError("boom", request=None, response=None)

    def json(self):
        return self._payload


class _FakeClient:
    """Records requested URLs and replays queued payloads."""

    def __init__(self, payloads):
        self.payloads = payloads
        self.calls: list[tuple[str, dict]] = []

    async def get(self, url, params=None):
        self.calls.append((url, params or {}))
        for pattern, payload in self.payloads.items():
            if pattern in url:
                return _FakeResponse(payload)
        return _FakeResponse({}, status_code=404)

    async def aclose(self):
        return None


def _poller(payloads):
    poller = BinanceRESTPoller()
    poller.client = _FakeClient(payloads)
    return poller


@pytest.mark.asyncio
async def test_funding_rate_accepts_list_response():
    poller = _poller(
        {
            "/fapi/v1/fundingRate": [
                {
                    "symbol": "BTCUSDT",
                    "fundingTime": 1700000000000,
                    "fundingRate": "0.0001",
                    "markPrice": "50000.5",
                }
            ]
        }
    )
    result = await poller.get_funding_rate("BTCUSDT")
    assert result is not None
    assert result["funding_rate"] == pytest.approx(0.0001)
    assert result["funding_time"] == 1700000000000
    assert result["mark_price"] == pytest.approx(50000.5)
    assert poller.client.calls[0][0].endswith("/fapi/v1/fundingRate")


@pytest.mark.asyncio
async def test_open_interest_uses_time_field():
    poller = _poller(
        {
            "/fapi/v1/openInterest": {
                "symbol": "BTCUSDT",
                "openInterest": "111165.383",
                "time": 1700000000000,
            }
        }
    )
    result = await poller.get_open_interest("BTCUSDT")
    assert result is not None
    assert result["open_interest"] == pytest.approx(111165.383)
    assert result["timestamp"] == 1700000000000


@pytest.mark.asyncio
async def test_long_short_ratio_accepts_list_response():
    poller = _poller(
        {
            "/futures/data/topLongShortPositionRatio": [
                {
                    "symbol": "BTCUSDT",
                    "longAccount": "0.6081",
                    "shortAccount": "0.3919",
                    "longShortRatio": "1.5516",
                    "timestamp": 1700000000000,
                }
            ]
        }
    )
    result = await poller.get_long_short_ratio("BTCUSDT")
    assert result is not None
    assert result["long_short_ratio"] == pytest.approx(1.5516)
    assert result["timestamp"] == 1700000000000


@pytest.mark.asyncio
async def test_taker_ratio_accepts_list_response():
    poller = _poller(
        {
            "/futures/data/takerlongshortRatio": [
                {
                    "symbol": "BTCUSDT",
                    "buyVol": "1479.62",
                    "sellVol": "866.015",
                    "buySellRatio": "1.7085",
                    "timestamp": 1700000000000,
                }
            ]
        }
    )
    result = await poller.get_taker_buy_sell_ratio("BTCUSDT")
    assert result is not None
    assert result["buy_sell_ratio"] == pytest.approx(1.7085)


@pytest.mark.asyncio
async def test_24h_ticker_uses_futures_path_and_field_names():
    poller = _poller(
        {
            "/fapi/v1/ticker/24hr": {
                "symbol": "BTCUSDT",
                "priceChange": "2026.9",
                "priceChangePercent": "4.247",
                "lastPrice": "49754.10",
                "lastQty": "0.002",
                "openPrice": "47727.20",
                "highPrice": "51104.40",
                "lowPrice": "46815.10",
                "volume": "403644.676",
                "quoteVolume": "19756247973.12",
                "count": 9418571,
                "closeTime": 1700000000000,
            }
        }
    )
    result = await poller.get_24h_ticker("BTCUSDT")
    assert result is not None
    url, params = poller.client.calls[0]
    assert url.endswith("/fapi/v1/ticker/24hr"), url
    assert params == {"symbol": "BTCUSDT"}
    assert result["base_vol"] == pytest.approx(403644.676)
    assert result["trade_count"] == 9418571
    assert result["timestamp"] == 1700000000000


@pytest.mark.asyncio
async def test_broken_payload_returns_none_instead_of_raising():
    poller = _poller({"/fapi/v1/openInterest": {"unexpected": True}})
    assert await poller.get_open_interest("BTCUSDT") is None
    assert await poller.get_funding_rate("BTCUSDT") is None
