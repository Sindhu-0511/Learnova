import random
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AnswerReview,
    Chapter,
    ImportJob,
    MockTest,
    MockTestQuestion,
    MockTestResult,
    PDFDocument,
    Question,
    Student,
    StudentResponse,
    UploadedAnswerImage,
)
from app.services.achievements import evaluate_and_award_mock_test_achievements
from app.schemas import (
    MockTestAutosaveRequest,
    MockTestCreateRequest,
    MockTestResultOut,
    MockTestStartOut,
    MockTestSubmitRequest,
    QuestionEvaluationOut,
    QuestionPublicOut,
    normalize_subject,
)
from app.services.auth import get_optional_student
from app.services.evaluator import evaluate_question_answer, generate_overall_feedback
from app.services.resource_importer import enqueue_resource_fetch_job

router = APIRouter(prefix="/api/mock-tests", tags=["Mock Tests"])


@router.get("/history")
def get_mock_test_history(
    student_id: Optional[int] = None,
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    q = db.query(MockTestResult)
    if current_student is not None:
        q = q.filter(MockTestResult.student_id == current_student.id)
    elif student_id is not None:
        target = db.query(Student).filter(Student.id == student_id).first()
        if target and target.password_hash:
            raise HTTPException(status_code=401, detail="Authentication required to view this student's history.")
        q = q.filter(MockTestResult.student_id == student_id)
    else:
        q = q.filter(MockTestResult.student_id.is_(None))
    results = q.order_by(MockTestResult.evaluated_at.desc()).limit(30).all()
    return [
        {
            "mock_test_id": r.mock_test_id,
            "board": r.board,
            "standard": r.standard,
            "medium": r.medium,
            "subject": r.subject,
            "total_marks": r.total_marks,
            "marks_obtained": r.marks_obtained,
            "percentage": r.percentage,
            "correct_count": r.correct_count,
            "incorrect_count": r.incorrect_count,
            "unanswered_count": r.unanswered_count,
            "time_taken_seconds": r.time_taken_seconds or 0,
            "evaluated_at": r.evaluated_at,
        }
        for r in results
    ]


@router.post("/start", response_model=MockTestStartOut)
async def start_mock_test(
    payload: MockTestCreateRequest,
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    # Enforce student ownership when authenticated, and block spoofing password-protected accounts
    effective_student_id = payload.student_id
    if current_student is not None:
        if payload.student_id is not None and payload.student_id != current_student.id:
            raise HTTPException(status_code=403, detail="Cannot start a mock test on behalf of another student.")
        effective_student_id = current_student.id
    elif payload.student_id is not None:
        owner = db.query(Student).filter(Student.id == payload.student_id).first()
        if owner and owner.password_hash:
            raise HTTPException(status_code=401, detail="Authentication required to start a mock test for this student account.")

    norm_subj = normalize_subject(payload.subject)
    subj_low = norm_subj.lower()
    is_lang_subj = subj_low in ("tamil", "english")

    # Query ONLY verified shared questions (exclude private student AI questions!) from Completed, non-quarantined PDFs
    q = (
        db.query(Question)
        .join(PDFDocument, Question.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            PDFDocument.archived == False,  # noqa: E712
            Question.generated_for_student_id.is_(None),
            Question.board == payload.board,
            Question.standard == payload.standard,
            func.lower(Question.subject) == subj_low,
        )
    )
    if not is_lang_subj:
        q = q.filter(Question.medium == payload.medium)

    chapter_name = None
    if payload.test_mode == "chapter":
        chap_ids = payload.chapter_ids or ([payload.chapter_id] if payload.chapter_id else [])
        if chap_ids:
            ch_q = (
                db.query(Chapter)
                .join(PDFDocument, Chapter.pdf_id == PDFDocument.id)
                .filter(
                    PDFDocument.status == "Completed",
                    PDFDocument.validation_status != "rejected",
                    Chapter.id.in_(chap_ids),
                    Chapter.board == payload.board,
                    Chapter.standard == payload.standard,
                    func.lower(Chapter.subject) == subj_low,
                )
            )
            if not is_lang_subj:
                ch_q = ch_q.filter(Chapter.medium == payload.medium)
            chapters = ch_q.all()
            if not chapters:
                raise HTTPException(
                    status_code=404,
                    detail="Selected chapter(s) not found or quarantined for this board, standard, medium & subject.",
                )
            chapter_name = ", ".join(f"Ch {c.chapter_number}: {c.chapter_name}" for c in chapters)
            q = q.filter(Question.chapter_id.in_([c.id for c in chapters]))
        else:
            # Allow chapter mode without chapter_id to trigger dynamic discovery if subject has no data yet
            has_any_for_subj = q.first() is not None
            if has_any_for_subj:
                raise HTTPException(
                    status_code=400,
                    detail="Please select at least one chapter for chapter-wise mock tests.",
                )

    if payload.question_types:
        q = q.filter(Question.question_type.in_(payload.question_types))
    else:
        # Exclude reference-only grammar explanation notes from timed exam auto-selection
        q = q.filter(Question.question_type != "grammar_note")

    # Exclude MCQs explicitly flagged as incomplete or duplicate options during Phase 5 QA
    q = q.filter(
        ~func.coalesce(Question.extraction_issues, "").contains("incomplete_mcq_options"),
        ~func.coalesce(Question.extraction_issues, "").contains("duplicate_mcq_options"),
    )

    pool = q.all()
    if not pool:
        now_utc = datetime.now(timezone.utc)
        recent_cutoff = now_utc - timedelta(minutes=10)
        transient_cooldown_cutoff = now_utc - timedelta(seconds=15)
        active_job = (
            db.query(ImportJob)
            .filter(
                ImportJob.board == payload.board,
                ImportJob.standard == payload.standard,
                ImportJob.medium == payload.medium,
                func.lower(ImportJob.subject) == subj_low,
                ImportJob.status.in_(["Pending", "Discovering", "Downloading", "Processing"]),
            )
            .order_by(ImportJob.created_at.desc())
            .first()
        )
        if active_job:
            return JSONResponse(
                status_code=202,
                content={
                    "status": active_job.status,
                    "job_id": active_job.id,
                    "progress_percent": active_job.progress_percent or 10,
                    "current_step": active_job.current_step or "Fetching official educational resources...",
                    "message": (
                        f"Official resource discovery and import is already running for "
                        f"{payload.board} {payload.standard} {payload.medium} {norm_subj}."
                    ),
                    "poll_url": f"/api/resources/jobs/{active_job.id}",
                    "board": payload.board,
                    "standard": payload.standard,
                    "medium": payload.medium,
                    "subject": norm_subj,
                },
            )

        # Check if user requested a specific question_type/chapter filter that simply has 0 rows even though PDFs exist
        any_subject_q = (
            db.query(Question.id)
            .join(PDFDocument, Question.pdf_id == PDFDocument.id)
            .filter(
                PDFDocument.status == "Completed",
                PDFDocument.validation_status != "rejected",
                Question.generated_for_student_id.is_(None),
                Question.board == payload.board,
                Question.standard == payload.standard,
                Question.medium == payload.medium,
                func.lower(Question.subject) == subj_low,
            )
            .first()
        )
        if any_subject_q is not None and (payload.question_types or payload.test_mode == "chapter"):
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "no_matching_filter_questions",
                    "message": (
                        f"No questions matched your selected filters (chapter/question type) for "
                        f"{payload.board} {payload.standard} {payload.medium} {norm_subj}. "
                        f"Try selecting all question types or full-syllabus mode."
                    ),
                    "board": payload.board,
                    "standard": payload.standard,
                    "medium": payload.medium,
                    "subject": norm_subj,
                },
            )

        # Do NOT lock out retries for 10 min on SourceUnavailable/Failed — only apply a short 15s cooldown!
        recent_done = (
            db.query(ImportJob)
            .filter(
                ImportJob.board == payload.board,
                ImportJob.standard == payload.standard,
                ImportJob.medium == payload.medium,
                func.lower(ImportJob.subject) == subj_low,
                ImportJob.status.in_(["Completed", "NoResults", "PartialSuccess"]),
                ImportJob.created_at >= recent_cutoff,
            )
            .order_by(ImportJob.created_at.desc())
            .first()
        )
        recent_unavailable = (
            db.query(ImportJob)
            .filter(
                ImportJob.board == payload.board,
                ImportJob.standard == payload.standard,
                ImportJob.medium == payload.medium,
                func.lower(ImportJob.subject) == subj_low,
                ImportJob.status.in_(["SourceUnavailable", "Failed"]),
                ImportJob.created_at >= transient_cooldown_cutoff,
            )
            .order_by(ImportJob.created_at.desc())
            .first()
        )
        if recent_unavailable:
            summary = recent_unavailable.result_summary or {}
            failed_domains = summary.get("failed_domains", [])
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "source_unavailable",
                    "error_kind": summary.get("error_kind", "source_unavailable"),
                    "retryable": True,
                    "failed_domains": failed_domains,
                    "message": (
                        recent_unavailable.current_step
                        or f"Official sources could not be reached for {payload.board} {payload.standard} {payload.medium} {norm_subj}."
                    ),
                    "board": payload.board,
                    "standard": payload.standard,
                    "medium": payload.medium,
                    "subject": norm_subj,
                    "job_id": recent_unavailable.id,
                    "job_status": recent_unavailable.status,
                    "checked_sources": summary.get("queried_sources") or summary.get("sources_checked", []),
                    "adapter_health": summary.get("adapter_health", []),
                    "details": recent_unavailable.error_message or recent_unavailable.current_step,
                },
            )

        if recent_done:
            summary = recent_done.result_summary or {}
            had_net_err = bool(summary.get("error_kind") in ("dns_error", "tls_error", "timeout", "http_error"))
            if had_net_err:
                raise HTTPException(
                    status_code=503,
                    detail={
                        "error": "source_unavailable",
                        "error_kind": summary.get("error_kind"),
                        "retryable": True,
                        "failed_domains": summary.get("failed_domains", []),
                        "message": recent_done.current_step or f"Official source error occurred for {norm_subj}.",
                        "board": payload.board,
                        "standard": payload.standard,
                        "medium": payload.medium,
                        "subject": norm_subj,
                        "job_id": recent_done.id,
                        "job_status": recent_done.status,
                        "checked_sources": summary.get("queried_sources") or summary.get("sources_checked", []),
                        "adapter_health": summary.get("adapter_health", []),
                        "details": recent_done.error_message or recent_done.current_step,
                    },
                )
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "resource_unavailable",
                    "retryable": True,
                    "message": (
                        f"Official discovery completed for {payload.board} {payload.standard} "
                        f"{payload.medium} {norm_subj}, but no verified questions could be imported yet."
                    ),
                    "board": payload.board,
                    "standard": payload.standard,
                    "medium": payload.medium,
                    "subject": norm_subj,
                    "job_id": recent_done.id,
                    "job_status": recent_done.status,
                    "checked_sources": summary.get("queried_sources") or summary.get("sources_checked", []),
                    "details": recent_done.error_message or recent_done.current_step,
                },
            )

        # Dynamically kick off external official resource discovery -> download -> parse -> import!
        job, _ = enqueue_resource_fetch_job(
            db=db,
            board=payload.board,
            standard=payload.standard,
            medium=payload.medium,
            subject=norm_subj,
            category="all",
            max_files=3,
        )
        return JSONResponse(
            status_code=202,
            content={
                "status": job.status,
                "job_id": job.id,
                "progress_percent": job.progress_percent or 5,
                "current_step": job.current_step or "Queued official resource discovery...",
                "message": (
                    f"No verified questions cached yet for {payload.board} {payload.standard} "
                    f"{payload.medium} {norm_subj}. Fetching official textbooks and question papers now."
                ),
                "poll_url": f"/api/resources/jobs/{job.id}",
                "board": payload.board,
                "standard": payload.standard,
                "medium": payload.medium,
                "subject": norm_subj,
            },
        )

    # Exclude corrupted / needs_review / merged / incomplete paragraph questions from mock tests
    clean_pool = [
        item for item in pool
        if (getattr(item, "encoding_status", "valid") or "valid") != "needs_review"
        and len((item.question_text or "").strip()) >= 10
        and len((item.question_text or "").strip()) <= 850
    ]
    dropped_corrupted = len(pool) - len(clean_pool)
    if clean_pool:
        pool = clean_pool
        target = min(payload.num_questions, len(pool))

    # Deduplicate by normalized question text
    _seen_mt: set[str] = set()
    _dedup_pool = []
    for item in pool:
        nk = " ".join((item.question_text or "").lower().split())[:180]
        if nk not in _seen_mt:
            _seen_mt.add(nk)
            _dedup_pool.append(item)
    pool = _dedup_pool
    target = min(payload.num_questions, len(pool))

    # CRITICAL ANSWER-ACCURACY PRIORITY:
    # Always prioritize questions that have a verified / authoritative answer stored for their exact ID!
    verified_pool = [
        item for item in pool
        if (item.correct_answer or "").strip()
        and (item.verification_status or "Answer unavailable") not in ("Unverified", "Answer unavailable")
    ]
    unverified_pool = [item for item in pool if item not in verified_pool]
    active_pool = verified_pool if len(verified_pool) >= target else (verified_pool + unverified_pool)
    if payload.exam_mode == "board_pattern":
        # Mode A: Board Exam Pattern Mock Test - prioritise verified PYQs, then sample papers, then textbook/exercise
        pyqs = [item for item in active_pool if item.question_category == "previous_year"]
        samples = [item for item in active_pool if item.question_category == "sample_paper"]
        others = [item for item in active_pool if item.question_category not in ("previous_year", "sample_paper", "ai_generated")]
        random.shuffle(pyqs)
        random.shuffle(samples)
        random.shuffle(others)
        ordered_pool = pyqs + samples + others

        buckets: dict[str, list[Question]] = {}
        for item in ordered_pool:
            buckets.setdefault(item.question_type, []).append(item)

        selected = []
        section_order = ["MCQ", "1_mark", "fill_blank", "true_false", "2_mark", "3_mark", "4_mark", "5_mark", "10_mark"]
        while len(selected) < target and any(buckets.values()):
            for sec in section_order:
                if buckets.get(sec) and len(selected) < target:
                    selected.append(buckets[sec].pop(0))
    else:
        mcqs = [item for item in active_pool if item.question_type in ("MCQ", "fill_blank", "true_false")]
        desc = [item for item in active_pool if item.question_type not in ("MCQ", "fill_blank", "true_false")]
        random.shuffle(mcqs)
        random.shuffle(desc)

        if payload.test_mode == "full_syllabus":
            by_chap: dict[int, list[Question]] = {}
            for item in active_pool:
                by_chap.setdefault(item.chapter_id, []).append(item)
            for items in by_chap.values():
                random.shuffle(items)
            selected = []
            chap_keys = list(by_chap.keys())
            random.shuffle(chap_keys)
            while len(selected) < target and any(by_chap.values()):
                for ck in chap_keys:
                    if by_chap[ck] and len(selected) < target:
                        selected.append(by_chap[ck].pop())
        else:
            mcq_target = min(len(mcqs), max(1, target // 2)) if mcqs and desc else min(len(mcqs), target)
            selected = mcqs[:mcq_target] + desc[: target - mcq_target]
            if len(selected) < target:
                remaining = [item for item in active_pool if item not in selected]
                random.shuffle(remaining)
                selected.extend(remaining[: target - len(selected)])

    # Re-ensure verified questions take top slots if unverified leaked ahead during balancing
    verified_sel = [item for item in selected if item in verified_pool]
    unverified_sel = [item for item in selected if item not in verified_pool]
    if len(verified_pool) >= target and unverified_sel:
        selected = verified_pool[:target]
    else:
        selected = verified_sel + unverified_sel

    if payload.target_total_marks:
        selected_marks = []
        running = 0
        for item in selected:
            if running + item.marks <= payload.target_total_marks or not selected_marks:
                selected_marks.append(item)
                running += item.marks
        selected = selected_marks

    random.shuffle(selected)
    total_marks = float(sum(item.marks for item in selected))
    unverified_in_test = sum(
        1 for item in selected
        if not (item.correct_answer or "").strip()
        or (item.verification_status or "Answer unavailable") in ("Unverified", "Answer unavailable")
    )
    shortage_parts = []
    if len(selected) < payload.num_questions:
        shortage_parts.append(
            f"Requested {payload.num_questions} question(s), but only {len(selected)} "
            f"question(s) are currently stored for {payload.board} {payload.standard} {payload.medium} {payload.subject}."
        )
    if unverified_in_test > 0:
        shortage_parts.append(
            f"{unverified_in_test} of {len(selected)} question(s) do not yet have a verified answer key and will be flagged for review rather than auto-graded with unverified text."
        )
    shortage_note = " ".join(shortage_parts)

    dur_secs = int(payload.duration_minutes) * 60
    started_at = datetime.now(timezone.utc)
    ends_at = started_at + timedelta(seconds=dur_secs)
    mock_test = MockTest(
        student_id=effective_student_id,
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        subject=norm_subj,
        test_mode=payload.test_mode,
        exam_mode=payload.exam_mode,
        exam_scope=payload.exam_scope or ("full_syllabus" if payload.test_mode == "full_syllabus" else "selected_chapters"),
        selected_chapters=payload.chapter_ids or ([payload.chapter_id] if payload.chapter_id else []),
        chapter_id=(payload.chapter_ids[0] if payload.chapter_ids else payload.chapter_id) if payload.test_mode == "chapter" else None,
        chapter_name=chapter_name,
        total_questions=len(selected),
        total_marks=total_marks,
        duration_minutes=payload.duration_minutes,
        duration_seconds=dur_secs,
        started_at=started_at,
        ends_at=ends_at,
        status="in_progress",
    )
    db.add(mock_test)
    db.flush()

    for idx, question in enumerate(selected):
        db.add(
            MockTestQuestion(
                mock_test_id=mock_test.id,
                question_id=question.id,
                order_index=idx,
            )
        )

    db.commit()
    db.refresh(mock_test)

    return MockTestStartOut(
        mock_test_id=mock_test.id,
        board=mock_test.board,
        standard=mock_test.standard,
        medium=mock_test.medium,
        subject=mock_test.subject,
        test_mode=mock_test.test_mode,
        chapter_name=mock_test.chapter_name,
        total_questions=mock_test.total_questions,
        total_marks=mock_test.total_marks,
        duration_minutes=mock_test.duration_minutes,
        duration_seconds=mock_test.duration_seconds,
        ends_at=mock_test.ends_at,
        exam_scope=mock_test.exam_scope or "full_syllabus",
        started_at=mock_test.started_at,
        shortage_note=shortage_note,
        questions=[QuestionPublicOut.model_validate(item) for item in selected],
    )


@router.post("/{mock_test_id}/autosave")
def autosave_mock_test(
    mock_test_id: int,
    payload: MockTestAutosaveRequest,
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    mock_test = db.query(MockTest).filter(MockTest.id == mock_test_id).first()
    if not mock_test:
        raise HTTPException(status_code=404, detail="Mock test not found.")
    if current_student is not None and mock_test.student_id not in (None, current_student.id):
        raise HTTPException(status_code=403, detail="You can only auto-save your own mock test.")
    if current_student is None and mock_test.student_id is not None:
        owner = db.query(Student).filter(Student.id == mock_test.student_id).first()
        if owner and owner.password_hash:
            raise HTTPException(status_code=401, detail="Authentication required.")
    if mock_test.status == "submitted":
        raise HTTPException(status_code=409, detail="Mock test has already been submitted.")
    now = datetime.now(timezone.utc)
    mock_test.auto_saved_draft = {
        str(item.question_id): item.model_dump() for item in payload.answers
    }
    mock_test.auto_saved_at = now
    db.commit()
    return {"saved": True, "auto_saved_at": now.isoformat(), "answers_count": len(payload.answers)}


@router.post("/{mock_test_id}/submit", response_model=MockTestResultOut)
async def submit_mock_test(
    mock_test_id: int,
    payload: MockTestSubmitRequest,
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    mock_test = db.query(MockTest).filter(MockTest.id == mock_test_id).first()
    if not mock_test:
        raise HTTPException(status_code=404, detail="Mock test not found.")
    if current_student is not None and mock_test.student_id not in (None, current_student.id):
        raise HTTPException(status_code=403, detail="You can only submit your own mock test.")
    if current_student is None and mock_test.student_id is not None:
        owner = db.query(Student).filter(Student.id == mock_test.student_id).first()
        if owner and owner.password_hash:
            raise HTTPException(status_code=401, detail="Authentication required to submit this mock test.")

    if mock_test.status == "submitted" and mock_test.result:
        raise HTTPException(
            status_code=409,
            detail="This mock test has already been submitted. Duplicate submissions are prevented.",
        )

    answer_map = {item.question_id: item for item in payload.answers}

    total_marks = 0.0
    marks_obtained = 0.0
    correct_count = 0
    incorrect_count = 0
    unanswered_count = 0
    topic_breakdown: dict[str, dict[str, float]] = {}
    chapter_breakdown: dict[str, dict[str, float]] = {}
    evaluations: list[QuestionEvaluationOut] = []

    pending_review_count = 0
    for mtq in mock_test.test_questions:
        question = mtq.question
        ans_item = answer_map.get(question.id)
        student_ans = ans_item.student_answer if ans_item else ""
        answer_format = ans_item.answer_format if ans_item else "text"
        image_ids = ans_item.image_ids if ans_item else []

        eval_res = await evaluate_question_answer(
            db=db,
            question=question,
            student_answer=student_ans,
            answer_format=answer_format,
            image_ids=image_ids,
        )

        requires_review = bool(eval_res.get("requires_human_review", False))
        img_paths = []
        if image_ids:
            imgs = db.query(UploadedAnswerImage).filter(UploadedAnswerImage.id.in_(image_ids)).all()
            img_paths = [i.stored_path for i in imgs]
            if any(i.ocr_status in ("low_confidence", "unavailable") for i in imgs):
                requires_review = True
        if requires_review:
            pending_review_count += 1

        total_marks += eval_res["max_marks"]
        marks_obtained += eval_res["marks_awarded"]

        has_answer = bool((student_ans or "").strip()) or bool(image_ids)
        if not has_answer:
            unanswered_count += 1
        elif eval_res["is_correct"]:
            correct_count += 1
        else:
            incorrect_count += 1

        topic_key = question.topic or "General"
        topic_breakdown.setdefault(topic_key, {"obtained": 0.0, "max": 0.0})
        topic_breakdown[topic_key]["obtained"] += eval_res["marks_awarded"]
        topic_breakdown[topic_key]["max"] += eval_res["max_marks"]

        chap_key = f"Ch {question.chapter_number}"
        chapter_breakdown.setdefault(chap_key, {"obtained": 0.0, "max": 0.0})
        chapter_breakdown[chap_key]["obtained"] += eval_res["marks_awarded"]
        chapter_breakdown[chap_key]["max"] += eval_res["max_marks"]

        sr = StudentResponse(
            mock_test_id=mock_test.id,
            question_id=question.id,
            student_answer=student_ans,
            answer_format=answer_format,
            extracted_handwriting_text=eval_res.get("extracted_handwriting_text", ""),
            image_paths=img_paths,
            is_correct=eval_res["is_correct"],
            marks_awarded=eval_res["marks_awarded"],
            max_marks=eval_res["max_marks"],
            evaluation_method=eval_res["evaluation_method"],
            feedback=eval_res["feedback"],
            missed_points=eval_res["missed_points"],
            correct_answer_snapshot=eval_res["correct_answer"],
            explanation_snapshot=eval_res["explanation"],
            answer_source_snapshot=str(eval_res.get("answer_source_label") or eval_res.get("answer_source_type") or "Unverified")[:120],
            answer_source_url_snapshot=eval_res.get("answer_source_url") or "",
            verification_status_snapshot=str(eval_res.get("verification_status") or "Unverified")[:40],
            extraction_confidence_snapshot=float(eval_res.get("extraction_confidence") or 0.0),
        )
        db.add(sr)
        db.flush()

        if requires_review:
            db.add(
                AnswerReview(
                    mock_test_id=mock_test.id,
                    student_response_id=sr.id,
                    question_id=question.id,
                    student_id=mock_test.student_id,
                    status="pending",
                    reason="Low-confidence OCR or ambiguous descriptive response requires admin review.",
                    proposed_marks=eval_res["marks_awarded"],
                )
            )

        evaluations.append(
            QuestionEvaluationOut(
                question_id=question.id,
                question_text=question.question_text,
                question_type=question.question_type,
                marks_awarded=eval_res["marks_awarded"],
                max_marks=eval_res["max_marks"],
                is_correct=eval_res["is_correct"],
                student_answer=student_ans,
                answer_format=answer_format,
                extracted_handwriting_text=eval_res.get("extracted_handwriting_text", ""),
                needs_clarification=eval_res.get("needs_clarification", False),
                correct_answer=eval_res["correct_answer"],
                explanation=eval_res["explanation"],
                feedback=eval_res["feedback"],
                missed_points=eval_res["missed_points"],
                evaluation_method=eval_res["evaluation_method"],
                source_type=question.source_type,
                requires_human_review=requires_review,
                answer_source_type=str(eval_res.get("answer_source_type") or "unavailable"),
                answer_source_label=str(eval_res.get("answer_source_label") or "Unverified"),
                answer_source_url=eval_res.get("answer_source_url"),
                verification_status=str(eval_res.get("verification_status") or "Unverified"),
                extraction_confidence=float(eval_res.get("extraction_confidence") or 0.0),
                formula=str(eval_res.get("formula") or ""),
                solution_steps=str(eval_res.get("solution_steps") or ""),
            )
        )

    percentage = round((marks_obtained / total_marks) * 100, 2) if total_marks > 0 else 0.0
    ai_feedback = await generate_overall_feedback(
        board=mock_test.board,
        standard=mock_test.standard,
        subject=mock_test.subject,
        percentage=percentage,
        correct_count=correct_count,
        incorrect_count=incorrect_count,
        unanswered_count=unanswered_count,
        topic_breakdown=topic_breakdown,
    )

    mock_test.status = "submitted"
    submitted_now = datetime.now(timezone.utc)
    mock_test.submitted_at = submitted_now
    started = mock_test.started_at
    if started and started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    time_taken = max(1, int((submitted_now - started).total_seconds())) if started else 0

    result = MockTestResult(
        mock_test_id=mock_test.id,
        student_id=mock_test.student_id,
        board=mock_test.board,
        standard=mock_test.standard,
        medium=mock_test.medium,
        subject=mock_test.subject,
        total_marks=total_marks,
        marks_obtained=marks_obtained,
        percentage=percentage,
        correct_count=correct_count,
        incorrect_count=incorrect_count,
        unanswered_count=unanswered_count,
        time_taken_seconds=time_taken,
        ai_performance_feedback=ai_feedback,
        topic_breakdown=topic_breakdown,
        chapter_breakdown=chapter_breakdown,
    )
    db.add(result)
    db.flush()
    earned_achievements = (
        evaluate_and_award_mock_test_achievements(db, result)
        if pending_review_count == 0
        else []
    )
    db.commit()
    db.refresh(result)

    return MockTestResultOut(
        mock_test_id=mock_test.id,
        student_id=mock_test.student_id,
        board=result.board,
        standard=result.standard,
        medium=result.medium,
        subject=result.subject,
        total_marks=result.total_marks,
        marks_obtained=result.marks_obtained,
        percentage=result.percentage,
        correct_count=result.correct_count,
        incorrect_count=result.incorrect_count,
        unanswered_count=result.unanswered_count,
        time_taken_seconds=result.time_taken_seconds or 0,
        ai_performance_feedback=result.ai_performance_feedback,
        topic_breakdown=result.topic_breakdown,
        chapter_breakdown=result.chapter_breakdown or {},
        evaluated_at=result.evaluated_at,
        student_name=mock_test.student.name if mock_test.student else "Guest Student",
        evaluation_status="pending_review" if pending_review_count > 0 else "finalized",
        earned_achievements=earned_achievements,
        question_evaluations=evaluations,
    )


@router.get("/{mock_test_id}/result", response_model=MockTestResultOut)
def get_mock_test_result(
    mock_test_id: int,
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    mock_test = db.query(MockTest).filter(MockTest.id == mock_test_id).first()
    if not mock_test:
        raise HTTPException(status_code=404, detail="Mock test not found.")
    if current_student is not None and mock_test.student_id not in (None, current_student.id):
        raise HTTPException(status_code=403, detail="You can only view your own mock test results.")
    if current_student is None and mock_test.student_id is not None:
        owner = db.query(Student).filter(Student.id == mock_test.student_id).first()
        if owner and owner.password_hash:
            raise HTTPException(status_code=401, detail="Authentication required to view this mock test result.")
    if mock_test.status != "submitted" or not mock_test.result:
        raise HTTPException(status_code=403, detail="Results are hidden until the mock test is submitted.")
    return _build_result_response(mock_test, db)


def _build_result_response(mock_test: MockTest, db: Session) -> MockTestResultOut:
    from app.services.evaluator import _extract_formula_and_steps

    result = mock_test.result
    responses = db.query(StudentResponse).filter(StudentResponse.mock_test_id == mock_test.id).all()
    evaluations = []
    for r in responses:
        formula, steps = _extract_formula_and_steps(
            r.explanation_snapshot or "",
            (r.question.marking_scheme or "") if r.question else "",
        )
        evaluations.append(
            QuestionEvaluationOut(
                question_id=r.question_id,
                question_text=r.question.question_text if r.question else "",
                question_type=r.question.question_type if r.question else "1_mark",
                marks_awarded=r.marks_awarded,
                max_marks=r.max_marks,
                is_correct=r.is_correct,
                student_answer=r.student_answer,
                answer_format=r.answer_format or "text",
                extracted_handwriting_text=r.extracted_handwriting_text or "",
                needs_clarification=False,
                correct_answer=r.correct_answer_snapshot,
                explanation=r.explanation_snapshot,
                feedback=r.feedback,
                missed_points=r.missed_points or [],
                evaluation_method=r.evaluation_method,
                source_type=r.question.source_type if r.question else "pdf_extracted",
                answer_source_label=getattr(r, "answer_source_snapshot", "") or "Unverified",
                answer_source_url=getattr(r, "answer_source_url_snapshot", "") or None,
                verification_status=getattr(r, "verification_status_snapshot", "") or "Unverified",
                extraction_confidence=float(getattr(r, "extraction_confidence_snapshot", 0.0) or 0.0),
                formula=formula,
                solution_steps=steps,
            )
        )
    return MockTestResultOut(
        mock_test_id=mock_test.id,
        student_id=mock_test.student_id,
        board=result.board,
        standard=result.standard,
        medium=result.medium,
        subject=result.subject,
        total_marks=result.total_marks,
        marks_obtained=result.marks_obtained,
        percentage=result.percentage,
        correct_count=result.correct_count,
        incorrect_count=result.incorrect_count,
        unanswered_count=result.unanswered_count,
        time_taken_seconds=result.time_taken_seconds or 0,
        ai_performance_feedback=result.ai_performance_feedback,
        topic_breakdown=result.topic_breakdown or {},
        chapter_breakdown=result.chapter_breakdown or {},
        evaluated_at=result.evaluated_at,
        student_name=mock_test.student.name if mock_test.student else "Guest Student",
        question_evaluations=evaluations,
    )
