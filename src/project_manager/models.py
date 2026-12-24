# Ref: docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md
# Ref: docs/adr/0002-contrato-batch-spec-y-materializacion-topologica-create-batch.md
"""Domain models for Project-Manager-Agent."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class CeremonyLevel(StrEnum):
    """Ceremony classification for an issue under issue-driven-workflow."""

    N1 = "N1"
    N2 = "N2"


class ModelProfile(StrEnum):
    """Canonical complexity and model routing profile for an issue."""

    FAST = "fast"
    BALANCED = "balanced"
    DEEP = "deep"


DEFAULT_RECOMMENDED_MODELS: dict[ModelProfile, str] = {
    ModelProfile.FAST: "Gemini 4 Hydrogen Medium",
    ModelProfile.BALANCED: "Gemini 4 Carbon Medium",
    ModelProfile.DEEP: "Neon High / Pro",
}


class GateStage(StrEnum):
    """Deterministic orchestration gate stages."""

    PRE_TASK = "pre-task"
    POST_MERGE = "post-merge"


class AuditPriority(StrEnum):
    """Severity levels for codebase-auditor findings."""

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


@dataclass(slots=True)
class GitWorkspaceStatus:
    """Local Git working tree and branch synchronization status."""

    branch: str
    is_clean: bool
    synced_with_origin_dev: bool
    head_sha: str = ""
    origin_dev_sha: str = ""
    dirty_files: list[str] = field(default_factory=list)


@dataclass(slots=True)
class BatchIssue:
    """GitHub issue metadata and preliminary triage signals for batch execution."""

    number: int
    title: str
    body: str
    state: str
    url: str
    labels: list[str] = field(default_factory=list)
    suggested_ceremony: CeremonyLevel = CeremonyLevel.N1
    requires_adr_review: bool = False
    model_profile: ModelProfile = ModelProfile.FAST
    recommended_model: str = DEFAULT_RECOMMENDED_MODELS[ModelProfile.FAST]
    referenced_files: list[str] = field(default_factory=list)
    depends_on_issues: list[int] = field(default_factory=list)


@dataclass(slots=True)
class OpenPRInfo:
    """Summary of an open Pull Request in the target repository."""

    number: int
    title: str
    state: str
    base_ref: str
    head_ref: str
    url: str


@dataclass(slots=True)
class MilestoneInfo:
    """Summary of an open GitHub Milestone in the target repository."""

    number: int
    title: str
    description: str
    open_issues: int
    closed_issues: int


@dataclass(slots=True)
class BatchExecutionPlan:
    """Deterministic topological plan, ADR review list, collisions, and cycles."""

    recommended_order: list[int] = field(default_factory=list)
    adr_review_issues: list[int] = field(default_factory=list)
    file_collisions: dict[str, list[int]] = field(default_factory=dict)
    dependency_cycles: list[list[int]] = field(default_factory=list)


@dataclass(slots=True)
class BatchInspectionBundle:
    """Full deterministic context collected during Phase 1 (Batch Triage)."""

    repo: str
    local_path: str | None
    git_status: GitWorkspaceStatus | None
    issues: list[BatchIssue] = field(default_factory=list)
    open_prs: list[OpenPRInfo] = field(default_factory=list)
    milestones: list[MilestoneInfo] = field(default_factory=list)
    roadmap_path: str | None = None
    roadmap_headings: list[str] = field(default_factory=list)
    has_check_workflow: bool = False
    has_close_issues_on_dev_workflow: bool = False
    has_dev_branch: bool = False
    governance_docs: dict[str, str] = field(default_factory=dict)
    recommended_order: list[int] = field(default_factory=list)
    adr_review_issues: list[int] = field(default_factory=list)
    file_collisions: dict[str, list[int]] = field(default_factory=dict)
    dependency_cycles: list[list[int]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize inspection bundle to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(slots=True)
class GateCheckResult:
    """Result of a deterministic pre-task or post-merge gate evaluation."""

    repo: str
    stage: GateStage
    passed: bool
    checks: dict[str, bool] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize gate check result to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(slots=True)
class LandResult:
    """Result of deterministic post-approval PR landing and post-merge verification."""

    repo: str
    local_path: str
    issue_number: int
    pr_number: int
    passed: bool
    steps: dict[str, bool] = field(default_factory=dict)
    deleted_local_branch: str | None = None
    post_merge_gate: GateCheckResult | None = None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize land result to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(slots=True)
class BatchSummaryItem:
    """Final execution status for a single issue in a batch."""

    issue_number: int
    issue_title: str
    issue_state: str
    issue_url: str
    pr_number: int | None = None
    pr_state: str | None = None
    pr_url: str | None = None
    completed: bool = False


@dataclass(slots=True)
class BatchSummaryReport:
    """Consolidated end-of-batch report for Architect release evaluation."""

    repo: str
    local_path: str | None
    git_status: GitWorkspaceStatus | None
    all_completed: bool
    ready_for_release_eval: bool
    items: list[BatchSummaryItem] = field(default_factory=list)
    markdown_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize batch summary report to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(slots=True)
class AuditIngestItem:
    """Preview or created GitHub Issue derived from a codebase-auditor finding."""

    finding_id: str
    priority: str
    title: str
    body: str
    labels: list[str] = field(default_factory=list)
    file: str = ""
    start_line: int | None = None
    end_line: int | None = None
    symbol: str = ""
    evidence: str = ""
    impact: str = ""
    suggested_ceremony: CeremonyLevel = CeremonyLevel.N1
    requires_adr_review: bool = False
    model_profile: ModelProfile = ModelProfile.FAST
    recommended_model: str = DEFAULT_RECOMMENDED_MODELS[ModelProfile.FAST]
    referenced_files: list[str] = field(default_factory=list)
    status: str = "dry-run"
    issue_number: int | None = None
    issue_url: str = ""


@dataclass(slots=True)
class AuditIngestReport:
    """Result of ingesting a codebase-auditor report in dry-run or confirm mode."""

    repo: str
    report_path: str
    min_priority: str
    dry_run: bool
    summary: str = ""
    total_findings: int = 0
    selected_count: int = 0
    skipped_count: int = 0
    items: list[AuditIngestItem] = field(default_factory=list)
    created_issue_numbers: list[int] = field(default_factory=list)
    recommended_order: list[int] = field(default_factory=list)
    adr_review_issues: list[int] = field(default_factory=list)
    file_collisions: dict[str, list[int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize audit ingestion report to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(slots=True)
class BatchCreateItem:
    """Validated preview or materialized GitHub Issue from a `batch_spec.json` item."""

    key: str
    title: str
    ceremony: CeremonyLevel
    body: str
    rendered_body: str
    labels: list[str] = field(default_factory=list)
    milestone: str | None = None
    depends_on_keys: list[str] = field(default_factory=list)
    depends_on_issues: list[int] = field(default_factory=list)
    requires_adr_review: bool = False
    model_profile: ModelProfile = ModelProfile.FAST
    recommended_model: str = DEFAULT_RECOMMENDED_MODELS[ModelProfile.FAST]
    referenced_files: list[str] = field(default_factory=list)
    status: str = "dry-run"
    issue_number: int | None = None
    issue_url: str = ""


@dataclass(slots=True)
class BatchCreateReport:
    """Result of validating or materializing an Epic `batch_spec.json` in topological order."""

    repo: str
    spec_path: str
    dry_run: bool
    epic: str = ""
    total_issues: int = 0
    topological_order: list[str] = field(default_factory=list)
    adr_review_keys: list[str] = field(default_factory=list)
    file_collision_keys: dict[str, list[str]] = field(default_factory=dict)
    items: list[BatchCreateItem] = field(default_factory=list)
    key_to_issue_number: dict[str, int] = field(default_factory=dict)
    created_issue_numbers: list[int] = field(default_factory=list)
    recommended_order: list[int] = field(default_factory=list)
    adr_review_issues: list[int] = field(default_factory=list)
    file_collisions: dict[str, list[int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize batch creation report to a JSON-compatible dictionary."""
        return asdict(self)
