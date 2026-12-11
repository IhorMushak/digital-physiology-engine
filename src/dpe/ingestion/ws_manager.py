"""WebSocket ingestion from Binance.

Handles tiered WebSocket paths:
- /public/ws: trades, order book depth
- /market/ws: liquidations, mark price, klines, funding rates

Uses the `websockets` library with asyncio.

Not wired into the runtime: the API lifespan does not start this manager
and no subscriptions or callbacks are registered here. Live data flows
through the REST snapshot in :mod:`dpe.api.main`; the server-side
``/ws/vital_signs`` stream to dashboard clients is a separate path.
"""

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import httpx
import websockets

from dpe.config import settings

logger = logging.getLogger(__name__)

# A message callback receives the decoded payload and returns a coroutine.
MessageCallback = Callable[..., Awaitable[Any]]


def _preview(message: str | bytes, limit: int = 100) -> str:
    """Return a short, printable preview of a WebSocket frame."""
    if isinstance(message, bytes):
        return message[:limit].decode("utf-8", "replace")
    return message[:limit]


class BinanceWebSocketManager:
    """Manages Binance WebSocket connections with tiered paths."""

    # Tier 1: public data (trades, depth)
    TIER_PUBLIC = "/public/ws"
    # Tier 2: market data (liquidations, mark price, klines)
    TIER_MARKET = "/market/ws"

    def __init__(self) -> None:
        self.public_ws_url = f"{settings.binance.futures_ws}{self.TIER_PUBLIC}"
        self.market_ws_url = f"{settings.binance.futures_ws}{self.TIER_MARKET}"
        self._public_connection: websockets.ClientConnection | None = None
        self._market_connection: websockets.ClientConnection | None = None
        self._public_streams: list[str] = []
        self._market_streams: list[str] = []
        self._message_callbacks: dict[str, list[MessageCallback]] = defaultdict(list)
        self._running = False

    async def start(self) -> None:
        """Start both WebSocket connections."""
        if self._running:
            logger.warning("WebSocket manager already running")
            return

        self._running = True
        asyncio.create_task(self._run_public_ws())
        asyncio.create_task(self._run_market_ws())
        logger.info("Binance WebSocket manager started")

    async def stop(self) -> None:
        """Stop WebSocket connections."""
        self._running = False
        if self._public_connection:
            await self._public_connection.close()
        if self._market_connection:
            await self._market_connection.close()
        logger.info("Binance WebSocket manager stopped")

    async def _run_public_ws(self) -> None:
        """Run public tier WebSocket connection."""
        try:
            async with websockets.connect(self.public_ws_url) as ws:
                self._public_connection = ws
                self._running = True
                logger.info(f"Connected to public WS: {self.public_ws_url}")

                async for message in ws:
                    if not self._running:
                        break
                    try:
                        data = json.loads(message)
                        stream = data.get("stream") or data.get("data", {}).get("e", "")
                        await self._process_public_message(data, stream)
                    except json.JSONDecodeError:
                        logger.warning("Failed to parse WS message: %s", _preview(message))
        except Exception as e:
            logger.error(f"Public WS connection error: {e}")
        finally:
            self._running = False
            logger.info("Public WS connection closed")

    async def _run_market_ws(self) -> None:
        """Run market tier WebSocket connection."""
        try:
            async with websockets.connect(self.market_ws_url) as ws:
                self._market_connection = ws
                self._running = True
                logger.info(f"Connected to market WS: {self.market_ws_url}")

                async for message in ws:
                    if not self._running:
                        break
                    try:
                        data = json.loads(message)
                        await self._process_market_message(data)
                    except json.JSONDecodeError:
                        logger.warning("Failed to parse WS message: %s", _preview(message))
        except Exception as e:
            logger.error(f"Market WS connection error: {e}")
        finally:
            self._running = False
            logger.info("Market WS connection closed")

    async def _process_public_message(self, data: dict[str, Any], stream: str) -> None:
        """Process public tier message."""
        for callback in self._message_callbacks.get("public", []):
            try:
                await callback(data, stream)
            except Exception as e:
                logger.error(f"Error in public message callback: {e}")

    async def _process_market_message(self, data: dict[str, Any]) -> None:
        """Process market tier message."""
        for callback in self._message_callbacks.get("market", []):
            try:
                await callback(data)
            except Exception as e:
                logger.error(f"Error in market message callback: {e}")

    def on_public(self, callback: MessageCallback) -> None:
        """Register callback for public tier messages."""
        self._message_callbacks["public"].append(callback)

    def on_market(self, callback: MessageCallback) -> None:
        """Register callback for market tier messages."""
        self._message_callbacks["market"].append(callback)

    async def subscribe_public(self, *streams: str) -> None:
        """Subscribe to public tier streams."""
        if not self._public_connection:
            logger.error("Public WS not connected")
            return

        await self._public_connection.send(
            json.dumps({"method": "SUBSCRIBE", "params": list(streams), "id": id(self)})
        )
        self._public_streams.extend(streams)
        logger.info(f"Subscribed to public streams: {streams}")

    async def subscribe_market(self, *streams: str) -> None:
        """Subscribe to market tier streams."""
        if not self._market_connection:
            logger.error("Market WS not connected")
            return

        await self._market_connection.send(
            json.dumps({"method": "SUBSCRIBE", "params": list(streams), "id": id(self)})
        )
        self._market_streams.extend(streams)
        logger.info(f"Subscribed to market streams: {streams}")

    async def publish(self, data: dict[str, Any]) -> None:
        """Publish data to all registered callbacks."""
        await self._process_public_message(data, "")
        await self._process_market_message(data)


class BinanceRESTPoller:
    """Polls Binance REST API for data not available via WebSocket."""

    def __init__(self) -> None:
        self.rest_url = settings.binance.futures_rest
        self.client = httpx.AsyncClient(timeout=30.0)

    async def close(self) -> None:
        """Close HTTP client."""
        await self.client.aclose()

    async def get_klines(
        self, symbol: str, interval: str = "1m", limit: int = 100
    ) -> list[dict[str, Any]]:
        """Get candlestick data from Binance REST."""
        try:
            resp = await self.client.get(
                f"{self.rest_url}/fapi/v1/klines",
                params={"symbol": symbol, "interval": interval, "limit": limit},
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []
        except httpx.HTTPError as e:
            logger.error(f"Error fetching klines for {symbol}: {e}")
            return []

    async def get_funding_rate(self, symbol: str) -> dict[str, Any] | None:
        """Get current funding rate from Binance REST.

        `/fapi/v1/fundingRate` answers with a list of records (newest last),
        so the most recent entry is used.
        """
        try:
            resp = await self.client.get(
                f"{self.rest_url}/fapi/v1/fundingRate", params={"symbol": symbol, "limit": 1}
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                if not data:
                    return None
                data = data[-1]
            if not isinstance(data, dict):
                return None
            return {
                "symbol": data.get("symbol", symbol),
                "funding_rate": float(data["fundingRate"]),
                "funding_time": int(data["fundingTime"]),
                "mark_price": float(data.get("markPrice", 0)),
            }
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            logger.error(f"Error fetching funding rate for {symbol}: {e}")
            return None

    async def get_open_interest(self, symbol: str) -> dict[str, Any] | None:
        """Get current open interest from Binance REST."""
        try:
            resp = await self.client.get(
                f"{self.rest_url}/fapi/v1/openInterest", params={"symbol": symbol}
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "symbol": data.get("symbol", symbol),
                "open_interest": float(data["openInterest"]),
                "timestamp": int(data.get("time", data.get("timestamp", 0))),
            }
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            logger.error(f"Error fetching open interest for {symbol}: {e}")
            return None

    async def get_long_short_ratio(self, symbol: str) -> dict[str, Any] | None:
        """Get long/short ratio from Binance REST."""
        try:
            resp = await self.client.get(
                f"{self.rest_url}/futures/data/topLongShortPositionRatio",
                params={"symbol": symbol, "period": "5m", "limit": 1},
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                if not data:
                    return None
                data = data[-1]
            if not isinstance(data, dict):
                return None
            return {
                "symbol": data.get("symbol", symbol),
                "long_account": float(data["longAccount"]),
                "short_account": float(data["shortAccount"]),
                "long_short_ratio": float(data["longShortRatio"]),
                "timestamp": int(data["timestamp"]),
            }
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            logger.error(f"Error fetching L/S ratio for {symbol}: {e}")
            return None

    async def get_taker_buy_sell_ratio(self, symbol: str) -> dict[str, Any] | None:
        """Get taker buy/sell volume ratio from Binance REST."""
        try:
            resp = await self.client.get(
                f"{self.rest_url}/futures/data/takerlongshortRatio",
                params={"symbol": symbol, "period": "5m", "limit": 1},
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                if not data:
                    return None
                data = data[-1]
            if not isinstance(data, dict):
                return None
            return {
                "symbol": data.get("symbol", symbol),
                "buy_vol": float(data["buyVol"]),
                "sell_vol": float(data["sellVol"]),
                "buy_sell_ratio": float(data["buySellRatio"]),
                "timestamp": int(data["timestamp"]),
            }
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            logger.error(f"Error fetching taker ratio for {symbol}: {e}")
            return None

    async def get_24h_ticker(self, symbol: str) -> dict[str, Any] | None:
        """Get 24h ticker from Binance REST.

        The futures ticker lives under `/fapi/v1/ticker/24hr` (the bare
        `/ticker/24hr` path is rejected with HTTP 403) and reports the
        volume as `volume`, the trade count as `count` and the close time
        as `closeTime`.
        """
        try:
            resp = await self.client.get(
                f"{self.rest_url}/fapi/v1/ticker/24hr", params={"symbol": symbol}
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "symbol": data.get("symbol", symbol),
                "price_change": float(data["priceChange"]),
                "price_change_percent": float(data["priceChangePercent"]),
                "last_price": float(data["lastPrice"]),
                "last_qty": float(data["lastQty"]),
                "bid_price": float(data.get("bidPrice", 0)),
                "ask_price": float(data.get("askPrice", 0)),
                "open_price": float(data["openPrice"]),
                "high_price": float(data["highPrice"]),
                "low_price": float(data["lowPrice"]),
                "base_vol": float(data.get("baseVolume", data.get("volume", 0))),
                "quote_vol": float(data["quoteVolume"]),
                "trade_count": int(data.get("tradeCount", data.get("count", 0))),
                "timestamp": int(data.get("closeTime", data.get("timestamp", 0))),
            }
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            logger.error(f"Error fetching ticker for {symbol}: {e}")
            return None


class ExternalApiPoller:
    """Polls external APIs for data not available from Binance."""

    def __init__(self) -> None:
        self.httpx_client = httpx.AsyncClient(timeout=30.0)
        self.fear_greed_url = settings.alternative_fg_url
        self.coingecko_base = settings.coingecko_base_url

    async def close(self) -> None:
        """Close HTTP client."""
        await self.httpx_client.aclose()

    async def get_fear_greed_index(self) -> dict[str, Any] | None:
        """Get Fear & Greed Index from Alternative.me."""
        try:
            resp = await self.httpx_client.get(self.fear_greed_url)
            resp.raise_for_status()
            # Alternative.me returns HTML, need to parse or use JSON endpoint
            # For now, return basic structure
            return {
                "value": 50,  # default
                "classification": "Neutral",
                "timestamp": datetime.utcnow().timestamp(),
            }
        except httpx.HTTPError as e:
            logger.error(f"Error fetching fear & greed: {e}")
            return None

    async def get_coingecko_trending(self, per_page: int = 10) -> list[dict[str, Any]] | None:
        """Get trending coins from CoinGecko."""
        try:
            resp = await self.httpx_client.get(
                f"{self.coingecko_base}/search/trending", params={"per_page": per_page}
            )
            resp.raise_for_status()
            data = resp.json()
            coins = data.get("coins", [])
            result: list[dict[str, Any]] = []
            for coin_id in coins:
                result.append({"id": coin_id, "symbol": coin_id.lower(), "name": coin_id.upper()})
            return result
        except httpx.HTTPError as e:
            logger.error(f"Error fetching CoinGecko trending: {e}")
            return None


# Module-level instances
ws_manager = BinanceWebSocketManager()
rest_poller = BinanceRESTPoller()
external_poller = ExternalApiPoller()
