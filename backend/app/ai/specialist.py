import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Generic, Optional, Type, TypeVar

from pydantic import BaseModel, ValidationError

from app.ai.context import ExecutionContext
from app.ai.llm_client import call_llm_json, has_llm_credentials
from app.ai.tool_registry import ToolRegistry

OutputT = TypeVar("OutputT", bound=BaseModel)


@dataclass
class SpecialistResult(Generic[OutputT]):
    agent_name: str
    ok: bool
    output: Optional[OutputT] = None
    error: str = ""
    retries_used: int = 0
    tool_calls_executed: list[str] = field(default_factory=list)


class SpecialistAgent(Generic[OutputT]):
    """
    Bounded specialist runner:
    - Executes read-only tools from ToolRegistry.
    - Once a payload selects `submit_result`, ignores any sibling non-submit tool calls.
    - Validates final output with Pydantic model_validate() and performs at most 1 repair retry.
    - Supports an optional deterministic offline handler when no LLM credentials are configured.
    """

    def __init__(
        self,
        name: str,
        system_prompt: str,
        output_model: Type[OutputT],
        tool_registry: Optional[ToolRegistry] = None,
        offline_handler: Optional[Callable[[dict[str, Any], ExecutionContext], Awaitable[dict[str, Any]]]] = None,
        max_retries: int = 1,
        temperature: float = 0.2,
    ):
        self.name = name
        self.system_prompt = system_prompt
        self.output_model = output_model
        self.tool_registry = tool_registry
        self.offline_handler = offline_handler
        self.max_retries = max(0, min(max_retries, 2))
        self.temperature = temperature

    async def run(
        self,
        task_input: dict[str, Any],
        ctx: ExecutionContext,
        *,
        llm_caller: Optional[Callable[..., Awaitable[Optional[dict]]]] = None,
    ) -> SpecialistResult[OutputT]:
        caller = llm_caller or call_llm_json
        executed_tools: list[str] = []

        # Deterministic offline fallback when no LLM key is set and no custom caller injected
        if llm_caller is None and not has_llm_credentials():
            if self.offline_handler is None:
                return SpecialistResult(
                    agent_name=self.name,
                    ok=False,
                    error="No LLM credentials configured and no offline handler provided.",
                )
            try:
                raw = await self.offline_handler(task_input, ctx)
                validated = self.output_model.model_validate(raw)
                return SpecialistResult(agent_name=self.name, ok=True, output=validated, tool_calls_executed=executed_tools)
            except Exception as exc:
                return SpecialistResult(agent_name=self.name, ok=False, error=str(exc)[:400])

        schema_json = json.dumps(self.output_model.model_json_schema(), ensure_ascii=False)
        tool_specs = self.tool_registry.describe_for_prompt(read_only_only=True) if self.tool_registry else []

        tool_results: list[dict] = []
        last_error = ""
        for attempt in range(self.max_retries + 1):
            repair_hint = f"\n\nPrevious output failed validation: {last_error}\nFix and return valid JSON." if last_error else ""
            user_prompt = (
                f"Context: {json.dumps(ctx.redacted_dict())}\n"
                f"Task: {json.dumps(task_input, default=str)}\n"
                f"Available Read-Only Tools: {json.dumps(tool_specs)}\n"
                f"Tool Results So Far: {json.dumps(tool_results, default=str)}\n"
                f"Respond with JSON matching either "
                f'{{"tool_calls": [{{"name": str, "args": dict}}], "submit_result": null}} '
                f'OR {{"tool_calls": [...], "submit_result": <OutputSchema>}}.\n'
                f"OutputSchema: {schema_json}{repair_hint}"
            )
            try:
                raw = await caller(
                    self.system_prompt,
                    user_prompt,
                    temperature=self.temperature,
                )
            except Exception as exc:
                last_error = f"LLM call failed: {exc}"
                continue

            if not isinstance(raw, dict):
                last_error = "LLM returned non-object response."
                continue

            # Rule: once submit_result is chosen, ignore all non-submit tool calls!
            if "submit_result" in raw and raw["submit_result"] is not None:
                candidate = raw["submit_result"]
                try:
                    validated = self.output_model.model_validate(candidate)
                    return SpecialistResult(
                        agent_name=self.name,
                        ok=True,
                        output=validated,
                        retries_used=attempt,
                        tool_calls_executed=executed_tools,
                    )
                except ValidationError as exc:
                    last_error = str(exc)[:400]
                    continue

            # If model returned output directly without submit_result wrapper, try validating it
            if not raw.get("tool_calls"):
                try:
                    validated = self.output_model.model_validate(raw)
                    return SpecialistResult(
                        agent_name=self.name,
                        ok=True,
                        output=validated,
                        retries_used=attempt,
                        tool_calls_executed=executed_tools,
                    )
                except ValidationError as exc:
                    last_error = str(exc)[:400]
                    continue

            # Execute bounded read-only tool calls
            if self.tool_registry:
                for tc in (raw.get("tool_calls") or [])[:3]:
                    if not isinstance(tc, dict):
                        continue
                    t_name = str(tc.get("name") or "")
                    if t_name == "submit_result":
                        continue
                    t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    executed_tools.append(t_name)
                    res = await self.tool_registry.execute(
                        t_name,
                        t_args,
                        ctx,
                        require_read_only=True,
                    )
                    tool_results.append({"tool": t_name, "result": res})
            last_error = "Tool calls executed; awaiting submit_result."

        return SpecialistResult(
            agent_name=self.name,
            ok=False,
            error=last_error or "Specialist exhausted retries without valid output.",
            retries_used=self.max_retries,
            tool_calls_executed=executed_tools,
        )
