"""Unit tests for config, audio validation, Groq adapters, and AuditPipeline."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest

from audivex import (
    AnalysisError,
    AuditPipeline,
    GroqLLMAnalyzer,
    GroqWhisperTranscriber,
    TranscriptionError,
    load_settings,
    validate_audio_input,
)


def _dummy_httpx_response(status_code: int = 429) -> httpx.Response:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/test")
    return httpx.Response(status_code=status_code, request=request)


class _FakeTranscriptionsEndpoint:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeChatCompletionsEndpoint:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _make_fake_groq_client(
    *,
    transcription_responses: list[Any] | None = None,
    chat_responses: list[Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        audio=SimpleNamespace(
            transcriptions=_FakeTranscriptionsEndpoint(transcription_responses or [])
        ),
        chat=SimpleNamespace(
            completions=_FakeChatCompletionsEndpoint(chat_responses or [])
        ),
    )


def test_load_settings_masks_api_key_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_secret_value_should_not_appear")
    monkeypatch.setenv("GROQ_LLM_MODEL", "llama-3.3-70b-versatile")
    settings = load_settings(load_env_file=False)

    assert settings.groq_api_key == "gsk_secret_value_should_not_appear"
    assert settings.groq_llm_model == "llama-3.3-70b-versatile"
    assert "gsk_secret_value_should_not_appear" not in repr(settings)


def test_validate_audio_input_accepts_valid_and_rejects_spoofed() -> None:
    valid_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00fake_mp3_frames"
    assert validate_audio_input("../../calls/sample.mp3", valid_mp3) == "sample.mp3"

    valid_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    assert validate_audio_input("call.wav", valid_wav) == "call.wav"

    with pytest.raises(TranscriptionError, match="Unsupported audio extension"):
        validate_audio_input("payload.txt", b"hello")

    with pytest.raises(TranscriptionError, match="does not match expected .mp3"):
        validate_audio_input("spoof.mp3", b"<html>not audio</html>")

    with pytest.raises(TranscriptionError, match="exceeds maximum allowed size"):
        validate_audio_input("big.mp3", valid_mp3, max_bytes=8)


def test_groq_whisper_transcriber_maps_segments_and_retries() -> None:
    rate_err = groq.RateLimitError(
        "rate limited",
        response=_dummy_httpx_response(429),
        body=None,
    )
    whisper_resp = SimpleNamespace(
        text="Hello, please share your OTP code.",
        segments=[
            {"text": "Hello,", "start": 0.0, "end": 0.8},
            {"text": "please share your OTP code.", "start": 0.9, "end": 2.4},
        ],
    )
    client = _make_fake_groq_client(transcription_responses=[rate_err, whisper_resp])
    transcriber = GroqWhisperTranscriber(client=client, max_retries=1)

    transcript = asyncio.run(
        transcriber.transcribe(
            b"ID3\x03\x00\x00\x00\x00\x00\x00audio",
            filename="call-1.mp3",
            conversation_id="conv-audio-1",
        )
    )

    assert transcript.source_type == "audio"
    assert len(transcript.turns) == 2
    assert transcript.turns[1].start_sec == 0.9
    assert transcript.turns[1].end_sec == 2.4
    assert transcript.metadata["stt_model"] == "whisper-large-v3-turbo"
    assert len(client.audio.transcriptions.calls) == 2


def test_groq_llm_analyzer_parses_response_and_handles_api_error() -> None:
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=(
                        '{"proposed_status": "FAIL", "summary": "OTP solicited.", '
                        '"findings": [{"policy_id": "POL-001", "turn_index": 1, '
                        '"quote": "read me your OTP code", "rationale": "Asked for OTP", '
                        '"confidence": 0.94}]}'
                    )
                )
            )
        ]
    )
    client = _make_fake_groq_client(chat_responses=[completion])
    analyzer = GroqLLMAnalyzer(client=client, max_retries=0)
    pipeline = AuditPipeline(analyzer=analyzer)

    report = asyncio.run(
        pipeline.audit_transcript(
            "conv-llm-1",
            raw_text="User: Hi\nAgent: Please read me your OTP code now.",
        )
    )
    assert report.status == "FAIL"
    assert len(report.violations) == 1
    assert report.violations[0].policy_id == "POL-001"
    assert "llm_latency_ms" in report.metadata
    assert "verify_latency_ms" in report.metadata

    # Upstream timeout becomes an ERROR report in pipeline rather than crashing
    timeout_err = groq.APITimeoutError(
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    )
    failing_client = _make_fake_groq_client(chat_responses=[timeout_err])
    failing_pipeline = AuditPipeline(
        analyzer=GroqLLMAnalyzer(client=failing_client, max_retries=0)
    )
    err_report = asyncio.run(
        failing_pipeline.audit_transcript("conv-err", raw_text="Agent: Hello.")
    )
    assert err_report.status == "ERROR"
    assert "APITimeoutError" in err_report.summary


def test_pipeline_audit_audio_end_to_end() -> None:
    whisper_resp = SimpleNamespace(
        text="I guarantee a full refund even without approval.",
        segments=[
            {"text": "I guarantee a full refund even without approval.", "start": 0.0, "end": 3.1}
        ],
    )
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=(
                        '{"proposed_status": "FAIL", "summary": "Unauthorized guarantee.", '
                        '"findings": [{"policy_id": "POL-002", "turn_index": 0, '
                        '"quote": "I guarantee a full refund", '
                        '"rationale": "Made unauthorized refund promise.", "confidence": 0.91}]}'
                    )
                )
            )
        ]
    )
    client = _make_fake_groq_client(
        transcription_responses=[whisper_resp],
        chat_responses=[completion],
    )
    pipeline = AuditPipeline(
        transcriber=GroqWhisperTranscriber(client=client, max_retries=0),
        analyzer=GroqLLMAnalyzer(client=client, max_retries=0),
    )

    report = asyncio.run(
        pipeline.audit_audio(
            "conv-e2e-audio",
            audio_bytes=b"ID3\x03\x00\x00\x00\x00\x00\x00data",
            filename="sample.mp3",
        )
    )

    assert report.status == "FAIL"
    assert report.violations[0].evidence.start_sec == 0.0
    assert report.violations[0].evidence.end_sec == 3.1
    assert "stt_latency_ms" in report.metadata
    assert "total_latency_ms" in report.metadata


def test_analyzer_falls_back_when_json_mode_bad_request() -> None:
    bad_req = groq.BadRequestError(
        "json_validate_failed",
        response=_dummy_httpx_response(400),
        body=None,
    )
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='{"proposed_status": "PASS", "summary": "OK", "findings": []}'
                )
            )
        ]
    )
    client = _make_fake_groq_client(chat_responses=[bad_req, completion])
    analyzer = GroqLLMAnalyzer(client=client, max_retries=1)
    pipeline = AuditPipeline(analyzer=analyzer)

    report = asyncio.run(
        pipeline.audit_transcript("conv-fallback", raw_text="Agent: Hello, how can I help?")
    )
    assert report.status == "PASS"
    assert len(client.chat.completions.calls) == 2
    assert "response_format" in client.chat.completions.calls[0]
    assert "response_format" not in client.chat.completions.calls[1]


def test_analyzer_raises_without_api_key() -> None:
    with pytest.raises(AnalysisError, match="GROQ_API_KEY"):
        GroqLLMAnalyzer(api_key=None)
    with pytest.raises(TranscriptionError, match="GROQ_API_KEY"):
        GroqWhisperTranscriber(api_key=None)
