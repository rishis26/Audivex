"""Concurrent batch evaluation runner and benchmark metrics for Audivex."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from audivex.analyzer import Analyzer, GroqLLMAnalyzer
from audivex.config import load_settings
from audivex.models import AuditReport, AuditStatus, LLMAnalysisPayload, Transcript
from audivex.pipeline import AuditPipeline
from audivex.policies import PolicyRegistry


class SampleConversationInput(BaseModel):
    """Schema for an evaluation conversation item loaded from JSON."""

    conversation_id: str
    raw_text: str | None = None
    turns: list[dict[str, Any]] | None = None
    expected_status: AuditStatus | None = None
    expected_policies: list[str] = Field(default_factory=list)


class EvaluationItemResult(BaseModel):
    """Per-conversation outcome and optional ground-truth match."""

    conversation_id: str
    status: AuditStatus
    expected_status: AuditStatus | None = None
    status_matched: bool | None = None
    verified_policies: list[str] = Field(default_factory=list)
    dropped_findings_count: int = 0
    total_latency_ms: float = 0.0
    report: AuditReport


class BatchBenchmarkMetrics(BaseModel):
    """Quantitative throughput, latency, and invariant summary for a batch run."""

    total_conversations: int
    concurrency_limit: int
    wall_time_sec: float
    throughput_calls_per_sec: float
    projected_calls_per_day: int
    avg_latency_ms: float
    p50_latency_ms: float
    p95_latency_ms: float
    counts_by_status: dict[str, int]
    total_verified_violations: int
    total_dropped_findings: int
    labeled_count: int = 0
    status_accuracy: float | None = None


class BatchEvaluationResult(BaseModel):
    """Complete batch execution result."""

    mode: Literal["live", "offline"]
    llm_model: str
    metrics: BatchBenchmarkMetrics
    results: list[EvaluationItemResult]


class _OfflineMockAnalyzer:
    """Deterministic local analyzer used only when --mode offline is requested."""

    model = "offline-deterministic-stub"

    async def analyze(
        self, transcript: Transcript, registry: PolicyRegistry
    ) -> LLMAnalysisPayload:
        if not transcript.turns:
            return LLMAnalysisPayload(
                proposed_status="NEEDS_REVIEW",
                summary="Empty transcript.",
                findings=[],
            )
        return LLMAnalysisPayload(
            proposed_status="PASS",
            summary="Offline stub executed verifier invariants.",
            findings=[],
        )


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    idx = (len(sorted_values) - 1) * (pct / 100.0)
    lower = math.floor(idx)
    upper = math.ceil(idx)
    if lower == upper:
        return round(sorted_values[lower], 2)
    fraction = idx - lower
    interpolated = sorted_values[lower] + fraction * (
        sorted_values[upper] - sorted_values[lower]
    )
    return round(interpolated, 2)


async def run_batch_audit(
    items: Sequence[SampleConversationInput],
    *,
    pipeline: AuditPipeline,
    max_concurrency: int = 8,
    mode: Literal["live", "offline"] = "live",
) -> BatchEvaluationResult:
    """Audit a batch of conversations concurrently under a bounded semaphore."""
    bounded_concurrency = max(1, max_concurrency)
    semaphore = asyncio.Semaphore(bounded_concurrency)

    async def _process_one(item: SampleConversationInput) -> EvaluationItemResult:
        async with semaphore:
            report = await pipeline.audit_transcript(
                item.conversation_id,
                raw_text=item.raw_text,
                turns=item.turns,
            )
        latency = float(report.metadata.get("total_latency_ms", 0.0))
        status_matched = (
            report.status == item.expected_status
            if item.expected_status is not None
            else None
        )
        return EvaluationItemResult(
            conversation_id=item.conversation_id,
            status=report.status,
            expected_status=item.expected_status,
            status_matched=status_matched,
            verified_policies=[v.policy_id for v in report.violations],
            dropped_findings_count=len(report.dropped_findings),
            total_latency_ms=latency,
            report=report,
        )

    wall_start = time.perf_counter()
    results = await asyncio.gather(*(_process_one(item) for item in items))
    wall_time_sec = max(time.perf_counter() - wall_start, 1e-6)

    latencies = sorted(res.total_latency_ms for res in results)
    counts_by_status: dict[str, int] = {"PASS": 0, "FAIL": 0, "NEEDS_REVIEW": 0, "ERROR": 0}
    for res in results:
        counts_by_status[res.status] = counts_by_status.get(res.status, 0) + 1

    labeled = [res for res in results if res.status_matched is not None]
    accuracy = (
        round(sum(1 for res in labeled if res.status_matched) / len(labeled), 4)
        if labeled
        else None
    )

    total = len(results)
    throughput = total / wall_time_sec if total > 0 else 0.0
    metrics = BatchBenchmarkMetrics(
        total_conversations=total,
        concurrency_limit=bounded_concurrency,
        wall_time_sec=round(wall_time_sec, 3),
        throughput_calls_per_sec=round(throughput, 2),
        projected_calls_per_day=int(round(throughput * 86400)),
        avg_latency_ms=round(sum(latencies) / total, 2) if total else 0.0,
        p50_latency_ms=_percentile(latencies, 50),
        p95_latency_ms=_percentile(latencies, 95),
        counts_by_status=counts_by_status,
        total_verified_violations=sum(len(res.report.violations) for res in results),
        total_dropped_findings=sum(res.dropped_findings_count for res in results),
        labeled_count=len(labeled),
        status_accuracy=accuracy,
    )

    return BatchEvaluationResult(
        mode=mode,
        llm_model=getattr(pipeline.analyzer, "model", "unknown"),
        metrics=metrics,
        results=list(results),
    )


def load_sample_conversations(path: Path) -> list[SampleConversationInput]:
    """Load and validate evaluation conversations from a JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Evaluation dataset JSON must be a list of objects")
    return [SampleConversationInput.model_validate(item) for item in raw]


async def _run_cli_async(args: argparse.Namespace) -> int:
    settings = load_settings()
    input_path = Path(args.input)
    items = load_sample_conversations(input_path)

    selected_mode: Literal["live", "offline"]
    if args.mode == "auto":
        selected_mode = "live" if settings.groq_api_key else "offline"
    else:
        selected_mode = args.mode

    analyzer: Analyzer
    if selected_mode == "live":
        if not settings.groq_api_key:
            print(
                "Error: GROQ_API_KEY is required for --mode live.",
                file=sys.stderr,
            )
            return 2
        analyzer = GroqLLMAnalyzer(
            api_key=settings.groq_api_key,
            model=settings.groq_llm_model,
            timeout_sec=settings.request_timeout_sec,
            max_retries=settings.max_retries,
        )
    else:
        analyzer = _OfflineMockAnalyzer()

    pipeline = AuditPipeline(analyzer=analyzer, registry=PolicyRegistry())
    try:
        evaluation = await run_batch_audit(
            items,
            pipeline=pipeline,
            max_concurrency=args.concurrency or settings.max_concurrency,
            mode=selected_mode,
        )
    finally:
        if hasattr(analyzer, "aclose"):
            await analyzer.aclose()

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(evaluation.model_dump_json(indent=2), encoding="utf-8")

    m = evaluation.metrics
    print(f"Audivex Batch Evaluation ({evaluation.mode}, model={evaluation.llm_model})")
    print(
        f"Processed {m.total_conversations} conversations in {m.wall_time_sec:.3f}s "
        f"(concurrency={m.concurrency_limit}, throughput={m.throughput_calls_per_sec} calls/s, "
        f"projected={m.projected_calls_per_day:,} calls/day)"
    )
    print(
        f"Latency: avg={m.avg_latency_ms}ms p50={m.p50_latency_ms}ms p95={m.p95_latency_ms}ms"
    )
    print(
        f"Statuses: {m.counts_by_status} | "
        f"Verified violations={m.total_verified_violations} | "
        f"Dropped={m.total_dropped_findings}"
    )
    if m.status_accuracy is not None:
        print(f"Labeled status accuracy: {m.status_accuracy * 100:.1f}% ({m.labeled_count} labeled)")

    for res in evaluation.results:
        policies = ",".join(res.verified_policies) if res.verified_policies else "-"
        print(
            f"  - {res.conversation_id}: status={res.status} "
            f"(expected={res.expected_status}) policies=[{policies}] "
            f"latency={res.total_latency_ms}ms"
        )

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Audivex batch conversation evaluation.")
    parser.add_argument(
        "--input",
        default="data/sample_conversations.json",
        help="Path to JSON evaluation dataset.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="Maximum concurrent audit tasks.",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "live", "offline"],
        default="auto",
        help="Execution mode (defaults to live if GROQ_API_KEY is set).",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Optional output path for full JSON evaluation report.",
    )
    args = parser.parse_args(argv)
    return asyncio.run(_run_cli_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
