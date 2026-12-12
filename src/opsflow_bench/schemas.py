"""Core data schemas for task bundles, trajectories, verification, and dataset export."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class VerdictStatus(str, Enum):
    PASS = "PASS"
    PARTIAL = "PARTIAL"
    FAIL = "FAIL"


class FailureCategory(str, Enum):
    NONE = "none"
    MATERIAL_MISSING = "material_missing"
    ENV_OR_GRADER_ERROR = "env_or_grader_error"
    AGENT_ERROR = "agent_error"


@dataclass
class SourceAttribution:
    origin: str
    license: str
    notes: str = ""


@dataclass
class ToleranceSpec:
    max_makespan_ratio: float = 1.05
    max_total_tardiness: float = 0.0
    allow_alternative_solutions: bool = True


@dataclass
class TaskSpec:
    task_id: str
    version: str
    domain: str
    title: str
    objective: str
    description: str
    source: SourceAttribution
    required_inputs: list[str]
    expected_artifacts: list[str]
    verifier_type: str = "shopfloor_schedule_v1"
    tolerances: ToleranceSpec = field(default_factory=ToleranceSpec)
    environment: dict[str, Any] = field(default_factory=dict)
    reference_metrics: dict[str, Any] = field(default_factory=dict)
    max_steps: int = 12
    token_budget: int = 16000

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskSpec":
        src = SourceAttribution(**data["source"])
        tol = ToleranceSpec(**data.get("tolerances", {}))
        return cls(
            task_id=data["task_id"],
            version=data["version"],
            domain=data["domain"],
            title=data["title"],
            objective=data["objective"],
            description=data["description"],
            source=src,
            required_inputs=list(data.get("required_inputs", [])),
            expected_artifacts=list(data.get("expected_artifacts", [])),
            verifier_type=data.get("verifier_type", "shopfloor_schedule_v1"),
            tolerances=tol,
            environment=dict(data.get("environment", {})),
            reference_metrics=dict(data.get("reference_metrics", {})),
            max_steps=int(data.get("max_steps", 12)),
            token_budget=int(data.get("token_budget", 16000)),
        )


@dataclass
class ManifestEntry:
    path: str
    sha256: str
    size_bytes: int


@dataclass
class CheckItem:
    check_id: str
    category: str  # artifact | hard_constraint | objective | process
    passed: bool
    severity: str  # hard | soft
    score: float
    max_score: float
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VerificationResult:
    task_id: str
    task_version: str
    status: VerdictStatus
    total_score: float
    max_score: float
    hard_constraints_passed: bool
    failure_category: FailureCategory
    checks: list[CheckItem] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["failure_category"] = self.failure_category.value
        return d


@dataclass
class StepRecord:
    step_index: int
    timestamp_utc: str
    actor: str  # agent | reference | replay
    thought: str
    tool_name: str
    tool_args: dict[str, Any]
    tool_output: Any
    success: bool
    duration_ms: float
    files_changed: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Trajectory:
    run_id: str
    task_id: str
    task_version: str
    bundle_sha256: str
    source_type: str  # reference_demo | agent_run | replay
    model: str
    provider: str
    started_at_utc: str
    finished_at_utc: str
    token_usage: dict[str, int] = field(default_factory=dict)
    steps: list[StepRecord] = field(default_factory=list)
    artifacts: list[ManifestEntry] = field(default_factory=list)
    verification: dict[str, Any] | None = None
    failure_category: str = FailureCategory.NONE.value

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
