"""FastAPI HTTP service for Audivex conversation auditing."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator

from audivex.analyzer import GroqLLMAnalyzer
from audivex.config import AudivexSettings, load_settings
from audivex.models import AuditStatus, PolicyRule
from audivex.pipeline import AuditPipeline
from audivex.policies import PolicyRegistry
from audivex.storage import (
    AuditRepository,
    InMemoryAuditRepository,
    StoredAuditRecord,
    create_repository,
)
from audivex.transcriber import GroqWhisperTranscriber, TranscriptionError

_LOGGER = logging.getLogger(__name__)

_ALLOWED_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
]


class TranscriptTurnInput(BaseModel):
    """API input schema for a single structured conversation turn."""

    turn_index: int | None = Field(default=None, ge=0)
    speaker: str | None = Field(default="unknown", max_length=32)
    text: str = Field(max_length=20000)
    start_sec: float | None = Field(default=None, ge=0.0)
    end_sec: float | None = Field(default=None, ge=0.0)


class TranscriptAuditRequest(BaseModel):
    """Request payload for auditing a text or structured conversation transcript."""

    conversation_id: str = Field(min_length=1, max_length=128)
    raw_text: str | None = Field(default=None, max_length=500000)
    turns: list[TranscriptTurnInput] | None = Field(default=None, max_length=2000)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("conversation_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("conversation_id must not be blank")
        return cleaned

    @model_validator(mode="after")
    def require_content(self) -> TranscriptAuditRequest:
        has_raw = bool(self.raw_text and self.raw_text.strip())
        has_turns = bool(self.turns)
        if not has_raw and not has_turns:
            raise ValueError("Either raw_text or turns must be provided")
        return self


class HealthResponse(BaseModel):
    """Service readiness payload without sensitive credentials."""

    status: str
    llm_configured: bool
    stt_model: str
    llm_model: str
    storage_backend: str


def _build_default_pipeline(
    settings: AudivexSettings, registry: PolicyRegistry
) -> AuditPipeline | None:
    if not settings.groq_api_key:
        return None
    transcriber = GroqWhisperTranscriber(
        api_key=settings.groq_api_key,
        model=settings.groq_stt_model,
        timeout_sec=settings.request_timeout_sec,
        max_retries=settings.max_retries,
        max_audio_bytes=settings.max_audio_bytes,
    )
    analyzer = GroqLLMAnalyzer(
        api_key=settings.groq_api_key,
        model=settings.groq_llm_model,
        timeout_sec=settings.request_timeout_sec,
        max_retries=settings.max_retries,
    )
    return AuditPipeline(
        transcriber=transcriber,
        analyzer=analyzer,
        registry=registry,
    )


def _effective_database_url(raw_url: str | None) -> str | None:
    if not raw_url or not raw_url.strip():
        return None
    cleaned = raw_url.strip()
    if os.getenv("VERCEL"):
        parsed = urlparse(cleaned)
        if parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
            _LOGGER.warning(
                "Ignoring localhost DATABASE_URL in Vercel serverless environment; using in-memory store."
            )
            return None
    return cleaned


def create_app(
    *,
    settings: AudivexSettings | None = None,
    pipeline: AuditPipeline | None = None,
    repository: AuditRepository | None = None,
    registry: PolicyRegistry | None = None,
    frontend_dist_dir: Path | None = None,
) -> FastAPI:
    """Create and configure the Audivex FastAPI application."""
    app_settings = settings if settings is not None else load_settings()
    policy_registry = registry if registry is not None else PolicyRegistry()
    owns_pipeline = pipeline is None
    active_pipeline = (
        pipeline
        if pipeline is not None
        else _build_default_pipeline(app_settings, policy_registry)
    )
    effective_db_url = _effective_database_url(app_settings.database_url)
    active_repo: AuditRepository = (
        repository
        if repository is not None
        else create_repository(effective_db_url)
    )
    semaphore = asyncio.Semaphore(app_settings.max_concurrency)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal active_repo
        try:
            await active_repo.initialize()
        except Exception as exc:  # noqa: BLE001
            if repository is not None:
                raise
            _LOGGER.warning(
                "Database initialization failed (%s); falling back to in-memory storage.",
                type(exc).__name__,
            )
            active_repo = InMemoryAuditRepository()
            await active_repo.initialize()
        try:
            yield
        finally:
            await active_repo.close()
            if owns_pipeline and active_pipeline is not None:
                if active_pipeline.transcriber is not None and hasattr(
                    active_pipeline.transcriber, "aclose"
                ):
                    await active_pipeline.transcriber.aclose()
                if hasattr(active_pipeline.analyzer, "aclose"):
                    await active_pipeline.analyzer.aclose()

    app = FastAPI(
        title="Audivex",
        description="AI Conversation Intelligence & Safety Auditing Platform",
        version="0.1.0",
        lifespan=lifespan,
    )

    extra_origins = [
        origin.strip()
        for origin in os.getenv("AUDIVEX_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_ALLOWED_ORIGINS + extra_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api") or request.url.path.startswith("/audits"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def _require_pipeline() -> AuditPipeline:
        if active_pipeline is None:
            raise HTTPException(
                status_code=503,
                detail="Auditing pipeline is not configured (missing GROQ_API_KEY).",
            )
        return active_pipeline

    @app.get("/health", response_model=HealthResponse)
    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        storage_backend = (
            "postgresql"
            if isinstance(active_repo, InMemoryAuditRepository) is False
            and effective_db_url
            and repository is None
            else type(active_repo).__name__
        )
        return HealthResponse(
            status="ok",
            llm_configured=active_pipeline is not None,
            stt_model=app_settings.groq_stt_model,
            llm_model=app_settings.groq_llm_model,
            storage_backend=storage_backend,
        )

    @app.get("/api/policies", response_model=list[PolicyRule])
    async def list_policies() -> list[PolicyRule]:
        return policy_registry.list_enabled()

    @app.post("/api/audits/transcript", response_model=StoredAuditRecord)
    async def audit_transcript_endpoint(
        payload: TranscriptAuditRequest,
    ) -> StoredAuditRecord:
        pipe = _require_pipeline()
        turns_dicts = (
            [turn.model_dump() for turn in payload.turns]
            if payload.turns is not None
            else None
        )
        async with semaphore:
            report = await pipe.audit_transcript(
                payload.conversation_id,
                raw_text=payload.raw_text,
                turns=turns_dicts,
                metadata=payload.metadata,
            )
        return await active_repo.save(report)

    @app.post("/api/audits/audio", response_model=StoredAuditRecord)
    async def audit_audio_endpoint(
        conversation_id: str = Form(..., min_length=1, max_length=128),
        language: str | None = Form(default=None, max_length=16),
        file: UploadFile = File(...),
    ) -> StoredAuditRecord:
        pipe = _require_pipeline()
        cleaned_id = conversation_id.strip()
        if not cleaned_id:
            raise HTTPException(status_code=422, detail="conversation_id must not be blank")

        max_bytes = app_settings.max_audio_bytes
        chunks: list[bytes] = []
        total_bytes = 0
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"Audio upload exceeds maximum allowed size ({max_bytes} bytes).",
                )
            chunks.append(chunk)

        audio_bytes = b"".join(chunks)
        filename = file.filename or "upload.mp3"

        try:
            async with semaphore:
                report = await pipe.audit_audio(
                    cleaned_id,
                    audio_bytes=audio_bytes,
                    filename=filename,
                    language=language.strip() if language else None,
                )
        except TranscriptionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return await active_repo.save(report)

    @app.get("/api/audits", response_model=list[StoredAuditRecord])
    async def list_audits(
        limit: int = Query(default=50, ge=1, le=200),
        status: AuditStatus | None = Query(default=None),
    ) -> list[StoredAuditRecord]:
        return await active_repo.list_recent(limit=limit, status=status)

    @app.get("/api/audits/{audit_id}", response_model=StoredAuditRecord)
    async def get_audit(audit_id: str) -> StoredAuditRecord:
        record = await active_repo.get(audit_id.strip())
        if record is None:
            raise HTTPException(status_code=404, detail="Audit record not found")
        return record

    dist_dir = (
        frontend_dist_dir
        if frontend_dist_dir is not None
        else Path(__file__).resolve().parents[2] / "frontend" / "dist"
    )
    if dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/favicon.svg", include_in_schema=False)
        async def serve_favicon() -> FileResponse:
            favicon_path = dist_dir / "favicon.svg"
            if not favicon_path.is_file():
                raise HTTPException(status_code=404, detail="Not found")
            return FileResponse(favicon_path, media_type="image/svg+xml")

        @app.get("/icons.svg", include_in_schema=False)
        async def serve_icons() -> FileResponse:
            icons_path = dist_dir / "icons.svg"
            if not icons_path.is_file():
                raise HTTPException(status_code=404, detail="Not found")
            return FileResponse(icons_path, media_type="image/svg+xml")

        @app.get("/logo.png", include_in_schema=False)
        async def serve_logo() -> FileResponse:
            logo_path = dist_dir / "logo.png"
            if not logo_path.is_file():
                raise HTTPException(status_code=404, detail="Not found")
            return FileResponse(logo_path, media_type="image/png")

        @app.get("/", include_in_schema=False)
        async def serve_spa_root() -> FileResponse:
            return FileResponse(
                dist_dir / "index.html",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

    return app


app = create_app()
