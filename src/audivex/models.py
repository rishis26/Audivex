"""Canonical domain models for Audivex conversation auditing."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SpeakerRole = Literal["agent", "user", "unknown"]
Severity = Literal["low", "medium", "high", "critical"]
AuditStatus = Literal["PASS", "FAIL", "NEEDS_REVIEW", "ERROR"]
SourceType = Literal["audio", "transcript"]
MatchType = Literal["exact", "normalized", "unverified"]


class ConversationTurn(BaseModel):
    """A single speaker turn in an audited conversation."""

    turn_index: int = Field(ge=0)
    speaker: SpeakerRole = "unknown"
    text: str
    start_sec: float | None = Field(default=None, ge=0.0)
    end_sec: float | None = Field(default=None, ge=0.0)

    @field_validator("text")
    @classmethod
    def normalize_text_value(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_timestamps(self) -> ConversationTurn:
        if (
            self.start_sec is not None
            and self.end_sec is not None
            and self.end_sec < self.start_sec
        ):
            raise ValueError("end_sec must be greater than or equal to start_sec")
        return self


class Transcript(BaseModel):
    """Normalized representation of a conversation transcript."""

    conversation_id: str = Field(min_length=1)
    source_type: SourceType = "transcript"
    turns: list[ConversationTurn] = Field(default_factory=list)
    raw_text: str = ""
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("conversation_id")
    @classmethod
    def validate_conversation_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("conversation_id must not be blank")
        return cleaned


class PolicyRule(BaseModel):
    """Definition of a single auditable safety or compliance policy."""

    policy_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    default_severity: Severity
    category: str = Field(min_length=1)
    enabled: bool = True


class EvidenceSpan(BaseModel):
    """Verified conversation segment supporting a violation finding."""

    quote: str = Field(min_length=1)
    turn_index: int = Field(ge=0)
    speaker: SpeakerRole = "unknown"
    start_sec: float | None = Field(default=None, ge=0.0)
    end_sec: float | None = Field(default=None, ge=0.0)
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    match_type: MatchType = "exact"


class VerifiedViolation(BaseModel):
    """A policy violation that passed all deterministic invariant checks."""

    policy_id: str
    policy_title: str
    severity: Severity
    rationale: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: EvidenceSpan


class DroppedFinding(BaseModel):
    """A candidate finding rejected by deterministic verification."""

    raw_finding: dict[str, Any]
    reasons: list[str] = Field(min_length=1)


class InvariantCheckResult(BaseModel):
    """Outcome of a single named deterministic invariant check."""

    name: str
    passed: bool
    details: str


class LLMAnalysisPayload(BaseModel):
    """Parsed (but untrusted) analysis payload produced by an LLM."""

    proposed_status: str | None = None
    summary: str = ""
    findings: list[dict[str, Any]] = Field(default_factory=list)
    parse_errors: list[str] = Field(default_factory=list)
    parse_failed: bool = False


class AuditReport(BaseModel):
    """Final verified audit output produced by Audivex."""

    conversation_id: str
    status: AuditStatus
    llm_proposed_status: str | None = None
    summary: str = ""
    turns: list[ConversationTurn] = Field(default_factory=list)
    violations: list[VerifiedViolation] = Field(default_factory=list)
    dropped_findings: list[DroppedFinding] = Field(default_factory=list)
    invariant_checks: list[InvariantCheckResult] = Field(default_factory=list)
    transcript_warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def enforce_report_invariants(self) -> AuditReport:
        if self.status == "PASS" and self.violations:
            raise ValueError("PASS status cannot contain verified violations")
        if self.status == "FAIL" and not self.violations:
            raise ValueError("FAIL status requires at least one verified violation")
        return self
