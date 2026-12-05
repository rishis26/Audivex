"""Speech-to-text transcription adapters and audio input validation."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Protocol

import groq

from audivex.models import Transcript
from audivex.transcript import build_transcript

ALLOWED_AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm", ".mp4", ".mpeg", ".mpga"}
)

_DEFAULT_MAX_AUDIO_BYTES = 25 * 1024 * 1024


class TranscriptionError(RuntimeError):
    """Raised when audio validation or speech-to-text transcription fails."""


class Transcriber(Protocol):
    """Protocol for swappable speech-to-text transcription backends."""

    model: str

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        filename: str,
        conversation_id: str,
        language: str | None = None,
    ) -> Transcript: ...


def _has_plausible_audio_signature(ext: str, data: bytes) -> bool:
    """Verify basic container/frame magic bytes for allowed audio types."""
    if len(data) < 4:
        return False

    if ext in {".mp3", ".mpeg", ".mpga"}:
        if data.startswith(b"ID3"):
            return True
        return data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
    if ext == ".wav":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    if ext == ".ogg":
        return data[:4] == b"OggS"
    if ext == ".flac":
        return data[:4] == b"fLaC"
    if ext in {".m4a", ".mp4"}:
        return len(data) >= 8 and data[4:8] == b"ftyp"
    if ext == ".webm":
        return data[:4] == b"\x1a\x45\xdf\xa3"
    return False


def validate_audio_input(
    filename: str,
    audio_bytes: bytes,
    *,
    max_bytes: int = _DEFAULT_MAX_AUDIO_BYTES,
) -> str:
    """Validate uploaded audio filename, size, extension, and header bytes."""
    safe_name = Path(filename.replace("\\", "/")).name.strip()
    if not safe_name:
        raise TranscriptionError("Audio filename must not be empty")

    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise TranscriptionError(f"Unsupported audio extension: {ext or '<none>'}")

    if not audio_bytes:
        raise TranscriptionError("Audio payload must not be empty")
    if len(audio_bytes) > max_bytes:
        raise TranscriptionError(
            f"Audio payload exceeds maximum allowed size ({max_bytes} bytes)"
        )

    if not _has_plausible_audio_signature(ext, audio_bytes):
        raise TranscriptionError(f"Audio content does not match expected {ext} format")

    return safe_name


def _is_retryable_groq_error(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            groq.RateLimitError,
            groq.APIConnectionError,
            groq.APITimeoutError,
            groq.InternalServerError,
        ),
    )


def _extract_attr_or_key(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class GroqWhisperTranscriber:
    """Speech-to-text adapter backed by Groq Whisper API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "whisper-large-v3-turbo",
        timeout_sec: float = 30.0,
        max_retries: int = 2,
        max_audio_bytes: int = _DEFAULT_MAX_AUDIO_BYTES,
        client: groq.AsyncGroq | Any | None = None,
    ) -> None:
        if client is None:
            if not api_key:
                raise TranscriptionError("GROQ_API_KEY is required for GroqWhisperTranscriber")
            self._client = groq.AsyncGroq(api_key=api_key, timeout=timeout_sec)
            self._owns_client = True
        else:
            self._client = client
            self._owns_client = False

        self.model = model
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.max_audio_bytes = max_audio_bytes

    async def aclose(self) -> None:
        if self._owns_client and hasattr(self._client, "close"):
            await self._client.close()

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        filename: str,
        conversation_id: str,
        language: str | None = None,
    ) -> Transcript:
        safe_name = validate_audio_input(
            filename, audio_bytes, max_bytes=self.max_audio_bytes
        )

        last_exc: Exception | None = None
        response: Any = None
        for attempt in range(self.max_retries + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": self.model,
                    "file": (safe_name, audio_bytes),
                    "response_format": "verbose_json",
                    "timestamp_granularities": ["segment"],
                    "temperature": 0.0,
                    "timeout": self.timeout_sec,
                }
                if language:
                    kwargs["language"] = language
                response = await self._client.audio.transcriptions.create(**kwargs)
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self.max_retries and _is_retryable_groq_error(exc):
                    await asyncio.sleep(0.5 * (2**attempt))
                    continue
                raise TranscriptionError(
                    f"Groq transcription failed ({type(exc).__name__})"
                ) from exc

        if response is None:
            raise TranscriptionError(
                f"Groq transcription failed ({type(last_exc).__name__ if last_exc else 'unknown'})"
            )

        raw_text = str(_extract_attr_or_key(response, "text", "") or "").strip()
        raw_segments = _extract_attr_or_key(response, "segments", None) or []

        turns: list[dict[str, Any]] = []
        for idx, segment in enumerate(raw_segments):
            seg_text = str(_extract_attr_or_key(segment, "text", "") or "").strip()
            if not seg_text:
                continue
            turns.append(
                {
                    "turn_index": idx,
                    "speaker": "unknown",
                    "text": seg_text,
                    "start_sec": _extract_attr_or_key(segment, "start", None),
                    "end_sec": _extract_attr_or_key(segment, "end", None),
                }
            )

        return build_transcript(
            conversation_id,
            raw_text=raw_text,
            turns=turns if turns else None,
            source_type="audio",
            metadata={
                "stt_backend": "groq_whisper",
                "stt_model": self.model,
                "filename": safe_name,
                "audio_bytes": len(audio_bytes),
            },
        )
