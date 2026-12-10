"""Narrative AI engine for text explanations.

Generates human-readable explanations of the organism's current state,
key drivers, and recommendations based on vital signs and state transitions.
"""

import time
from typing import TypedDict

from dpe.models import (
    AlertSeverity,
    CausalEdge,
    NarrativeOutput,
    NarrativeSegment,
    OrganismState,
    VitalSignsSnapshot,
)

__all__ = ["NarrativeOutput", "NarrativeSegment", "generate_narrative"]


class _NarrativeTemplate(TypedDict):
    """Text blocks used to render the narrative of one organism state."""

    headline: str
    summary: str
    drivers: list[str]
    recommendation: str


# Template narratives for different states
_NARRATIVE_TEMPLATES: dict[OrganismState, _NarrativeTemplate] = {
    OrganismState.HEALTHY: {
        "headline": "Market Organism in Healthy State",
        "summary": (
            "The Binance organism is functioning normally with balanced liquidity, "
            "moderate volatility, and stable sentiment."
        ),
        "drivers": [
            "Liquidity depth is adequate across major order book levels",
            "Volatility is within normal ranges",
            "Fear & Greed index indicates neutral sentiment",
            "Trading activity is moderate and stable",
        ],
        "recommendation": "Continue monitoring for any significant changes in vital signs.",
    },
    OrganismState.TENSION: {
        "headline": "Market Organism Entering Tension Phase",
        "summary": (
            "Early signs of stress are building. Liquidity may be thinning and "
            "volatility increasing."
        ),
        "drivers": [
            "One or more vital signs approaching critical thresholds",
            "Increasing order-flow imbalance",
            "Rising funding rates indicating leverage buildup",
        ],
        "recommendation": (
            "Monitor closely for escalation to Stress state. Consider reducing exposure "
            "if risk tolerance is low."
        ),
    },
    OrganismState.STRESS: {
        "headline": "Market Organism in Stress State",
        "summary": (
            "The organism is experiencing significant systemic stress. Liquidations may "
            "be accelerating and correlation between assets increasing."
        ),
        "drivers": [
            "Elevated liquidation velocity",
            "Open interest declining rapidly",
            "Correlation between BTC, ETH, and SOL increasing",
            "Funding rates at extremes",
        ],
        "recommendation": (
            "Expect heightened volatility. Consider protective stops. Avoid aggressive "
            "new positions."
        ),
    },
    OrganismState.ACUTE_SHOCK: {
        "headline": "Market Organism Acute Shock",
        "summary": (
            "Crisis conditions are present. Cascade liquidations, liquidity vacuum, and "
            "correlated failures across markets are possible."
        ),
        "drivers": [
            "Massive liquidation velocity",
            "Liquidity depth collapsing across multiple venues",
            "Funding dislocation (positive funding in bear market or negative in bull)",
            "Abnormal wallet activity and whale movements",
        ],
        "recommendation": (
            "Emergency mode: reduce exposure immediately. Expect high volatility and "
            "potential order book freezes. Do not attempt new positions."
        ),
    },
}


def generate_narrative(
    state: OrganismState,
    composite_score: float,
    vital_signs: VitalSignsSnapshot,
    previous_state: OrganismState | None = None,
    causal_edges: list[CausalEdge] | None = None,
) -> NarrativeOutput:
    """Generate a human-readable narrative explanation of the current state.

    Args:
        state: Current organism state
        composite_score: Weighted composite score 0-100
        vital_signs: Vital signs snapshot
        previous_state: Previous state (for transition narrative)
        causal_edges: List of significant causal relationships

    Returns:
        NarrativeOutput with headline, summary, segments, key drivers, and recommendation
    """
    template = _NARRATIVE_TEMPLATES.get(state, _NARRATIVE_TEMPLATES[OrganismState.HEALTHY])

    # Build key drivers from vital signs
    key_drivers: list[str] = []
    for vs_name, vs_score in vital_signs.scores.items():
        if vs_score > 60:
            # High stress contributor
            name_map = {
                "liquidity": "liquidity dry-up",
                "volatility": "volatility spike",
                "stress": "systemic stress",
                "leverage": "leverage buildup",
                "fear": "market fear",
                "activity": "unusual activity",
            }
            key_drivers.append(name_map.get(vs_name, f"{vs_name} elevated"))

    # Build segments
    segments: list[NarrativeSegment] = []
    if previous_state and previous_state != state:
        # Transition occurred
        severity_map = {
            (OrganismState.HEALTHY, OrganismState.TENSION): "escalating",
            (OrganismState.TENSION, OrganismState.STRESS): "worsening",
            (OrganismState.STRESS, OrganismState.ACUTE_SHOCK): "critical",
        }
        severity = severity_map.get((previous_state, state), "changing")
        segments.append(
            NarrativeSegment(
                title=f"State Transition: {previous_state.value} → {state.value}",
                body=f"The organism has transitioned from {previous_state.value} to {state.value}. "
                f"This {severity} state change is driven by composite score of "
                f"{composite_score:.1f}.",
                severity=AlertSeverity.WARNING,
            )
        )

    # Add vital sign segments
    for vs_name, vs_score in vital_signs.scores.items():
        if vs_score > 50:
            segments.append(
                NarrativeSegment(
                    title=f"{vs_name.value.title()}: {vs_score}",
                    body=f"The {vs_name.value} vital sign is elevated at {vs_score}, "
                    f"contributing to the current {state.value} state.",
                    severity=AlertSeverity.INFO if vs_score < 80 else AlertSeverity.CRITICAL,
                )
            )

    # Add causal segments if available
    if causal_edges:
        top_causes = sorted(causal_edges, key=lambda e: abs(e.correlation), reverse=True)[:3]
        for edge in top_causes:
            segments.append(
                NarrativeSegment(
                    title=f"Causal: {edge.source} → {edge.target}",
                    body=f"{edge.source} influences {edge.target} with correlation "
                    f"{edge.correlation:.2f} (lag: {edge.lag_seconds}s).",
                    severity=AlertSeverity.INFO,
                )
            )

    # Determine recommendation based on state
    recommendation = _NARRATIVE_TEMPLATES[state]["recommendation"]

    # Build the full narrative
    narrative = NarrativeOutput(
        headline=template["headline"],
        summary=template["summary"],
        segments=segments,
        key_drivers=key_drivers + template["drivers"],
        recommendation=recommendation,
        generated_at=time.time() * 1000,
    )

    return narrative
