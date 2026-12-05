"""Runtime configuration loading for Audivex."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field


class AudivexSettings(BaseModel):
    """Typed runtime settings loaded from environment variables."""

    groq_api_key: str | None = Field(default=None, repr=False)
    groq_stt_model: str = "whisper-large-v3-turbo"
    groq_llm_model: str = "openai/gpt-oss-20b"
    request_timeout_sec: float = Field(default=30.0, gt=0.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_concurrency: int = Field(default=8, ge=1, le=64)
    max_audio_bytes: int = Field(default=25 * 1024 * 1024, gt=0)
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    database_url: str | None = Field(default=None, repr=False)


def _get_env_str(name: str, default: str | None = None) -> str | None:
    raw = os.getenv(name)
    if raw is None:
        return default
    cleaned = raw.strip()
    return cleaned if cleaned else default


def _get_env_int(name: str, default: int) -> int:
    raw = _get_env_str(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer") from exc


def _get_env_float(name: str, default: float) -> float:
    raw = _get_env_str(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a number") from exc


def load_settings(
    *,
    env_file: str | Path | None = None,
    load_env_file: bool = True,
) -> AudivexSettings:
    """Load Audivex settings from environment variables and optional .env file."""
    if load_env_file:
        load_dotenv(dotenv_path=env_file, override=False)

    return AudivexSettings(
        groq_api_key=_get_env_str("GROQ_API_KEY"),
        groq_stt_model=_get_env_str("GROQ_STT_MODEL", "whisper-large-v3-turbo")
        or "whisper-large-v3-turbo",
        groq_llm_model=_get_env_str("GROQ_LLM_MODEL", "openai/gpt-oss-20b")
        or "openai/gpt-oss-20b",
        request_timeout_sec=_get_env_float("AUDIVEX_REQUEST_TIMEOUT_SEC", 30.0),
        max_retries=_get_env_int("AUDIVEX_MAX_RETRIES", 2),
        max_concurrency=_get_env_int("AUDIVEX_MAX_CONCURRENCY", 8),
        max_audio_bytes=_get_env_int("AUDIVEX_MAX_AUDIO_BYTES", 25 * 1024 * 1024),
        app_host=_get_env_str("APP_HOST", "127.0.0.1") or "127.0.0.1",
        app_port=_get_env_int("APP_PORT", 8000),
        database_url=_get_env_str("DATABASE_URL"),
    )
