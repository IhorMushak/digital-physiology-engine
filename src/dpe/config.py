"""Application configuration using Pydantic Settings.

Loads from (in order of precedence):
1. Environment variables (prefixed with DPE_ or specific prefixes)
2. .env file
3. config/settings.yaml
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _load_yaml_config() -> dict:
    """Load settings.yaml from the config directory.

    Returns empty dict if pyyaml is not installed or file is missing.
    """
    if yaml is None:
        return {}
    config_path = Path(__file__).parent.parent.parent / "config" / "settings.yaml"
    if config_path.exists():
        with open(config_path) as f:
            return yaml.safe_load(f) or {}
    return {}


class BinanceSettings(BaseModel):
    """Binance API connection settings."""

    futures_ws: str = "wss://fstream.binance.com"
    futures_rest: str = "https://fapi.binance.com"
    spot_ws: str = "wss://stream.binance.com:9443"
    spot_rest: str = "https://api.binance.com"


class VitalSignsThresholds(BaseModel):
    """Thresholds for classifying vital sign health levels.

    For vital signs where LOW is bad (liquidity):
      - critical < warning < healthy (score below critical = critical)
    For vital signs where HIGH is bad (all others):
      - critical > warning > healthy (score above critical = critical)
    """

    critical: float = 80
    warning: float = 60
    healthy: float = 30


class VitalSignsConfig(BaseModel):
    """Vital signs calculation configuration."""

    update_interval: float = 10.0  # seconds
    state_check_interval: float = 30.0  # seconds
    symbols: list[str] = Field(
        default_factory=lambda: [
            "btcusdt",
            "ethusdt",
            "solusdt",
            "bnbusdt",
            "xrpusdt",
            "adausdt",
            "dogeusdt",
            "avaxusdt",
            "linkusdt",
            "dotusdt",
        ]
    )


class StateMachineConfig(BaseModel):
    """State machine transition thresholds.

    Forward (escalation) thresholds: higher = harder to escalate.
    Backward (recovery) thresholds: lower = need sustained improvement.
    Hysteresis gap prevents flapping.
    """

    healthy_to_tension: float = 40.0
    tension_to_stress: float = 60.0
    stress_to_shock: float = 80.0
    # Recovery thresholds (lower than escalation)
    shock_to_stress: float = 60.0
    stress_to_tension: float = 40.0
    tension_to_healthy: float = 20.0
    # Minimum time in state before transition (seconds)
    min_time_in_state: float = 60.0


class AlertsConfig(BaseModel):
    """Alert system configuration."""

    min_interval_seconds: float = 300.0
    webhook_url: str = ""
    discord_webhook: str = ""


class CompositeWeights(BaseModel):
    """Weights for composite score calculation.

    Weights sum to 1.0. Higher weight = more influence on overall stress.
    """

    liquidity: float = 0.20
    volatility: float = 0.15
    stress: float = 0.25
    leverage: float = 0.15
    fear: float = 0.15
    activity: float = 0.10

    @model_validator(mode="after")
    def _weights_sum_to_one(self) -> CompositeWeights:
        total = (
            self.liquidity
            + self.volatility
            + self.stress
            + self.leverage
            + self.fear
            + self.activity
        )
        if abs(total - 1.0) > 0.01:
            msg = f"Composite weights must sum to 1.0, got {total}"
            raise ValueError(msg)
        return self


class AppConfig(BaseModel):
    """Application metadata."""

    name: str = "digital-physiology-engine"
    version: str = "0.1.0"
    description: str = "AI Market Intelligence System"
    debug: bool = False


class ServerConfig(BaseModel):
    """Server configuration."""

    host: str = "0.0.0.0"
    port: int = 8000


class Settings(BaseSettings):
    """Root settings model. Loads from YAML defaults, then env vars, then .env."""

    model_config = SettingsConfigDict(
        env_prefix="DPE_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Nested config (loaded from YAML, overridable via env)
    app: AppConfig = Field(default_factory=AppConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    binance: BinanceSettings = Field(default_factory=BinanceSettings)
    vital_signs: VitalSignsConfig = Field(default_factory=VitalSignsConfig)
    thresholds: dict[str, VitalSignsThresholds] = Field(default_factory=dict)
    state_machine: StateMachineConfig = Field(default_factory=StateMachineConfig)
    composite_weights: CompositeWeights = Field(default_factory=CompositeWeights)
    alerts: AlertsConfig = Field(default_factory=AlertsConfig)

    # Direct env overrides
    env: Literal["development", "staging", "production"] = "development"
    debug: bool = False
    db_path: str = "data/dpe.db"
    api_key: str = ""
    alternative_fg_url: str = "https://api.alternative.me/fng/"
    coingecko_base_url: str = "https://api.coingecko.com/api/v3"

    @model_validator(mode="before")
    @classmethod
    def _load_yaml_defaults(cls, values: dict) -> dict:
        """Load YAML config as defaults before env vars override."""
        yaml_data = _load_yaml_config()

        # Merge YAML into values (env vars take precedence)
        if yaml_data:
            for key, val in yaml_data.items():
                if key not in values or values[key] is None:
                    values[key] = val

        return values

    @model_validator(mode="after")
    def _set_thresholds_defaults(self) -> Settings:
        """Ensure thresholds dict has defaults from YAML or built-in values."""
        if not self.thresholds:
            self.thresholds = {
                "liquidity": VitalSignsThresholds(critical=20, warning=40, healthy=70),
                "volatility": VitalSignsThresholds(critical=90, warning=70, healthy=40),
                "stress": VitalSignsThresholds(critical=80, warning=60, healthy=30),
                "leverage": VitalSignsThresholds(critical=85, warning=70, healthy=40),
                "fear": VitalSignsThresholds(critical=90, warning=75, healthy=50),
                "activity": VitalSignsThresholds(critical=95, warning=80, healthy=50),
            }
        return self


# Module-level singleton -- import and use directly
# from dpe.config import settings
settings = Settings()
