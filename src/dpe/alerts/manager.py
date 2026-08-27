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
from dpe.models import AlertEvent, AlertRule, AlertSeverity, OrganismState, VitalSign, VitalSignsSnapshot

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
    """Create default alert rules as specified — 7 rules (3 state + 4 vital)."""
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
        AlertRule(
            rule_id="rule_vital_volatility_high",
            name="Volatility Spike",
            enabled=True,
            state_triggers=[],
            vital_sign_thresholds={"volatility": 70},
            min_interval_seconds=min_interval,
            webhook_url=webhook_url,
            discord_webhook=discord_webhook,
        ),
        AlertRule(
            rule_id="rule_vital_fear_high",
            name="Fear/Greed Extreme",
            enabled=True,
            state_triggers=[],
            vital_sign_thresholds={"fear": 80},
            min_interval_seconds=min_interval,
            webhook_url=webhook_url,
            discord_webhook=discord_webhook,
        ),
        AlertRule(
            rule_id="rule_vital_liquidity_critical",
            name="Liquidity Dry-Up",
            enabled=True,
            state_triggers=[],
            vital_sign_thresholds={"liquidity": 20},
            min_interval_seconds=min_interval,
            webhook_url=webhook_url,
            discord_webhook=discord_webhook,
        ),
    ]


def _recommendation(state: OrganismState) -> str:
    """Map organism state to actionable recommendation (same as narrative)."""
    return {
        OrganismState.HEALTHY: "Continue monitoring for any significant changes in vital signs. Normal operation.",
        OrganismState.TENSION: "Monitor closely for escalation to Stress. Consider reducing exposure / leverage. Reduce leverage.",
        OrganismState.STRESS: "Expect heightened volatility. Consider protective stops. Avoid aggressive new positions.",
        OrganismState.ACUTE_SHOCK: "Emergency mode: reduce exposure immediately. Expect high volatility and potential order book freezes. Do not attempt new positions.",
    }.get(state, "Continue monitoring.")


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
        Supports inverted logic for liquidity (low score = bad).
        Builds rich title/message with drivers, recommendation, critical values.
        """
        now_ms = time.time() * 1000
        now_s = now_ms / 1000.0

        # Convert vital signs to dict[str, float] using VitalSignName.value
        scores = vital_signs.scores  # dict[VitalSignName, float]
        vital_str_dict: dict[str, float] = {k.value: float(v) for k, v in scores.items()}
        # Map name -> VitalSign object for labels/components
        vital_by_name: dict[str, VitalSign] = {
            "liquidity": vital_signs.liquidity,
            "volatility": vital_signs.volatility,
            "stress": vital_signs.stress,
            "leverage": vital_signs.leverage,
            "fear": vital_signs.fear,
            "activity": vital_signs.activity,
        }

        # Precompute risk drivers (top vitals elevated)
        # For most vitals, >60 is elevated; for liquidity, <20-30 is dry (inverted)
        def _risk_items():
            items = []
            for k, vs in vital_by_name.items():
                sc = float(vs.score)
                if k == "liquidity":
                    if sc < 30:
                        items.append((k, vs, sc))
                else:
                    if sc > 60:
                        items.append((k, vs, sc))
            # sort by risk severity: liquidity low => high risk, others high score => high risk
            def _risk_score(t):
                kk, _, ss = t
                return (100 - ss) if kk == "liquidity" else ss
            items.sort(key=_risk_score, reverse=True)
            return items

        risk_drivers = _risk_items()
        # Title drivers string: vitals >60 plus liquidity dry, else composite fallback
        _emoji_map = {
            OrganismState.HEALTHY: "🟢",
            OrganismState.TENSION: "🟡",
            OrganismState.STRESS: "🟠",
            OrganismState.ACUTE_SHOCK: "🔴",
        }
        emoji = _emoji_map.get(state, "⚠️")
        if risk_drivers:
            # build drivers for title as "k int(score) (label)" like "volatility 15 (Low)"
            title_drivers = ", ".join([f"{k} {int(vs.score)} ({vs.label})" for k, vs, _ in risk_drivers[:3]])
        else:
            # fallback to composite or high vitals >50
            alt = [f"{k} {int(v)} ({vital_by_name[k].label})" for k, v in vital_str_dict.items() if v > 60]
            if alt:
                title_drivers = ", ".join(alt[:3])
            else:
                title_drivers = f"composite {composite:.0f}"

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
            fire_reasons: list[str] = []

            # State trigger
            if rule.state_triggers and state in rule.state_triggers:
                should_fire = True
                fire_reasons.append(f"state={state.value}")

            # Vital sign thresholds (inverted for liquidity)
            if rule.vital_sign_thresholds:
                for vs_name, threshold in rule.vital_sign_thresholds.items():
                    # Normalise key to lower
                    key = vs_name.lower() if isinstance(vs_name, str) else str(vs_name).lower()
                    score = vital_str_dict.get(key)
                    if score is None:
                        continue
                    vs_obj = vital_by_name.get(key)
                    label = vs_obj.label if vs_obj else ""
                    if key == "liquidity":
                        # low score = dry = bad
                        if score < float(threshold):
                            should_fire = True
                            fire_reasons.append(f"{key} {score:.0f} ({label}) < {threshold:.0f} dry")
                            break
                    else:
                        if score > float(threshold):
                            should_fire = True
                            fire_reasons.append(f"{key} {score:.0f} ({label}) > {threshold:.0f}")
                            break

            if not should_fire:
                continue

            # Determine severity — more granular
            if rule.rule_id == "rule_state_SHOCK" or state == OrganismState.ACUTE_SHOCK or rule.rule_id == "rule_vital_liquidity_critical":
                severity = AlertSeverity.CRITICAL
            elif vital_str_dict.get("liquidity", 100) < 20:
                # dry liquidity anywhere is critical
                severity = AlertSeverity.CRITICAL
            elif state == OrganismState.STRESS or state == OrganismState.TENSION:
                severity = AlertSeverity.WARNING
            elif rule.rule_id in ("rule_vital_stress_high", "rule_vital_volatility_high", "rule_vital_fear_high"):
                severity = AlertSeverity.WARNING
            elif any(v > 80 for k, v in vital_str_dict.items() if k != "liquidity"):
                severity = AlertSeverity.WARNING
            else:
                severity = AlertSeverity.INFO

            # Rich title: emoji state — drivers or composite — also keep rule name hint if vital rule
            # Keep API compatible but informative: title must contain state and drivers
            if rule.vital_sign_thresholds and not risk_drivers:
                # vital rule but no elevated drivers -> show threshold breach in title
                title = f"{emoji} {state.value} — {title_drivers} — {rule.name}"
            else:
                title = f"{emoji} {state.value} — {title_drivers}"
            # Ensure rule name not lost completely for vital-only alerts where state HEALTHY
            if state == OrganismState.HEALTHY and rule.vital_sign_thresholds:
                # prepend rule context if title would otherwise be just composite
                if "composite" in title_drivers:
                    title = f"{emoji} {state.value} — {rule.name}: {title_drivers}"

            # Build rich multi-line message
            lines: list[str] = []
            # 1. State transition line
            prev_state_str = self._history[-1].state.value if self._history else "unknown"
            if prev_state_str != state.value and prev_state_str != "unknown":
                lines.append(f"Organism transitioned to {state.value} (composite {composite:.1f}) from {prev_state_str}")
            else:
                lines.append(f"Organism transitioned to {state.value} (composite {composite:.1f})")
            # try to add time_in_state hint if available via vital_signs timestamp? not available, skip
            # 2. Trigger line
            trigger_detail = ", ".join(fire_reasons) if fire_reasons else rule.rule_id
            lines.append(f"Triggered by: {trigger_detail} — rule '{rule.name}' ({rule.rule_id})")
            # 3. Drivers (top 2-3 vitals >60 with score/label/components)
            if risk_drivers:
                lines.append(f"Drivers ({len(risk_drivers)} elevated):")
                for k, vs, _ in risk_drivers[:3]:
                    comps = vs.components or {}
                    meta = vs.metadata or {}
                    comp_detail = ""
                    if k == "liquidity":
                        sp = comps.get("spread_pct", comps.get("spread", meta.get("spread_pct")))
                        dp = comps.get("depth_score", comps.get("depth", meta.get("depth_score")))
                        parts = []
                        if sp is not None:
                            try:
                                parts.append(f"spread {float(sp):.3f}%")
                            except Exception:
                                parts.append(f"spread {sp}")
                        if dp is not None:
                            parts.append(f"depth {dp}")
                        if parts:
                            comp_detail = " — " + ", ".join(parts)
                    elif k == "volatility":
                        rv = comps.get("realized_vol_pct", comps.get("realized", meta.get("realized_vol_pct")))
                        if rv is not None:
                            try:
                                comp_detail = f" — realized {float(rv):.2f}%/min"
                            except Exception:
                                comp_detail = f" — realized {rv}"
                    elif k == "stress":
                        lv = comps.get("liquidation_velocity", comps.get("liq_velocity", meta.get("liquidation_velocity")))
                        if lv is not None:
                            comp_detail = f" — liq velocity {lv}"
                    elif k == "fear":
                        fg = comps.get("fear_greed_value", comps.get("value", comps.get("fear_greed", meta.get("fear_greed_value"))))
                        if fg is not None:
                            try:
                                comp_detail = f" — F&G={int(float(fg))}"
                            except Exception:
                                comp_detail = f" — F&G={fg}"
                    elif k == "leverage":
                        fr = comps.get("funding_rate", meta.get("funding_rate", comps.get("funding")))
                        if fr is not None:
                            try:
                                comp_detail = f" — funding {float(fr):.4%}"
                            except Exception:
                                comp_detail = f" — funding {fr}"
                    elif k == "activity":
                        vol = comps.get("quote_volume", comps.get("volume", meta.get("quote_volume")))
                        if vol is not None:
                            try:
                                comp_detail = f" — vol {float(vol):.0f}"
                            except Exception:
                                comp_detail = f" — vol {vol}"
                    lines.append(f"  • {k} {int(vs.score)} ({vs.label}){comp_detail}")
            else:
                # no drivers elevated, list all vitals briefly
                all_vitals_str = ", ".join([f"{kk} {int(vital_by_name[kk].score)} ({vital_by_name[kk].label})" for kk in vital_str_dict])
                lines.append(f"Vitals: {all_vitals_str}")
            # 4. Recommendation
            lines.append(f"Recommendation: {_recommendation(state)}")
            # 5. Critical values / metadata if available
            crit_parts = []
            # spread
            try:
                sp = vital_by_name["liquidity"].components.get("spread_pct")
                if sp is not None:
                    crit_parts.append(f"spread {float(sp):.3f}%")
            except Exception:
                pass
            try:
                rv = vital_by_name["volatility"].components.get("realized_vol_pct")
                if rv is not None:
                    crit_parts.append(f"realized {float(rv):.2f}%")
            except Exception:
                pass
            try:
                fr = vital_by_name["leverage"].components.get("funding_rate") or vital_by_name["leverage"].metadata.get("funding_rate")
                if fr is not None:
                    crit_parts.append(f"funding {float(fr):.5f}")
            except Exception:
                pass
            try:
                fg = vital_by_name["fear"].components.get("fear_greed_value")
                if fg is not None:
                    crit_parts.append(f"F&G {int(float(fg))}")
            except Exception:
                pass
            if crit_parts:
                lines.append("Critical values: " + ", ".join(crit_parts))
            # 6. Footer with raw thresholds/vitals for backward compatibility (ensures 'Rule' search still works if needed)
            lines.append(f"Rule {rule.rule_id} thresholds={rule.vital_sign_thresholds} vitals={vital_str_dict}")
            message = "\n".join(lines)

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
