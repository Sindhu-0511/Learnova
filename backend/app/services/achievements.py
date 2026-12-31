from sqlalchemy.orm import Session
from app.models import Achievement, MockTestResult, StudentAchievement

DEFAULT_ACHIEVEMENTS = [
    {
        "code": "first_mock_test",
        "title": "First Mock Test Completed",
        "description": "Completed your very first timed examination on Learnova AI.",
        "icon": "rocket",
        "color": "#6366f1",
        "criteria_type": "tests_completed",
        "criteria_value": 1,
    },
    {
        "code": "five_correct",
        "title": "Five Questions Correct",
        "description": "Answered at least 5 questions correctly in a single examination.",
        "icon": "check-circle",
        "color": "#14b8a6",
        "criteria_type": "correct_count",
        "criteria_value": 5,
    },
    {
        "code": "perfect_score",
        "title": "Perfect Score!",
        "description": "Achieved 100% marks on a completed mock examination.",
        "icon": "crown",
        "color": "#f59e0b",
        "criteria_type": "percentage",
        "criteria_value": 100,
    },
    {
        "code": "full_marks_achievement",
        "title": "Full Marks Master",
        "description": "Scored full marks with zero incorrect or unanswered questions.",
        "icon": "trophy",
        "color": "#ec4899",
        "criteria_type": "full_clean",
        "criteria_value": 100,
    },
    {
        "code": "improved_score",
        "title": "Score Improver",
        "description": "Improved your percentage compared to your previous examination.",
        "icon": "trending-up",
        "color": "#10b981",
        "criteria_type": "improvement",
        "criteria_value": 1,
    },
    {
        "code": "consistent_learner",
        "title": "Consistent Learner",
        "description": "Completed 3 or more mock examinations on Learnova AI.",
        "icon": "flame",
        "color": "#f97316",
        "criteria_type": "tests_completed",
        "criteria_value": 3,
    },
    {
        "code": "perfect_chapter_practice",
        "title": "Perfect Chapter Practice",
        "description": "Answered all questions correctly in a Chapter Practice session.",
        "icon": "sparkles",
        "color": "#8b5cf6",
        "criteria_type": "practice_perfect",
        "criteria_value": 100,
    },
]


def ensure_default_achievements(db: Session) -> None:
    existing = {a.code for a in db.query(Achievement).all()}
    added = False
    for item in DEFAULT_ACHIEVEMENTS:
        if item["code"] not in existing:
            db.add(Achievement(**item))
            added = True
    if added:
        db.commit()


def _grant(db: Session, student_id: int, code: str, mock_test_id: int | None = None, meta: dict | None = None) -> dict | None:
    ach = db.query(Achievement).filter(Achievement.code == code).first()
    if not ach:
        return None
    q = db.query(StudentAchievement).filter(
        StudentAchievement.student_id == student_id,
        StudentAchievement.achievement_id == ach.id,
    )
    if mock_test_id is not None and code in ("perfect_score", "full_marks_achievement", "improved_score"):
        q = q.filter(StudentAchievement.mock_test_id == mock_test_id)
    if q.first():
        return None
    sa = StudentAchievement(
        student_id=student_id,
        achievement_id=ach.id,
        mock_test_id=mock_test_id,
        metadata_json=meta or {},
    )
    db.add(sa)
    db.flush()
    return {
        "code": ach.code,
        "title": ach.title,
        "description": ach.description,
        "icon": ach.icon,
        "color": ach.color,
        "earned_at": sa.earned_at.isoformat() if sa.earned_at else None,
    }


def evaluate_and_award_mock_test_achievements(db: Session, result: MockTestResult) -> list[dict]:
    """Award genuine achievements strictly from finalized/computed mock test results."""
    if not result.student_id:
        return []
    ensure_default_achievements(db)
    earned: list[dict] = []

    all_results = (
        db.query(MockTestResult)
        .filter(MockTestResult.student_id == result.student_id)
        .order_by(MockTestResult.evaluated_at.desc(), MockTestResult.id.desc())
        .all()
    )
    total_tests = len(all_results)

    if total_tests >= 1:
        g = _grant(db, result.student_id, "first_mock_test", result.mock_test_id, {"total_tests": total_tests})
        if g:
            earned.append(g)

    if total_tests >= 3:
        g = _grant(db, result.student_id, "consistent_learner", result.mock_test_id, {"total_tests": total_tests})
        if g:
            earned.append(g)

    if (result.correct_count or 0) >= 5:
        g = _grant(db, result.student_id, "five_correct", result.mock_test_id, {"correct_count": result.correct_count})
        if g:
            earned.append(g)

    if (result.total_marks or 0) > 0 and (result.percentage or 0) >= 100.0:
        g1 = _grant(db, result.student_id, "perfect_score", result.mock_test_id, {"percentage": result.percentage})
        if g1:
            earned.append(g1)
        if (result.incorrect_count or 0) == 0 and (result.unanswered_count or 0) == 0:
            g2 = _grant(
                db,
                result.student_id,
                "full_marks_achievement",
                result.mock_test_id,
                {"marks": f"{result.marks_obtained}/{result.total_marks}"},
            )
            if g2:
                earned.append(g2)

    prev_results = [r for r in all_results if r.id != result.id]
    if prev_results and (result.percentage or 0) > (prev_results[0].percentage or 0):
        g = _grant(
            db,
            result.student_id,
            "improved_score",
            result.mock_test_id,
            {"previous": prev_results[0].percentage, "current": result.percentage},
        )
        if g:
            earned.append(g)

    return earned
