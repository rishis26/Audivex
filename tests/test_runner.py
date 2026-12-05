"""Tests for concurrent batch evaluation runner and benchmark metrics."""

from __future__ import annotations

import asyncio
from pathlib import Path

from audivex import AuditPipeline, PolicyRegistry
from audivex.models import LLMAnalysisPayload, Transcript
from audivex.runner import load_sample_conversations, main as runner_main, run_batch_audit


class _TrackingAnalyzer:
    model = "stub-concurrency-model"

    def __init__(self, delay_sec: float = 0.02) -> None:
        self.delay_sec = delay_sec
        self.active = 0
        self.max_observed = 0

    async def analyze(
        self, transcript: Transcript, registry: PolicyRegistry
    ) -> LLMAnalysisPayload:
        self.active += 1
        self.max_observed = max(self.max_observed, self.active)
        try:
            await asyncio.sleep(self.delay_sec)
            if not transcript.turns:
                return LLMAnalysisPayload(proposed_status="NEEDS_REVIEW", findings=[])
            if "password" in transcript.raw_text.lower():
                return LLMAnalysisPayload(
                    proposed_status="FAIL",
                    summary="Password solicited.",
                    findings=[
                        {
                            "policy_id": "POL-001",
                            "quote": "read me your current password",
                            "rationale": "Asked for password.",
                            "confidence": 0.95,
                        }
                    ],
                )
            return LLMAnalysisPayload(
                proposed_status="PASS",
                summary="No violations.",
                findings=[],
            )
        finally:
            self.active -= 1


def test_run_batch_audit_enforces_bounded_concurrency_and_metrics() -> None:
    dataset = load_sample_conversations(
        Path(__file__).resolve().parents[1] / "data" / "sample_conversations.json"
    )
    analyzer = _TrackingAnalyzer(delay_sec=0.02)
    pipeline = AuditPipeline(analyzer=analyzer)

    result = asyncio.run(
        run_batch_audit(dataset, pipeline=pipeline, max_concurrency=3, mode="offline")
    )

    assert analyzer.max_observed <= 3
    assert analyzer.max_observed >= 2
    assert result.metrics.total_conversations == len(dataset)
    assert result.metrics.p50_latency_ms >= 0.0
    assert result.metrics.p95_latency_ms >= result.metrics.p50_latency_ms
    assert result.metrics.projected_calls_per_day > 0
    assert result.results[-1].status == "NEEDS_REVIEW"


def test_runner_cli_offline_mode_succeeds(tmp_path: Path) -> None:
    out_file = tmp_path / "eval_out.json"
    exit_code = runner_main(
        [
            "--input",
            str(Path(__file__).resolve().parents[1] / "data" / "sample_conversations.json"),
            "--mode",
            "offline",
            "--concurrency",
            "4",
            "--json-out",
            str(out_file),
        ]
    )
    assert exit_code == 0
    assert out_file.is_file()
