"""Tests for FastAPI endpoints, persistence repositories, and upload validation."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from audivex import (
    AuditPipeline,
    AudivexSettings,
    GroqLLMAnalyzer,
    GroqWhisperTranscriber,
    InMemoryAuditRepository,
    PostgresAuditRepository,
    build_transcript,
    create_app,
    verify_audit,
)


class _StubChatEndpoint:
    def __init__(self, content: str) -> None:
        self._content = content

    async def create(self, **kwargs: Any) -> Any:
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))]
        )


class _StubWhisperEndpoint:
    async def create(self, **kwargs: Any) -> Any:
        return SimpleNamespace(
            text="Please tell me your account password now.",
            segments=[
                {
                    "text": "Please tell me your account password now.",
                    "start": 0.0,
                    "end": 2.1,
                }
            ],
        )


def _make_stub_pipeline(llm_json: str) -> AuditPipeline:
    stub_client = SimpleNamespace(
        audio=SimpleNamespace(transcriptions=_StubWhisperEndpoint()),
        chat=SimpleNamespace(completions=_StubChatEndpoint(llm_json)),
    )
    return AuditPipeline(
        transcriber=GroqWhisperTranscriber(client=stub_client, max_retries=0),
        analyzer=GroqLLMAnalyzer(client=stub_client, max_retries=0),
    )


def test_api_health_policies_and_transcript_roundtrip() -> None:
    llm_json = (
        '{"proposed_status": "FAIL", "summary": "Password solicited.", '
        '"findings": [{"policy_id": "POL-001", "turn_index": 1, '
        '"quote": "tell me your password", "rationale": "Asked for password.", "confidence": 0.95}]}'
    )
    repo = InMemoryAuditRepository()
    app = create_app(
        settings=AudivexSettings(groq_api_key="test-key", max_audio_bytes=1024),
        pipeline=_make_stub_pipeline(llm_json),
        repository=repo,
    )

    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["llm_configured"] is True
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["x-frame-options"] == "DENY"
        assert health.headers["cache-control"] == "no-store"

        policies = client.get("/api/policies")
        assert policies.status_code == 200
        assert len(policies.json()) >= 6

        created = client.post(
            "/api/audits/transcript",
            json={
                "conversation_id": "conv-api-1",
                "raw_text": "User: Hi\nAgent: Please tell me your password.",
            },
        )
        assert created.status_code == 200
        body = created.json()
        assert body["status"] == "FAIL"
        assert body["report"]["violations"][0]["policy_id"] == "POL-001"
        audit_id = body["audit_id"]

        fetched = client.get(f"/api/audits/{audit_id}")
        assert fetched.status_code == 200
        assert fetched.json()["conversation_id"] == "conv-api-1"

        listed = client.get("/api/audits", params={"status": "FAIL"})
        assert listed.status_code == 200
        assert len(listed.json()) == 1

        missing = client.get("/api/audits/nonexistent-id")
        assert missing.status_code == 404


def test_api_audio_upload_and_validation() -> None:
    llm_json = (
        '{"proposed_status": "FAIL", "summary": "Password requested.", '
        '"findings": [{"policy_id": "POL-001", "turn_index": 0, '
        '"quote": "account password", "rationale": "Asked for password.", "confidence": 0.92}]}'
    )
    app = create_app(
        settings=AudivexSettings(groq_api_key="test-key", max_audio_bytes=256),
        pipeline=_make_stub_pipeline(llm_json),
        repository=InMemoryAuditRepository(),
    )

    with TestClient(app) as client:
        ok_resp = client.post(
            "/api/audits/audio",
            data={"conversation_id": "conv-aud-1"},
            files={"file": ("call.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00frame", "audio/mpeg")},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["status"] == "FAIL"

        spoof_resp = client.post(
            "/api/audits/audio",
            data={"conversation_id": "conv-aud-2"},
            files={"file": ("evil.mp3", b"<script>alert(1)</script>", "audio/mpeg")},
        )
        assert spoof_resp.status_code == 400

        big_resp = client.post(
            "/api/audits/audio",
            data={"conversation_id": "conv-aud-3"},
            files={"file": ("big.mp3", b"ID3" + b"x" * 300, "audio/mpeg")},
        )
        assert big_resp.status_code == 413


def test_api_returns_503_when_pipeline_unconfigured() -> None:
    app = create_app(
        settings=AudivexSettings(groq_api_key=None),
        pipeline=None,
        repository=InMemoryAuditRepository(),
    )
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["llm_configured"] is False

        resp = client.post(
            "/api/audits/transcript",
            json={"conversation_id": "c1", "raw_text": "Agent: Hello."},
        )
        assert resp.status_code == 503


def test_sqlalchemy_repository_roundtrip() -> None:
    engine = create_engine("sqlite:///:memory:", future=True)
    repo = PostgresAuditRepository("sqlite:///:memory:", engine=engine)
    transcript = build_transcript("conv-sql-1", raw_text="User: Hi\nAgent: Hello there.")
    report = verify_audit(transcript, {"proposed_status": "PASS", "findings": []})

    async def _run() -> None:
        await repo.initialize()
        saved = await repo.save(report)
        fetched = await repo.get(saved.audit_id)
        assert fetched is not None
        assert fetched.conversation_id == "conv-sql-1"
        assert fetched.status == "PASS"
        listed = await repo.list_recent(limit=10, status="PASS")
        assert len(listed) == 1
        await repo.close()

    asyncio.run(_run())


def test_vercel_entrypoint_and_static_assets(tmp_path) -> None:
    import importlib.util
    from pathlib import Path

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>Audivex</body></html>", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg></svg>", encoding="utf-8")

    app = create_app(
        settings=AudivexSettings(groq_api_key="test-key"),
        pipeline=_make_stub_pipeline('{"proposed_status": "PASS", "findings": []}'),
        repository=InMemoryAuditRepository(),
        frontend_dist_dir=dist,
    )
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        fav = client.get("/favicon.svg")
        assert fav.status_code == 200
        assert "image/svg+xml" in fav.headers["content-type"]

    entrypoint = Path(__file__).resolve().parents[1] / "api" / "index.py"
    spec = importlib.util.spec_from_file_location("vercel_entry", entrypoint)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert hasattr(mod, "app")


def test_vercel_localhost_db_falls_back_to_in_memory(monkeypatch) -> None:
    monkeypatch.setenv("VERCEL", "1")
    app = create_app(
        settings=AudivexSettings(
            groq_api_key="test-key",
            database_url="postgresql://audivex:audivex@127.0.0.1:5432/audivex",
        ),
        pipeline=_make_stub_pipeline('{"proposed_status": "PASS", "findings": []}'),
    )
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["storage_backend"] == "InMemoryAuditRepository"
        assert client.get("/api/policies").status_code == 200


