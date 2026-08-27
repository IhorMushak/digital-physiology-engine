"""Alert manager for Digital Physiology Engine.

Handles rule evaluation, cooldown, history, and webhook dispatch.
"""

from __future__ import annotations

import ipaddress
import logging
import time
import uuid
from urllib.parse import urlparse

import httpx

from dpe.config import settings
from dpe.models import AlertEvent, AlertRule, AlertSeverity, OrganismState, VitalSignsSnapshot

logger = logging.getLogger(__name__)


def _is_safe_webhook_url(url: str) -> bool:
    """Validate webhook URL against SSRF vectors.

    - scheme must be http or https only
    - reject empty / file/ftp/gopher etc
    - block localhost, 127.0.0.1, ::1, 0.0.0.0, 10/8, 192.168/16, 172.16-31/12, 169.254.169.254, metadata.google.internal
    """
    if not url or not url.strip():
        return False
    url = url.strip()
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    # Only http/https allowed; rejects file/ftp/gopher etc
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    if not parsed.netloc or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    # Direct blocked hosts
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "metadata.google.internal", "169.254.169.254"):
        return False
    # IPv4 private ranges
    if host.startswith("10."):
        return False
    if host.startswith("192.168."):
        return False
    if host.startswith("172."):
        parts = host.split(".")
        if len(parts) >= 2:
            try:
                second = int(parts[1])
                if 16 <= second <= 31:
                    return False
            except ValueError:
                pass
    # Cloud metadata IP (also covers 169.254.169.254 already)
    if host.startswith("169.254."):
        return False
    # Try ipaddress check for robustness (e.g. 0x7f.0.0.1 etc not caught above, but extra safety)
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            # ip.is_private covers 10/8, 172.16/12, 192.168/16
            # but also blocks legitimate private webhooks intentionally for MVP
            return False
        # block cloud metadata explicitly
        if str(ip) == "169.254.169.254":
            return False
    except ValueError:
        # hostname is not an IP, already checked string cases
        pass
    return True


def _default_rules() -> list[AlertRule]:
    """Create default alert rules as specified."""
    min_interval = settings.alerts.min_interval_seconds
    webhook_url = settings.alerts.webhook_url
    discord_webhook = settings.alerts.discord_webhook
    return [
        AlertRule(
            rule_id="rule_state_TENSION",
            name="Transition to TENSION",
            enabled=True,
            state_triggers=[OrganismState.TENSION],
            vital_sign_thresholds={},
            min_interval_seconds=min_interval,
            webhook_url=webhook_url,
            discord_webhook=discord_webhook,
        ),
        AlertRule(
            rule_id="rule_state_STRESS",
            name="Transition to STRESS",
            enabled=True,
            state_triggers=[OrganismState.STRESS],
            vital_sign_thresholds={},
            min_interval_seconds=min_interval,
            webhook_url=webhook_url,
            discord_webhook=discord_webhook,
        ),
        AlertRule(
            rule_id="rule_state_SHOCK",
            name="Transition to ACUTE_SHOCK",
            enabled=True,
            state_triggers=[OrganismState.ACUTE_SHOCK],
            vital_sign_thresholds={},
            min_interval_seconds=min_interval,
            webhook_url=webhook_url,
            discord_webhook=discord_webhook,
        ),
        AlertRule(
            rule_id="rule_vital_stress_high",
            name="Stress Score High",
            enabled=True,
            state_triggers=[],
            vital_sign_thresholds={"stress": 80},
            min_interval_seconds=min_interval,
            webhook_url=webhook_url,
            discord_webhook=discord_webhook,
        ),
    ]


class AlertManager:
    """Evaluates alert rules and dispatches alerts via webhooks."""

    def __init__(self, rules: list[AlertRule] | None = None) -> None:
        self.rules: list[AlertRule] = rules if rules is not None else _default_rules()
        self._last_sent: dict[str, float] = {}
        self._history: list[AlertEvent] = []
        self._max_history: int = 1000

    def check(
        self,
        state: OrganismState,
        composite: float,
        vital_signs: VitalSignsSnapshot,
    ) -> list[AlertEvent]:
        """Evaluate rules against current state and vital signs.

        Returns list of triggered AlertEvent (already stored in history).
        Respects cooldown via min_interval_seconds per rule_id.
        """
        now_ms = time.time() * 1000
        now_s = now_ms / 1000.0

        # Convert vital signs to dict[str, float] using VitalSignName.value
        scores = vital_signs.scores  # dict[VitalSignName, float]
        vital_str_dict: dict[str, float] = {k.value: float(v) for k, v in scores.items()}

        triggered: list[AlertEvent] = []

        for rule in self.rules:
            if not rule.enabled:
                continue

            # Cooldown check
            min_interval = rule.min_interval_seconds or settings.alerts.min_interval_seconds
            last = self._last_sent.get(rule.rule_id)
            if last is not None and (now_s - last) < min_interval:
                continue

            should_fire = False

            # State trigger
            if rule.state_triggers and state in rule.state_triggers:
                should_fire = True

            # Vital sign thresholds
            if rule.vital_sign_thresholds:
                for vs_name, threshold in rule.vital_sign_thresholds.items():
                    # Normalise key to lower
                    key = vs_name.lower() if isinstance(vs_name, str) else str(vs_name).lower()
                    score = vital_str_dict.get(key)
                    if score is not None and score > threshold:
                        should_fire = True
                        break

            if not should_fire:
                continue

            # Determine severity
            if rule.rule_id == "rule_state_SHOCK" or state == OrganismState.ACUTE_SHOCK:
                severity = AlertSeverity.CRITICAL
            elif (
                rule.rule_id == "rule_vital_stress_high"
                or state == OrganismState.STRESS
                or state == OrganismState.TENSION
            ):
                severity = AlertSeverity.WARNING
            else:
                severity = AlertSeverity.INFO

            title = f"Alert: {rule.name}"
            # Build message with context
            parts = [f"state={state} composite={composite:.1f}"]
            if rule.vital_sign_thresholds:
                parts.append(f"thresholds={rule.vital_sign_thresholds}")
            parts.append(f"vitals={vital_str_dict}")
            message = f"Rule {rule.rule_id} triggered: " + " ".join(parts)

            event = AlertEvent(
                alert_id=str(uuid.uuid4()),
                rule_id=rule.rule_id,
                severity=severity,
                title=title,
                message=message,
                state=state,
                composite_score=composite,
                vital_signs=vital_str_dict,
                dispatched_at=now_ms,
                webhook_url=rule.webhook_url or settings.alerts.webhook_url,
                delivered=False,
                delivery_error=None,
            )

            self._last_sent[rule.rule_id] = now_s
            self._history.append(event)
            if len(self._history) > self._max_history:
                self._history = self._history[-self._max_history :]
            triggered.append(event)

        return triggered

    async def dispatch(self, alert: AlertEvent) -> AlertEvent:
        """Send alert to webhook_url and discord_webhook via httpx.

        Never raises. Sets delivered flag and delivery_error.
        """
        # Determine URLs to send to
        generic_urls: list[str] = []
        discord_urls: list[str] = []

        # Generic webhook
        generic = alert.webhook_url or settings.alerts.webhook_url
        if generic:
            generic_urls.append(generic)

        # Discord webhook - prefer rule's config, fallback to global
        rule_discord: str | None = None
        for r in self.rules:
            if r.rule_id == alert.rule_id and r.discord_webhook:
                rule_discord = r.discord_webhook
                break
        discord = rule_discord or settings.alerts.discord_webhook
        if discord and discord not in generic_urls:
            discord_urls.append(discord)

        if not generic_urls and not discord_urls:
            alert.delivery_error = "no webhook configured"
            alert.delivered = False
            logger.warning("No webhook configured for alert %s", alert.alert_id)
            return alert

        delivered_any = False
        last_error: str | None = None

        try:
            # Support test mocks that don't accept follow_redirects
            try:
                _client = httpx.AsyncClient(timeout=5, follow_redirects=False)
            except TypeError:
                _client = httpx.AsyncClient(timeout=5)
            async with _client as client:
                for url in generic_urls:
                    if not _is_safe_webhook_url(url):
                        last_error = "blocked unsafe url"
                        logger.warning("blocked unsafe webhook url %s for alert %s", url, alert.alert_id)
                        continue
                    try:
                        resp = await client.post(url, json=alert.model_dump(mode="json"), timeout=5)
                        if resp.status_code < 400:
                            delivered_any = True
                        else:
                            last_error = f"webhook {url} returned {resp.status_code}"
                            logger.error(last_error)
                    except Exception as e:
                        last_error = str(e)
                        logger.error("webhook dispatch failed for %s: %s", url, e)

                for url in discord_urls:
                    if not _is_safe_webhook_url(url):
                        last_error = "blocked unsafe url"
                        logger.warning("blocked unsafe discord url %s for alert %s", url, alert.alert_id)
                        continue
                    try:
                        payload = {
                            "content": f"**{alert.title}**\n{alert.message}\n"
                            f"State: {alert.state} Score: {alert.composite_score:.1f}"
                        }
                        resp = await client.post(url, json=payload, timeout=5)
                        if resp.status_code < 400:
                            delivered_any = True
                        else:
                            last_error = f"discord webhook {url} returned {resp.status_code}"
                            logger.error(last_error)
                    except Exception as e:
                        last_error = str(e)
                        logger.error("discord webhook dispatch failed for %s: %s", url, e)
        except Exception as e:
            last_error = str(e)
            logger.error("Alert dispatch outer error: %s", e)

        alert.delivered = delivered_any
        alert.delivery_error = last_error if not delivered_any else None
        return alert

    def get_history(
        self,
        limit: int = 50,
        since: float | None = None,
        severity: AlertSeverity | None = None,
    ) -> list[AlertEvent]:
        """Return filtered history (newest first)."""
        filtered = self._history
        if since is not None:
            filtered = [a for a in filtered if a.dispatched_at > since]
        if severity is not None:
            filtered = [a for a in filtered if a.severity == severity]
        # Newest first
        filtered = list(reversed(filtered))
        return filtered[:limit]

    @property
    def history(self) -> list[AlertEvent]:
        return list(self._history)

    def clear_history(self) -> None:
        self._history.clear()
        self._last_sent.clear()


# Singleton export
manager = AlertManager()
