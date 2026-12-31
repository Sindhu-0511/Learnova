from dataclasses import dataclass
from typing import Optional
import uuid


@dataclass(frozen=True)
class ExecutionContext:
    """
    Immutable caller-scoped execution context passed to the Supervisor and tools.
    Identity/scope fields (student_id, board, standard, medium) originate exclusively
    from authenticated server state — NEVER from LLM/tool arguments.
    """

    student_id: Optional[int]
    role: str  # "student" | "admin" | "system"
    board: str
    standard: str
    medium: str
    conversation_id: Optional[int] = None
    request_id: str = ""
    job_id: Optional[int] = None

    def __post_init__(self):
        if not self.request_id:
            object.__setattr__(self, "request_id", uuid.uuid4().hex[:16])

    def redacted_dict(self) -> dict:
        """PII-free metadata snapshot safe for structured logging & agent_run_events."""
        return {
            "role": self.role,
            "board": self.board,
            "standard": self.standard,
            "medium": self.medium,
            "has_student": self.student_id is not None,
            "job_id": self.job_id,
            "request_id": self.request_id,
        }
