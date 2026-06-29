"""用量服务：usage_events 表，按供应商×模型×时间聚合。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List, Optional

from ..db import get_db
from ..schemas.usage import (
    UsageByModel,
    UsageByProvider,
    UsageEvent,
    UsageSeriesPoint,
    UsageSummary,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class UsageService:
    def __init__(self) -> None:
        self.db = get_db()
        self._init()

    def _init(self) -> None:
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS usage_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                user_key TEXT NOT NULL DEFAULT 'default',
                session_id TEXT,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                agent_name TEXT DEFAULT '',
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                latency_ms REAL DEFAULT 0,
                source TEXT DEFAULT 'chat'
            )
            """
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_usage_user_ts ON usage_events (user_key, ts)"
        )

    def record(
        self,
        *,
        user_key: str,
        provider: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        session_id: Optional[str] = None,
        agent_name: str = "",
        latency_ms: float = 0.0,
        source: str = "chat",
    ) -> None:
        self.db.execute(
            """
            INSERT INTO usage_events
            (ts, user_key, session_id, provider, model, agent_name,
             input_tokens, output_tokens, total_tokens, latency_ms, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _now(),
                user_key,
                session_id,
                provider,
                model,
                agent_name,
                input_tokens,
                output_tokens,
                total_tokens or (input_tokens + output_tokens),
                latency_ms,
                source,
            ),
        )

    def list_events(
        self, user_key: str, limit: int = 100, offset: int = 0
    ) -> tuple[List[UsageEvent], int]:
        total_row = self.db.query_one(
            "SELECT COUNT(*) AS c FROM usage_events WHERE user_key = ?", (user_key,)
        )
        total = total_row["c"] if total_row else 0
        rows = self.db.query(
            "SELECT * FROM usage_events WHERE user_key = ? ORDER BY id DESC LIMIT ? OFFSET ?",
            (user_key, limit, offset),
        )
        events = [
            UsageEvent(
                id=r["id"],
                ts=r["ts"],
                userKey=r["user_key"],
                sessionId=r["session_id"],
                provider=r["provider"],
                model=r["model"],
                agentName=r["agent_name"] or "",
                inputTokens=r["input_tokens"],
                outputTokens=r["output_tokens"],
                totalTokens=r["total_tokens"],
                latencyMs=r["latency_ms"] or 0.0,
                source=r["source"] or "chat",
            )
            for r in rows
        ]
        return events, total

    def summary(
        self,
        user_key: str,
        days: int = 30,
        pricing_lookup=None,
    ) -> UsageSummary:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        start_iso, end_iso = start.isoformat(), end.isoformat()

        rows = self.db.query(
            """
            SELECT provider, model,
                   COUNT(*) AS calls,
                   SUM(input_tokens) AS in_t,
                   SUM(output_tokens) AS out_t,
                   SUM(total_tokens) AS tot_t
            FROM usage_events
            WHERE user_key = ? AND ts >= ?
            GROUP BY provider, model
            ORDER BY tot_t DESC
            """,
            (user_key, start_iso),
        )

        providers: dict[str, UsageByProvider] = {}
        total_calls = total_in = total_out = total_tok = 0
        total_cost = 0.0
        for r in rows:
            provider, model = r["provider"], r["model"]
            in_t, out_t = r["in_t"] or 0, r["out_t"] or 0
            tot_t, calls = r["tot_t"] or 0, r["calls"] or 0
            cost = 0.0
            if pricing_lookup:
                pricing = pricing_lookup(provider, model)
                if pricing:
                    cost = (in_t / 1_000_000) * pricing.input + (
                        out_t / 1_000_000
                    ) * pricing.output
            bp = providers.setdefault(
                provider, UsageByProvider(provider=provider)
            )
            bp.calls += calls
            bp.inputTokens += in_t
            bp.outputTokens += out_t
            bp.totalTokens += tot_t
            bp.cost += cost
            bp.models.append(
                UsageByModel(
                    provider=provider,
                    model=model,
                    calls=calls,
                    inputTokens=in_t,
                    outputTokens=out_t,
                    totalTokens=tot_t,
                    cost=cost,
                )
            )
            total_calls += calls
            total_in += in_t
            total_out += out_t
            total_tok += tot_t
            total_cost += cost

        # 日序列（按天聚合）
        series_rows = self.db.query(
            """
            SELECT substr(ts, 1, 10) AS d, provider, model,
                   SUM(input_tokens) AS in_t, SUM(output_tokens) AS out_t,
                   SUM(total_tokens) AS tot_t, COUNT(*) AS calls
            FROM usage_events
            WHERE user_key = ? AND ts >= ?
            GROUP BY d, provider, model
            ORDER BY d ASC
            """,
            (user_key, start_iso),
        )
        series = [
            UsageSeriesPoint(
                date=r["d"],
                provider=r["provider"],
                model=r["model"],
                inputTokens=r["in_t"] or 0,
                outputTokens=r["out_t"] or 0,
                totalTokens=r["tot_t"] or 0,
                calls=r["calls"] or 0,
            )
            for r in series_rows
        ]

        return UsageSummary(
            rangeStart=start_iso,
            rangeEnd=end_iso,
            totalCalls=total_calls,
            totalInputTokens=total_in,
            totalOutputTokens=total_out,
            totalTokens=total_tok,
            totalCost=round(total_cost, 4),
            byProvider=list(providers.values()),
            series=series,
        )


_usage_service: UsageService | None = None


def get_usage_service() -> UsageService:
    global _usage_service
    if _usage_service is None:
        _usage_service = UsageService()
    return _usage_service
