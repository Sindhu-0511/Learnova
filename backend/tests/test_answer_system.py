"""Automated validation tests for Learnova AI Answer Extraction, Anti-Mismatch Mapping & Evaluation."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models import Question
from app.services.answer_retrieval import (
    LABEL_AI_ASSISTED,
    LABEL_UNVERIFIED,
    UNVERIFIED_DISPLAY_TEXT,
    get_authoritative_answer_payload,
    solve_grammar_transformation,
    validate_answer_for_question,
)
from app.services.evaluator import (
    _evaluate_grammar_transformation,
    _rubric_fallback_evaluate,
    evaluate_mcq,
    evaluate_question_answer,
)


def _make_q(**kwargs):
    defaults = dict(
        id=1,
        pdf_id=1,
        chapter_id=1,
        board="Tamil Nadu State Board",
        standard="11th",
        medium="English",
        subject="English",
        chapter_number=1,
        question_number="1",
        question_type="2_mark",
        marks=2,
        question_text="",
        options=None,
        correct_answer="",
        marking_scheme="",
        keywords=[],
        explanation="",
        answer_source="unavailable",
        answer_source_type="unavailable",
        answer_source_url=None,
        verification_status=LABEL_UNVERIFIED,
        extraction_confidence=0.0,
        is_math=False,
    )
    defaults.update(kwargs)
    return Question(**defaults)


def test_mcq_rejects_garbage_and_formula_answers():
    q = _make_q(
        question_type="MCQ",
        marks=1,
        question_text="HCF of (3^3 * 5^2 * 2) is:",
        options={"A": "360", "B": "180", "C": "90", "D": "45"},
    )
    ok1, _, _ = validate_answer_for_question(q, "– 3")
    ok2, _, _ = validate_answer_for_question(q, "– 5 f0 Modal class")
    ok3, val3, _ = validate_answer_for_question(q, "(B)")
    ok4, val4, _ = validate_answer_for_question(q, "180")
    assert not ok1
    assert not ok2
    assert ok3 and val3 == "B"
    assert ok4 and val4 == "B"


def test_neighboring_question_rejected_as_answer():
    q = _make_q(
        subject="Science",
        question_text="Define inertia. Give its classification.",
    )
    ok, _, reason = validate_answer_for_question(q, "Give its classification. Define moment of a couple.")
    assert not ok
    assert "neighbor" in reason


def test_unverified_question_never_leaks_unrelated_pdf_text():
    q = _make_q(
        subject="Physics",
        question_text="Explain Lenz's law.",
        correct_answer="",
        verification_status=LABEL_UNVERIFIED,
    )
    prov = get_authoritative_answer_payload(q)
    assert prov["has_verified_answer"] is False
    assert prov["answer_text"] == UNVERIFIED_DISPLAY_TEXT
    assert prov["verification_status"] == LABEL_UNVERIFIED


def test_grammar_solver_pranav_direct_speech():
    q_txt = "Pranav said that he had been walking along the street. (Change into direct speech)"
    solved = solve_grammar_transformation(q_txt)
    assert solved is not None
    ans, expl = solved
    assert "Pranav said" in ans
    assert '"' in ans
    assert "I" in ans
    assert "walking along the street" in ans
    assert len(expl) > 20

    q = _make_q(question_text=q_txt, correct_answer=ans, verification_status=LABEL_AI_ASSISTED)
    # Accept BOTH "was walking" and "have been walking"
    r1 = _evaluate_grammar_transformation(q, 'Pranav said, "I was walking along the street."', ans)
    r2 = _evaluate_grammar_transformation(q, 'Pranav said, "I have been walking along the street."', ans)
    assert r1["is_correct"] and r1["marks_awarded"] == 2.0
    assert r2["is_correct"] and r2["marks_awarded"] == 2.0


def test_grammar_solver_direct_to_indirect_speech():
    q_txt = 'Sharmila said, "I haven\'t seen her". [Change into indirect speech]'
    solved = solve_grammar_transformation(q_txt)
    assert solved is not None
    ans, _ = solved
    assert "that" in ans.lower()
    assert "she" in ans.lower()
    assert "had not" in ans.lower()


def test_mcq_exact_evaluation():
    q = _make_q(
        subject="Science",
        question_type="MCQ",
        marks=1,
        question_text="Inertia of a body depends on",
        options={"A": "Weight", "B": "Gravity", "C": "Mass", "D": "Both A and B"},
        correct_answer="C",
        verification_status="Verified Official",
    )
    assert evaluate_mcq(q, "C")["is_correct"] is True
    assert evaluate_mcq(q, "Mass")["is_correct"] is True
    assert evaluate_mcq(q, "A")["is_correct"] is False


def test_math_numerical_and_unit_equivalence():
    q = _make_q(
        subject="Physics",
        question_type="2_mark",
        marks=2,
        is_math=True,
        question_text="Calculate velocity if mass=5 kg and momentum=2.5 kg m/s.",
        correct_answer="0.5 m/s",
        verification_status="Verified Official",
    )
    assert _rubric_fallback_evaluate(q, "1/2 m/s")["is_correct"] is True
    assert _rubric_fallback_evaluate(q, "0.50 m/s")["is_correct"] is True
    assert _rubric_fallback_evaluate(q, "v = 0.5 m/s")["marks_awarded"] == 2.0
    mismatch = _rubric_fallback_evaluate(q, "0.5 km/h")
    assert mismatch["evaluation_method"] == "math_unit_mismatch"
    assert mismatch["marks_awarded"] < 2.0


def test_five_and_ten_mark_semantic_anti_keyword_stuffing():
    q5 = _make_q(
        subject="Biology",
        question_type="5_mark",
        marks=5,
        question_text="Explain photosynthesis.",
        correct_answer="Photosynthesis is the process by which green plants prepare food using sunlight, chlorophyll, carbon dioxide, and water, releasing oxygen.",
        keywords=["photosynthesis", "plants", "sunlight", "chlorophyll", "oxygen", "water"],
        verification_status="Verified Official",
    )
    # Valid paraphrased answer in student's own words scores strongly
    good = _rubric_fallback_evaluate(
        q5,
        "Green plants make their own food with the help of sunlight, water, and carbon dioxide using chlorophyll and release oxygen.",
    )
    assert good["marks_awarded"] >= 3.5

    # Short 2-word keyword stuffing MUST be capped well below full marks on 5-mark question!
    stuffed = _rubric_fallback_evaluate(q5, "plants sunlight")
    assert stuffed["marks_awarded"] <= 2.0

    # Contradiction / negation flip MUST be penalized heavily
    flipped = _rubric_fallback_evaluate(q5, "Plants never make food using sunlight and do not release oxygen.")
    assert flipped["marks_awarded"] <= 1.5


def test_ten_mark_unanswered_returns_unverified_not_random_text():
    q10 = _make_q(
        subject="History",
        question_type="10_mark",
        marks=10,
        question_text="Analyse the causes of World War I.",
        correct_answer="",
        verification_status=LABEL_UNVERIFIED,
    )
    res = asyncio.run(evaluate_question_answer(None, q10, ""))
    assert res["correct_answer"] == UNVERIFIED_DISPLAY_TEXT
    assert res["verification_status"] == LABEL_UNVERIFIED
    assert res["marks_awarded"] == 0.0


def test_door_moment_rejects_velocity_and_accepts_36_nm():
    from app.services.answer_retrieval import has_valid_mcq_options
    from app.services.evaluator import _extract_formula_and_steps

    q_door = _make_q(
        subject="Science",
        question_type="2_mark",
        marks=2,
        is_math=True,
        question_text="A door is pushed, at a point whose distance from the hinges is 90 cm, with a force of 40 N. Calculate the moment of the force about the hinges.",
        correct_answer="36 Nm",
        marking_scheme="Formula: M = F × d. Convert: d = 90 cm = 0.90 m. Calculation: M = 40 × 0.90 = 36 Nm.",
        explanation=(
            "Formula: Moment of force (M) = Force (F) × Perpendicular distance (d).\n"
            "Given: Force (F) = 40 N, Distance (d) = 90 cm = 0.90 m.\n"
            "Calculation: M = 40 × 0.90 = 36 Nm.\n"
            "Final Answer: 36 Nm."
        ),
        verification_status="Verified Official",
    )

    # Anti-mismatch validator MUST reject '0.5 m/s' on a moment-of-force question!
    ok_bad, _, reason = validate_answer_for_question(q_door, "0.5 m/s")
    assert not ok_bad
    assert reason == "moment_question_has_velocity_unit"

    # Equivalent correct answers ALL score full marks (2/2)!
    for good_ans in ("36 Nm", "36 N m", "36 N·m", "M = 40 * 0.90 = 36 Nm"):
        r = _rubric_fallback_evaluate(q_door, good_ans)
        assert r["is_correct"] is True, f"Failed on {good_ans!r}: {r}"
        assert r["marks_awarded"] == 2.0

    # Wrong unrelated answer '0.5 m/s' MUST score 0!
    r_wrong = _rubric_fallback_evaluate(q_door, "0.5 m/s")
    assert r_wrong["is_correct"] is False
    assert r_wrong["marks_awarded"] == 0.0

    # Partial credit when student writes correct formula / forgets cm -> m conversion (3600 instead of 36)
    r_partial = _rubric_fallback_evaluate(q_door, "M = F * d = 40 * 90 = 3600")
    assert r_partial["evaluation_method"] == "math_partial_steps"
    assert r_partial["marks_awarded"] == 1.0

    # Formula & step-by-step lines extracted accurately
    formula, steps = _extract_formula_and_steps(q_door.explanation, q_door.marking_scheme)
    assert "Force" in formula and "distance" in formula.lower()
    assert "0.90" in steps and "36 Nm" in steps

    # Noisy figure-caption / textbook-title MCQ options rejected!
    ok_opt, _ = has_valid_mcq_options({"A": "Fig. 1.15", "B": "Fig. 1.15", "C": "10th Standard Mathematics"})
    assert not ok_opt
    ok_opt2, _ = has_valid_mcq_options({"A": "Mass", "B": "Weight", "C": "Gravity", "D": "Force"})
    assert ok_opt2
