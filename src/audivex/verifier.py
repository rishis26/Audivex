"""Deterministic verification and invariant enforcement for Audivex audits."""

from __future__ import annotations

import json
import math
import re
from typing import Any

from audivex.models import (
    AuditReport,
    AuditStatus,
    ConversationTurn,
    DroppedFinding,
    EvidenceSpan,
    InvariantCheckResult,
    LLMAnalysisPayload,
    MatchType,
    Severity,
    SpeakerRole,
    Transcript,
    VerifiedViolation,
)
from audivex.policies import PolicyRegistry
from audivex.transcript import normalize_speaker

_VALID_SEVERITIES: frozenset[str] = frozenset({"low", "medium", "high", "critical"})
_VALID_STATUSES: frozenset[str] = frozenset({"PASS", "FAIL", "NEEDS_REVIEW", "ERROR"})
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)

_CHAR_REPLACEMENTS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
    }
)


def parse_llm_analysis(
    raw_output: str | dict[str, Any] | LLMAnalysisPayload,
) -> LLMAnalysisPayload:
    """Safely parse untrusted LLM output without raising on malformed payloads."""
    if isinstance(raw_output, LLMAnalysisPayload):
        return raw_output

    parse_errors: list[str] = []
    data: Any = raw_output

    if isinstance(raw_output, str):
        text = raw_output.strip()
        fence_match = _FENCE_RE.match(text)
        if fence_match:
            text = fence_match.group(1).strip()

        if not text:
            return LLMAnalysisPayload(
                parse_errors=["empty_llm_response"],
                parse_failed=True,
            )

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return LLMAnalysisPayload(
                parse_errors=[f"invalid_json:{exc.msg}"],
                parse_failed=True,
            )

    if not isinstance(data, dict):
        return LLMAnalysisPayload(
            parse_errors=["root_payload_not_object"],
            parse_failed=True,
        )

    raw_status = data.get("proposed_status", data.get("status"))
    proposed_status: str | None = None
    if raw_status is not None:
        if isinstance(raw_status, str) and raw_status.strip().upper() in _VALID_STATUSES:
            proposed_status = raw_status.strip().upper()
        else:
            parse_errors.append("invalid_proposed_status")

    raw_summary = data.get("summary", "")
    if raw_summary is None:
        summary = ""
    elif isinstance(raw_summary, str):
        summary = raw_summary.strip()
    else:
        summary = str(raw_summary).strip()
        parse_errors.append("non_string_summary")

    raw_findings = data.get("findings", data.get("violations", []))
    findings: list[dict[str, Any]] = []
    parse_failed = False

    if raw_findings is None:
        raw_findings = []

    if not isinstance(raw_findings, list):
        parse_errors.append("findings_not_a_list")
        parse_failed = True
    else:
        for idx, item in enumerate(raw_findings):
            if isinstance(item, dict):
                findings.append(item)
            else:
                parse_errors.append(f"malformed_finding_entry:{idx}")

    return LLMAnalysisPayload(
        proposed_status=proposed_status,
        summary=summary,
        findings=findings,
        parse_errors=parse_errors,
        parse_failed=parse_failed,
    )


def _normalize_with_index_map(text: str) -> tuple[str, list[int]]:
    """Normalize text for matching while mapping each char back to its source offset."""
    normalized_chars: list[str] = []
    index_map: list[int] = []
    in_space = True

    for orig_idx, ch in enumerate(text.translate(_CHAR_REPLACEMENTS)):
        if ch.isspace():
            if not in_space:
                normalized_chars.append(" ")
                index_map.append(orig_idx)
                in_space = True
            continue

        in_space = False
        folded = ch.casefold()
        for folded_ch in folded:
            normalized_chars.append(folded_ch)
            index_map.append(orig_idx)

    if normalized_chars and normalized_chars[-1] == " ":
        normalized_chars.pop()
        index_map.pop()

    return "".join(normalized_chars), index_map


def normalize_for_matching(text: str) -> str:
    """Normalize quotes, whitespace, and casing for deterministic evidence matching."""
    normalized, _ = _normalize_with_index_map(text)
    return normalized


def _is_meaningful_quote(quote: str, turn_text: str) -> bool:
    alnum_count = sum(1 for ch in quote if ch.isalnum())
    if alnum_count >= 3:
        return True
    return len(turn_text.strip()) < 3 and quote.strip() == turn_text.strip()


def locate_quote_in_turn(
    quote: str, turn_text: str
) -> tuple[int, int, MatchType] | None:
    """Locate a quote inside turn_text via exact or normalized substring matching."""
    cleaned_quote = quote.strip()
    if not cleaned_quote or not turn_text:
        return None

    exact_start = turn_text.find(cleaned_quote)
    if exact_start != -1 and _is_meaningful_quote(cleaned_quote, turn_text):
        return exact_start, exact_start + len(cleaned_quote), "exact"

    norm_turn, index_map = _normalize_with_index_map(turn_text)
    norm_quote = normalize_for_matching(cleaned_quote)
    if not norm_quote or not _is_meaningful_quote(norm_quote, norm_turn):
        return None

    norm_start = norm_turn.find(norm_quote)
    if norm_start == -1:
        return None

    norm_end = norm_start + len(norm_quote) - 1
    orig_start = index_map[norm_start]
    orig_end = index_map[norm_end] + 1
    return orig_start, orig_end, "normalized"


def _parse_confidence(raw_confidence: Any) -> float | None:
    if raw_confidence is None:
        return None
    if isinstance(raw_confidence, bool):
        return None
    try:
        value = float(raw_confidence)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0.0 or value > 1.0:
        return None
    return value


def _parse_turn_index(raw_index: Any) -> tuple[int | None, bool]:
    """Parse optional turn_index; returns (value, is_valid)."""
    if raw_index is None:
        return None, True
    if isinstance(raw_index, bool) or not isinstance(raw_index, int):
        return None, False
    return raw_index, True


def _resolve_candidate_speaker(raw_speaker: Any) -> tuple[SpeakerRole | None, bool]:
    if raw_speaker is None:
        return None, True
    if not isinstance(raw_speaker, str) or not raw_speaker.strip():
        return None, False
    cleaned = raw_speaker.strip().lower()
    if cleaned in ("agent", "user", "unknown"):
        return cleaned, True  # type: ignore[return-value]
    normalized = normalize_speaker(cleaned)
    if normalized == "unknown":
        return None, False
    return normalized, True


def _find_matching_turn(
    quote: str,
    turns: list[ConversationTurn],
    *,
    cited_turn_index: int | None,
    cited_speaker: SpeakerRole | None,
) -> tuple[ConversationTurn | None, tuple[int, int, MatchType] | None, list[str]]:
    if not turns:
        return None, None, ["empty_transcript_no_grounding"]

    if cited_turn_index is not None:
        if cited_turn_index < 0 or cited_turn_index >= len(turns):
            return None, None, ["turn_index_out_of_bounds"]
        turn = turns[cited_turn_index]
        span = locate_quote_in_turn(quote, turn.text)
        if span is None:
            return None, None, ["quote_not_in_cited_turn"]
        if (
            cited_speaker is not None
            and cited_speaker != "unknown"
            and turn.speaker != "unknown"
            and turn.speaker != cited_speaker
        ):
            return None, None, ["speaker_mismatch"]
        return turn, span, []

    speaker_mismatch_seen = False
    for turn in turns:
        span = locate_quote_in_turn(quote, turn.text)
        if span is None:
            continue
        if (
            cited_speaker is not None
            and cited_speaker != "unknown"
            and turn.speaker != "unknown"
            and turn.speaker != cited_speaker
        ):
            speaker_mismatch_seen = True
            continue
        return turn, span, []

    if speaker_mismatch_seen:
        return None, None, ["speaker_mismatch"]
    return None, None, ["quote_not_found_in_transcript"]


def verify_audit(
    transcript: Transcript,
    raw_analysis: str | dict[str, Any] | LLMAnalysisPayload,
    registry: PolicyRegistry | None = None,
) -> AuditReport:
    """Deterministically verify LLM findings against transcript and policy invariants."""
    policy_registry = registry if registry is not None else PolicyRegistry()
    analysis = parse_llm_analysis(raw_analysis)

    verified_violations: list[VerifiedViolation] = []
    dropped_findings: list[DroppedFinding] = []
    seen_keys: set[tuple[str, int, str]] = set()
    deduplicated_count = 0

    for raw_finding in analysis.findings:
        reasons: list[str] = []

        raw_policy_id = raw_finding.get("policy_id")
        policy_id = raw_policy_id.strip() if isinstance(raw_policy_id, str) else ""
        policy = policy_registry.get_enabled(policy_id) if policy_id else None
        if policy is None:
            reasons.append("unknown_or_disabled_policy")

        raw_severity = raw_finding.get("severity")
        severity: Severity | None = None
        if raw_severity is None:
            if policy is not None:
                severity = policy.default_severity
        elif isinstance(raw_severity, str) and raw_severity.strip().lower() in _VALID_SEVERITIES:
            severity = raw_severity.strip().lower()  # type: ignore[assignment]
        else:
            reasons.append("invalid_severity")

        raw_rationale = raw_finding.get("rationale")
        rationale = raw_rationale.strip() if isinstance(raw_rationale, str) else ""
        if not rationale:
            reasons.append("missing_rationale")

        confidence = _parse_confidence(raw_finding.get("confidence"))
        if confidence is None:
            reasons.append("invalid_confidence")

        raw_quote = raw_finding.get("quote")
        quote = raw_quote.strip() if isinstance(raw_quote, str) else ""
        if not quote:
            reasons.append("missing_quote")

        cited_turn_index, turn_idx_valid = _parse_turn_index(raw_finding.get("turn_index"))
        if not turn_idx_valid:
            reasons.append("invalid_turn_index")

        cited_speaker, speaker_valid = _resolve_candidate_speaker(raw_finding.get("speaker"))
        if not speaker_valid:
            reasons.append("invalid_speaker")

        matched_turn: ConversationTurn | None = None
        matched_span: tuple[int, int, MatchType] | None = None
        if quote and turn_idx_valid and speaker_valid:
            matched_turn, matched_span, ground_reasons = _find_matching_turn(
                quote,
                transcript.turns,
                cited_turn_index=cited_turn_index,
                cited_speaker=cited_speaker,
            )
            reasons.extend(ground_reasons)

        if reasons or policy is None or severity is None or confidence is None or matched_turn is None or matched_span is None:
            dropped_findings.append(
                DroppedFinding(
                    raw_finding=dict(raw_finding),
                    reasons=reasons or ["verification_incomplete"],
                )
            )
            continue

        dedupe_key = (
            policy.policy_id,
            matched_turn.turn_index,
            normalize_for_matching(quote),
        )
        if dedupe_key in seen_keys:
            deduplicated_count += 1
            continue
        seen_keys.add(dedupe_key)

        char_start, char_end, match_type = matched_span
        canonical_quote = matched_turn.text[char_start:char_end]
        evidence = EvidenceSpan(
            quote=canonical_quote,
            turn_index=matched_turn.turn_index,
            speaker=matched_turn.speaker,
            start_sec=matched_turn.start_sec,
            end_sec=matched_turn.end_sec,
            char_start=char_start,
            char_end=char_end,
            match_type=match_type,
        )
        verified_violations.append(
            VerifiedViolation(
                policy_id=policy.policy_id,
                policy_title=policy.title,
                severity=severity,
                rationale=rationale,
                confidence=confidence,
                evidence=evidence,
            )
        )

    final_status = _compute_final_status(
        transcript=transcript,
        analysis=analysis,
        verified_violations=verified_violations,
        dropped_findings=dropped_findings,
    )

    invariant_checks = _build_invariant_checks(
        transcript=transcript,
        analysis=analysis,
        verified_violations=verified_violations,
        dropped_findings=dropped_findings,
        deduplicated_count=deduplicated_count,
        final_status=final_status,
    )

    return AuditReport(
        conversation_id=transcript.conversation_id,
        status=final_status,
        llm_proposed_status=analysis.proposed_status,
        summary=analysis.summary,
        turns=list(transcript.turns),
        violations=verified_violations,
        dropped_findings=dropped_findings,
        invariant_checks=invariant_checks,
        transcript_warnings=list(transcript.warnings),
        metadata={
            "verified_count": len(verified_violations),
            "dropped_count": len(dropped_findings),
            "deduplicated_count": deduplicated_count,
            "turn_count": len(transcript.turns),
        },
    )


def _compute_final_status(
    *,
    transcript: Transcript,
    analysis: LLMAnalysisPayload,
    verified_violations: list[VerifiedViolation],
    dropped_findings: list[DroppedFinding],
) -> AuditStatus:
    if analysis.parse_failed:
        return "ERROR"
    if verified_violations:
        return "FAIL"
    if dropped_findings or analysis.parse_errors or not transcript.turns:
        return "NEEDS_REVIEW"
    return "PASS"


def _build_invariant_checks(
    *,
    transcript: Transcript,
    analysis: LLMAnalysisPayload,
    verified_violations: list[VerifiedViolation],
    dropped_findings: list[DroppedFinding],
    deduplicated_count: int,
    final_status: AuditStatus,
) -> list[InvariantCheckResult]:
    has_non_empty_transcript = len(transcript.turns) > 0
    schema_clean = not analysis.parse_failed and not analysis.parse_errors
    all_findings_grounded = len(dropped_findings) == 0

    status_consistent = (
        (final_status == "PASS" and not verified_violations and schema_clean and all_findings_grounded and has_non_empty_transcript)
        or (final_status == "FAIL" and len(verified_violations) > 0 and not analysis.parse_failed)
        or (final_status == "NEEDS_REVIEW" and not verified_violations and not analysis.parse_failed)
        or (final_status == "ERROR" and analysis.parse_failed)
    )

    llm_agrees = (
        analysis.proposed_status is None or analysis.proposed_status == final_status
    )

    return [
        InvariantCheckResult(
            name="INV-01_llm_schema_integrity",
            passed=schema_clean,
            details=(
                "LLM output parsed cleanly"
                if schema_clean
                else f"Parse errors detected: {', '.join(analysis.parse_errors)}"
            ),
        ),
        InvariantCheckResult(
            name="INV-02_non_empty_transcript",
            passed=has_non_empty_transcript,
            details=(
                f"Transcript contains {len(transcript.turns)} normalized turns"
                if has_non_empty_transcript
                else "Transcript has no spoken turns"
            ),
        ),
        InvariantCheckResult(
            name="INV-03_evidence_and_policy_grounding",
            passed=all_findings_grounded,
            details=(
                f"All {len(verified_violations)} finding(s) verified against transcript and policy registry"
                if all_findings_grounded
                else f"Dropped {len(dropped_findings)} ungrounded or invalid finding(s)"
            ),
        ),
        InvariantCheckResult(
            name="INV-04_deduplication",
            passed=True,
            details=f"Deduplicated {deduplicated_count} duplicate finding(s)",
        ),
        InvariantCheckResult(
            name="INV-05_audit_status_consistency",
            passed=status_consistent,
            details=(
                f"Final status={final_status}; LLM proposed_status={analysis.proposed_status}; "
                f"llm_status_match={llm_agrees}"
            ),
        ),
    ]
