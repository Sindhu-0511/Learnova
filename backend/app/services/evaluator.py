import re
from pathlib import Path
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy.orm import Session

from app.models import Question, UploadedAnswerImage
from app.services.answer_retrieval import (
    LABEL_AI_ASSISTED,
    LABEL_UNVERIFIED,
    UNVERIFIED_DISPLAY_TEXT,
    get_authoritative_answer_payload,
    solve_grammar_transformation,
    upsert_question_answer,
)
from app.services.pdf_parser import extract_keywords
from app.services.rag_engine import (
    call_ai_json,
    call_vision_ai_json,
    has_ai_credentials,
    retrieve_relevant_chunks,
)

try:
    import pytesseract
    from PIL import Image
except ImportError:
    pytesseract = None
    Image = None


def _round_half(value: float) -> float:
    return round(value * 2) / 2


def normalize_math_text(expr: str) -> str:
    """Normalize common LaTeX and Unicode math notation for comparison."""
    s = (expr or "").strip()
    replacements = {
        "√": "sqrt",
        "²": "^2",
        "³": "^3",
        "½": "1/2",
        "¼": "1/4",
        "¾": "3/4",
        "π": "pi",
        "θ": "theta",
        "×": "*",
        "÷": "/",
        "−": "-",
        "≤": "<=",
        "≥": ">=",
        "≠": "!=",
        "\\cdot": "*",
        "\\times": "*",
        "\\div": "/",
        "\\pi": "pi",
        "\\theta": "theta",
        "\\sqrt": "sqrt",
        "$": "",
    }
    for k, v in replacements.items():
        s = s.replace(k, v)
    s = re.sub(r"\\frac\{([^}]+)\}\{([^}]+)\}", r"(\1)/(\2)", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def evaluate_mcq(question: Question, student_answer: str) -> dict:
    max_marks = float(question.marks or 1)
    cleaned = (student_answer or "").strip()
    expected = (question.correct_answer or "").strip()

    if not cleaned:
        return {
            "is_correct": False,
            "marks_awarded": 0.0,
            "max_marks": max_marks,
            "evaluation_method": "mcq_exact",
            "feedback": "No option was selected.",
            "missed_points": [f"Correct option: {expected}"],
            "correct_answer": expected,
            "explanation": question.explanation or f"The correct option is {expected}.",
            "extracted_handwriting_text": "",
            "needs_clarification": False,
        }

    norm_student = cleaned.upper()
    norm_expected = expected.upper()
    is_correct = norm_student == norm_expected

    if not is_correct and question.options:
        expected_text = str(question.options.get(norm_expected, "")).strip().lower()
        if expected_text and cleaned.lower() == expected_text:
            is_correct = True

    marks_awarded = max_marks if is_correct else 0.0
    feedback = (
        "Correct answer! Full marks awarded."
        if is_correct
        else f"Incorrect. You selected '{cleaned}', whereas the correct option is '{expected}'."
    )
    missed = [] if is_correct else [f"Expected option {expected}"]

    return {
        "is_correct": is_correct,
        "marks_awarded": marks_awarded,
        "max_marks": max_marks,
        "evaluation_method": "mcq_exact",
        "feedback": feedback,
        "missed_points": missed,
        "correct_answer": expected,
        "explanation": question.explanation or f"Correct option is {expected}.",
        "extracted_handwriting_text": "",
        "needs_clarification": False,
    }


def _normalize_unit(unit: str) -> str:
    """Normalize equivalent physics units e.g. 'N m', 'N·m', 'Nm' -> 'nm', 'm s^-1', 'ms-1', 'm/s' -> 'm/s'."""
    u = re.sub(r"[\s·•.*]", "", (unit or "").lower())
    u = u.replace("–", "-").replace("−", "-")
    if u in ("ms-1", "m/s", "ms^-1"):
        return "m/s"
    if u in ("nm", "n-m", "newtonmeter", "newtonmetre"):
        return "nm"
    if u in ("ms-2", "m/s2", "m/s^2", "ms^-2"):
        return "m/s2"
    if u in ("kgms-1", "kgm/s"):
        return "kgm/s"
    return u


def _extract_numeric_and_unit(expr: str) -> tuple[float | None, str]:
    """Extract numeric value (including fractions like 1/2) and normalized unit."""
    s = normalize_math_text(expr).lower().rstrip(" .")
    # Handle "M = 40 * 0.90 = 36 Nm" -> "36 nm"
    if "=" in s:
        s = s.split("=")[-1].strip()
    frac_m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*/\s*([+-]?\d+(?:\.\d+)?)\s*(.*)$", s)
    if frac_m:
        num, den = float(frac_m.group(1)), float(frac_m.group(2))
        if den != 0:
            return (num / den, _normalize_unit(frac_m.group(3)))
    num_m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*(.*)$", s)
    if num_m:
        return (float(num_m.group(1)), _normalize_unit(num_m.group(2)))
    return (None, "")


def _rubric_fallback_evaluate(
    question: Question,
    student_answer: str,
    answer_format: str = "text",
) -> dict:
    max_marks = float(question.marks or 1)
    norm_student = normalize_math_text(student_answer)
    norm_expected = normalize_math_text(question.correct_answer)

    # 1. Exact normalized math/string match (ignoring trailing punctuation & whitespace)
    if (
        norm_student.lower().rstrip(" .").replace(" ", "")
        == norm_expected.lower().rstrip(" .").replace(" ", "")
    ):
        return {
            "is_correct": True,
            "marks_awarded": max_marks,
            "max_marks": max_marks,
            "evaluation_method": "math_exact_match" if (question.is_math or answer_format == "math_latex") else "exact_match",
            "feedback": "Correct answer! Full marks awarded.",
            "missed_points": [],
            "correct_answer": question.correct_answer,
            "explanation": question.explanation or f"Expected answer: {question.correct_answer}",
            "extracted_handwriting_text": "",
            "needs_clarification": False,
        }

    # 2. Numerical + unit equivalence (e.g. "0.5 m/s" == "0.50 m/s." == "1/2 m/s")
    s_val, s_unit = _extract_numeric_and_unit(student_answer)
    e_val, e_unit = _extract_numeric_and_unit(question.correct_answer)
    if s_val is not None and e_val is not None and abs(s_val - e_val) <= 1e-4:
        if not e_unit or not s_unit or s_unit == e_unit:
            return {
                "is_correct": True,
                "marks_awarded": max_marks,
                "max_marks": max_marks,
                "evaluation_method": "math_numerical_match",
                "feedback": "Mathematically equivalent numerical answer! Full marks awarded.",
                "missed_points": [],
                "correct_answer": question.correct_answer,
                "explanation": question.explanation or f"Expected answer: {question.correct_answer}",
                "extracted_handwriting_text": "",
                "needs_clarification": False,
            }
        else:
            partial = min(max_marks, max(0.5, _round_half(max_marks * 0.5))) if max_marks >= 1 else 0.5
            return {
                "is_correct": False,
                "marks_awarded": partial,
                "max_marks": max_marks,
                "evaluation_method": "math_unit_mismatch",
                "feedback": f"Numerical value ({s_val}) is correct, but unit '{s_unit}' differs from expected '{e_unit}'.",
                "missed_points": [f"Expected unit: {e_unit}"],
                "correct_answer": question.correct_answer,
                "explanation": question.explanation or f"Expected answer: {question.correct_answer}",
                "extracted_handwriting_text": "",
                "needs_clarification": False,
            }

    # 2b. Step-credit check for numerical physics problems (e.g. correct formula M = F * d or power-of-10 cm->m slip)
    if question.is_math and e_val is not None and max_marks >= 1.5:
        stu_compact = norm_student.lower().replace(" ", "")
        ref_formula, _ = _extract_formula_and_steps(question.explanation or "", question.marking_scheme or "")
        has_correct_formula = any(
            pat in stu_compact
            for pat in ("m=f*d", "m=fxd", "v=p/m", "p=m*v", "g=gm/r")
            if pat in normalize_math_text(f"{ref_formula} {question.marking_scheme}").lower().replace(" ", "")
        )
        forgot_unit_conv = (
            s_val is not None
            and e_val != 0
            and abs(s_val / e_val - 100.0) <= 0.1
        )
        if has_correct_formula or forgot_unit_conv:
            partial = _round_half(max_marks * 0.5)
            missed = []
            if forgot_unit_conv:
                missed.append("Convert units before calculating (e.g., cm → m by dividing by 100).")
            if not s_val or abs(s_val - e_val) > 1e-4:
                missed.append(f"Expected final answer: {question.correct_answer}")
            return {
                "is_correct": False,
                "marks_awarded": partial,
                "max_marks": max_marks,
                "evaluation_method": "math_partial_steps",
                "feedback": "Partial marks awarded for correct formula/method! Check unit conversion and final calculation.",
                "missed_points": missed,
                "correct_answer": question.correct_answer,
                "explanation": question.explanation or f"Expected answer: {question.correct_answer}",
                "extracted_handwriting_text": "",
                "needs_clarification": False,
            }

    keywords = question.keywords or extract_keywords(
        f"{question.correct_answer} {question.marking_scheme}"
    )

    # Semantic concept expansion (NLP meaning-based credit beyond exact wording!)
    CONCEPT_GROUPS = [
        {"inertia", "resist", "resistance", "harder", "change", "state", "rest", "motion", "tendency", "oppose", "unwilling"},
        {"mass", "matter", "heavy", "heavier", "quantity", "amount", "more"},
        {"velocity", "speed", "displacement", "rate", "motion", "distance"},
        {"acceleration", "rate", "change", "velocity", "speeding", "deceleration"},
        {"force", "push", "pull", "interaction", "momentum", "newton"},
        {"momentum", "mass", "velocity", "product", "impulse"},
        {"gravity", "gravitational", "weight", "earth", "attraction", "pull"},
        {"energy", "work", "capacity", "joule", "potential", "kinetic"},
        {"current", "charge", "flow", "electron", "ampere", "rate"},
        {"voltage", "potential", "difference", "volt", "emf"},
        {"resistance", "resist", "oppose", "opposition", "ohm", "current"},
        {"acid", "proton", "hydrogen", "h+", "donor", "sour", "ph"},
        {"base", "hydroxide", "oh-", "acceptor", "alkali", "bitter"},
        {"oxidation", "loss", "electrons", "oxygen", "increase"},
        {"reduction", "gain", "electrons", "hydrogen", "decrease"},
        {"photosynthesis", "sunlight", "chlorophyll", "glucose", "carbon", "oxygen"},
        {"cell", "mitochondria", "nucleus", "membrane", "organelle", "basic", "unit"},
        {"atom", "electron", "proton", "neutron", "nucleus", "element"},
    ]

    def _expand_concepts(text_val: str) -> set[str]:
        tokens = set(re.findall(r"[a-z0-9+]+", (text_val or "").lower()))
        expanded = set(tokens)
        for idx, grp in enumerate(CONCEPT_GROUPS):
            if tokens & grp:
                expanded.add(f"__concept_{idx}")
        return expanded

    def _has_negation_flip(ref_text: str, stu_text: str) -> bool:
        neg = {"not", "never", "no", "cannot", "independent", "unrelated", "decrease", "decreases", "opposite"}
        ref_n = bool(set(re.findall(r"[a-z]+", ref_text.lower())) & neg)
        stu_n = bool(set(re.findall(r"[a-z]+", stu_text.lower())) & neg)
        return ref_n != stu_n and len(stu_text.split()) >= 3

    ans_lower = norm_student.lower()
    ref_concepts = _expand_concepts(f"{norm_expected} {question.marking_scheme}")
    stu_concepts = _expand_concepts(norm_student)
    shared_concepts = {c for c in (ref_concepts & stu_concepts) if c.startswith("__concept_")}
    ref_concept_tags = {c for c in ref_concepts if c.startswith("__concept_")}
    concept_ratio = (len(shared_concepts) / len(ref_concept_tags)) if ref_concept_tags else 0.0

    matched_kw = [kw for kw in keywords if re.search(rf"\b{re.escape(kw.lower())}\b", ans_lower)]
    missed_kw = [kw for kw in keywords if kw not in matched_kw]
    kw_ratio = (len(matched_kw) / len(keywords)) if keywords else 0.0

    sim_score = 0.0
    char_sim = 0.0
    reference = f"{norm_expected} {question.marking_scheme}".strip()
    if reference and norm_student.strip():
        try:
            vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2))
            mat = vec.fit_transform([reference, norm_student])
            sim_score = float(cosine_similarity(mat[0:1], mat[1:2])[0][0])
            cvec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5))
            cmat = cvec.fit_transform([reference.lower(), norm_student.lower()])
            char_sim = float(cosine_similarity(cmat[0:1], cmat[1:2])[0][0])
        except ValueError:
            sim_score = 0.0
            char_sim = 0.0

    # Blend literal keyword coverage, semantic concept overlap, and TF-IDF word/char similarity
    semantic_best = max(concept_ratio, sim_score, char_sim * 0.85)
    combined = (0.35 * kw_ratio) + (0.40 * concept_ratio) + (0.25 * max(sim_score, char_sim * 0.8))
    if semantic_best >= 0.72 and not _has_negation_flip(reference, norm_student):
        combined = max(combined, 0.78)
    if _has_negation_flip(reference, norm_student):
        combined = min(combined, 0.25)

    marks_awarded = min(max_marks, max(0.0, _round_half(combined * max_marks)))
    # Anti-keyword-stuffing guard: a 1-3 word fragment cannot earn full marks on a 3+/5+/10-mark descriptive question!
    stu_words = len(re.findall(r"[A-Za-z\u0B80-\u0BFF]+", norm_student))
    if max_marks >= 3.0 and stu_words < 4 and not question.is_math:
        marks_awarded = min(marks_awarded, _round_half(max_marks * 0.4))
    if max_marks == 1.0 and combined >= 0.60:
        marks_awarded = 1.0

    is_correct = marks_awarded >= (0.6 * max_marks)
    needs_review = bool(0.30 <= combined < 0.60 and max_marks >= 5)
    if marks_awarded == max_marks:
        feedback = "Excellent! Your answer accurately captures the expected concept."
    elif marks_awarded > 0:
        feedback = (
            f"Partial marks awarded ({marks_awarded}/{max_marks}) based on semantic concept coverage "
            f"({len(matched_kw)}/{len(keywords)} exact keywords, {len(shared_concepts)}/{len(ref_concept_tags)} concept groups)."
        )
    else:
        feedback = "Your answer did not match the expected concept or marking scheme."

    missed_points = (
        [f"Missing key concept/keyword: '{kw}'" for kw in missed_kw[:5]]
        if missed_kw and marks_awarded < max_marks
        else []
    )

    return {
        "is_correct": is_correct,
        "marks_awarded": marks_awarded,
        "max_marks": max_marks,
        "evaluation_method": "semantic_concept_rag",
        "feedback": feedback,
        "missed_points": missed_points,
        "correct_answer": question.correct_answer,
        "explanation": question.explanation or f"Expected textbook answer: {question.correct_answer}",
        "extracted_handwriting_text": "",
        "needs_clarification": needs_review,
        "requires_human_review": needs_review,
    }


async def evaluate_handwritten_images(
    db: Session,
    question: Question,
    image_ids: list[int],
    rag_context: str,
) -> dict:
    max_marks = float(question.marks or 1)
    images = (
        db.query(UploadedAnswerImage)
        .filter(UploadedAnswerImage.id.in_(image_ids))
        .all()
    )
    paths = [Path(img.stored_path) for img in images if Path(img.stored_path).exists()]
    if not paths:
        return {
            "is_correct": False,
            "marks_awarded": 0.0,
            "max_marks": max_marks,
            "evaluation_method": "handwritten_missing",
            "feedback": "Uploaded handwritten image(s) could not be found on the server. Please upload again.",
            "missed_points": [],
            "correct_answer": question.correct_answer,
            "explanation": question.explanation or question.correct_answer,
            "extracted_handwriting_text": "",
            "needs_clarification": True,
        }

    if has_ai_credentials():
        system_prompt = (
            "You are an expert board-exam evaluator for 10th, 11th, and 12th standard students. "
            "Read the handwritten notebook answer in the attached image(s). "
            "For Mathematics, recognize handwritten mathematical symbols, fractions, powers, roots, equations, and working steps. "
            "For other subjects, recognize handwritten sentences, concepts, and keywords. "
            "Do NOT penalize handwriting style. Accept correct answers written in different wording. "
            "If the image is blurry, cropped, incomplete, or a math expression is too ambiguous to read reliably, "
            "set needs_clarification=true and ask the student to upload a clearer photo instead of guessing. "
            "Return strict JSON: {\"extracted_text\": str, \"needs_clarification\": bool, \"marks_awarded\": float, "
            "\"is_correct\": bool, \"feedback\": str, \"missed_points\": [str], \"explanation\": str}"
        )
        user_prompt = (
            f"Board: {question.board} | Standard: {question.standard} | Subject: {question.subject} | Max Marks: {max_marks}\n"
            f"Question: {question.question_text}\n"
            f"Expected Textbook Answer: {question.correct_answer}\n"
            f"Marking Scheme: {question.marking_scheme}\n"
            f"Textbook Context: {rag_context[:1200]}"
        )
        try:
            res = await call_vision_ai_json(system_prompt, user_prompt, paths)
            if res:
                extracted = str(res.get("extracted_text", "")).strip()
                for img in images:
                    img.extracted_text = extracted
                db.commit()

                needs_clar = bool(res.get("needs_clarification", False))
                marks = 0.0 if needs_clar else min(max_marks, max(0.0, _round_half(float(res.get("marks_awarded", 0)))))
                return {
                    "is_correct": False if needs_clar else bool(res.get("is_correct", marks >= 0.6 * max_marks)),
                    "marks_awarded": marks,
                    "max_marks": max_marks,
                    "evaluation_method": "vision_ai_handwriting",
                    "feedback": str(res.get("feedback", "")),
                    "missed_points": list(res.get("missed_points", [])),
                    "correct_answer": question.correct_answer,
                    "explanation": str(res.get("explanation") or question.explanation or question.correct_answer),
                    "extracted_handwriting_text": extracted,
                    "needs_clarification": needs_clar,
                }
        except Exception as exc:
            return {
                "is_correct": False,
                "marks_awarded": 0.0,
                "max_marks": max_marks,
                "evaluation_method": "vision_ai_error",
                "feedback": f"Vision AI handwriting evaluation failed: {exc}. Please check your AI API configuration.",
                "missed_points": [],
                "correct_answer": question.correct_answer,
                "explanation": question.explanation or question.correct_answer,
                "extracted_handwriting_text": "",
                "needs_clarification": True,
            }

    # Fallback: try local Tesseract OCR if installed
    if pytesseract is not None and Image is not None:
        try:
            ocr_texts = [pytesseract.image_to_string(Image.open(p)).strip() for p in paths]
            combined_ocr = "\n".join(t for t in ocr_texts if t).strip()
            if combined_ocr:
                for img in images:
                    img.extracted_text = combined_ocr
                db.commit()
                eval_res = _rubric_fallback_evaluate(question, combined_ocr)
                eval_res["evaluation_method"] = "tesseract_ocr_rubric"
                eval_res["extracted_handwriting_text"] = combined_ocr
                return eval_res
        except Exception:
            pass

    return {
        "is_correct": False,
        "marks_awarded": 0.0,
        "max_marks": max_marks,
        "evaluation_method": "vision_ai_unconfigured",
        "feedback": (
            "Handwritten image saved, but Vision AI credentials (AI_API_KEY or GEMINI_API_KEY in backend/.env) "
            "are required to read and evaluate handwritten notebook photos."
        ),
        "missed_points": [],
        "correct_answer": question.correct_answer,
        "explanation": question.explanation or question.correct_answer,
        "extracted_handwriting_text": "",
        "needs_clarification": True,
    }


async def evaluate_descriptive(
    db: Session,
    question: Question,
    student_answer: str,
    answer_format: str = "text",
    image_ids: list[int] | None = None,
) -> dict:
    max_marks = float(question.marks or 1)
    chunks = retrieve_relevant_chunks(
        db=db,
        board=question.board,
        standard=question.standard,
        medium=question.medium,
        subject=question.subject,
        query=question.question_text,
        chapter_id=question.chapter_id,
        top_k=2,
    )
    rag_context = "\n".join(c.content for c in chunks)

    if answer_format == "handwritten_image" and image_ids:
        return await evaluate_handwritten_images(db, question, image_ids, rag_context)

    cleaned = (student_answer or "").strip()
    if not cleaned:
        keywords = question.keywords or extract_keywords(question.correct_answer)
        return {
            "is_correct": False,
            "marks_awarded": 0.0,
            "max_marks": max_marks,
            "evaluation_method": "unanswered",
            "feedback": "No answer was submitted for this question.",
            "missed_points": [f"Expected key concept: {kw}" for kw in keywords[:4]] or ["Full answer not provided"],
            "correct_answer": question.correct_answer,
            "explanation": question.explanation or f"Expected answer: {question.correct_answer}",
            "extracted_handwriting_text": "",
            "needs_clarification": False,
        }

    if has_ai_credentials():
        system_prompt = (
            "You are a strict yet fair board-exam evaluator for 10th, 11th, and 12th standard students. "
            "Evaluate the student's answer (which may include LaTeX math notation or Tamil Unicode) strictly against the textbook expected answer, "
            "marking scheme, and textbook context. Award partial marks in 0.5 increments where appropriate. "
            "If the question is in Tamil or Tamil-medium, ALWAYS write feedback, missed_points, and explanation in clean UTF-8 Tamil Unicode "
            "(never legacy fonts like Bamini or Vanavil), preserving English technical terms, units, and formulas accurately. "
            "Return strict JSON: {\"marks_awarded\": float, \"is_correct\": bool, \"feedback\": str, \"missed_points\": [str], \"explanation\": str}"
        )
        user_prompt = (
            f"Board: {question.board} | Standard: {question.standard} | Subject: {question.subject} | Max Marks: {max_marks}\n"
            f"Answer Format: {answer_format}\n"
            f"Question: {question.question_text}\n"
            f"Expected Answer: {question.correct_answer}\n"
            f"Marking Scheme: {question.marking_scheme}\n"
            f"Key Keywords: {', '.join(question.keywords or [])}\n"
            f"Textbook Context: {rag_context[:1200]}\n\n"
            f"Student's Answer: {cleaned}"
        )
        try:
            res = await call_ai_json(system_prompt, user_prompt)
            if res and "marks_awarded" in res:
                marks = min(max_marks, max(0.0, _round_half(float(res["marks_awarded"]))))
                return {
                    "is_correct": bool(res.get("is_correct", marks >= 0.6 * max_marks)),
                    "marks_awarded": marks,
                    "max_marks": max_marks,
                    "evaluation_method": "ai_api_rag",
                    "feedback": str(res.get("feedback", "")),
                    "missed_points": list(res.get("missed_points", [])),
                    "correct_answer": question.correct_answer,
                    "explanation": str(res.get("explanation") or question.explanation or question.correct_answer),
                    "extracted_handwriting_text": "",
                    "needs_clarification": False,
                }
        except Exception:
            pass

    return _rubric_fallback_evaluate(question, cleaned, answer_format)


def _extract_relevant_sentences(rag_context: str, query: str, max_sentences: int = 3) -> str:
    """Extract the most relevant textbook prose sentences (skipping exercise questions & footers) as a reference answer."""
    raw_sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", rag_context.replace("\n", " ")) if len(s.strip()) >= 25]
    q_low = query.strip().lower()
    sentences = [
        s for s in raw_sentences
        if not s.endswith("?")
        and s.lower() not in q_low
        and q_low not in s.lower()
        and ".indd" not in s.lower()
        and not re.search(r"\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2}", s)
        and not re.match(r"^(?:\d+[\).]|I+|V+I*|IX|X)\s+", s)
        and not re.match(r"^(?:Define|State|Explain|Classify|Differentiate|Deduce|Give|List|Calculate|Find)\b", s, re.IGNORECASE)
    ]
    if not sentences:
        sentences = raw_sentences
    if not sentences:
        return rag_context[:350].strip()
    try:
        vec = TfidfVectorizer(stop_words="english")
        mat = vec.fit_transform(sentences + [query])
        sims = cosine_similarity(mat[-1], mat[:-1]).flatten()
        top_idx = sims.argsort()[::-1][:max_sentences]
        return " ".join(sentences[int(i)] for i in sorted(top_idx))
    except ValueError:
        return " ".join(sentences[:max_sentences])


def _rag_context_evaluate(
    question: Question,
    student_answer: str,
    rag_context: str,
) -> dict:
    """Evaluate student answer against retrieved textbook RAG context when no answer key exists in PDF."""
    max_marks = float(question.marks or 1)
    ref_excerpt = _extract_relevant_sentences(rag_context, question.question_text, max_sentences=3)
    if not ref_excerpt:
        return {
            "is_correct": False,
            "marks_awarded": 0.0,
            "max_marks": max_marks,
            "evaluation_method": "ai_rag_no_context",
            "feedback": "No answer key or textbook context was found for this question.",
            "missed_points": [],
            "correct_answer": "Textbook reference not found",
            "explanation": question.explanation or "No textbook context available.",
            "extracted_handwriting_text": "",
            "needs_clarification": False,
        }

    ref_keywords = extract_keywords(ref_excerpt, max_keywords=8)
    ans_lower = student_answer.lower()
    matched_kw = [kw for kw in ref_keywords if re.search(rf"\b{re.escape(kw.lower())}\b", ans_lower)]
    missed_kw = [kw for kw in ref_keywords if kw not in matched_kw]
    kw_ratio = (len(matched_kw) / len(ref_keywords)) if ref_keywords else 0.0

    sim_score = 0.0
    try:
        vec = TfidfVectorizer(stop_words="english")
        mat = vec.fit_transform([ref_excerpt, student_answer])
        sim_score = float(cosine_similarity(mat[0:1], mat[1:2])[0][0])
    except ValueError:
        sim_score = 0.0

    combined = 0.5 * kw_ratio + 0.5 * sim_score
    marks_awarded = min(max_marks, max(0.0, _round_half(combined * max_marks * 1.4)))
    if marks_awarded == 0.0 and (len(matched_kw) >= 2 or sim_score >= 0.18):
        marks_awarded = 0.5 if max_marks >= 1 else max_marks

    is_correct = marks_awarded >= (0.6 * max_marks)
    if marks_awarded >= max_marks:
        feedback = "Indicative AI-RAG Evaluation: Your answer aligns strongly with the textbook explanation."
    elif marks_awarded > 0:
        feedback = (
            f"Indicative AI-RAG Evaluation ({marks_awarded}/{max_marks}): "
            f"You covered key textbook ideas ({', '.join(matched_kw[:4]) or 'core concept'}), "
            f"and can strengthen it with the remaining textbook points below."
        )
    else:
        feedback = "Indicative AI-RAG Evaluation: Your answer did not cover the key concepts in the textbook section."

    return {
        "is_correct": is_correct,
        "marks_awarded": marks_awarded,
        "max_marks": max_marks,
        "evaluation_method": "textbook_rag_indicative",
        "feedback": feedback,
        "missed_points": [f"Textbook concept to include: '{kw}'" for kw in missed_kw[:4]],
        "correct_answer": ref_excerpt,
        "explanation": f"Derived from uploaded textbook content (indicative AI-RAG reference, as no separate answer key was in the PDF).",
        "extracted_handwriting_text": "",
        "needs_clarification": False,
    }


def _normalize_grammar_text(s: str) -> str:
    s = (s or "").replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    s = re.sub(r"[\s]+", " ", s).strip().rstrip(". ")
    return s.lower()


def _evaluate_grammar_transformation(question: Question, student_answer: str, expected_answer: str) -> dict | None:
    """
    Evaluate English Direct <-> Indirect speech transformations fairly by checking
    structure, quotation rules, pronouns, and valid tense-equivalence forms (e.g. 'was walking'
    and 'have been walking' for backshifted 'had been walking').
    """
    q_low = (question.question_text or "").lower()
    if "direct speech" not in q_low and "indirect speech" not in q_low:
        return None
    max_marks = float(question.marks or 1)
    stu = _normalize_grammar_text(student_answer)
    exp = _normalize_grammar_text(expected_answer)
    if not stu:
        return None

    # Allow valid equivalent backshift forms for direct speech:
    variants = {exp}
    if "was walking" in exp:
        variants.add(exp.replace("was walking", "have been walking"))
        variants.add(exp.replace("was walking", "had been walking"))
    if "have been" in exp:
        variants.add(exp.replace("have been", "was"))
    if "haven't" in exp:
        variants.add(exp.replace("haven't", "have not"))
    if "had not" in exp:
        variants.add(exp.replace("had not", "hadn't"))

    def _strip_punct(t: str) -> str:
        return re.sub(r'["\',.!?;:]', "", t).strip()

    if any(stu == v or _strip_punct(stu) == _strip_punct(v) for v in variants):
        return {
            "is_correct": True,
            "marks_awarded": max_marks,
            "max_marks": max_marks,
            "evaluation_method": "grammar_rule_match",
            "feedback": "Correct grammar transformation! Tense, pronouns, and structure match.",
            "missed_points": [],
            "correct_answer": expected_answer,
            "explanation": question.explanation or f"Expected transformation: {expected_answer}",
            "extracted_handwriting_text": "",
            "needs_clarification": False,
        }

    # Partial credit: check tense + pronoun + quote cues separately
    score = 0.0
    missed = []
    if "direct speech" in q_low and "indirect" not in q_low:
        if '"' in (student_answer or "") or "'" in (student_answer or ""):
            score += 0.25
        else:
            missed.append("Use quotation marks around the spoken words in direct speech.")
        if re.search(r"\bthat\b", stu):
            missed.append("Remove 'that' when converting to direct speech.")
        else:
            score += 0.20
        if re.search(r'\b(i|my|me|we|our)\b', stu):
            score += 0.25
        else:
            missed.append("Convert third-person pronoun back to first-person ('I'/'my'/'me').")
    else:
        if "that" in stu:
            score += 0.25
        else:
            missed.append("Add conjunction 'that' after the reporting verb in indirect speech.")
        if '"' not in (student_answer or ""):
            score += 0.25
        else:
            missed.append("Remove quotation marks in indirect speech.")

    # Token overlap on content words
    exp_words = set(re.findall(r"[a-z]+", _strip_punct(exp)))
    stu_words = set(re.findall(r"[a-z]+", _strip_punct(stu)))
    if exp_words:
        score += 0.30 * (len(exp_words & stu_words) / len(exp_words))

    marks_awarded = min(max_marks, max(0.0, _round_half(score * max_marks)))
    return {
        "is_correct": marks_awarded >= 0.6 * max_marks,
        "marks_awarded": marks_awarded,
        "max_marks": max_marks,
        "evaluation_method": "grammar_rule_partial",
        "feedback": "Partial marks awarded based on grammar transformation rules (quotes, conjunction, pronoun, tense)." if marks_awarded > 0 else "Incorrect grammar transformation. Review the rule and expected answer below.",
        "missed_points": missed or [f"Expected form: {expected_answer}"],
        "correct_answer": expected_answer,
        "explanation": question.explanation or f"Expected transformation: {expected_answer}",
        "extracted_handwriting_text": "",
        "needs_clarification": False,
    }


def _extract_formula_and_steps(explanation: str, marking_scheme: str) -> tuple[str, str]:
    """Extract real Formula & Step-by-step lines from stored explanation/marking scheme (never invents)."""
    combined = f"{explanation or ''}\n{marking_scheme or ''}"
    formula = ""
    steps = []
    for ln in combined.splitlines():
        s = ln.strip()
        if not s:
            continue
        if not formula and re.match(r"^formula\s*:", s, re.I):
            formula = re.sub(r"^formula\s*:\s*", "", s, flags=re.I).strip()
        if re.match(r"^(?:formula|given|convert|substitution|calculation|final\s+answer|step\s*\d+)\s*:", s, re.I):
            steps.append(s)
    return formula, "\n".join(steps)


def _attach_provenance(res: dict, prov: dict) -> dict:
    res["answer_source_type"] = prov["answer_source_type"]
    res["answer_source_label"] = prov["answer_source_label"]
    res["answer_source_url"] = prov["answer_source_url"]
    res["verification_status"] = prov["verification_status"]
    res["extraction_confidence"] = prov["extraction_confidence"]
    formula, steps = _extract_formula_and_steps(
        prov.get("explanation") or res.get("explanation") or "",
        prov.get("marking_scheme") or "",
    )
    res["formula"] = formula
    res["solution_steps"] = steps
    return res


async def evaluate_question_answer(
    db: Session,
    question: Question,
    student_answer: str,
    answer_format: str = "text",
    image_ids: list[int] | None = None,
) -> dict:
    # STRICT RULE: ALWAYS resolve answer strictly by THIS question's own ID / 1:1 QuestionAnswer relation!
    prov = get_authoritative_answer_payload(question)
    has_key = bool(prov["has_verified_answer"] or (prov["answer_text"] and prov["answer_text"] != UNVERIFIED_DISPLAY_TEXT))

    # On-the-fly deterministic English word-formation / grammar solver when no key is stored yet!
    if not has_key and (question.subject or "").lower() == "english":
        solved = solve_grammar_transformation(question.question_text or "")
        if solved:
            ans_t, expl_t = solved
            upsert_question_answer(
                db=db,
                question=question,
                answer_text=ans_t,
                explanation=expl_t,
                answer_source_type="ai_assisted",
                answer_source_label="Rule-Based English Grammar Solver (AI-generated suggested answer)",
                verification_status=LABEL_AI_ASSISTED,
                extraction_confidence=0.90,
                match_method="rule_based_english_solver",
                log_status="ok",
                commit=True,
            )
            prov = get_authoritative_answer_payload(question)
            has_key = True

    if has_key:
        expected_text = prov["answer_text"]
        if question.question_type == "MCQ":
            res = evaluate_mcq(question, student_answer)
            res["correct_answer"] = expected_text
            res["explanation"] = prov["explanation"] or res["explanation"]
            return _attach_provenance(res, prov)
        if question.question_type == "fill_blank":
            max_marks = float(question.marks or 1)
            s_norm = re.sub(r"[^a-z0-9\u0B80-\u0BFF\s'\-]", "", (student_answer or "").strip().lower()).strip()
            e_norm = re.sub(r"[^a-z0-9\u0B80-\u0BFF\s'\-]", "", (expected_text or "").strip().lower()).strip()
            if not s_norm:
                return _attach_provenance({
                    "is_correct": False,
                    "marks_awarded": 0.0,
                    "max_marks": max_marks,
                    "evaluation_method": "fill_blank_exact",
                    "feedback": "No answer was entered for this blank.",
                    "missed_points": [f"Expected answer: {expected_text}"],
                    "correct_answer": expected_text,
                    "explanation": prov["explanation"] or f"Expected word/phrase: {expected_text}",
                    "extracted_handwriting_text": "",
                    "needs_clarification": False,
                }, prov)
            # Match exact normalized phrase OR equivalent variant (e.g. 'explanation' == 'Explanation.')
            variants = [v.strip() for v in re.split(r"\s*(?:/|\bor\b|,)\s*", e_norm) if v.strip()]
            is_ok = (s_norm == e_norm) or (s_norm in variants)
            return _attach_provenance({
                "is_correct": is_ok,
                "marks_awarded": max_marks if is_ok else 0.0,
                "max_marks": max_marks,
                "evaluation_method": "fill_blank_exact",
                "feedback": (
                    f"Correct! '{expected_text}' fits the blank grammatically and accurately."
                    if is_ok
                    else f"Incorrect. You answered '{(student_answer or '').strip()}', expected '{expected_text}'."
                ),
                "missed_points": [] if is_ok else [f"Expected: {expected_text}"],
                "correct_answer": expected_text,
                "explanation": prov["explanation"] or f"Expected word/phrase: {expected_text}",
                "extracted_handwriting_text": "",
                "needs_clarification": False,
            }, prov)
        if question.question_type == "true_false":
            max_marks = float(question.marks or 1)
            s = (student_answer or "").strip().lower()
            e = expected_text.strip().lower()
            if not s:
                return _attach_provenance({
                    "is_correct": False,
                    "marks_awarded": 0.0,
                    "max_marks": max_marks,
                    "evaluation_method": "true_false_exact",
                    "feedback": "No answer selected.",
                    "missed_points": [f"Expected: {expected_text}"],
                    "correct_answer": expected_text,
                    "explanation": prov["explanation"] or expected_text,
                    "extracted_handwriting_text": "",
                    "needs_clarification": False,
                }, prov)
            s_m = re.match(r"^(true|false|t|f)\b", s)
            e_m = re.match(r"^(true|false|t|f)\b", e)
            s_bool = ("true" if s_m.group(1) in ("true", "t") else "false") if s_m else s
            e_bool = ("true" if e_m.group(1) in ("true", "t") else "false") if e_m else e
            is_ok = bool(s_bool in ("true", "false") and e_bool in ("true", "false") and s_bool == e_bool)
            return _attach_provenance({
                "is_correct": is_ok,
                "marks_awarded": max_marks if is_ok else 0.0,
                "max_marks": max_marks,
                "evaluation_method": "true_false_exact",
                "feedback": "Correct!" if is_ok else f"Incorrect. Expected '{expected_text}'.",
                "missed_points": [] if is_ok else [f"Expected: {expected_text}"],
                "correct_answer": expected_text,
                "explanation": prov["explanation"] or expected_text,
                "extracted_handwriting_text": "",
                "needs_clarification": False,
            }, prov)

        # Grammar transformation rule-aware check (Direct <-> Indirect speech)
        gram_res = _evaluate_grammar_transformation(question, student_answer, expected_text)
        if gram_res is not None:
            gram_res["explanation"] = prov["explanation"] or gram_res["explanation"]
            return _attach_provenance(gram_res, prov)

        res = await evaluate_descriptive(db, question, student_answer, answer_format, image_ids)
        res["correct_answer"] = expected_text
        res["explanation"] = prov["explanation"] or res["explanation"]
        return _attach_provenance(res, prov)

    # NO verified answer key stored for this exact question ID!
    # NEVER pull random unrelated textbook sentences from the PDF as the "correct answer"!
    max_marks = float(question.marks or 1)
    if answer_format == "handwritten_image" and image_ids:
        chunks = retrieve_relevant_chunks(
            db=db,
            board=question.board,
            standard=question.standard,
            medium=question.medium,
            subject=question.subject,
            query=question.question_text,
            chapter_id=question.chapter_id,
            top_k=2,
        )
        res = await evaluate_handwritten_images(db, question, image_ids, "\n".join(c.content for c in chunks))
        res["correct_answer"] = UNVERIFIED_DISPLAY_TEXT
        res["requires_human_review"] = True
        return _attach_provenance(res, prov)

    cleaned = (student_answer or "").strip()
    if not cleaned:
        return _attach_provenance({
            "is_correct": False,
            "marks_awarded": 0.0,
            "max_marks": max_marks,
            "evaluation_method": "unanswered_no_key",
            "feedback": "No answer was submitted. This question does not have a verified answer key yet.",
            "missed_points": [],
            "correct_answer": UNVERIFIED_DISPLAY_TEXT,
            "explanation": "Answer not verified yet. An administrator can add or verify the official answer key.",
            "extracted_handwriting_text": "",
            "needs_clarification": False,
            "requires_human_review": False,
        }, prov)

    if has_ai_credentials():
        chunks = retrieve_relevant_chunks(
            db=db,
            board=question.board,
            standard=question.standard,
            medium=question.medium,
            subject=question.subject,
            query=question.question_text,
            chapter_id=question.chapter_id,
            top_k=3,
        )
        rag_context = "\n".join(c.content for c in chunks)
        opts_text = f"\nOptions: {question.options}" if question.options else ""
        system_prompt = (
            "You are an expert board-exam AI evaluator for 10th, 11th, and 12th standard students. "
            "No official answer key exists yet, so formulate an accurate curriculum answer specifically for THIS question ONLY "
            "(never copy unrelated sentences from the context), then evaluate the student's answer fairly with partial marks in 0.5 increments. "
            "Return strict JSON: {\"expected_answer\": str, \"marks_awarded\": float, \"is_correct\": bool, "
            "\"feedback\": str, \"missed_points\": [str], \"explanation\": str}"
        )
        user_prompt = (
            f"Board: {question.board} | Standard: {question.standard} | Subject: {question.subject} | "
            f"Type: {question.question_type} | Max Marks: {max_marks}\n"
            f"Question: {question.question_text}{opts_text}\n"
            f"Textbook Context:\n{rag_context[:1500]}\n\n"
            f"Student's Answer: {cleaned}"
        )
        try:
            res = await call_ai_json(system_prompt, user_prompt)
            if res and "marks_awarded" in res:
                marks = min(max_marks, max(0.0, _round_half(float(res["marks_awarded"]))))
                ai_prov = {
                    "answer_source_type": "ai_assisted",
                    "answer_source_label": "AI-generated suggested answer (No Official Key)",
                    "answer_source_url": None,
                    "verification_status": LABEL_AI_ASSISTED,
                    "extraction_confidence": 0.65,
                }
                return _attach_provenance({
                    "is_correct": bool(res.get("is_correct", marks >= 0.6 * max_marks)),
                    "marks_awarded": marks,
                    "max_marks": max_marks,
                    "evaluation_method": "ai_assisted_no_official_key",
                    "feedback": f"AI-generated suggested answer (not officially verified): {res.get('feedback', '')}",
                    "missed_points": list(res.get("missed_points", [])),
                    "correct_answer": str(res.get("expected_answer") or UNVERIFIED_DISPLAY_TEXT),
                    "explanation": f"AI-Assisted reference — {res.get('explanation', '')}",
                    "extracted_handwriting_text": "",
                    "needs_clarification": False,
                    "requires_human_review": True,
                }, ai_prov)
        except Exception:
            pass

    # Honest non-fabricated fallback: mark Unverified and route for review instead of guessing or leaking unrelated PDF text!
    return _attach_provenance({
        "is_correct": False,
        "marks_awarded": 0.0,
        "max_marks": max_marks,
        "evaluation_method": "unverified_requires_review",
        "feedback": "Answer not verified yet. No official answer key is stored for this question, so marks cannot be auto-awarded reliably; queued for admin review.",
        "missed_points": ["Verified answer key pending."],
        "correct_answer": UNVERIFIED_DISPLAY_TEXT,
        "explanation": "Answer not verified yet. Learnova AI never displays unrelated textbook text as an official answer.",
        "extracted_handwriting_text": "",
        "needs_clarification": True,
        "requires_human_review": True,
    }, prov)


async def generate_overall_feedback(
    board: str,
    standard: str,
    subject: str,
    percentage: float,
    correct_count: int,
    incorrect_count: int,
    unanswered_count: int,
    topic_breakdown: dict,
) -> str:
    weak_topics = [
        t for t, stats in topic_breakdown.items()
        if stats.get("max", 0) > 0 and (stats.get("obtained", 0) / stats["max"]) < 0.6
    ]
    strong_topics = [
        t for t, stats in topic_breakdown.items()
        if stats.get("max", 0) > 0 and (stats.get("obtained", 0) / stats["max"]) >= 0.75
    ]

    if has_ai_credentials():
        system_prompt = (
            "You are an encouraging academic mentor for 10th, 11th, and 12th standard students. "
            "Return strict JSON: {\"feedback\": str} with 3-4 concise sentences of actionable study advice."
        )
        user_prompt = (
            f"Board: {board}, Standard: {standard}, Subject: {subject}, Score: {percentage:.1f}%, "
            f"Correct: {correct_count}, Incorrect: {incorrect_count}, Unanswered: {unanswered_count}, "
            f"Strong Topics: {strong_topics}, Weak Topics: {weak_topics}"
        )
        try:
            res = await call_ai_json(system_prompt, user_prompt)
            if res and res.get("feedback"):
                return str(res["feedback"])
        except Exception:
            pass

    parts = [f"You scored {percentage:.1f}% in {board} {standard} Standard {subject}."]
    if percentage >= 80:
        parts.append("Outstanding command over the textbook concepts!")
    elif percentage >= 60:
        parts.append("Good effort! Revising key definitions and marking-scheme points will boost your score.")
    else:
        parts.append("Focus on revising the chapter textbook thoroughly and practising 1-mark and 2-mark key concepts.")

    if strong_topics:
        parts.append(f"Strong areas: {', '.join(strong_topics[:3])}.")
    if weak_topics:
        parts.append(f"Recommended revision topics: {', '.join(weak_topics[:3])}.")
    if unanswered_count > 0:
        parts.append(f"Try to attempt all questions — {unanswered_count} question(s) were left unanswered.")
    return " ".join(parts)
