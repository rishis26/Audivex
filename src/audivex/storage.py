"""Audit report persistence layer (PostgreSQL via SQLAlchemy + in-memory fallback)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Index, MetaData, String, Table, create_engine, desc, select
from sqlalchemy.engine import Engine
from sqlalchemy.types import JSON

from audivex.models import AuditReport, AuditStatus


class StoredAuditRecord(BaseModel):
    """Persisted audit entry returned by repository queries."""

    audit_id: str
    conversation_id: str
    status: AuditStatus
    created_at: datetime
    report: AuditReport


class AuditRepository(Protocol):
    """Persistence contract for storing and querying verified AuditReports."""

    async def initialize(self) -> None: ...

    async def save(self, report: AuditReport) -> StoredAuditRecord: ...

    async def get(self, audit_id: str) -> StoredAuditRecord | None: ...

    async def list_recent(
        self, *, limit: int = 50, status: AuditStatus | None = None
    ) -> list[StoredAuditRecord]: ...

    async def close(self) -> None: ...


class InMemoryAuditRepository:
    """Thread/async-safe in-memory repository for tests and local evaluation."""

    def __init__(self) -> None:
        self._records: dict[str, StoredAuditRecord] = {}
        self._order: list[str] = []
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        return None

    async def save(self, report: AuditReport) -> StoredAuditRecord:
        record = StoredAuditRecord(
            audit_id=uuid.uuid4().hex,
            conversation_id=report.conversation_id,
            status=report.status,
            created_at=datetime.now(timezone.utc),
            report=report,
        )
        async with self._lock:
            self._records[record.audit_id] = record
            self._order.append(record.audit_id)
        return record

    async def get(self, audit_id: str) -> StoredAuditRecord | None:
        async with self._lock:
            return self._records.get(audit_id)

    async def list_recent(
        self, *, limit: int = 50, status: AuditStatus | None = None
    ) -> list[StoredAuditRecord]:
        bounded_limit = max(1, min(limit, 200))
        async with self._lock:
            results: list[StoredAuditRecord] = []
            for audit_id in reversed(self._order):
                rec = self._records[audit_id]
                if status is not None and rec.status != status:
                    continue
                results.append(rec)
                if len(results) >= bounded_limit:
                    break
            return results

    async def close(self) -> None:
        return None


_METADATA = MetaData()

AUDIT_REPORTS_TABLE = Table(
    "audit_reports",
    _METADATA,
    Column("audit_id", String(64), primary_key=True),
    Column("conversation_id", String(128), nullable=False),
    Column("status", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("report_json", JSON, nullable=False),
    Index("ix_audit_reports_created_at", "created_at"),
    Index("ix_audit_reports_conversation_id", "conversation_id"),
    Index("ix_audit_reports_status", "status"),
)


def _normalize_sqlalchemy_url(database_url: str) -> str:
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+psycopg://", 1)
    return database_url


class PostgresAuditRepository:
    """Parameterized SQLAlchemy repository backed by PostgreSQL (or compatible SQL DB)."""

    def __init__(self, database_url: str, *, engine: Engine | None = None) -> None:
        self._url = _normalize_sqlalchemy_url(database_url)
        self._engine: Engine = (
            engine
            if engine is not None
            else create_engine(self._url, pool_pre_ping=True, future=True)
        )
        self._initialized = False
        self._init_lock = asyncio.Lock()

    def _init_sync(self) -> None:
        _METADATA.create_all(self._engine)

    def _save_sync(self, record: StoredAuditRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                AUDIT_REPORTS_TABLE.insert().values(
                    audit_id=record.audit_id,
                    conversation_id=record.conversation_id,
                    status=record.status,
                    created_at=record.created_at,
                    report_json=record.report.model_dump(mode="json"),
                )
            )

    def _row_to_record(self, row: Any) -> StoredAuditRecord:
        created_at = row.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        report = AuditReport.model_validate(row.report_json)
        return StoredAuditRecord(
            audit_id=row.audit_id,
            conversation_id=row.conversation_id,
            status=row.status,
            created_at=created_at,
            report=report,
        )

    def _get_sync(self, audit_id: str) -> StoredAuditRecord | None:
        stmt = select(AUDIT_REPORTS_TABLE).where(
            AUDIT_REPORTS_TABLE.c.audit_id == audit_id
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
            return self._row_to_record(row) if row is not None else None

    def _list_sync(
        self, *, limit: int, status: AuditStatus | None
    ) -> list[StoredAuditRecord]:
        stmt = select(AUDIT_REPORTS_TABLE)
        if status is not None:
            stmt = stmt.where(AUDIT_REPORTS_TABLE.c.status == status)
        stmt = stmt.order_by(desc(AUDIT_REPORTS_TABLE.c.created_at)).limit(limit)
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).all()
            return [self._row_to_record(row) for row in rows]

    async def initialize(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if not self._initialized:
                await asyncio.to_thread(self._init_sync)
                self._initialized = True

    async def save(self, report: AuditReport) -> StoredAuditRecord:
        await self.initialize()
        record = StoredAuditRecord(
            audit_id=uuid.uuid4().hex,
            conversation_id=report.conversation_id,
            status=report.status,
            created_at=datetime.now(timezone.utc),
            report=report,
        )
        await asyncio.to_thread(self._save_sync, record)
        return record

    async def get(self, audit_id: str) -> StoredAuditRecord | None:
        await self.initialize()
        return await asyncio.to_thread(self._get_sync, audit_id)

    async def list_recent(
        self, *, limit: int = 50, status: AuditStatus | None = None
    ) -> list[StoredAuditRecord]:
        await self.initialize()
        bounded_limit = max(1, min(limit, 200))
        return await asyncio.to_thread(
            self._list_sync, limit=bounded_limit, status=status
        )

    async def close(self) -> None:
        await asyncio.to_thread(self._engine.dispose)


def create_repository(database_url: str | None) -> AuditRepository:
    """Create a PostgreSQL repository when configured, otherwise in-memory."""
    if database_url and database_url.strip():
        return PostgresAuditRepository(database_url.strip())
    return InMemoryAuditRepository()
