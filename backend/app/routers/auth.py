from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AdminUser, Student
from app.schemas import (
    AdminLoginRequest,
    StudentLoginRequest,
    StudentOut,
    StudentRegisterRequest,
    StudentUpdateRequest,
    normalize_board,
    normalize_standard,
)
from app.services.auth import (
    create_access_token,
    decode_access_token,
    ensure_default_admin,
    hash_password,
    require_student,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post("/student/register")
def register_student(payload: StudentRegisterRequest, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    existing = db.query(Student).filter(Student.email == email).first()
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists. Please log in.")

    student = Student(
        name=payload.name.strip(),
        email=email,
        password_hash=hash_password(payload.password),
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        academic_group=payload.academic_group.strip() if payload.academic_group else None,
        academic_year=payload.academic_year or "2026-27",
        roll_number=payload.roll_number.strip() if payload.roll_number else None,
        preferred_subject=payload.preferred_subject,
    )
    db.add(student)
    db.commit()
    db.refresh(student)

    token = create_access_token(sub=student.email, role="student", user_id=student.id)
    return {
        "access_token": token,
        "role": "student",
        "student": StudentOut.model_validate(student),
    }


@router.post("/student/login")
def login_student(payload: StudentLoginRequest, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    student = db.query(Student).filter(Student.email == email).first()
    if not student or not verify_password(payload.password, student.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = create_access_token(sub=student.email, role="student", user_id=student.id)
    return {
        "access_token": token,
        "role": "student",
        "student": StudentOut.model_validate(student),
    }


@router.post("/admin/login")
def login_admin(payload: AdminLoginRequest, db: Session = Depends(get_db)):
    ensure_default_admin(db)
    admin = db.query(AdminUser).filter(AdminUser.username == payload.username.strip()).first()
    if not admin or not verify_password(payload.password, admin.password_hash):
        raise HTTPException(status_code=401, detail="Invalid admin username or password.")

    token = create_access_token(sub=admin.username, role="admin", user_id=admin.id)
    return {
        "access_token": token,
        "role": "admin",
        "admin": {
            "id": admin.id,
            "username": admin.username,
            "full_name": admin.full_name,
        },
    }


@router.get("/me")
def get_current_session(authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    if not authorization or not authorization.lower().startswith("bearer "):
        return {"authenticated": False, "role": None}
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    if not payload:
        return {"authenticated": False, "role": None}

    if payload.get("role") == "admin":
        admin = db.query(AdminUser).filter(AdminUser.id == payload.get("user_id")).first()
        if not admin:
            return {"authenticated": False, "role": None}
        return {
            "authenticated": True,
            "role": "admin",
            "admin": {"id": admin.id, "username": admin.username, "full_name": admin.full_name},
        }

    student = db.query(Student).filter(Student.id == payload.get("user_id")).first()
    if not student:
        return {"authenticated": False, "role": None}
    return {
        "authenticated": True,
        "role": "student",
        "student": StudentOut.model_validate(student),
    }


@router.put("/me")
def update_my_profile(
    payload: StudentUpdateRequest,
    current_student: Student = Depends(require_student),
    db: Session = Depends(get_db),
):
    if payload.name is not None:
        current_student.name = payload.name.strip()
    if payload.board is not None:
        current_student.board = payload.board
    if payload.standard is not None:
        current_student.standard = payload.standard
    if payload.medium is not None:
        current_student.medium = payload.medium
    if payload.academic_group is not None:
        current_student.academic_group = payload.academic_group.strip() or None
    if payload.academic_year is not None:
        current_student.academic_year = payload.academic_year.strip() or "2026-27"
    if payload.roll_number is not None:
        current_student.roll_number = payload.roll_number.strip() or None
    if payload.preferred_subject is not None:
        current_student.preferred_subject = payload.preferred_subject.strip() or None

    db.commit()
    db.refresh(current_student)
    return {
        "authenticated": True,
        "role": "student",
        "student": StudentOut.model_validate(current_student),
    }


@router.get("/groups")
def get_academic_groups(board: str = "Tamil Nadu State Board", standard: str = "12th"):
    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if std == "10th":
        return {
            "board": brd,
            "standard": std,
            "groups": [
                {
                    "id": "general",
                    "name": "General (All Core Subjects)",
                    "subjects": ["Tamil", "English", "Mathematics", "Science", "Social Science"],
                }
            ],
        }

    if brd == "Tamil Nadu State Board":
        return {
            "board": brd,
            "standard": std,
            "groups": [
                {
                    "id": "bio_maths",
                    "name": "Group I — Bio-Maths (Physics, Chemistry, Biology, Mathematics)",
                    "subjects": ["Tamil", "English", "Physics", "Chemistry", "Bio-Botany", "Bio-Zoology", "Mathematics"],
                },
                {
                    "id": "cs_maths",
                    "name": "Group II — Computer Science (Physics, Chemistry, CS, Mathematics)",
                    "subjects": ["Tamil", "English", "Physics", "Chemistry", "Computer Science", "Mathematics"],
                },
                {
                    "id": "pure_science",
                    "name": "Group III — Pure Science (Physics, Chemistry, Botany, Zoology)",
                    "subjects": ["Tamil", "English", "Physics", "Chemistry", "Botany", "Zoology"],
                },
                {
                    "id": "commerce",
                    "name": "Group IV — Commerce & Accountancy",
                    "subjects": ["Tamil", "English", "Accountancy", "Commerce", "Economics", "Computer Application"],
                },
                {
                    "id": "business_maths",
                    "name": "Group V — Commerce with Business Mathematics & Statistics",
                    "subjects": ["Tamil", "English", "Accountancy", "Commerce", "Economics", "Business Mathematics and Statistics"],
                },
            ],
        }

    return {"board": brd, "standard": std, "groups": []}
