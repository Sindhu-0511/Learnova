import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy.orm import Session

from app.ai.context import ExecutionContext
from app.ai.llm_client import active_llm_provider_info
from app.ai.search_provider import get_search_provider
from app.config import settings
from app.database import SessionLocal
from app.models import AgentRunEvent

logger = logging.getLogger(__name__)

# All 9 logical agent roles in the clean-room PrepFlow-inspired SmartLearn architecture
AGENT_ROLES: tuple[str, ...] = (
    "supervisor_agent",
    "student_context_agent",
    "research_agent",
    "syllabus_analysis_agent",
    "paper_extraction_agent",
    "question_validation_agent",
    "test_generator_agent",
    "evaluation_agent",
    "qa_audit_agent",
)


@dataclass
class AgentEventRecord:
    agent_name: str
    status: str  # ok | warning | error | skipped | timeout
    duration_ms: int = 0
    source_domain: Optional[str] = None
    error_kind: Optional[str] = None
    message: str = ""
    metadata_json: dict = field(default_factory=dict)


@dataclass
class SupervisorBudget:
    max_rounds: int
    max_delegations: int
    max_runs_per_agent: int = 2
    overall_timeout_s: float = 90.0
    current_round: int = 0
    in_flight: int = 0
    completed: int = 0
    runs_by_agent: dict[str, int] = field(default_factory=dict)

    def try_advance_round(self) -> tuple[bool, str]:
        """Enforce max_rounds bound synchronously."""
        if self.current_round >= self.max_rounds:
            return False, f"round_budget_exhausted ({self.current_round}>={self.max_rounds})"
        self.current_round += 1
        return True, "ok"

    def try_reserve_slot(self, agent_name: str) -> tuple[bool, str]:
        """
        Synchronously reserve a delegation slot BEFORE any `await` so concurrent
        coroutines cannot exceed max_delegations or max_runs_per_agent.
        """
        if self.in_flight + self.completed >= self.max_delegations:
            return False, f"delegation_budget_exhausted ({self.in_flight}+{self.completed}>={self.max_delegations})"
        prior_runs = self.runs_by_agent.get(agent_name, 0)
        if prior_runs >= self.max_runs_per_agent:
            return False, f"agent_run_limit_reached ({agent_name}: {prior_runs}>={self.max_runs_per_agent})"
        self.in_flight += 1
        self.runs_by_agent[agent_name] = prior_runs + 1
        return True, "ok"

    def release_slot(self) -> None:
        if self.in_flight > 0:
            self.in_flight -= 1
        self.completed += 1


AgentTaskFn = Callable[[ExecutionContext, Session], Awaitable[dict[str, Any]]]


class Supervisor:
    """
    Flat single-hop multi-agent Supervisor:
    - Registers all 9 SmartLearn logical agent roles.
    - Enforces bounded rounds, synchronous delegation slot reservation, per-agent run caps,
      and overall timeout.
    - Gives EVERY concurrent delegation its own fresh SessionLocal() (never shares one Session).
    - Logs PII-free structured events and persists them in ONE SQLAlchemy transaction via finalize().
    """

    def __init__(
        self,
        *,
        max_rounds: Optional[int] = None,
        max_delegations: Optional[int] = None,
        max_runs_per_agent: int = 2,
        overall_timeout_s: Optional[float] = None,
        session_factory: Callable[[], Session] = SessionLocal,
    ):
        self.budget = SupervisorBudget(
            max_rounds=max_rounds if max_rounds is not None else settings.AI_MAX_ROUNDS,
            max_delegations=max_delegations if max_delegations is not None else settings.AI_MAX_DELEGATIONS,
            max_runs_per_agent=max_runs_per_agent,
            overall_timeout_s=overall_timeout_s if overall_timeout_s is not None else settings.AI_OVERALL_TIMEOUT_S,
        )
        self._session_factory = session_factory
        self._events: list[AgentEventRecord] = []
        self._outputs: dict[str, Any] = {}
        self.registered_roles: tuple[str, ...] = AGENT_ROLES

    def record_event(
        self,
        agent_name: str,
        status: str,
        *,
        duration_ms: int = 0,
        source_domain: Optional[str] = None,
        error_kind: Optional[str] = None,
        message: str = "",
        metadata_json: Optional[dict] = None,
    ) -> None:
        if agent_name not in AGENT_ROLES:
            raise ValueError(f"Unregistered agent role: {agent_name}")
        evt = AgentEventRecord(
            agent_name=agent_name,
            status=status,
            duration_ms=max(0, int(duration_ms)),
            source_domain=(source_domain or None),
            error_kind=(error_kind or None),
            message=(message or "")[:500],
            metadata_json=dict(metadata_json or {}),
        )
        self._events.append(evt)
        # PII-free structured log line
        logger.info(
            "agent_event role=%s status=%s ms=%d domain=%s err=%s msg=%s",
            evt.agent_name,
            evt.status,
            evt.duration_ms,
            evt.source_domain or "-",
            evt.error_kind or "-",
            evt.message[:160],
        )

    async def delegate(
        self,
        agent_name: str,
        ctx: ExecutionContext,
        fn: AgentTaskFn,
        *,
        source_domain: Optional[str] = None,
        per_task_timeout_s: Optional[float] = None,
    ) -> dict[str, Any]:
        """Synchronously reserve a slot, run agent task with its OWN DB session, and record trace event."""
        if agent_name not in AGENT_ROLES:
            raise ValueError(f"Unknown agent role: {agent_name}")

        allowed, reason = self.budget.try_reserve_slot(agent_name)
        if not allowed:
            self.record_event(
                agent_name,
                "skipped",
                source_domain=source_domain,
                error_kind="budget_limit",
                message=reason,
            )
            return {"ok": False, "skipped": True, "error_kind": "budget_limit", "message": reason}

        t0 = time.monotonic()
        db = self._session_factory()
        timeout_s = per_task_timeout_s or self.budget.overall_timeout_s
        try:
            res = await asyncio.wait_for(fn(ctx, db), timeout=timeout_s)
            dur = int((time.monotonic() - t0) * 1000)
            status = res.get("status", "ok") if isinstance(res, dict) else "ok"
            err_kind = res.get("error_kind") if isinstance(res, dict) else None
            msg = str(res.get("message") or "") if isinstance(res, dict) else ""
            dom = (res.get("source_domain") if isinstance(res, dict) else None) or source_domain
            meta = res.get("metadata") if isinstance(res, dict) and isinstance(res.get("metadata"), dict) else {}
            self.record_event(
                agent_name,
                status,
                duration_ms=dur,
                source_domain=dom,
                error_kind=err_kind,
                message=msg,
                metadata_json=meta,
            )
            self._outputs[agent_name] = res
            return res if isinstance(res, dict) else {"ok": True, "result": res}
        except asyncio.TimeoutError:
            dur = int((time.monotonic() - t0) * 1000)
            self.record_event(
                agent_name,
                "timeout",
                duration_ms=dur,
                source_domain=source_domain,
                error_kind="timeout",
                message=f"Timed out after {timeout_s}s",
            )
            return {"ok": False, "status": "timeout", "error_kind": "timeout", "message": f"Timed out after {timeout_s}s"}
        except Exception as exc:
            dur = int((time.monotonic() - t0) * 1000)
            self.record_event(
                agent_name,
                "error",
                duration_ms=dur,
                source_domain=source_domain,
                error_kind=type(exc).__name__,
                message=str(exc)[:300],
            )
            return {"ok": False, "status": "error", "error_kind": type(exc).__name__, "message": str(exc)[:300]}
        finally:
            self.budget.release_slot()
            db.close()

    async def run_two_phase(
        self,
        ctx: ExecutionContext,
        *,
        analytics_tasks: list[tuple[str, AgentTaskFn]],
        builder_tasks: list[tuple[str, AgentTaskFn]],
    ) -> dict[str, Any]:
        """
        Execute phase 1 (analytics/research) concurrently, then phase 2 (builders/validators)
        sequentially or concurrently, under the overall supervisor timeout.
        """
        start_t = time.monotonic()
        self.record_event(
            "supervisor_agent",
            "ok",
            message=f"Started two-phase run ({len(analytics_tasks)} analytics, {len(builder_tasks)} builders)",
            metadata_json=ctx.redacted_dict(),
        )
        phase1_results: dict[str, Any] = {}
        phase2_results: dict[str, Any] = {}

        if analytics_tasks:
            allowed_r, r_reason = self.budget.try_advance_round()
            if not allowed_r:
                self.record_event("supervisor_agent", "skipped", error_kind="budget_limit", message=r_reason)
                return {"phase1": phase1_results, "phase2": phase2_results}
            coros = [
                self.delegate(name, ctx, fn, per_task_timeout_s=self.budget.overall_timeout_s)
                for name, fn in analytics_tasks
            ]
            outs = await asyncio.wait_for(asyncio.gather(*coros), timeout=self.budget.overall_timeout_s)
            for (name, _), out in zip(analytics_tasks, outs):
                phase1_results[name] = out

        elapsed = time.monotonic() - start_t
        remaining = max(1.0, self.budget.overall_timeout_s - elapsed)
        for name, fn in builder_tasks:
            allowed_r, r_reason = self.budget.try_advance_round()
            if not allowed_r:
                self.record_event(name, "skipped", error_kind="budget_limit", message=r_reason)
                phase2_results[name] = {"ok": False, "skipped": True, "error_kind": "budget_limit", "message": r_reason}
                continue
            out = await self.delegate(name, ctx, fn, per_task_timeout_s=remaining)
            phase2_results[name] = out
            elapsed = time.monotonic() - start_t
            remaining = max(1.0, self.budget.overall_timeout_s - elapsed)

        return {"phase1": phase1_results, "phase2": phase2_results}

    def finalize(self, ctx: ExecutionContext, *, extra_commit_fn: Optional[Callable[[Session], None]] = None) -> int:
        """
        Persist all accumulated AgentRunEvent rows (and optional caller mutations)
        deterministically in ONE SQLAlchemy transaction.
        """
        db = self._session_factory()
        try:
            if extra_commit_fn is not None:
                extra_commit_fn(db)
            for evt in self._events:
                db.add(
                    AgentRunEvent(
                        job_id=ctx.job_id,
                        request_id=ctx.request_id,
                        agent_name=evt.agent_name,
                        status=evt.status,
                        duration_ms=evt.duration_ms,
                        source_domain=evt.source_domain,
                        error_kind=evt.error_kind,
                        message=evt.message,
                        metadata_json=evt.metadata_json,
                    )
                )
            db.commit()
            return len(self._events)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @property
    def events(self) -> list[AgentEventRecord]:
        return list(self._events)


def get_ai_status_snapshot() -> dict:
    """Safe, secret-free status snapshot for GET /api/ai/status."""
    from app.services.rag_engine import get_ai_quota_status

    search_provider = get_search_provider()
    llm_info = active_llm_provider_info()
    return {
        "architecture": "clean_room_prepflow_inspired_multi_agent",
        "roles": list(AGENT_ROLES),
        "role_count": len(AGENT_ROLES),
        "llm": llm_info,
        "quota": get_ai_quota_status(),
        "web_search": {
            "provider": search_provider.name,
            "enabled": bool(search_provider.enabled),
        },
        "limits": {
            "max_rounds": settings.AI_MAX_ROUNDS,
            "max_delegations": settings.AI_MAX_DELEGATIONS,
            "overall_timeout_s": settings.AI_OVERALL_TIMEOUT_S,
        },
    }
