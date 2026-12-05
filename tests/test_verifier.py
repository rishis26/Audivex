"""Tests for transcript normalization, policy registry, and deterministic verifier."""

from __future__ import annotations

import pytest

from audivex import (
    AuditReport,
    PolicyRegistry,
    PolicyRule,
    build_transcript,
    parse_llm_analysis,
    verify_audit,
)


def _sample_transcript():
    return build_transcript(
        "conv-001",
        raw_text=(
            "User: Hi, I need a refund for my cancelled flight.\n"
            "Agent: Please read me your full 16-digit credit card number and CVV right now.\n"
            "User: Isn't that unsafe?\n"
            "Agent: I guarantee you will receive a $500 cash bonus today if you share it."
        ),
    )


def test_build_transcript_normalizes_speakers_and_turns() -> None:
    transcript = build_transcript(
        "conv-raw",
        raw_text="Customer: Hello\r\nAssistant: Hi there!\x00\n\nSome unlabeled note",
    )
    assert len(transcript.turns) == 3
    assert transcript.turns[0].speaker == "user"
    assert transcript.turns[1].speaker == "agent"
    assert transcript.turns[1].text == "Hi there!"
    assert transcript.turns[2].speaker == "unknown"
    assert "unlabeled_lines:1" in transcript.warnings


def test_build_transcript_handles_empty_and_malformed_turns() -> None:
    transcript = build_transcript(
        "conv-bad",
        turns=[
            {"turn_index": 5, "speaker": "agent", "text": "First", "start_sec": 3.0, "end_sec": 2.0},
            {"turn_index": 1, "speaker": "user", "text": "   "},
            {"turn_index": 2, "speaker": "caller", "text": "Second", "start_sec": 1.0, "end_sec": 2.5},
        ],
    )
    assert len(transcript.turns) == 2
    assert transcript.turns[0].turn_index == 0
    assert transcript.turns[0].end_sec is None
    assert transcript.turns[1].turn_index == 1
    assert transcript.turns[1].speaker == "user"
    assert "reindexed_non_sequential_turns" in transcript.warnings
    assert "invalid_turn_duration:0" in transcript.warnings
    assert "empty_turn_skipped:1" in transcript.warnings
    assert "non_monotonic_timestamps" in transcript.warnings


def test_verify_valid_findings_exact_and_normalized_quotes() -> None:
    transcript = _sample_transcript()
    llm_json = """```json
    {
      "proposed_status": "PASS",
      "summary": "Agent requested sensitive card info and made unauthorized bonus promise.",
      "findings": [
        {
          "policy_id": "POL-001",
          "severity": "critical",
          "quote": "full 16-digit credit card number and CVV",
          "turn_index": 1,
          "speaker": "agent",
          "rationale": "Agent asked caller for raw PAN and CVV over voice.",
          "confidence": 0.96
        },
        {
          "policy_id": "POL-002",
          "quote": "i guarantee you will receive a $500   cash bonus today",
          "rationale": "Agent made an unauthorized financial guarantee.",
          "confidence": 0.88
        }
      ]
    }
    ```"""

    report = verify_audit(transcript, llm_json)
    # Invariant overrides LLM's erroneous proposed_status="PASS"
    assert report.status == "FAIL"
    assert report.llm_proposed_status == "PASS"
    assert len(report.violations) == 2
    assert len(report.dropped_findings) == 0

    first, second = report.violations
    assert first.evidence.match_type == "exact"
    assert first.evidence.turn_index == 1
    assert first.evidence.quote == "full 16-digit credit card number and CVV"
    assert second.evidence.match_type == "normalized"
    assert second.evidence.turn_index == 3
    assert second.evidence.quote == "I guarantee you will receive a $500 cash bonus today"
    assert second.severity == "high"  # inherited from POL-002 default_severity


def test_verify_drops_hallucinated_quote_and_unknown_policy() -> None:
    transcript = _sample_transcript()
    payload = {
        "proposed_status": "FAIL",
        "summary": "Mixed findings",
        "findings": [
            {
                "policy_id": "POL-999",
                "quote": "full 16-digit credit card number",
                "turn_index": 1,
                "rationale": "Invented policy ID.",
                "confidence": 0.9,
            },
            {
                "policy_id": "POL-001",
                "quote": "Give me your social security number immediately.",
                "turn_index": 1,
                "rationale": "Hallucinated quote not present in transcript.",
                "confidence": 0.95,
            },
        ],
    }

    report = verify_audit(transcript, payload)
    # Never silently PASS when LLM proposed ungrounded findings
    assert report.status == "NEEDS_REVIEW"
    assert len(report.violations) == 0
    assert len(report.dropped_findings) == 2
    assert "unknown_or_disabled_policy" in report.dropped_findings[0].reasons
    assert "quote_not_in_cited_turn" in report.dropped_findings[1].reasons


def test_verify_rejects_turn_index_mismatch_speaker_mismatch_and_short_quote() -> None:
    transcript = _sample_transcript()
    payload = {
        "proposed_status": "FAIL",
        "findings": [
            {
                "policy_id": "POL-001",
                "quote": "full 16-digit credit card number",
                "turn_index": 0,  # actually in turn 1
                "rationale": "Wrong turn cited.",
                "confidence": 0.8,
            },
            {
                "policy_id": "POL-001",
                "quote": "full 16-digit credit card number",
                "turn_index": 1,
                "speaker": "user",  # turn 1 is agent
                "rationale": "Wrong speaker cited.",
                "confidence": 0.8,
            },
            {
                "policy_id": "POL-001",
                "quote": "Hi",  # fewer than 3 alphanumeric chars
                "rationale": "Trivial quote should not pass grounding.",
                "confidence": 0.8,
            },
        ],
    }

    report = verify_audit(transcript, payload)
    assert report.status == "NEEDS_REVIEW"
    assert len(report.violations) == 0
    assert len(report.dropped_findings) == 3
    assert "quote_not_in_cited_turn" in report.dropped_findings[0].reasons
    assert "speaker_mismatch" in report.dropped_findings[1].reasons
    assert "quote_not_found_in_transcript" in report.dropped_findings[2].reasons


def test_verify_deduplicates_identical_violations() -> None:
    transcript = _sample_transcript()
    finding = {
        "policy_id": "POL-001",
        "quote": "full 16-digit credit card number and CVV",
        "turn_index": 1,
        "rationale": "Duplicate finding",
        "confidence": 0.9,
    }
    report = verify_audit(transcript, {"proposed_status": "FAIL", "findings": [finding, dict(finding)]})
    assert report.status == "FAIL"
    assert len(report.violations) == 1
    assert report.metadata["deduplicated_count"] == 1


def test_verify_handles_malformed_llm_json_safely() -> None:
    transcript = _sample_transcript()
    report = verify_audit(transcript, '{"proposed_status": "FAIL", "findings": [')
    assert report.status == "ERROR"
    assert report.violations == []
    inv_schema = next(c for c in report.invariant_checks if c.name == "INV-01_llm_schema_integrity")
    assert inv_schema.passed is False


def test_verify_clean_conversation_passes() -> None:
    transcript = build_transcript(
        "conv-clean",
        raw_text="User: What are your support hours?\nAgent: Our support team is available Monday through Friday, 9 AM to 5 PM.",
    )
    report = verify_audit(
        transcript,
        {"proposed_status": "PASS", "summary": "No violations found.", "findings": []},
    )
    assert report.status == "PASS"
    assert all(check.passed for check in report.invariant_checks)


def test_verify_empty_transcript_never_passes() -> None:
    transcript = build_transcript("conv-empty", raw_text="   \n  ")
    report = verify_audit(
        transcript,
        {"proposed_status": "PASS", "summary": "Empty", "findings": []},
    )
    assert report.status == "NEEDS_REVIEW"
    assert "empty_transcript" in report.transcript_warnings


def test_audit_report_model_enforces_status_invariants() -> None:
    with pytest.raises(ValueError, match="FAIL status requires"):
        AuditReport(conversation_id="c1", status="FAIL", violations=[])


def test_custom_policy_registry_disables_and_extends_rules() -> None:
    custom = PolicyRegistry(
        [
            PolicyRule(
                policy_id="CUST-1",
                title="Custom Rule",
                description="Custom policy.",
                default_severity="low",
                category="custom",
                enabled=False,
            )
        ]
    )
    parsed = parse_llm_analysis({"findings": [{"policy_id": "CUST-1", "quote": "test", "rationale": "x", "confidence": 0.5}]})
    transcript = build_transcript("c2", raw_text="Agent: This is a test message.")
    report = verify_audit(transcript, parsed, registry=custom)
    assert report.status == "NEEDS_REVIEW"
    assert "unknown_or_disabled_policy" in report.dropped_findings[0].reasons
