from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Chapter, ExternalResource, PDFDocument, Question
from app.schemas import (
    GenerateQuestionsRequest,
    PracticeEvaluateRequest,
    QuestionEvaluationOut,
    QuestionPublicOut,
    normalize_board,
    normalize_medium,
    normalize_standard,
    normalize_subject,
)
from app.services.evaluator import evaluate_question_answer
from app.services.external_research import is_non_academic_resource
from app.services.rag_engine import generate_rag_questions_from_chunks, retrieve_relevant_chunks

router = APIRouter(prefix="/api/practice", tags=["Practice"])


@router.post("/generate")
async def generate_chapter_questions(
    payload: GenerateQuestionsRequest,
    db: Session = Depends(get_db),
):
    norm_subj = normalize_subject(payload.subject)
    subj_low = norm_subj.lower()
    is_lang_subj = subj_low in ("tamil", "english")
    chapter_q = (
        db.query(Chapter)
        .join(PDFDocument, Chapter.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            Chapter.id == payload.chapter_id,
            Chapter.board == payload.board,
            Chapter.standard == payload.standard,
            func.lower(Chapter.subject) == subj_low,
        )
    )
    if not is_lang_subj:
        chapter_q = chapter_q.filter(Chapter.medium == payload.medium)
    chapter = chapter_q.first()
    if not chapter:
        raise HTTPException(
            status_code=404,
            detail="Chapter not found for the selected board, standard, medium, and subject.",
        )

    q_filter = (
        db.query(Question)
        .join(PDFDocument, Question.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            Question.generated_for_student_id.is_(None),
            Question.board == payload.board,
            Question.standard == payload.standard,
            func.lower(Question.subject) == subj_low,
            Question.chapter_id == payload.chapter_id,
        )
    )
    if not is_lang_subj:
        q_filter = q_filter.filter(Question.medium == payload.medium)
    if payload.question_type:
        q_filter = q_filter.filter(Question.question_type == payload.question_type)
    if payload.question_category and payload.question_category != "all":
        q_filter = q_filter.filter(Question.question_category == payload.question_category)
    if payload.difficulty:
        q_filter = q_filter.filter(Question.difficulty == payload.difficulty)
    if payload.exam_year:
        q_filter = q_filter.filter(Question.exam_year == payload.exam_year)

    # Exclude MCQs flagged with incomplete/duplicate options from practice generation
    q_filter = q_filter.filter(
        ~func.coalesce(Question.extraction_issues, "").contains("incomplete_mcq_options"),
        ~func.coalesce(Question.extraction_issues, "").contains("duplicate_mcq_options"),
    )

    existing_questions = (
        q_filter
        .order_by(Question.source_type.desc(), Question.id)
        .limit(payload.count)
        .all()
    )

    questions_list = list(existing_questions)

    # AI-RAG generation allowed ONLY when explicitly enabled and never masqueraded as PYQ/sample paper
    can_generate_ai = (
        len(questions_list) < payload.count
        and payload.use_ai_rag_fallback
        and payload.question_type
        and payload.question_category not in ("previous_year", "sample_paper")
    )
    if can_generate_ai:
        needed = payload.count - len(questions_list)
        chunks = retrieve_relevant_chunks(
            db=db,
            board=payload.board,
            standard=payload.standard,
            medium=payload.medium,
            subject=payload.subject,
            query=f"{chapter.chapter_name} {payload.question_type}",
            chapter_id=chapter.id,
            top_k=5,
        )
        generated = await generate_rag_questions_from_chunks(
            chunks=chunks,
            board=payload.board,
            standard=payload.standard,
            medium=payload.medium,
            subject=payload.subject,
            chapter_name=chapter.chapter_name,
            question_type=payload.question_type,
            count=needed,
        )
        for item in generated:
            new_q = Question(
                pdf_id=chapter.pdf_id,
                chapter_id=chapter.id,
                board=payload.board,
                standard=payload.standard,
                medium=payload.medium,
                academic_year=chapter.academic_year,
                subject=payload.subject,
                chapter_number=chapter.chapter_number,
                chapter_name=chapter.chapter_name,
                topic=item["topic"],
                question_type=item["question_type"],
                question_category="ai_generated",
                marks=item["marks"],
                question_text=item["question_text"],
                options=item["options"],
                correct_answer=item["correct_answer"],
                marking_scheme=item["marking_scheme"],
                keywords=item["keywords"],
                explanation=item["explanation"],
                answer_source="AI Generated Answer",
                verification_status="AI Generated",
                source_type="ai_rag_generated",
            )
            db.add(new_q)
            db.flush()
            questions_list.append(new_q)
        if generated:
            db.commit()

    def _serialize_q(q_obj):
        dto = QuestionPublicOut.model_validate(q_obj)
        if getattr(q_obj, "encoding_status", "valid") == "needs_review":
            dto.verification_status = "Answer unavailable"
        if getattr(q_obj, "pdf", None) is not None:
            dto.source_pdf = q_obj.pdf.filename or ""
        return dto

    return {
        "board": payload.board,
        "standard": payload.standard,
        "medium": payload.medium,
        "subject": payload.subject,
        "chapter_id": chapter.id,
        "chapter_name": chapter.chapter_name,
        "question_type": payload.question_type,
        "question_category": payload.question_category,
        "total_returned": len(questions_list),
        "questions": [_serialize_q(q) for q in questions_list],
    }


@router.post("/evaluate", response_model=list[QuestionEvaluationOut])
async def evaluate_practice_answers(
    payload: PracticeEvaluateRequest,
    db: Session = Depends(get_db),
):
    norm_subj = normalize_subject(payload.subject)
    subj_low = norm_subj.lower()
    is_lang_subj = subj_low in ("tamil", "english")
    evaluations: list[QuestionEvaluationOut] = []
    for ans in payload.answers:
        eval_q = (
            db.query(Question)
            .join(PDFDocument, Question.pdf_id == PDFDocument.id)
            .filter(
                PDFDocument.status == "Completed",
                PDFDocument.validation_status != "rejected",
                Question.generated_for_student_id.is_(None),
                Question.id == ans.question_id,
                Question.board == payload.board,
                Question.standard == payload.standard,
                func.lower(Question.subject) == subj_low,
                Question.chapter_id == payload.chapter_id,
            )
        )
        if not is_lang_subj:
            eval_q = eval_q.filter(Question.medium == payload.medium)
        question = eval_q.first()
        if not question:
            continue

        result = await evaluate_question_answer(
            db=db,
            question=question,
            student_answer=ans.student_answer,
            answer_format=ans.answer_format,
            image_ids=ans.image_ids,
        )
        evaluations.append(
            QuestionEvaluationOut(
                question_id=question.id,
                question_text=question.question_text,
                question_type=question.question_type,
                marks_awarded=result["marks_awarded"],
                max_marks=result["max_marks"],
                is_correct=result["is_correct"],
                student_answer=ans.student_answer,
                answer_format=ans.answer_format,
                extracted_handwriting_text=result.get("extracted_handwriting_text", ""),
                needs_clarification=result.get("needs_clarification", False),
                correct_answer=result["correct_answer"],
                explanation=result["explanation"],
                feedback=result["feedback"],
                missed_points=result["missed_points"],
                evaluation_method=result["evaluation_method"],
                source_type=question.source_type,
                requires_human_review=result.get("requires_human_review", False),
                answer_source_type=str(result.get("answer_source_type") or "unavailable"),
                answer_source_label=str(result.get("answer_source_label") or "Unverified"),
                answer_source_url=result.get("answer_source_url"),
                verification_status=str(result.get("verification_status") or "Unverified"),
                extraction_confidence=float(result.get("extraction_confidence") or 0.0),
                formula=str(result.get("formula") or ""),
                solution_steps=str(result.get("solution_steps") or ""),
            )
        )
    return evaluations


@router.get("/question/{question_id}/solution")
async def get_question_solution(question_id: int, db: Session = Depends(get_db)):
    """Return authoritative answer, source provenance, and explanation strictly by question ID."""
    from app.services.answer_retrieval import (
        UNVERIFIED_DISPLAY_TEXT,
        get_authoritative_answer_payload,
        solve_grammar_transformation,
        upsert_question_answer,
        LABEL_AI_ASSISTED,
    )

    q = (
        db.query(Question)
        .join(PDFDocument, Question.pdf_id == PDFDocument.id)
        .filter(
            Question.id == question_id,
            Question.generated_for_student_id.is_(None),
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
        )
        .first()
    )
    if not q:
        raise HTTPException(status_code=404, detail="Question not found.")
    pdf = db.query(PDFDocument).filter(PDFDocument.id == q.pdf_id).first()

    prov = get_authoritative_answer_payload(q)
    # Try deterministic grammar transformer on-the-fly if English grammar Q has no answer yet
    if not prov["has_verified_answer"] and (q.subject or "").lower() == "english":
        solved = solve_grammar_transformation(q.question_text or "")
        if solved:
            ans_t, expl_t = solved
            upsert_question_answer(
                db=db,
                question=q,
                answer_text=ans_t,
                explanation=expl_t,
                answer_source_type="ai_assisted",
                answer_source_label="Rule-Based Grammar Solver (AI-Assisted)",
                verification_status=LABEL_AI_ASSISTED,
                extraction_confidence=0.88,
                match_method="rule_based_grammar_transformer",
                log_status="ok",
                commit=True,
            )
            prov = get_authoritative_answer_payload(q)

    # On-demand Gemini AI-Assisted solving + caching when no official key exists (NEVER labeled Verified Official!)
    if not prov["has_verified_answer"] and (getattr(q, "encoding_status", "valid") or "valid") != "needs_review":
        from app.services.answer_retrieval import validate_answer_for_question
        from app.services.rag_engine import call_ai_json, has_ai_credentials, retrieve_relevant_chunks

        if has_ai_credentials():
            chunks = retrieve_relevant_chunks(
                db=db,
                board=q.board,
                standard=q.standard,
                medium=q.medium,
                subject=q.subject,
                query=q.question_text,
                chapter_id=q.chapter_id,
                top_k=2,
            )
            rag_ctx = "\n".join(c.content for c in chunks)[:1500]
            opts_str = f"\nOptions: {q.options}" if q.options else ""
            sys_p = (
                "You are an expert Tamil Nadu State Board (Samacheer Kalvi) teacher for Classes 10-12 (English & Tamil medium). "
                "Solve ONLY the given question accurately. "
                "If question_type is MCQ, correct_answer MUST be the single option letter A, B, C, or D. "
                "For numerical/physics/math problems, include Formula, Given, Calculation, and Final Answer clearly in explanation. "
                "For Tamil questions or Tamil-medium questions, ALWAYS write clean UTF-8 Tamil Unicode (never legacy fonts like Bamini or Vanavil), "
                "preserving English technical terms, acronyms, formulas, and numbers accurately. "
                "Return strict JSON: {\"correct_answer\": str, \"explanation\": str, \"marking_scheme\": str}"
            )
            usr_p = (
                f"Board: {q.board} | Standard: {q.standard} | Medium: {q.medium} | Subject: {q.subject} | "
                f"Type: {q.question_type} | Marks: {q.marks}\n"
                f"Question: {q.question_text}{opts_str}\n"
                f"Optional Textbook Context (ignore if unrelated): {rag_ctx}"
            )
            try:
                ai_res = await call_ai_json(sys_p, usr_p)
                cand_ans = str((ai_res or {}).get("correct_answer") or "").strip()
                ok, cleaned, _ = validate_answer_for_question(q, cand_ans)
                if ok:
                    upsert_question_answer(
                        db=db,
                        question=q,
                        answer_text=cleaned,
                        explanation=str((ai_res or {}).get("explanation") or ""),
                        marking_scheme=str((ai_res or {}).get("marking_scheme") or ""),
                        answer_source_type="ai_assisted",
                        answer_source_url=None,
                        answer_source_label="Gemini AI-Generated Suggested Answer",
                        verification_status=LABEL_AI_ASSISTED,
                        extraction_confidence=0.80,
                        match_method="gemini_on_demand_solver",
                        is_approved=None,
                        log_status="ok",
                        log_details=f"Solved on-demand via {q.subject} Gemini AI-Assisted (validated).",
                        commit=True,
                    )
                    prov = get_authoritative_answer_payload(q)
            except Exception:
                pass

    from app.services.answer_retrieval import build_page_source_url
    ans = prov["answer_text"] if prov["has_verified_answer"] else UNVERIFIED_DISPLAY_TEXT
    option_text = ""
    if q.question_type == "MCQ" and q.options and prov["has_verified_answer"]:
        option_text = str(q.options.get(ans.upper(), ""))

    # Use verified textbook source page when available; otherwise fall back to question's own page ONLY when source PDF matches!
    raw_src_url = prov["answer_source_url"] or (pdf.source_url if pdf else None)
    tb_name = prov.get("textbook_name") or (pdf.filename if pdf and (pdf.material_category == "textbook") else "")
    src_page = prov.get("source_page") or (
        q.page_number if (pdf and raw_src_url and pdf.source_url and raw_src_url.split("#", 1)[0] == pdf.source_url.split("#", 1)[0] and q.page_number and q.page_number > 0)
        else None
    )
    src_ch_name = prov.get("source_chapter_name") or q.chapter_name or ""
    src_ch_num = prov.get("source_chapter_number") if prov.get("source_chapter_number") is not None else q.chapter_number
    src_excerpt = prov.get("source_excerpt") or ""
    page_src_url = build_page_source_url(raw_src_url, src_page)

    return {
        "question_id": q.id,
        "correct_answer": ans,
        "correct_option_text": option_text,
        "explanation": prov["explanation"],
        "marking_scheme": prov["marking_scheme"],
        "answer_source": prov["answer_source_label"],
        "answer_source_type": prov["answer_source_type"],
        "answer_source_url": page_src_url,
        "raw_source_url": raw_src_url,
        "textbook_name": tb_name,
        "chapter_name": src_ch_name,
        "chapter_number": src_ch_num,
        "source_page": src_page,
        "source_excerpt": src_excerpt,
        "verification_status": "Answer unavailable" if (getattr(q, "encoding_status", "valid") or "valid") == "needs_review" else prov["verification_status"],
        "encoding_status": getattr(q, "encoding_status", "valid") or "valid",
        "extraction_issues": getattr(q, "extraction_issues", "") or "",
        "extraction_confidence": prov["extraction_confidence"],
        "source_pdf": pdf.filename if pdf else "",
        "topic": q.topic,
        "page_number": q.page_number,
        "exam_year": q.exam_year,
        "question_category": q.question_category,
    }


@router.get("/previous-year")
def list_previous_year_questions(
    board: str = "Tamil Nadu State Board",
    standard: str = "10th",
    medium: str = "English",
    subject: str = "",
    chapter_id: Optional[int] = None,
    exam_year: str = "",
    question_type: str = "",
    question_category: str = "previous_year",
    marks: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Searchable Previous-Year & Sample Paper Question Bank (strictly separates PYQs from Sample/AI Qs)."""
    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
        med = normalize_medium(medium)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if question_category not in ("previous_year", "sample_paper"):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid question_category '{question_category}'. Allowed values: previous_year, sample_paper.",
        )
    allowed_cat = question_category

    norm_subj = normalize_subject(subject)
    is_lang_subj = norm_subj.lower() in ("tamil", "english") if norm_subj else False
    q = (
        db.query(Question)
        .join(PDFDocument, Question.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            Question.generated_for_student_id.is_(None),
            Question.board == brd,
            Question.standard == std,
            Question.question_category == allowed_cat,
        )
    )
    if norm_subj:
        q = q.filter(func.lower(Question.subject) == norm_subj.lower())
        if not is_lang_subj:
            q = q.filter(Question.medium == med)
    else:
        from sqlalchemy import or_
        q = q.filter(or_(Question.medium == med, Question.subject.in_(["Tamil", "English"])))
    if chapter_id is not None:
        q = q.filter(Question.chapter_id == chapter_id)
    if exam_year.strip():
        q = q.filter(Question.exam_year == exam_year.strip())
    # Collect available marks & question types BEFORE applying marks/question_type filters
    all_scope_rows = q.all()
    available_marks = sorted({int(r.marks) for r in all_scope_rows if r.marks is not None})
    available_qtypes = sorted({r.question_type for r in all_scope_rows if r.question_type})

    if question_type.strip():
        q = q.filter(Question.question_type == question_type.strip())
    if marks is not None:
        q = q.filter(Question.marks == marks)

    def _qno_sort_key(r: Question):
        m = str(r.question_number or "").strip()
        return (-(int(r.exam_year) if (r.exam_year or "").isdigit() else 0), r.chapter_number or 0, 0 if m.isdigit() else 1, int(m) if m.isdigit() else 9999, m, r.id)

    rows = sorted(q.all(), key=_qno_sort_key)[:300]
    available_years = sorted({r.exam_year for r in all_scope_rows if r.exam_year}, reverse=True)
    pdf_map = {
        p.id: (p.filename, p.source_url, p.source_domain)
        for p in db.query(PDFDocument).filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected").all()
    }

    # Strictly scope official_paper_links to matching board, standard, medium, subject & category
    ext_q = db.query(ExternalResource).filter(
        ExternalResource.board == brd,
        ExternalResource.standard == std,
        ExternalResource.medium == med,
        ExternalResource.material_category == allowed_cat,
        ExternalResource.validation_status != "rejected",
    )
    if norm_subj:
        ext_q = ext_q.filter(func.lower(ExternalResource.subject) == norm_subj.lower())
    ext_papers = [
        e
        for e in ext_q.order_by(ExternalResource.discovered_at.desc()).limit(30).all()
        if not is_non_academic_resource(e.title, e.source_url)
    ][:15]

    from app.services.answer_retrieval import build_page_source_url
    return {
        "question_category": allowed_cat,
        "available_years": available_years,
        "available_marks": available_marks,
        "available_question_types": available_qtypes,
        "total_matching": len(rows),
        "questions": [
            {
                "id": r.id,
                "board": r.board,
                "standard": r.standard,
                "medium": r.medium,
                "subject": r.subject,
                "chapter_number": (r.answer_record.source_chapter_number if r.answer_record and r.answer_record.source_chapter_number is not None else r.chapter_number),
                "chapter_name": (r.answer_record.source_chapter_name if r.answer_record and r.answer_record.source_chapter_name else r.chapter_name),
                "question_number": r.question_number,
                "question_type": r.question_type,
                "question_category": r.question_category,
                "marks": r.marks,
                "exam_year": r.exam_year,
                "topic": r.topic,
                "question_text": r.question_text,
                "options": r.options,
                "correct_answer": r.correct_answer,
                "correct_option_text": (
                    str(r.options.get((r.correct_answer or "").strip().upper(), ""))
                    if r.question_type == "MCQ" and isinstance(r.options, dict) and r.correct_answer
                    else ""
                ),
                "explanation": r.explanation,
                "answer_source": (r.answer_record.answer_source_label if r.answer_record else (r.answer_source_name or r.verification_status)),
                "textbook_name": (r.answer_record.textbook_name if r.answer_record and r.answer_record.textbook_name else ""),
                "source_page": (
                    r.answer_record.source_page
                    if r.answer_record and r.answer_record.source_page
                    else (r.page_number if r.page_number and r.page_number > 0 else None)
                ),
                "source_excerpt": (r.answer_record.source_excerpt if r.answer_record and r.answer_record.source_excerpt else ""),
                "verification_status": "Answer unavailable" if (getattr(r, "encoding_status", "valid") or "valid") == "needs_review" else r.verification_status,
                "encoding_status": getattr(r, "encoding_status", "valid") or "valid",
                "extraction_issues": getattr(r, "extraction_issues", "") or "",
                "page_number": r.page_number,
                "source_type": r.source_type,
                "source_pdf": pdf_map.get(r.pdf_id, ("", None, None))[0],
                "source_url": build_page_source_url(
                    (r.answer_record.answer_source_url if r.answer_record and r.answer_record.answer_source_url else pdf_map.get(r.pdf_id, ("", None, None))[1]),
                    (r.answer_record.source_page if r.answer_record and r.answer_record.source_page else r.page_number),
                ),
                "source_domain": pdf_map.get(r.pdf_id, ("", None, None))[2],
            }
            for r in rows
        ],
        "official_paper_links": [
            {
                "title": e.title,
                "source_url": e.source_url,
                "source_domain": e.source_domain,
                "material_category": e.material_category,
                "exam_year": e.exam_year,
            }
            for e in ext_papers
        ],
    }
