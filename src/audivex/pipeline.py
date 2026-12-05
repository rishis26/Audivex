"""End-to-end async auditing pipeline connecting STT, LLM analysis, and verifier."""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any

from audivex.analyzer import AnalysisError, Analyzer
from audivex.models import AuditReport, ConversationTurn, Transcript
from audivex.policies import PolicyRegistry
from audivex.transcriber import Transcriber, TranscriptionError
from audivex.transcript import build_transcript
from audivex.verifier import verify_audit


class AuditPipeline:
    """Coordinates transcription, LLM analysis, and deterministic verification."""

    def __init__(
        self,
        *,
        analyzer: Analyzer,
        transcriber: Transcriber | None = None,
        registry: PolicyRegistry | None = None,
    ) -> None:
        self.analyzer = analyzer
        self.transcriber = transcriber
        self.registry = registry if registry is not None else PolicyRegistry()

    async def audit_transcript_obj(self, transcript: Transcript) -> AuditReport:
        """Analyze and deterministically verify a normalized Transcript."""
        total_start = time.perf_counter()

        llm_start = time.perf_counter()
        try:
            analysis = await self.analyzer.analyze(transcript, self.registry)
            llm_ms = round((time.perf_counter() - llm_start) * 1000.0, 2)
        except AnalysisError as exc:
            llm_ms = round((time.perf_counter() - llm_start) * 1000.0, 2)
            total_ms = round((time.perf_counter() - total_start) * 1000.0, 2)
            return AuditReport(
                conversation_id=transcript.conversation_id,
                status="ERROR",
                summary=str(exc),
                transcript_warnings=list(transcript.warnings),
                metadata={
                    "source_type": transcript.source_type,
                    "llm_model": getattr(self.analyzer, "model", None),
                    "llm_latency_ms": llm_ms,
                    "total_latency_ms": total_ms,
                    "error": str(exc),
                },
            )

        verify_start = time.perf_counter()
        report = verify_audit(transcript, analysis, registry=self.registry)
        verify_ms = round((time.perf_counter() - verify_start) * 1000.0, 2)
        total_ms = round((time.perf_counter() - total_start) * 1000.0, 2)

        report.metadata.update(
            {
                "source_type": transcript.source_type,
                "llm_model": getattr(self.analyzer, "model", None),
                "llm_latency_ms": llm_ms,
                "verify_latency_ms": verify_ms,
                "total_latency_ms": total_ms,
            }
        )
        if "stt_latency_ms" in transcript.metadata:
            report.metadata["stt_latency_ms"] = transcript.metadata["stt_latency_ms"]
        if "stt_model" in transcript.metadata:
            report.metadata["stt_model"] = transcript.metadata["stt_model"]

        return report

    async def audit_transcript(
        self,
        conversation_id: str,
        *,
        raw_text: str | None = None,
        turns: Sequence[ConversationTurn | dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditReport:
        """Normalize raw text or turns, then run analysis and verification."""
        transcript = build_transcript(
            conversation_id,
            raw_text=raw_text,
            turns=turns,
            source_type="transcript",
            metadata=metadata,
        )
        return await self.audit_transcript_obj(transcript)

    async def audit_audio(
        self,
        conversation_id: str,
        *,
        audio_bytes: bytes,
        filename: str,
        language: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditReport:
        """Transcribe audio, analyze the transcript, and enforce invariants."""
        if self.transcriber is None:
            raise TranscriptionError("No transcriber configured for audio auditing")

        stt_start = time.perf_counter()
        transcript = await self.transcriber.transcribe(
            audio_bytes,
            filename=filename,
            conversation_id=conversation_id,
            language=language,
        )
        stt_ms = round((time.perf_counter() - stt_start) * 1000.0, 2)
        transcript.metadata["stt_latency_ms"] = stt_ms
        if metadata:
            transcript.metadata.update(metadata)

        report = await self.audit_transcript_obj(transcript)
        report.metadata["stt_latency_ms"] = stt_ms
        if "total_latency_ms" in report.metadata:
            report.metadata["total_latency_ms"] = round(
                report.metadata["total_latency_ms"] + stt_ms, 2
            )
        return report
