"""Value objects for the PCCP scoring engine.

Guardrail #3 in object form: a pillar score is never a bare number. It is a
list of `Checkpoint`s, and every checkpoint carries what we observed, what the
local cluster's median was, the gap between them, and the evidence behind it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from ...guardrails import BASIS_MEASURED, BASIS_MODELED, assert_labelled

CONF_HIGH = "high"
CONF_MEDIUM = "medium"
CONF_LOW = "low"
CONF_NOT_ASSESSED = "not_assessed"

SOURCE_GOOGLE = "google_places"
SOURCE_OTA = "ota_manual_capture"
SOURCE_META = "meta_public"
SOURCE_CLUSTER = "cluster_derived"
SOURCE_NONE = "not_assessed"


@dataclass
class Checkpoint:
    key: str
    label: str
    observed_display: str
    cluster_display: str
    gap_display: str
    points: float
    max_points: float
    confidence: str = CONF_HIGH
    source: str = SOURCE_GOOGLE
    observed: Any = None
    cluster_median: Any = None
    gap: float | None = None
    evidence: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def assessed(self) -> bool:
        return self.confidence != CONF_NOT_ASSESSED

    @property
    def working(self) -> str:
        """The one-line 'show your working' string used everywhere in reports."""
        return f"observed {self.observed_display} | cluster median {self.cluster_display} | gap {self.gap_display}"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["working"] = self.working
        data["assessed"] = self.assessed
        return data

    @classmethod
    def not_assessed(
        cls, key: str, label: str, max_points: float, reason: str, source: str = SOURCE_NONE
    ) -> "Checkpoint":
        return cls(
            key=key,
            label=label,
            observed_display="not assessed",
            cluster_display="—",
            gap_display="—",
            points=0.0,
            max_points=max_points,
            confidence=CONF_NOT_ASSESSED,
            source=source,
            note=reason,
        )


@dataclass
class Pillar:
    key: str
    label: str
    weight: float
    checkpoints: list[Checkpoint] = field(default_factory=list)

    @property
    def assessed_checkpoints(self) -> list[Checkpoint]:
        return [c for c in self.checkpoints if c.assessed]

    @property
    def assessed_max(self) -> float:
        return sum(c.max_points for c in self.assessed_checkpoints)

    @property
    def score(self) -> float:
        """0-100 over the checkpoints that could actually be assessed."""
        total = self.assessed_max
        if total <= 0:
            return 0.0
        return round(100.0 * sum(c.points for c in self.assessed_checkpoints) / total, 1)

    @property
    def coverage(self) -> float:
        """Share of this pillar's possible points that we were able to assess."""
        possible = sum(c.max_points for c in self.checkpoints)
        return round(self.assessed_max / possible, 3) if possible else 0.0

    @property
    def fully_assessed(self) -> bool:
        return all(c.assessed for c in self.checkpoints)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "weight": self.weight,
            "score": self.score,
            "coverage": self.coverage,
            "fully_assessed": self.fully_assessed,
            "checkpoints": [c.to_dict() for c in self.checkpoints],
        }


@dataclass
class Leak:
    """One quantified revenue leak.

    `basis` labels the *monetary* figure: MEASURED means every input to the
    rupee number came from observed data; MODELED means at least one input is
    an industry benchmark. `inputs` spells out which is which, so the label can
    always be audited (guardrail #4).
    """

    key: str
    title: str
    basis: str
    monthly_low: float
    monthly_high: float
    rationale: str
    inputs: dict[str, Any] = field(default_factory=dict)
    observed_inputs: list[str] = field(default_factory=list)
    assumed_inputs: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    confidence: str = CONF_MEDIUM
    fix: str = ""

    def __post_init__(self) -> None:
        assert_labelled(self.basis, f"leak '{self.key}'")
        if self.monthly_low > self.monthly_high:
            self.monthly_low, self.monthly_high = self.monthly_high, self.monthly_low
        if self.basis == BASIS_MODELED and not self.assumed_inputs:
            raise ValueError(
                f"leak '{self.key}' is labelled MODELED but lists no assumed inputs"
            )
        if self.basis == BASIS_MEASURED and self.assumed_inputs:
            raise ValueError(
                f"leak '{self.key}' is labelled MEASURED but depends on assumptions: "
                f"{self.assumed_inputs}"
            )

    @property
    def headline(self) -> float:
        """Reports always quote the conservative end of the range."""
        return self.monthly_low

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["headline_monthly"] = self.headline
        return data


__all__ = [
    "BASIS_MEASURED",
    "BASIS_MODELED",
    "CONF_HIGH",
    "CONF_LOW",
    "CONF_MEDIUM",
    "CONF_NOT_ASSESSED",
    "Checkpoint",
    "Leak",
    "Pillar",
    "SOURCE_CLUSTER",
    "SOURCE_GOOGLE",
    "SOURCE_META",
    "SOURCE_NONE",
    "SOURCE_OTA",
]
