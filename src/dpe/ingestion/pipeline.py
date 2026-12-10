"""Main ingestion pipeline - orchestrates data collection from all sources.

Coordinates:
1. Binance WebSocket manager (real-time data)
2. Binance REST poller (periodic data)
3. External API poller (fear & greed, trending)
4. Data accumulator (SQLite storage)

Run as: uv run python -m dpe.ingestion.pipeline
"""

import asyncio
import logging
import time

from dpe.config import settings
from dpe.ingestion.accumulator import DataAccumulator
from dpe.ingestion.ws_manager import external_poller, rest_poller, ws_manager

logger = logging.getLogger(__name__)


class IngestionPipeline:
    """Main pipeline that coordinates all data ingestion."""

    def __init__(self) -> None:
        # The accumulator is created lazily: importing this module must not open
        # a database connection (the API imports it only to reach `ws_manager`).
        self._accumulator: DataAccumulator | None = None
        self._running = False
        self._last_vital_signs = 0
        self._last_state_check = 0

    @property
    def accumulator(self) -> DataAccumulator:
        """The shared data accumulator (created on first use)."""
        if self._accumulator is None:
            self._accumulator = DataAccumulator()
        return self._accumulator

    async def start(self) -> None:
        """Start the ingestion pipeline."""
        if self._running:
            logger.warning("Pipeline already running")
            return

        self._running = True
        logger.info("Starting Digital Physiology Engine ingestion pipeline")

        # Start WebSocket manager
        await ws_manager.start()

        # Start periodic tasks
        asyncio.create_task(self._periodic_rest_poll())
        asyncio.create_task(self._periodic_vital_signs())
        asyncio.create_task(self._periodic_state_check())
        asyncio.create_task(self._periodic_external_poll())

        logger.info("Ingestion pipeline started")

    async def stop(self) -> None:
        """Stop the ingestion pipeline."""
        self._running = False
        await ws_manager.stop()
        await rest_poller.close()
        await external_poller.close()
        if self._accumulator is not None:
            self._accumulator.close()
            self._accumulator = None
        logger.info("Ingestion pipeline stopped")

    async def _periodic_rest_poll(self) -> None:
        """Periodically poll Binance REST API for key data."""
        while self._running:
            try:
                # Poll for each symbol
                for symbol in settings.vital_signs.symbols:
                    # Get funding rate (every 30 seconds)
                    funding = await rest_poller.get_funding_rate(symbol)
                    if funding:
                        self.accumulator.store_funding_rate(
                            symbol,
                            funding["funding_rate"],
                            funding["funding_time"],
                            funding["mark_price"],
                        )

                    # Get open interest (every minute)
                    oi = await rest_poller.get_open_interest(symbol)
                    if oi:
                        self.accumulator.store_open_interest(
                            symbol, oi["open_interest"], oi["timestamp"]
                        )

                    # Get L/S ratio (every minute)
                    ls = await rest_poller.get_long_short_ratio(symbol)
                    if ls:
                        # Store as part of market data
                        pass  # Will be used by vital signs

                    # Get taker ratio (every minute)
                    tv = await rest_poller.get_taker_buy_sell_ratio(symbol)
                    if tv:
                        pass  # Will be used by vital signs

                # Wait before next poll cycle
                await asyncio.sleep(15)  # 15-second cycle for REST polling

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in REST poll: {e}")
                await asyncio.sleep(5)

    async def _periodic_vital_signs(self) -> None:
        """Calculate and store vital signs at regular intervals."""
        while self._running:
            try:
                current_time = int(time.time() * 1000)  # Unix ms

                # Only calculate every DPE_VITAL_SIGNS_INTERVAL seconds
                if current_time - self._last_vital_signs < 10000:  # 10 seconds
                    await asyncio.sleep(1)
                    continue

                # Get recent data from accumulator for vital signs calculation
                # This will be implemented in Phase 3
                # For now, store placeholder

                self._last_vital_signs = current_time

                # Wait before next calculation
                await asyncio.sleep(10)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error calculating vital signs: {e}")
                await asyncio.sleep(5)

    async def _periodic_state_check(self) -> None:
        """Check and classify organism state at regular intervals."""
        while self._running:
            try:
                current_time = int(time.time() * 1000)

                # Only check every DPE_STATE_CHECK_INTERVAL seconds
                if current_time - self._last_state_check < 30000:  # 30 seconds
                    await asyncio.sleep(1)
                    continue

                # Get recent vital signs history
                history = self.accumulator.get_vital_signs_history(hours=1)
                if len(history) < 5:
                    await asyncio.sleep(5)
                    continue

                # Calculate composite score and classify state
                # This will be implemented in Phase 4
                # For now, just log

                self._last_state_check = current_time

                # Wait before next check
                await asyncio.sleep(30)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error checking state: {e}")
                await asyncio.sleep(5)

    async def _periodic_external_poll(self) -> None:
        """Periodically poll external APIs (fear & greed, trending)."""
        while self._running:
            try:
                # Fear & Greed Index (every 4 hours - API limit)
                fg = await external_poller.get_fear_greed_index()
                if fg:
                    self.accumulator.store_fear_greed(
                        fg.get("timestamp", int(time.time() * 1000)),
                        fg.get("value", 50),
                        fg.get("classification", "Neutral"),
                    )

                # CoinGecko trending (every hour)
                trending = await external_poller.get_coingecko_trending()
                if trending:
                    # Store trending data if needed
                    pass

                # Wait before next external poll
                await asyncio.sleep(300)  # 5 minutes

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in external poll: {e}")
                await asyncio.sleep(30)


# Module-level pipeline instance
pipeline = IngestionPipeline()


async def start_pipeline() -> None:
    """Start the ingestion pipeline."""
    await pipeline.start()


async def stop_pipeline() -> None:
    """Stop the ingestion pipeline."""
    await pipeline.stop()


if __name__ == "__main__":
    asyncio.run(start_pipeline())
