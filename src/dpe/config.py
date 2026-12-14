"""Application configuration using Pydantic Settings.

Loads from (in order of precedence):
1. Environment variables (prefixed with DPE_ or specific prefixes)
2. .env file
3. config/settings.yaml
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any, Literal

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _load_yaml_config() -> dict[str, Any]:
    """Load settings.yaml from the config directory.

    Returns empty dict if pyyaml is not installed or file is missing.
    """
    if yaml is None:
        return {}
    candidates = [
        # repository layout: <root>/src/dpe/config.py -> <root>/config/settings.yaml
        Path(__file__).resolve().parents[2] / "config" / "settings.yaml",
        # running from the project directory
        Path.cwd() / "config" / "settings.yaml",
    ]
    for config_path in candidates:
        if config_path.exists():
            with open(config_path) as f:
                return yaml.safe_load(f) or {}
    return {}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Merge `override` into `base`, recursing into nested dicts.

    Values from `override` win; nested dicts are merged key by key so a
    partial override (e.g. only `vital_signs.symbols` from env) does not
    drop the remaining YAML defaults.
    """
    merged = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _deep_merge(current, value)
        else:
            merged[key] = value
    return merged


# Legacy (flat) environment variable names kept for backwards compatibility.
# New deployments should use the nested form, e.g. DPE_ALERTS__WEBHOOK_URL.
LEGACY_ENV_MAP: dict[str, tuple[str, ...]] = {
    "APP_ENV": ("env",),
    "APP_DEBUG": ("debug",),
    "APP_PORT": ("server", "port"),
    "BINANCE_FUTURES_WS": ("binance", "futures_ws"),
    "BINANCE_FUTURES_REST": ("binance", "futures_rest"),
    "BINANCE_SPOT_WS": ("binance", "spot_ws"),
    "BINANCE_SPOT_REST": ("binance", "spot_rest"),
    "ALTERNATIVE_FG_URL": ("alternative_fg_url",),
    "COINGECKO_BASE_URL": ("coingecko_base_url",),
    "DB_PATH": ("db_path",),
    "ALERT_WEBHOOK_URL": ("alerts", "webhook_url"),
    "ALERT_DISCORD_WEBHOOK": ("alerts", "discord_webhook"),
    "ALERT_MIN_INTERVAL_SECONDS": ("alerts", "min_interval_seconds"),
    "DPE_SYMBOLS": ("vital_signs", "symbols"),
    "DPE_VITAL_SIGNS_INTERVAL": ("vital_signs", "update_interval"),
    "DPE_STATE_CHECK_INTERVAL": ("vital_signs", "state_check_interval"),
}


def _legacy_env_values() -> dict[str, str]:
    """Collect legacy env var names from the process environment and .env file.

    Real environment variables win over values defined in the .env file.
    """
    values: dict[str, str] = {}
    dotenv_path = Path.cwd() / ".env"
    if dotenv_path.exists():
        try:
            from dotenv import dotenv_values

            for key, value in dotenv_values(dotenv_path).items():
                if value is not None:
                    values[key] = value
        except Exception:  # pragma: no cover - dotenv is optional at runtime
            pass
    values.update(os.environ)
    return values


def _apply_legacy_env(values: dict[str, Any]) -> None:
    """Inject legacy flat env vars into the nested settings structure.

    Only fills leaves that are not already present, so canonical variables
    (``DPE_DB_PATH``, ``DPE_ALERTS__WEBHOOK_URL``, ...) always win.
    """
    legacy_values = _legacy_env_values()
    for env_name, path in LEGACY_ENV_MAP.items():
        raw = legacy_values.get(env_name)
        if raw is None:
            continue
        node: dict[str, Any] = values
        for part in path[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        if path[-1] not in node:
            node[path[-1]] = raw


class BinanceSettings(BaseModel):
    """Binance API connection settings."""

    futures_ws: str = "wss://fstream.binance.com"
    futures_rest: str = "https://fapi.binance.com"
    spot_ws: str = "wss://stream.binance.com:9443"
    spot_rest: str = "https://api.binance.com"


class VitalSignsThresholds(BaseModel):
    """Thresholds for classifying vital sign health levels.

    All vital signs are stress oriented: the score grows with the severity of
    the observed condition, so critical > warning > healthy
    (score above critical = critical).
    """

    critical: float = 80
    warning: float = 60
    healthy: float = 30


class VitalSignsConfig(BaseModel):
    """Vital signs calculation configuration."""

    update_interval: float = 10.0  # seconds
    state_check_interval: float = 30.0  # seconds
    symbols: Annotated[list[str], NoDecode] = Field(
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

    @field_validator("symbols", mode="before")
    @classmethod
    def _parse_symbols(cls, value: Any) -> Any:
        """Accept a JSON list or a comma-separated string from the environment."""
        if not isinstance(value, str):
            return value
        raw = value.strip()
        if raw.startswith("["):
            try:
                parsed = yaml.safe_load(raw) if yaml is not None else None
            except Exception:
                parsed = None
            if isinstance(parsed, list):
                return [str(item).strip().lower() for item in parsed if str(item).strip()]
        return [item.strip().lower() for item in raw.split(",") if item.strip()]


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
    # Deprecated since the asymmetric dwell gate (2B): kept so existing
    # configs keep loading. An explicitly passed StateClassifier(
    # min_time_in_state=...) still applies it to both directions.
    min_time_in_state: float = 60.0
    # Asymmetric dwell gate (2B): escalation applies on the first evaluation
    # (0 = immediate, no consecutive requirement); recovery additionally
    # requires this dwell in the current state.
    escalation_dwell_seconds: float = 0.0
    recovery_dwell_seconds: float = 60.0


class AlertsConfig(BaseModel):
    """Alert system configuration."""

    min_interval_seconds: float = 300.0
    webhook_url: str = ""
    discord_webhook: str = ""
    # Dual-slot rotation lists (S-1): during a webhook rotation the new URL
    # is added here while the old one stays reachable via the singular field
    # (or an earlier list entry) until it is revoked at the provider.
    webhook_urls: Annotated[list[str], NoDecode] = Field(default_factory=list)
    discord_webhooks: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("webhook_urls", "discord_webhooks", mode="before")
    @classmethod
    def _parse_url_list(cls, value: Any) -> Any:
        """Accept a JSON list or a comma-separated string from the environment."""
        if not isinstance(value, str):
            return value
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                parsed = yaml.safe_load(raw) if yaml is not None else None
            except Exception:
                parsed = None
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in raw.split(",") if item.strip()]


class RateLimitConfig(BaseModel):
    """App-level rate limiting (R-1).

    Budgets themselves are code constants in ``dpe.api.ratelimit`` and are
    intentionally not configurable here; only the switch and the proxy trust
    list are operational knobs. ``trusted_proxies`` lists the direct peers
    whose ``X-Forwarded-For`` header may be trusted (e.g. the Caddy IP from
    the production compose network).
    """

    enabled: bool = True
    trusted_proxies: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["127.0.0.1", "172.30.0.2"]
    )

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _parse_trusted_proxies(cls, value: Any) -> Any:
        """Accept a JSON list or a comma-separated string from the environment."""
        if not isinstance(value, str):
            return value
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                parsed = yaml.safe_load(raw) if yaml is not None else None
            except Exception:
                parsed = None
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in raw.split(",") if item.strip()]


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
        env_nested_delimiter="__",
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
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)

    # Direct env overrides
    env: Literal["development", "staging", "production"] = "development"
    debug: bool = False
    db_path: str = "data/dpe.db"
    api_key: str = ""
    alternative_fg_url: str = "https://api.alternative.me/fng/"
    coingecko_base_url: str = "https://api.coingecko.com/api/v3"
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # Voluntary support (donations). Opt-in: empty by default, so a
    # self-hosted deployment shows nothing. Only an instance that explicitly
    # sets these variables exposes the links (see `GET /support`).
    sponsor_url: str = ""
    sponsor_label: str = ""
    crypto_address: str = ""

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value: Any) -> Any:
        """Accept a JSON list or a comma-separated string from the environment."""
        if not isinstance(value, str):
            return value
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                parsed = yaml.safe_load(raw) if yaml is not None else None
            except Exception:
                parsed = None
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in raw.split(",") if item.strip()]

    @model_validator(mode="before")
    @classmethod
    def _load_yaml_defaults(cls, values: dict[str, Any]) -> dict[str, Any]:
        """Load YAML config as defaults and apply legacy flat env variables.

        Precedence (highest first): canonical env vars (DPE_... / DPE_...__...),
        legacy flat env vars, YAML file, built-in defaults.
        """
        merged = dict(values or {})
        _apply_legacy_env(merged)
        yaml_data = _load_yaml_config()
        if yaml_data:
            return _deep_merge(yaml_data, merged)
        return merged

    @model_validator(mode="after")
    def _set_thresholds_defaults(self) -> Settings:
        """Ensure thresholds dict has defaults from YAML or built-in values."""
        if not self.thresholds:
            self.thresholds = {
                "liquidity": VitalSignsThresholds(critical=80, warning=60, healthy=30),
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
