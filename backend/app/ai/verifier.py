import hashlib
import json
import random
from typing import Awaitable, Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.ai.llm_client import call_llm_json, has_llm_credentials

MIN_VERIFIED_QUESTIONS = 3
OPTION_KEYS = ("A", "B", "C", "D")


class VerifierAnswerItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_index: int = Field(..., ge=0)
    chosen_key: Literal["A", "B", "C", "D"]
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""


class VerifierBatchOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answers: list[VerifierAnswerItem]


def _normalize_options_dict(options: Optional[dict[str, str]]) -> Optional[dict[str, str]]:
    if not isinstance(options, dict):
        return None
    cleaned = {str(k).strip().upper(): str(v).strip() for k, v in options.items() if str(v).strip()}
    if not all(k in cleaned for k in OPTION_KEYS) or len(cleaned) != 4:
        return None
    return {k: cleaned[k] for k in OPTION_KEYS}


def deterministic_shuffle_options(
    question_text: str,
    options: dict[str, str],
    correct_key: str,
    seed_salt: str = "",
) -> tuple[dict[str, str], str]:
    """
    Deterministically shuffle MCQ options into fresh A..D keys matching SmartLearn's
    dict[str, str] + letter-key schema, and return (shuffled_options, new_correct_key).
    """
    norm_opts = _normalize_options_dict(options)
    if norm_opts is None:
        raise ValueError("MCQ must contain exactly A, B, C, D non-empty options.")
    ck = (correct_key or "").strip().upper()
    if ck not in OPTION_KEYS:
        raise ValueError(f"Invalid MCQ correct_key: {correct_key!r}")

    seed_bytes = hashlib.sha256(f"{seed_salt}|{question_text}|{json.dumps(norm_opts, sort_keys=True)}".encode("utf-8")).digest()
    rng = random.Random(int.from_bytes(seed_bytes[:8], "big"))

    items = [(k, norm_opts[k]) for k in OPTION_KEYS]
    rng.shuffle(items)

    shuffled: dict[str, str] = {}
    new_correct = ""
    for new_k, (old_k, val) in zip(OPTION_KEYS, items):
        shuffled[new_k] = val
        if old_k == ck:
            new_correct = new_k
    return shuffled, new_correct


async def verify_generated_mcqs(
    candidates: list[dict],
    *,
    min_questions: int = MIN_VERIFIED_QUESTIONS,
    seed_salt: str = "smartlearn_verify",
    llm_caller: Optional[Callable[..., Awaitable[Optional[dict]]]] = None,
) -> dict:
    """
    Blinded second-pass MCQ verifier (temperature=0, hidden answer key, deterministic
    option shuffle into fresh A..D keys, 1 schema-repair retry, fail-closed below min_questions).
    NEVER approves self-generated MCQs without an independent blinded solve matching the key.
    """
    prepared: list[dict] = []
    blinded_prompt_items: list[dict] = []

    for cand in candidates:
        q_text = str(cand.get("question_text") or "").strip()
        raw_opts = cand.get("options")
        raw_key = str(cand.get("correct_answer") or "").strip().upper()
        if not q_text:
            continue
        try:
            shuffled_opts, shuffled_key = deterministic_shuffle_options(
                q_text,
                raw_opts,
                raw_key,
                seed_salt=f"{seed_salt}|{len(prepared)}",
            )
        except ValueError:
            continue
        idx = len(prepared)
        prepared.append({
            **cand,
            "options": shuffled_opts,
            "correct_answer": shuffled_key,
            "_original_correct_key": raw_key,
        })
        # KEY IS STRICTLY HIDDEN from verifier prompt!
        blinded_prompt_items.append({
            "question_index": idx,
            "question_text": q_text,
            "options": shuffled_opts,
        })

    if not prepared:
        return {
            "passed": False,
            "reason": "no_valid_mcqs",
            "verified": [],
            "rejected_count": len(candidates),
            "verifier_mode": "none",
        }

    # Fail closed if neither caller nor LLM credentials exist — never self-approve unverified MCQs!
    if llm_caller is None and not has_llm_credentials():
        return {
            "passed": False,
            "reason": "verifier_unavailable_fail_closed",
            "verified": [],
            "rejected_count": len(candidates),
            "verifier_mode": "offline_fail_closed",
        }

    caller = llm_caller or call_llm_json
    system_prompt = (
        "You are a strict blinded exam verifier. Solve each MCQ independently using ONLY the question "
        "and options provided. Return strict JSON: "
        '{"answers": [{"question_index": int, "chosen_key": "A"|"B"|"C"|"D", "confidence": float, "reason": str}]}.'
    )

    last_err = ""
    parsed_batch: Optional[VerifierBatchOutput] = None
    for attempt in range(2):  # 1 initial try + 1 schema-repair retry
        repair_note = f"\nPrevious response failed schema validation: {last_err}\nFix JSON strictly." if last_err else ""
        user_prompt = f"Solve these MCQs independently:\n{json.dumps(blinded_prompt_items, ensure_ascii=False)}{repair_note}"
        try:
            raw = await caller(system_prompt, user_prompt, temperature=0.0)
            parsed_batch = VerifierBatchOutput.model_validate(raw)
            break
        except (ValidationError, Exception) as exc:
            last_err = str(exc)[:300]
            parsed_batch = None

    if parsed_batch is None:
        return {
            "passed": False,
            "reason": f"verifier_schema_error: {last_err}",
            "verified": [],
            "rejected_count": len(candidates),
            "verifier_mode": "blinded_llm",
        }

    ver_map = {item.question_index: item for item in parsed_batch.answers}
    verified: list[dict] = []
    rejected = len(candidates) - len(prepared)
    for idx, item in enumerate(prepared):
        v = ver_map.get(idx)
        if v is None or v.chosen_key != item["correct_answer"]:
            rejected += 1
            continue
        out_item = {k: val for k, val in item.items() if not k.startswith("_")}
        out_item["verification_status"] = "AI Verified MCQ"
        out_item["verifier_confidence"] = v.confidence
        verified.append(out_item)

    passed = len(verified) >= min_questions
    return {
        "passed": passed,
        "reason": "ok" if passed else f"below_min_questions ({len(verified)} < {min_questions})",
        "verified": verified if passed else [],
        "rejected_count": rejected,
        "verifier_mode": "blinded_llm",
    }
