
from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator


StandardType = Literal["10th", "11th", "12th"]
BoardType = Literal["Tamil Nadu State Board"]
MediumType = Literal["English", "Tamil"]
QuestionTypeLiteral = Literal[
    "MCQ",
    "fill_blank",
    "true_false",
    "1_mark",
    "2_mark",
    "3_mark",
    "4_mark",
    "5_mark",
    "6_mark",
    "7_mark",
    "8_mark",
    "10_mark",
    "14_mark",
    "grammar_note",
]
TestModeLiteral = Literal["chapter", "full_syllabus"]
AnswerFormatLiteral = Literal["text", "math_latex", "handwritten_image"]


def normalize_standard(value: str) -> str:
    cleaned = value.strip()
    mapping = {
        "10": "10th",
        "10th": "10th",
        "11": "11th",
        "11th": "11th",
        "12": "12th",
        "12th": "12th",
    }

    normalized = mapping.get(cleaned.lower())

    if not normalized:
        raise ValueError(
            "Platform is exclusively for 10th, 11th, and 12th standard students."
        )

    return normalized


def normalize_board(value: str) -> str:
    cleaned = (value or "").strip().lower()

    if cleaned in (
        "tamil nadu state board",
        "tamil nadu",
        "state board",
        "samacheer",
        "samacheer kalvi",
        "tn",
        "tn state board",
        "tndge",
        "scert",
    ):
        return "Tamil Nadu State Board"

    raise ValueError("Learnova supports exclusively 'Tamil Nadu State Board'.")


def normalize_medium(value: str) -> str:
    cleaned = value.strip().lower()

    if cleaned in ("english", "en", "eng"):
        return "English"

    if cleaned in ("tamil", "ta", "tam"):
        return "Tamil"

    raise ValueError("Learnova AI supports only 'English' and 'Tamil' mediums.")


def normalize_subject(raw: str) -> str:
    """Normalize user/API subject strings to canonical casing without mangling multi-word subjects."""
    if raw is None:
        return ""
    cleaned = " ".join(str(raw).replace("_", " ").strip().split())
    if not cleaned:
        return ""
    low = cleaned.lower()
    if low == "all":
        return "ALL"

    compact = low.replace("-", " ")
    exact_map = {
        "math": "Mathematics",
        "maths": "Mathematics",
        "mathematics": "Mathematics",
        "applied math": "Applied Mathematics",
        "applied maths": "Applied Mathematics",
        "applied mathematics": "Applied Mathematics",
        "phy": "Physics",
        "physics": "Physics",
        "chem": "Chemistry",
        "chemistry": "Chemistry",
        "bio": "Biology",
        "biology": "Biology",
        "bio chemistry": "Bio-Chemistry",
        "biochemistry": "Bio-Chemistry",
        "bio-chemistry": "Bio-Chemistry",
        "bio botany": "Bio-Botany",
        "bio-botany": "Bio-Botany",
        "bio zoology": "Bio-Zoology",
        "bio-zoology": "Bio-Zoology",
        "botany": "Botany",
        "zoology": "Zoology",
        "sci": "Science",
        "science": "Science",
        "sst": "Social Science",
        "social": "Social Science",
        "social science": "Social Science",
        "cs": "Computer Science",
        "comp sci": "Computer Science",
        "computer science": "Computer Science",
        "computer applications": "Computer Applications",
        "data science": "Data Science",
        "library information science": "Library Information Science",
        "library and information science": "Library Information Science",
        "physical education": "Physical Education",
        "pe": "Physical Education",
        "eng": "English",
        "english": "English",
        "tam": "Tamil",
        "tamil": "Tamil",
        "hin": "Hindi",
        "hindi": "Hindi",
        "accountancy": "Accountancy",
        "accounts": "Accountancy",
        "economics": "Economics",
        "econ": "Economics",
        "commerce": "Commerce",
        "business studies": "Business Studies",
        "history": "History",
        "geography": "Geography",
        "sociology": "Sociology",
        "psychology": "Psychology",
        "general": "General",
    }
    if low in exact_map:
        return exact_map[low]
    if compact in exact_map:
        return exact_map[compact]
    # Preserve clean Title Case for unknown subjects (keeping hyphenated parts capitalized)
    return "-".join(
        " ".join(word.capitalize() for word in part.split())
        for part in cleaned.split("-")
    )


class StudentRegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=4, max_length=180)
    password: str = Field(..., min_length=6, max_length=128)
    board: BoardType = "Tamil Nadu State Board"
    standard: StandardType
    medium: MediumType = "English"
    academic_group: Optional[str] = None
    academic_year: str = "2026-27"
    roll_number: Optional[str] = None
    preferred_subject: Optional[str] = None

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)


class StudentLoginRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)


class AdminLoginRequest(BaseModel):
    username: str = Field(..., min_length=2)
    password: str = Field(..., min_length=1)


class StudentCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    board: BoardType = "Tamil Nadu State Board"
    standard: StandardType
    medium: MediumType = "English"
    email: Optional[str] = None
    roll_number: Optional[str] = None
    preferred_subject: Optional[str] = None

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)


class StudentUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    board: Optional[BoardType] = None
    standard: Optional[StandardType] = None
    medium: Optional[MediumType] = None
    academic_group: Optional[str] = None
    academic_year: Optional[str] = None
    roll_number: Optional[str] = None
    preferred_subject: Optional[str] = None

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: Optional[str]) -> Optional[str]:
        return normalize_standard(v) if v is not None else None

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: Optional[str]) -> Optional[str]:
        return normalize_board(v) if v is not None else None

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: Optional[str]) -> Optional[str]:
        return normalize_medium(v) if v is not None else None


class StudentOut(BaseModel):
    id: int
    name: str
    board: str
    standard: str
    medium: str
    academic_group: Optional[str] = None
    academic_year: str = "2026-27"
    email: Optional[str] = None
    roll_number: Optional[str] = None
    preferred_subject: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class PDFDocumentOut(BaseModel):
    id: int
    filename: str
    board: str
    standard: str
    medium: str
    academic_year: str
    exam_year: Optional[str] = None
    edition: str = "Standard Edition"
    volume: Optional[str] = "Single"
    academic_group: Optional[str] = None
    archived: bool = False
    source_origin: str = "Admin Upload"
    source_url: Optional[str] = None
    source_domain: Optional[str] = None
    source_classification: str = "admin_upload"
    material_category: str = "textbook"
    validation_status: str = "verified"
    review_reason: str = ""
    last_checked_at: Optional[datetime] = None
    download_timestamp: Optional[datetime] = None
    extraction_timestamp: Optional[datetime] = None
    subject: str
    chapter_number: int
    chapter_name: str
    total_pages: int
    extracted_char_count: int
    ocr_used: bool = False
    status: str
    processing_error: str = ""
    uploaded_at: datetime
    question_count: int = 0
    mcq_count: int = 0
    descriptive_count: int = 0
    math_count: int = 0
    chunk_count: int = 0
    duplicate_detected: bool = False

    model_config = {"from_attributes": True}


class ChapterOut(BaseModel):
    id: int
    pdf_id: int
    board: str
    standard: str
    medium: str
    academic_year: str
    edition: str = "Standard Edition"
    volume: Optional[str] = "Single"
    academic_group: Optional[str] = None
    archived: bool = False
    source_origin: str = "Admin Upload"
    source_url: Optional[str] = None
    material_category: str = "textbook"
    subject: str
    chapter_number: int
    chapter_name: str
    doc_kind: str = "textbook_chapter"
    unit_name: Optional[str] = None
    pdf_page: Optional[int] = None
    topics: list[str] = []
    summary: str = ""
    question_count: int = 0

    model_config = {"from_attributes": True}


class QuestionCreate(BaseModel):
    pdf_id: int
    chapter_id: int
    board: BoardType = "Tamil Nadu State Board"
    standard: StandardType
    medium: MediumType = "English"
    subject: str
    chapter_number: int
    topic: str = "General"
    question_type: QuestionTypeLiteral
    marks: int = Field(..., ge=1, le=10)
    question_text: str = Field(..., min_length=5)
    options: Optional[dict[str, str]] = None
    correct_answer: str = Field(..., min_length=1)
    marking_scheme: str = ""
    keywords: list[str] = []
    explanation: str = ""

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        return normalize_subject(v)


class QuestionUpdate(BaseModel):
    question_number: Optional[str] = None
    topic: Optional[str] = None
    question_type: Optional[QuestionTypeLiteral] = None
    marks: Optional[int] = Field(default=None, ge=1, le=10)
    question_text: Optional[str] = None
    options: Optional[dict[str, str]] = None
    correct_answer: Optional[str] = None
    marking_scheme: Optional[str] = None
    explanation: Optional[str] = None
    is_math: Optional[bool] = None


class QuestionPublicOut(BaseModel):
    id: int
    board: str
    standard: str
    medium: str
    subject: str
    chapter_number: int
    chapter_name: str = ""
    question_number: str = ""
    page_number: int = 1
    is_math: bool = False
    topic: str
    question_type: str
    question_category: str = "textbook"
    difficulty: str = "medium"
    exam_year: Optional[str] = None
    marks: int
    question_text: str
    options: Optional[dict[str, str]] = None
    source_type: str
    verification_status: str = "Unverified"
    encoding_status: str = "valid"
    extraction_issues: str = ""
    source_pdf: str = ""

    model_config = {"from_attributes": True}


class QuestionDetailOut(QuestionPublicOut):
    pdf_id: int
    chapter_id: int
    academic_year: str
    correct_answer: str
    marking_scheme: str
    keywords: list[str] = []
    explanation: str = ""


class GenerateQuestionsRequest(BaseModel):
    board: BoardType = "Tamil Nadu State Board"
    standard: StandardType
    medium: MediumType = "English"
    subject: str = Field(..., min_length=2)
    chapter_id: int
    question_type: Optional[QuestionTypeLiteral] = None
    question_category: Optional[str] = None
    difficulty: Optional[Literal["easy", "medium", "hard"]] = None
    exam_year: Optional[str] = None
    count: int = Field(default=5, ge=1, le=25)
    use_ai_rag_fallback: bool = True

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        return normalize_subject(v)


class PracticeAnswerItem(BaseModel):
    question_id: int
    student_answer: str = ""
    answer_format: AnswerFormatLiteral = "text"
    image_ids: list[int] = []


class PracticeEvaluateRequest(BaseModel):
    board: BoardType = "Tamil Nadu State Board"
    standard: StandardType
    medium: MediumType = "English"
    subject: str
    chapter_id: int
    answers: list[PracticeAnswerItem]

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        return normalize_subject(v)


class QuestionEvaluationOut(BaseModel):
    question_id: int
    question_text: str
    question_type: str
    marks_awarded: float
    max_marks: float
    is_correct: bool
    student_answer: str
    answer_format: str = "text"
    extracted_handwriting_text: str = ""
    needs_clarification: bool = False
    correct_answer: str
    explanation: str
    feedback: str
    missed_points: list[str] = []
    evaluation_method: str
    source_type: str
    requires_human_review: bool = False
    answer_source_type: str = "unavailable"
    answer_source_label: str = "Unverified"
    answer_source_url: Optional[str] = None
    verification_status: str = "Unverified"
    extraction_confidence: float = 0.0
    formula: str = ""
    solution_steps: str = ""


class AdminAnswerUpdateRequest(BaseModel):
    answer_text: str = Field(..., min_length=1)
    explanation: str = ""
    marking_scheme: str = ""
    answer_source_type: str = "admin_manual"
    answer_source_url: Optional[str] = None
    answer_source_label: str = "Admin Verified Answer"
    verification_status: str = "Verified Official"
    extraction_confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class MockTestCreateRequest(BaseModel):
    student_id: Optional[int] = None
    board: BoardType = "Tamil Nadu State Board"
    standard: StandardType
    medium: MediumType = "English"
    subject: str = Field(..., min_length=2)
    test_mode: TestModeLiteral = "chapter"
    exam_mode: Literal["board_pattern", "custom"] = "custom"
    exam_scope: Literal["full_syllabus", "selected_chapters", "chapter_wise"] = "full_syllabus"
    chapter_id: Optional[int] = None
    chapter_ids: list[int] = []
    question_types: list[str] = []
    num_questions: int = Field(default=10, ge=1, le=50)
    target_total_marks: Optional[int] = Field(default=None, ge=1, le=200)
    duration_minutes: int = Field(default=30, ge=5, le=180)

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        return normalize_subject(v)


class MockTestStartOut(BaseModel):
    mock_test_id: int
    board: str
    standard: str
    medium: str
    subject: str
    test_mode: str
    chapter_name: Optional[str] = None
    total_questions: int
    total_marks: float
    duration_minutes: int
    duration_seconds: Optional[int] = None
    ends_at: Optional[datetime] = None
    exam_scope: str = "full_syllabus"
    started_at: datetime
    shortage_note: str = ""
    questions: list[QuestionPublicOut]


class MockTestAutosaveRequest(BaseModel):
    answers: list[PracticeAnswerItem]


class MockTestSubmitRequest(BaseModel):
    answers: list[PracticeAnswerItem]


class MockTestResultOut(BaseModel):
    mock_test_id: int
    student_id: Optional[int] = None
    board: str
    standard: str
    medium: str
    subject: str
    total_marks: float
    marks_obtained: float
    percentage: float
    correct_count: int
    incorrect_count: int
    unanswered_count: int
    time_taken_seconds: int = 0
    ai_performance_feedback: str
    topic_breakdown: dict
    chapter_breakdown: dict = {}
    evaluated_at: datetime
    student_name: str = ""
    evaluation_status: str = "finalized"
    earned_achievements: list[dict] = []
    question_evaluations: list[QuestionEvaluationOut]


class ExternalSearchRequest(BaseModel):
    board: BoardType
    standard: StandardType
    medium: MediumType = "English"
    academic_year: str = "2025-26"
    subject: str = Field(..., min_length=2)

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        return normalize_subject(v)


class OfficialImportRequest(BaseModel):
    board: Literal["ALL", "Tamil Nadu State Board"] = "Tamil Nadu State Board"
    standard: Literal["ALL", "10th", "11th", "12th"] = "ALL"
    medium: MediumType = "English"
    subject: str = "ALL"
    category: Literal["textbook", "syllabus", "previous_year", "sample_paper", "question_bank", "all"] = "all"
    academic_year: str = ""
    max_files: int = Field(default=20, ge=1, le=30)

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        return normalize_subject(v) or "ALL"


class ResourceDiscoverRequest(BaseModel):
    board: BoardType
    standard: StandardType
    medium: MediumType = "English"
    subject: str = Field(default="ALL", min_length=1)
    chapter: Optional[str] = None
    category: str = "all"
    academic_year: str = ""
    exam_year: Optional[str] = None

    @field_validator("standard", mode="before")
    @classmethod
    def validate_standard(cls, v: str) -> str:
        return normalize_standard(v)

    @field_validator("board", mode="before")
    @classmethod
    def validate_board(cls, v: str) -> str:
        return normalize_board(v)

    @field_validator("medium", mode="before")
    @classmethod
    def validate_medium(cls, v: str) -> str:
        return normalize_medium(v)

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        return normalize_subject(v) or "ALL"


class ResourceFetchRequest(ResourceDiscoverRequest):
    max_files: int = Field(default=4, ge=1, le=15)
    force_refresh: bool = False


class ImportJobOut(BaseModel):
    id: int
    board: str
    standard: str
    medium: str
    subject: str
    category: str
    status: str
    progress_percent: int = 0
    current_step: str = "Pending"
    result_summary: Optional[dict] = None
    total_found: int
    imported_count: int
    skipped_count: int
    error_message: str = ""
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ExternalResourceOut(BaseModel):
    id: int
    board: str
    standard: str
    medium: str
    academic_year: str
    exam_year: Optional[str] = None
    subject: str
    title: str
    source_domain: str
    source_url: str
    marking_scheme_url: Optional[str] = None
    source_classification: str = "official"
    material_category: str = "textbook"
    resource_type: str
    validation_status: str = "discovered"
    review_reason: str = ""
    last_checked_at: Optional[datetime] = None
    download_timestamp: Optional[datetime] = None
    approved_by_admin: bool
    imported_pdf_id: Optional[int] = None
    discovered_at: datetime

    model_config = {"from_attributes": True}
