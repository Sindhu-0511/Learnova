import asyncio
import inspect
from dataclasses import dataclass
from typing import Any, Callable, Optional, Type

from pydantic import BaseModel, ConfigDict, ValidationError

from app.ai.context import ExecutionContext

# Identity/tenant scope keys that MUST NEVER be supplied by LLM/tool arguments.
FORBIDDEN_LLM_ARG_KEYS: frozenset[str] = frozenset({
    "student_id",
    "user_id",
    "board",
    "standard",
    "medium",
    "role",
    "generated_for_student_id",
})


class StrictToolArgs(BaseModel):
    """Base model for tool arguments forbidding unknown keys (blocks scope injection)."""

    model_config = ConfigDict(extra="forbid")


class ToolError(Exception):
    """Structured error raised inside or by ToolRegistry."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: Type[BaseModel]
    read_only: bool
    timeout_s: float
    handler: Callable[..., Any]


class ToolRegistry:
    """Bounded, schema-validated tool registry enforcing context isolation."""

    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        # Enforce at registration time that args_model cannot accept forbidden scope keys
        model_fields = set(spec.args_model.model_fields.keys())
        leaked = model_fields.intersection(FORBIDDEN_LLM_ARG_KEYS)
        if leaked:
            raise ValueError(
                f"Tool '{spec.name}' args_model must not declare server-scoped fields: {sorted(leaked)}"
            )
        self._tools[spec.name] = spec

    def get(self, name: str) -> Optional[ToolSpec]:
        return self._tools.get(name)

    def list_specs(self, *, read_only_only: bool = False) -> list[ToolSpec]:
        specs = list(self._tools.values())
        if read_only_only:
            specs = [s for s in specs if s.read_only]
        return specs

    def describe_for_prompt(self, *, read_only_only: bool = False) -> list[dict]:
        return [
            {
                "name": s.name,
                "description": s.description,
                "read_only": s.read_only,
                "schema": s.args_model.model_json_schema(),
            }
            for s in self.list_specs(read_only_only=read_only_only)
        ]

    async def execute(
        self,
        name: str,
        raw_args: Optional[dict[str, Any]],
        ctx: ExecutionContext,
        *,
        require_read_only: bool = False,
    ) -> dict[str, Any]:
        """Validate args against Pydantic schema + forbidden key guard, run with timeout."""
        spec = self._tools.get(name)
        if spec is None:
            return {"success": False, "error": {"code": "unknown_tool", "message": f"Tool '{name}' is not registered."}}
        if require_read_only and not spec.read_only:
            return {
                "success": False,
                "error": {"code": "forbidden_write", "message": f"Tool '{name}' is write-capable and blocked here."},
            }

        args_dict = dict(raw_args or {})
        injected = FORBIDDEN_LLM_ARG_KEYS.intersection(args_dict.keys())
        if injected:
            return {
                "success": False,
                "error": {
                    "code": "scope_injection_blocked",
                    "message": f"Caller/LLM may not pass server-scoped field(s): {sorted(injected)}",
                },
            }

        try:
            validated = spec.args_model.model_validate(args_dict)
        except ValidationError as exc:
            return {
                "success": False,
                "error": {"code": "invalid_args", "message": str(exc)[:400]},
            }

        try:
            result = spec.handler(validated, ctx)
            if inspect.isawaitable(result):
                data = await asyncio.wait_for(result, timeout=spec.timeout_s)
            else:
                data = result
            return {"success": True, "data": data}
        except ToolError as exc:
            return {"success": False, "error": {"code": exc.code, "message": exc.message}}
        except asyncio.TimeoutError:
            return {
                "success": False,
                "error": {"code": "timeout", "message": f"Tool '{name}' exceeded {spec.timeout_s}s timeout."},
            }
        except Exception as exc:
            return {
                "success": False,
                "error": {"code": "execution_error", "message": str(exc)[:300]},
            }
