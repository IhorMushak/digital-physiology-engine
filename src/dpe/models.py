"""All Pydantic data models for the Digital Physiology Engine.

Covers: raw market data, normalized data, vital signs, system state,
causal graph, narrative output, alerts, and API request/response models.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

# Use StrEnum for Python 3.11+ (we're on 3.12+)
try:
    from enum import StrEnum
except ImportError:  # pragma: no cover
    from enum import Enum as StrEnum  # type: ignore[no-redef]

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class OrganismState(StrEnum):
    """Overall state of the Binance organism."""

    HEALTHY = "HEALTHY"
    TENSION = "TENSION"
    STRESS = "STRESS"
    ACUTE_SHOCK = "ACUTE_SHOCK"


class VitalSignName(StrEnum):
    """Names of the 6 vital sign subsystems."""

    LIQUIDITY = "liquidity"
    VOLATILITY = "volatility"
    STRESS = "stress"
    LEVERAGE = "leverage"
    FEAR = "fear"
    ACTIVITY = "activity"


class TradeSide(StrEnum):
    """Aggregated trade side."""

    BUY = "BUY"
    SELL = "SELL"


class KlineInterval(StrEnum):
    """Supported kline intervals."""

    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


class AlertSeverity(StrEnum):
    """Alert severity levels."""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class TransitionType(StrEnum):
    """Direction of state transition."""

    ESCALATION = "ESCALATION"
    RECOVERY = "RECOVERY"


# ---------------------------------------------------------------------------
# Raw Market Data Models
# ---------------------------------------------------------------------------


class TradeEvent(BaseModel):
    """Raw aggregated trade from Binance WS aggTrade stream."""

    model_config = {"frozen": True}

    symbol: str
    trade_id: int
    price: float
    quantity: float
    quote_quantity: float
    side: TradeSide
    timestamp: float  # Unix ms


class OrderBookLevel(BaseModel):
    """Single price level in the order book."""

    price: float
    quantity: float


class OrderBookSnapshot(BaseModel):
    """Partial book depth snapshot from Binance WS depth stream."""

    model_config = {"frozen": True}

    symbol: str
    bids: list[OrderBookLevel]
    asks: list[OrderBookLevel]
    timestamp: float  # Unix ms

    @property
    def best_bid(self) -> float | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> float | None:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> float | None:
        if self.best_bid is not None and self.best_ask is not None:
            return self.best_ask - self.best_bid
        return None

    @property
    def mid_price(self) -> float | None:
        if self.best_bid is not None and self.best_ask is not None:
            return (self.best_bid + self.best_ask) / 2
        return None


class KlineEvent(BaseModel):
    """Kline/candlestick event from Binance WS kline stream."""

    model_config = {"frozen": True}

    symbol: str
    interval: KlineInterval
    open_time: float  # Unix ms
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    trades_count: int
    is_closed: bool


class LiquidationEvent(BaseModel):
    """Liquidation event from Binance WS liquidation stream."""

    model_config = {"frozen": True}

    symbol: str
    side: TradeSide
    order_type: Literal["LIMIT", "MARKET"]
    time_in_force: Literal["GTC", "IOC", "FOK"]
    price: float
    quantity: float
    average_price: float
    status: str
    last_filled_price: float
    timestamp: float  # Unix ms


# ---------------------------------------------------------------------------
# Polling Data Models (REST)
# ---------------------------------------------------------------------------


class FundingRate(BaseModel):
    """Funding rate record from Binance REST API."""

    model_config = {"frozen": True}

    symbol: str
    funding_rate: float
    funding_time: float  # Unix ms
    mark_price: float | None = None


class OpenInterest(BaseModel):
    """Open interest record from Binance REST API."""

    model_config = {"frozen": True}

    symbol: str
    open_interest: float
    timestamp: float  # Unix ms


class LongShortRatio(BaseModel):
    """Long/short account ratio from Binance futures data API."""

    model_config = {"frozen": True}

    symbol: str
    long_short_ratio: float
    long_account: float
    short_account: float
    timestamp: float  # Unix ms


class TakerVolume(BaseModel):
    """Taker buy/sell volume from Binance futures data API."""

    model_config = {"frozen": True}

    symbol: str
    buy_volume: float
    sell_volume: float
    timestamp: float  # Unix ms


class FearGreedIndex(BaseModel):
    """Fear & Greed Index from Alternative.me."""

    model_config = {"frozen": True}

    value: int = Field(ge=0, le=100)
    classification: str  # "Extreme Fear", "Fear", "Neutral", "Greed", "Extreme Greed"
    timestamp: float  # Unix ms


class TrendingCoin(BaseModel):
    """Trending coin from CoinGecko."""

    model_config = {"frozen": True}

    coin_id: str
    name: str
    symbol: str
    market_cap_rank: int | None = None
    score: float


# ---------------------------------------------------------------------------
# Accumulated / Normalized Data
# ---------------------------------------------------------------------------


class TradeAccumulation(BaseModel):
    """Accumulated trade data over a sliding window."""

    symbol: str
    window_seconds: float
    total_volume: float
    total_quote_volume: float
    trade_count: int
    buy_volume: float
    sell_volume: float
    buy_ratio: float  # buy_volume / total_volume
    vwap: float  # volume-weighted average price
    price_range_pct: float  # (max - min) / min * 100


class LiquidationAccumulation(BaseModel):
    """Accumulated liquidation data over a sliding window."""

    symbol: str
    window_seconds: float
    total_count: int
    total_volume: float
    total_value_usd: float
    long_liquidations: int
    short_liquidations: int
    max_single_liquidation: float


class OrderBookAnalysis(BaseModel):
    """Analyzed order book snapshot."""

    symbol: str
    spread_pct: float  # spread / mid_price * 100
    bid_depth_total: float  # total bid quantity
    ask_depth_total: float  # total ask quantity
    imbalance: float  # (bid - ask) / (bid + ask), range [-1, 1]
    support_levels: int  # number of significant bid levels
    resistance_levels: int  # number of significant ask levels


# ---------------------------------------------------------------------------
# Vital Signs Models
# ---------------------------------------------------------------------------


class VitalSign(BaseModel):
    """Single vital sign score with metadata."""

    name: VitalSignName
    score: float = Field(ge=0.0, le=100.0)
    label: str  # human-readable label: "Healthy", "Stressed", "Critical"
    components: dict[str, float] = Field(default_factory=dict)
    # ^ individual component scores that feed into this vital sign
    metadata: dict[str, Any] = Field(default_factory=dict)
    # ^ extra info (e.g., raw values used in calculation)
    calculated_at: float  # Unix ms


class VitalSignsSnapshot(BaseModel):
    """All 6 vital sign scores at a point in time."""

    liquidity: VitalSign
    volatility: VitalSign
    stress: VitalSign
    leverage: VitalSign
    fear: VitalSign
    activity: VitalSign
    timestamp: float  # Unix ms

    @property
    def scores(self) -> dict[VitalSignName, float]:
        """Map of vital sign name -> score."""
        return {
            VitalSignName.LIQUIDITY: self.liquidity.score,
            VitalSignName.VOLATILITY: self.volatility.score,
            VitalSignName.STRESS: self.stress.score,
            VitalSignName.LEVERAGE: self.leverage.score,
            VitalSignName.FEAR: self.fear.score,
            VitalSignName.ACTIVITY: self.activity.score,
        }


class CompositeScore(BaseModel):
    """Weighted composite stress score derived from all vital signs."""

    value: float = Field(ge=0.0, le=100.0)
    weights: dict[str, float] = Field(default_factory=dict)
    contributing_factors: list[str] = Field(default_factory=list)
    # ^ names of vital signs contributing most to stress
    calculated_at: float  # Unix ms


# ---------------------------------------------------------------------------
# State Machine Models
# ---------------------------------------------------------------------------


class StateTransition(BaseModel):
    """Record of a state transition."""

    from_state: OrganismState
    to_state: OrganismState
    transition_type: TransitionType
    composite_score: float
    trigger_vital_signs: dict[str, float]
    timestamp: float  # Unix ms
    duration_in_previous_state: float  # seconds spent in from_state


class OrganismStateSnapshot(BaseModel):
    """Current state of the organism with full context."""

    state: OrganismState
    composite_score: float
    vital_signs: VitalSignsSnapshot
    time_in_current_state: float  # seconds since last transition
    last_transition: StateTransition | None = None
    state_history: list[StateTransition] = Field(default_factory=list)
    # ^ last N transitions
    timestamp: float  # Unix ms


# ---------------------------------------------------------------------------
# Causal Graph Models
# ---------------------------------------------------------------------------


class CausalEdge(BaseModel):
    """Directed edge in the causal graph."""

    source: VitalSignName
    target: VitalSignName
    correlation: float = Field(ge=-1.0, le=1.0)
    lag_seconds: float = Field(ge=0.0)
    # ^ typical delay before source influences target
    confidence: float = Field(ge=0.0, le=1.0)
    window_seconds: float  # rolling window used for calculation
    updated_at: float  # Unix ms


class CausalGraphSnapshot(BaseModel):
    """Current state of the causal graph."""

    edges: list[CausalEdge]
    strongest_causes: list[CausalEdge]
    # ^ top N edges by |correlation|
    timestamp: float  # Unix ms


# ---------------------------------------------------------------------------
# Narrative Models
# ---------------------------------------------------------------------------


class NarrativeSegment(BaseModel):
    """Single paragraph of narrative explanation."""

    title: str
    body: str
    severity: AlertSeverity


class NarrativeOutput(BaseModel):
    """Complete narrative explanation of current organism state."""

    headline: str
    summary: str
    segments: list[NarrativeSegment]
    key_drivers: list[str]
    # ^ what's driving the current state
    recommendation: str
    generated_at: float  # Unix ms


# ---------------------------------------------------------------------------
# Alert Models
# ---------------------------------------------------------------------------


class AlertRule(BaseModel):
    """Defines when an alert should fire."""

    rule_id: str
    name: str
    enabled: bool = True
    state_triggers: list[OrganismState] = Field(default_factory=list)
    # ^ fire on transition to these states
    vital_sign_thresholds: dict[str, float] = Field(default_factory=dict)
    # ^ fire when any vital sign crosses threshold
    min_interval_seconds: float = 300.0  # cooldown between alerts
    webhook_url: str = ""
    discord_webhook: str = ""


class AlertEvent(BaseModel):
    """An alert that was dispatched."""

    alert_id: str
    rule_id: str
    severity: AlertSeverity
    title: str
    message: str
    state: OrganismState
    composite_score: float
    vital_signs: dict[str, float]
    dispatched_at: float  # Unix ms
    webhook_url: str
    delivered: bool = False
    delivery_error: str | None = None


# ---------------------------------------------------------------------------
# API Request/Response Models
# ---------------------------------------------------------------------------


class APIResponse(BaseModel):
    """Standard API response envelope."""

    ok: bool
    data: Any = None
    error: str | None = None
    timestamp: float = Field(default_factory=lambda: datetime.now().timestamp())


class VitalSignsHistoryQuery(BaseModel):
    """Query parameters for vital signs history."""

    hours: int = Field(default=1, ge=1, le=168)  # max 7 days
    symbol: str | None = None  # optional: filter by specific symbol


class VitalSignsHistoryResponse(BaseModel):
    """Response for vital signs history."""

    points: list[dict[str, Any]]
    # ^ list of {timestamp, liquidity, volatility, stress, leverage, fear, activity}
    interval_seconds: float


class StateHistoryResponse(BaseModel):
    """Response for state history."""

    transitions: list[StateTransition]
    current_state: OrganismState
    total_time_in_states: dict[str, float]
    # ^ seconds spent in each state over query period


class AlertsQuery(BaseModel):
    """Query parameters for alerts."""

    limit: int = Field(default=50, ge=1, le=500)
    since: float | None = None  # Unix ms: only alerts after this time
    severity: AlertSeverity | None = None


class AlertsResponse(BaseModel):
    """Response for alerts."""

    alerts: list[AlertEvent]
    total: int


class HealthResponse(BaseModel):
    """System health check response."""

    status: str
    uptime_seconds: float
    symbols_monitored: int
    last_vital_signs_update: float | None = None
    last_state_check: float | None = None
    ws_connected: bool = False


class SymbolsResponse(BaseModel):
    """Response for monitored symbols."""

    symbols: list[str]
    count: int
    intervals: dict[str, float]
    # ^ mapping of data type to polling interval in seconds
