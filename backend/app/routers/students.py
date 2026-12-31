from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Achievement, Chapter, ExternalResource, MockTestResult, PDFDocument, Question, Student, StudentAchievement
from app.services.achievements import ensure_default_achievements
from app.services.auth import get_optional_student, require_admin
from app.services.external_research import is_non_academic_resource
from app.schemas import (
    ChapterOut,
    StudentCreate,
    StudentOut,
    normalize_board,
    normalize_medium,
    normalize_standard,
    normalize_subject,
)

router = APIRouter(prefix="/api/students", tags=["Students"])


@router.post("", response_model=StudentOut)
def create_or_get_student(payload: StudentCreate, db: Session = Depends(get_db)):
    student = Student(
        name=payload.name.strip(),
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        email=payload.email.strip().lower() if payload.email else None,
        roll_number=payload.roll_number.strip() if payload.roll_number else None,
        preferred_subject=payload.preferred_subject,
    )
    db.add(student)
    db.commit()
    db.refresh(student)
    return student


@router.get("", response_model=list[StudentOut], dependencies=[Depends(require_admin)])
def list_students(db: Session = Depends(get_db)):
    return db.query(Student).order_by(Student.created_at.desc()).limit(50).all()


@router.get("/syllabus")
def get_ordered_syllabus(
    board: str = "Tamil Nadu State Board",
    standard: str = "10th",
    medium: str = "English",
    db: Session = Depends(get_db),
):
    """
    Return ONLY real, source-traceable Tamil Nadu State Board subjects & chapters imported into SQLite.
    Compulsory language subjects (Tamil & English) are surfaced for BOTH English-medium and Tamil-medium
    students; all non-language core subjects remain strictly scoped to the selected medium.
    """
    from sqlalchemy import and_, or_
    from app.config import settings

    excluded_low = {s.lower() for s in settings.EXCLUDED_SUBJECTS}

    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
        med = normalize_medium(medium)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    valid_pdfs = [
        p
        for p in db.query(PDFDocument)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            PDFDocument.archived == False,  # noqa: E712
            PDFDocument.board == brd,
            PDFDocument.standard == std,
            or_(
                PDFDocument.medium == med,
                PDFDocument.subject.in_(["Tamil", "English"]),
            ),
        )
        .all()
        if (p.subject or "").strip().lower() not in excluded_low
    ]
    valid_pdf_ids = [p.id for p in valid_pdfs]
    pdf_by_id = {p.id: p for p in valid_pdfs}

    # ONLY return real textbook/syllabus chapters — NEVER PYQ booklet names!
    chapters = (
        db.query(Chapter)
        .filter(
            Chapter.pdf_id.in_(valid_pdf_ids),
            Chapter.doc_kind.in_(["textbook_chapter", "syllabus_unit"]),
        )
        .order_by(Chapter.subject, Chapter.volume, Chapter.chapter_number)
        .all()
        if valid_pdf_ids
        else []
    )

    ext_rows = (
        db.query(ExternalResource)
        .filter(
            ExternalResource.board == brd,
            ExternalResource.standard == std,
            or_(
                ExternalResource.medium == med,
                ExternalResource.subject.in_(["Tamil", "English"]),
            ),
            ExternalResource.validation_status != "rejected",
        )
        .order_by(ExternalResource.last_checked_at.desc(), ExternalResource.discovered_at.desc())
        .all()
    )
    _REGIONAL_EXCLUDE = (
        "malayalam", "limboo", "lepcha", "bengali", "assamese", "odia", "oriya",
        "punjabi", "gujarati", "marathi", "telugu", "kannada", "urdu", "sanskrit",
        "nepali", "kashmiri", "sindhi", "manipuri", "bodo", "dogri", "maithili",
        "santhali", "mizo", "khasi", "garo", "tibetan", "bhutia", "hindi",
        "french", "german", "spanish", "arabic", "persian", "russian", "japanese",
        "bahasa", "tangkhul", "sherpa", "kokborok",
    )

    clean_ext = [
        e
        for e in ext_rows
        if (e.subject or "").strip().lower() not in excluded_low
        and not is_non_academic_resource(e.title, e.source_url)
        and not (
            med in ("English", "Tamil")
            and any(lang in f"{e.title or ''} {e.source_url or ''}".lower() for lang in _REGIONAL_EXCLUDE)
            and e.subject != "Tamil"
        )
    ]

    # Collect strictly real subjects from imported PDFs & discovered official resources
    subject_names: set[str] = set()
    for p in valid_pdfs:
        if p.subject and p.subject != "General":
            if brd == "Tamil Nadu State Board" and std in ("11th", "12th") and p.subject == "Science":
                continue
            subject_names.add(p.subject)
    for e in clean_ext:
        if e.subject and e.subject != "General" and e.medium == med:
            if brd == "Tamil Nadu State Board" and std in ("11th", "12th") and e.subject == "Science":
                continue
            subject_names.add(e.subject)

    # Put compulsory languages first: Tamil, English, Mathematics, Science, Social Science, then alphabetical
    _PRIORITY_ORDER = {
        "Tamil": 0,
        "English": 1,
        "Mathematics": 2,
        "Science": 3,
        "Social Science": 4,
        "Physics": 5,
        "Chemistry": 6,
        "Biology": 7,
        "Botany": 8,
        "Zoology": 9,
        "Computer Science": 10,
    }
    sorted_subjects = sorted(subject_names, key=lambda s: (_PRIORITY_ORDER.get(s, 50), s))

    filtered_links = [
        {
            "title": e.title,
            "subject": e.subject,
            "source_url": e.source_url,
            "source_domain": e.source_domain,
            "material_category": e.material_category,
            "exam_year": e.exam_year,
            "last_checked_at": e.last_checked_at or e.discovered_at,
        }
        for e in clean_ext
    ][:12]

    subjects_out = []
    for subj in sorted_subjects:
        subj_pdfs = [p for p in valid_pdfs if p.subject == subj]
        subj_chaps = [c for c in chapters if c.subject == subj]
        subj_ext = [e for e in clean_ext if e.subject == subj and e.medium == med]

        subj_q_rows = (
            db.query(Question.question_category)
            .filter(
                Question.pdf_id.in_([p.id for p in subj_pdfs]),
                Question.generated_for_student_id.is_(None),
                Question.board == brd,
                Question.standard == std,
                func.lower(Question.subject) == subj.lower(),
            )
            .all()
            if subj_pdfs
            else []
        )
        cat_counts = {
            "textbook": 0,
            "exercise": 0,
            "important": 0,
            "previous_year": 0,
            "sample_paper": 0,
            "ai_generated": 0,
        }
        for row in subj_q_rows:
            k = row[0] or "textbook"
            cat_counts[k] = cat_counts.get(k, 0) + 1

        checked_ts = [p.last_checked_at for p in subj_pdfs if p.last_checked_at] + [
            e.last_checked_at for e in subj_ext if e.last_checked_at
        ]
        last_checked = max(checked_ts) if checked_ts else None

        sources = sorted({p.source_domain for p in subj_pdfs if p.source_domain} | {e.source_domain for e in subj_ext if e.source_domain})
        classifications = sorted({p.source_classification for p in subj_pdfs if p.source_classification})

        subjects_out.append({
            "subject": subj,
            "syllabus_count": sum(1 for p in subj_pdfs if p.material_category == "syllabus"),
            "textbook_count": sum(1 for p in subj_pdfs if p.material_category == "textbook"),
            "textbook_volumes": sorted({(p.volume or "Single") for p in subj_pdfs if p.material_category == "textbook"}),
            "pyq_paper_count": sum(1 for p in subj_pdfs if p.material_category == "previous_year"),
            "sample_paper_count": sum(1 for p in subj_pdfs if p.material_category == "sample_paper"),
            "chapter_count": len(subj_chaps),
            "question_count": sum(cat_counts.values()),
            "textbook_question_count": cat_counts["textbook"] + cat_counts["exercise"] + cat_counts["important"],
            "pyq_count": cat_counts["previous_year"],
            "sample_question_count": cat_counts["sample_paper"],
            "ai_question_count": cat_counts["ai_generated"],
            "discovered_external_count": len(subj_ext),
            "last_checked_at": last_checked,
            "source_domains": sources,
            "source_classification": classifications[0] if classifications else ("official" if subj_ext else "none"),
            "chapters": [
                {
                    "id": c.id,
                    "chapter_number": c.chapter_number,
                    "chapter_name": c.chapter_name,
                    "unit_name": c.unit_name,
                    "volume": c.volume or (pdf_by_id[c.pdf_id].volume if c.pdf_id in pdf_by_id else "Single"),
                    "pdf_page": c.pdf_page or 1,
                    "doc_kind": c.doc_kind,
                    "topics": c.topics or [],
                    "summary": c.summary or "",
                    "material_category": pdf_by_id[c.pdf_id].material_category if c.pdf_id in pdf_by_id else "textbook",
                    "source_url": pdf_by_id[c.pdf_id].source_url if c.pdf_id in pdf_by_id else None,
                    "source_domain": pdf_by_id[c.pdf_id].source_domain if c.pdf_id in pdf_by_id else None,
                }
                for c in subj_chaps
            ],
        })

    return {
        "board": brd,
        "standard": std,
        "medium": med,
        "subjects": subjects_out,
        "official_links": filtered_links,
        "is_dynamic": True,
    }


@router.get("/catalog")
def get_catalog(
    board: str = "Tamil Nadu State Board",
    standard: str = "10th",
    medium: str = "English",
    db: Session = Depends(get_db),
):
    from sqlalchemy import or_

    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
        med = normalize_medium(medium)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    chapters = (
        db.query(Chapter)
        .join(PDFDocument, Chapter.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            PDFDocument.archived == False,  # noqa: E712
            Chapter.doc_kind.in_(["textbook_chapter", "syllabus_unit"]),
            Chapter.board == brd,
            Chapter.standard == std,
            or_(Chapter.medium == med, Chapter.subject.in_(["Tamil", "English"])),
        )
        .order_by(Chapter.subject, Chapter.volume, Chapter.chapter_number)
        .all()
    )

    uploaded_subjects = sorted({c.subject for c in chapters})

    chapters_by_subject: dict[str, list[ChapterOut]] = {}
    for ch in chapters:
        q_count = db.query(Question).filter(
            Question.chapter_id == ch.id,
            Question.generated_for_student_id.is_(None),
            Question.board == brd,
            Question.standard == std,
            func.lower(Question.subject) == ch.subject.lower(),
        ).count()
        chapters_by_subject.setdefault(ch.subject, []).append(
            ChapterOut(
                id=ch.id,
                pdf_id=ch.pdf_id,
                board=ch.board,
                standard=ch.standard,
                medium=ch.medium,
                academic_year=ch.academic_year,
                subject=ch.subject,
                chapter_number=ch.chapter_number,
                chapter_name=ch.chapter_name,
                doc_kind=ch.doc_kind or "textbook_chapter",
                unit_name=ch.unit_name,
                volume=ch.volume or "Single",
                pdf_page=ch.pdf_page,
                topics=ch.topics or [],
                summary=ch.summary or "",
                question_count=q_count,
            )
        )

    return {
        "board": brd,
        "standard": std,
        "medium": med,
        "uploaded_subjects": uploaded_subjects,
        "chapters_by_subject": chapters_by_subject,
    }


@router.get("/{student_id}/results")
def get_student_results(
    student_id: int,
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    if current_student is not None and current_student.id != student_id:
        raise HTTPException(status_code=403, detail="You can only view your own mock test results.")
    if current_student is None:
        target = db.query(Student).filter(Student.id == student_id).first()
        if target and target.password_hash:
            raise HTTPException(status_code=401, detail="Authentication required to view this student's results.")
    return (
        db.query(MockTestResult)
        .filter(MockTestResult.student_id == student_id)
        .order_by(MockTestResult.evaluated_at.desc())
        .all()
    )


@router.get("/search")
def search_library(
    board: str = "Tamil Nadu State Board",
    standard: str = "10th",
    medium: str = "English",
    q: str = "",
    category: str = "",
    exam_year: str = "",
    db: Session = Depends(get_db),
):
    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
        med = normalize_medium(medium)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    import unicodedata

    term = unicodedata.normalize("NFC", q.strip()).lower()
    alias_map = {
        "math": "mathematics",
        "maths": "mathematics",
        "sci": "science",
        "phy": "physics",
        "chem": "chemistry",
        "bio": "biology",
        "cs": "computer science",
        "sst": "social science",
        "eng": "english",
    }
    expanded_term = alias_map.get(term, term)

    from sqlalchemy import or_

    chap_query = (
        db.query(Chapter)
        .join(PDFDocument, Chapter.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            PDFDocument.archived == False,  # noqa: E712
            Chapter.board == brd,
            Chapter.standard == std,
            or_(Chapter.medium == med, Chapter.subject.in_(["Tamil", "English"])),
        )
    )
    matching_chapters = []
    for ch in chap_query.all():
        topics_str = " ".join(ch.topics or []).lower()
        hay = unicodedata.normalize("NFC", f"{ch.subject} {ch.chapter_name} {topics_str}").lower()
        if not term or term in hay or expanded_term in hay:
            matching_chapters.append({
                "id": ch.id,
                "subject": ch.subject,
                "chapter_number": ch.chapter_number,
                "chapter_name": ch.chapter_name,
                "topics": ch.topics or [],
            })

    q_query = (
        db.query(Question)
        .join(PDFDocument, Question.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            PDFDocument.archived == False,  # noqa: E712
            Question.generated_for_student_id.is_(None),
            Question.board == brd,
            Question.standard == std,
            or_(Question.medium == med, Question.subject.in_(["Tamil", "English"])),
        )
    )
    if category.strip():
        q_query = q_query.filter(Question.question_category == category.strip())
    if exam_year.strip():
        q_query = q_query.filter(Question.exam_year == exam_year.strip())

    # Scan across all scoped questions (avoid truncating Tamil matches behind an arbitrary 400-row slice!)
    matching_questions = []
    for item in q_query.all():
        haystack = unicodedata.normalize("NFC", f"{item.subject} {item.chapter_name} {item.topic} {item.question_text}").lower()
        if not term or term in haystack or expanded_term in haystack:
            enc_st = getattr(item, "encoding_status", "valid") or "valid"
            matching_questions.append({
                "id": item.id,
                "subject": item.subject,
                "chapter_id": item.chapter_id,
                "chapter_number": item.chapter_number,
                "chapter_name": item.chapter_name,
                "question_number": item.question_number,
                "question_type": item.question_type,
                "question_category": item.question_category,
                "exam_year": item.exam_year,
                "marks": item.marks,
                "topic": item.topic,
                "question_text": item.question_text,
                "source_type": item.source_type,
                "encoding_status": enc_st,
                "extraction_issues": getattr(item, "extraction_issues", "") or "",
                "verification_status": "Unverified" if enc_st == "needs_review" else item.verification_status,
                "page_number": item.page_number,
                "source_pdf": item.pdf.filename if item.pdf else "",
            })
        if len(matching_questions) >= 30:
            break

    return {
        "board": brd,
        "standard": std,
        "medium": med,
        "query": q,
        "total_matches": len(matching_chapters) + len(matching_questions),
        "chapters": matching_chapters[:25],
        "questions": matching_questions,
    }


@router.get("/achievements")
def get_my_achievements(
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    ensure_default_achievements(db)
    defs = db.query(Achievement).order_by(Achievement.id).all()
    earned_map: dict[int, StudentAchievement] = {}
    if current_student is not None:
        for sa in (
            db.query(StudentAchievement)
            .filter(StudentAchievement.student_id == current_student.id)
            .order_by(StudentAchievement.earned_at.desc())
            .all()
        ):
            earned_map.setdefault(sa.achievement_id, sa)
    return {
        "achievements": [
            {
                "code": d.code,
                "title": d.title,
                "description": d.description,
                "icon": d.icon,
                "color": d.color,
                "earned": d.id in earned_map,
                "earned_at": earned_map[d.id].earned_at.isoformat() if d.id in earned_map and earned_map[d.id].earned_at else None,
            }
            for d in defs
        ],
        "earned_count": len(earned_map),
        "total_count": len(defs),
    }


@router.get("/progress")
def get_my_progress(
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    ensure_default_achievements(db)
    if current_student is None:
        return {
            "authenticated": False,
            "tests_completed": 0,
            "average_percentage": 0.0,
            "best_percentage": 0.0,
            "latest_percentage": 0.0,
            "subject_mastery": [],
            "recent_results": [],
            "earned_achievements": [],
        }

    results = (
        db.query(MockTestResult)
        .filter(MockTestResult.student_id == current_student.id)
        .order_by(MockTestResult.evaluated_at.desc())
        .all()
    )
    pcts = [float(r.percentage or 0.0) for r in results]
    by_subj: dict[str, list[float]] = {}
    for r in results:
        by_subj.setdefault(r.subject, []).append(float(r.percentage or 0.0))

    earned_rows = (
        db.query(StudentAchievement)
        .filter(StudentAchievement.student_id == current_student.id)
        .order_by(StudentAchievement.earned_at.desc())
        .all()
    )
    earned_out = []
    for sa in earned_rows:
        if sa.achievement:
            earned_out.append({
                "code": sa.achievement.code,
                "title": sa.achievement.title,
                "description": sa.achievement.description,
                "icon": sa.achievement.icon,
                "color": sa.achievement.color,
                "earned_at": sa.earned_at.isoformat() if sa.earned_at else None,
            })

    return {
        "authenticated": True,
        "tests_completed": len(results),
        "average_percentage": round(sum(pcts) / len(pcts), 1) if pcts else 0.0,
        "best_percentage": round(max(pcts), 1) if pcts else 0.0,
        "latest_percentage": round(pcts[0], 1) if pcts else 0.0,
        "subject_mastery": [
            {
                "subject": subj,
                "attempts": len(vals),
                "average_percentage": round(sum(vals) / len(vals), 1),
                "best_percentage": round(max(vals), 1),
            }
            for subj, vals in sorted(by_subj.items())
        ],
        "recent_results": [
            {
                "mock_test_id": r.mock_test_id,
                "subject": r.subject,
                "board": r.board,
                "standard": r.standard,
                "marks_obtained": r.marks_obtained,
                "total_marks": r.total_marks,
                "percentage": r.percentage,
                "correct_count": r.correct_count,
                "incorrect_count": r.incorrect_count,
                "evaluated_at": r.evaluated_at.isoformat() if r.evaluated_at else None,
            }
            for r in results[:10]
        ],
        "earned_achievements": earned_out,
    }
