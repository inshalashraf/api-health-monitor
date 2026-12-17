"""Authenticated REST API for the API Health Monitor."""
from __future__ import annotations

import hmac
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from .monitor import check_endpoint


class TargetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=8, max_length=2048)
    expected_status: int = Field(default=200, ge=100, le=599)
    max_response_time_ms: float | None = Field(default=None, gt=0)


def _connect(path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _initialize(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(_connect(path)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS targets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                expected_status INTEGER NOT NULL DEFAULT 200,
                max_response_time_ms REAL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
                checked_at TEXT NOT NULL,
                status_code INTEGER,
                response_time_ms REAL,
                healthy INTEGER NOT NULL,
                error TEXT,
                attempts INTEGER NOT NULL,
                total_duration_ms REAL
            );
            CREATE INDEX IF NOT EXISTS idx_checks_target_checked
                ON checks(target_id, checked_at DESC);
        """)
        db.commit()


def create_app(*, database_path: str | None = None, api_key: str | None = None) -> FastAPI:
    db_path = database_path or os.getenv("API_HEALTH_DB", "data/api-health.db")
    configured_key = api_key if api_key is not None else os.getenv("API_KEY")
    _initialize(db_path)
    application = FastAPI(
        title="API Health Monitor",
        version="2.0.0",
        description="Authenticated endpoint monitoring, persistent check history, and uptime summaries.",
    )

    def require_api_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
        if not configured_key:
            raise HTTPException(status_code=503, detail="API_KEY is not configured")
        if x_api_key is None or not hmac.compare_digest(x_api_key, configured_key):
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    Auth = Annotated[None, Depends(require_api_key)]

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "api-health-monitor"}

    @application.post("/api/v1/targets", status_code=status.HTTP_201_CREATED, tags=["targets"])
    def create_target(payload: TargetCreate, _: Auth) -> dict[str, Any]:
        from .monitor import _valid_http_url
        if not _valid_http_url(payload.url):
            raise HTTPException(status_code=422, detail="url must be an absolute HTTP(S) URL")
        created_at = datetime.now(timezone.utc).isoformat()
        with closing(_connect(db_path)) as db:
            cursor = db.execute(
                "INSERT INTO targets(name,url,expected_status,max_response_time_ms,created_at) VALUES(?,?,?,?,?)",
                (payload.name.strip(), payload.url, payload.expected_status, payload.max_response_time_ms, created_at),
            )
            db.commit()
            return dict(db.execute("SELECT * FROM targets WHERE id=?", (cursor.lastrowid,)).fetchone())

    @application.get("/api/v1/targets", tags=["targets"])
    def list_targets(_: Auth) -> list[dict[str, Any]]:
        with closing(_connect(db_path)) as db:
            return [dict(row) for row in db.execute("SELECT * FROM targets ORDER BY id").fetchall()]

    @application.delete("/api/v1/targets/{target_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["targets"])
    def delete_target(target_id: int, _: Auth) -> Response:
        with closing(_connect(db_path)) as db:
            cursor = db.execute("DELETE FROM targets WHERE id=?", (target_id,))
            db.commit()
            if cursor.rowcount == 0:
                raise HTTPException(status_code=404, detail="Target not found")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @application.post("/api/v1/targets/{target_id}/check", tags=["checks"])
    def check_target(target_id: int, _: Auth) -> dict[str, Any]:
        with closing(_connect(db_path)) as db:
            target = db.execute("SELECT * FROM targets WHERE id=?", (target_id,)).fetchone()
            if target is None:
                raise HTTPException(status_code=404, detail="Target not found")
        result = check_endpoint(
            {"name": target["name"], "url": target["url"],
             "expected_status": target["expected_status"],
             "max_response_time_ms": target["max_response_time_ms"]},
            expected_status=target["expected_status"],
        )
        payload = result.to_dict()
        with closing(_connect(db_path)) as db:
            cursor = db.execute(
                """INSERT INTO checks(target_id,checked_at,status_code,response_time_ms,
                   healthy,error,attempts,total_duration_ms) VALUES(?,?,?,?,?,?,?,?)""",
                (target_id, result.checked_at, result.status_code, result.response_time_ms,
                 int(result.healthy), result.error, result.attempts, result.total_duration_ms),
            )
            db.commit()
            payload["id"] = cursor.lastrowid
            payload["target_id"] = target_id
        return payload

    @application.get("/api/v1/history", tags=["checks"])
    def history(
        _: Auth,
        target_id: int | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        query = "SELECT c.*, t.name, t.url FROM checks c JOIN targets t ON t.id=c.target_id"
        params: list[Any] = []
        if target_id is not None:
            query += " WHERE c.target_id=?"
            params.append(target_id)
        query += " ORDER BY c.id DESC LIMIT ?"
        params.append(limit)
        with closing(_connect(db_path)) as db:
            return [dict(row) for row in db.execute(query, params).fetchall()]

    @application.get("/api/v1/summary", tags=["checks"])
    def summary(_: Auth) -> list[dict[str, Any]]:
        with closing(_connect(db_path)) as db:
            rows = db.execute("""
                SELECT t.id AS target_id,t.name,t.url,COUNT(c.id) AS checks,
                COALESCE(SUM(c.healthy),0) AS healthy,
                COUNT(c.id)-COALESCE(SUM(c.healthy),0) AS unhealthy,
                CASE WHEN COUNT(c.id)=0 THEN NULL
                     ELSE ROUND(100.0*SUM(c.healthy)/COUNT(c.id),2) END AS uptime_percentage,
                ROUND(AVG(c.response_time_ms),2) AS average_response_time_ms
                FROM targets t LEFT JOIN checks c ON c.target_id=t.id
                GROUP BY t.id ORDER BY t.id
            """).fetchall()
            return [dict(row) for row in rows]

    return application


app = create_app()
