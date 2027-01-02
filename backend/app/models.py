from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Float,
    Boolean,
    DateTime,
    ForeignKey,
    JSON,
)
from sqlalchemy.orm import relationship
from app.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Student(Base):
    __tablename__ = "students"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board", index=True)
    standard = Column(String(10), nullable=False, index=True)  # Only 10th, 11th, 12th
    medium = Column(String(30), nullable=False, default="English", index=True)
    email = Column(String(180), nullable=True, index=True)
    password_hash = Column(String(255), nullable=True)
    academic_group = Column(String(120), nullable=True)
    academic_year = Column(String(20), nullable=False, default="2026-27")
    roll_number = Column(String(60), nullable=True)
    preferred_subject = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    mock_tests = relationship("MockTest", back_populates="student", cascade="all, delete-orphan")
    results = relationship("MockTestResult", back_populates="student", cascade="all, delete-orphan")


class AdminUser(Base):
    __tablename__ = "admin_users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(80), unique=True, nullable=False, index=True)
    full_name = Column(String(120), nullable=False, default="Platform Administrator")
    password_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class PDFDocument(Base):
    __tablename__ = "pdf_documents"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String(255), nullable=False)
    stored_path = Column(String(500), nullable=False)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board", index=True)
    standard = Column(String(10), nullable=False, index=True)
    medium = Column(String(30), nullable=False, default="English", index=True)
    academic_year = Column(String(20), nullable=False, default="2025-26", index=True)
    exam_year = Column(String(20), nullable=True, index=True)
    edition = Column(String(80), nullable=False, default="Standard Edition")
    volume = Column(String(30), nullable=True, default="Single")  # Vol-1 | Vol-2 | Single
    academic_group = Column(String(120), nullable=True)
    archived = Column(Boolean, nullable=False, default=False, index=True)
    source_origin = Column(String(255), nullable=False, default="Admin Upload")
    source_url = Column(String(600), nullable=True)
    source_domain = Column(String(120), nullable=True)
    source_classification = Column(String(40), nullable=False, default="admin_upload")  # official | secondary | admin_upload
    material_category = Column(String(40), nullable=False, default="textbook")  # textbook | syllabus | previous_year | sample_paper | question_bank | answer_key | marking_scheme
    file_hash = Column(String(64), nullable=True, index=True)
    etag = Column(String(255), nullable=True)
    last_modified = Column(String(255), nullable=True)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    download_timestamp = Column(DateTime(timezone=True), nullable=True)
    extraction_timestamp = Column(DateTime(timezone=True), nullable=True)
    validation_status = Column(String(30), nullable=False, default="verified")  # verified | needs_review | rejected
    review_reason = Column(Text, default="")
    subject = Column(String(100), nullable=False, index=True)
    chapter_number = Column(Integer, nullable=False, index=True)
    chapter_name = Column(String(255), nullable=False)
    total_pages = Column(Integer, default=0)
    extracted_char_count = Column(Integer, default=0)
    ocr_used = Column(Boolean, default=False)
    # Pending | Processing | Completed | Failed | Quarantined | NeedsReview
    status = Column(String(30), default="Pending", index=True)
    processing_error = Column(Text, default="")
    uploaded_at = Column(DateTime(timezone=True), default=utc_now)

    chapters = relationship("Chapter", back_populates="pdf", cascade="all, delete-orphan")
    chunks = relationship("TextbookChunk", back_populates="pdf", cascade="all, delete-orphan")
    questions = relationship("Question", back_populates="pdf", cascade="all, delete-orphan")


class Chapter(Base):
    __tablename__ = "chapters"

    id = Column(Integer, primary_key=True, index=True)
    pdf_id = Column(Integer, ForeignKey("pdf_documents.id", ondelete="CASCADE"), nullable=False)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board", index=True)
    standard = Column(String(10), nullable=False, index=True)
    medium = Column(String(30), nullable=False, default="English", index=True)
    academic_year = Column(String(20), nullable=False, default="2025-26")
    subject = Column(String(100), nullable=False, index=True)
    chapter_number = Column(Integer, nullable=False, index=True)
    chapter_name = Column(String(255), nullable=False)
    doc_kind = Column(String(40), nullable=False, default="textbook_chapter", index=True)  # textbook_chapter | syllabus_unit | paper_section | sample_paper_section
    unit_name = Column(String(255), nullable=True)
    volume = Column(String(30), nullable=True)
    pdf_page = Column(Integer, nullable=True)
    import_status = Column(String(30), nullable=False, default="imported")
    verification_status = Column(String(40), nullable=False, default="verified")
    topics = Column(JSON, default=list)
    summary = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utc_now)

    pdf = relationship("PDFDocument", back_populates="chapters")
    chunks = relationship("TextbookChunk", back_populates="chapter", cascade="all, delete-orphan")
    questions = relationship("Question", back_populates="chapter", cascade="all, delete-orphan")


class TextbookChunk(Base):
    __tablename__ = "textbook_chunks"

    id = Column(Integer, primary_key=True, index=True)
    pdf_id = Column(Integer, ForeignKey("pdf_documents.id", ondelete="CASCADE"), nullable=False)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board", index=True)
    standard = Column(String(10), nullable=False, index=True)
    medium = Column(String(30), nullable=False, default="English", index=True)
    subject = Column(String(100), nullable=False, index=True)
    chapter_number = Column(Integer, nullable=False)
    chunk_index = Column(Integer, nullable=False)
    topic = Column(String(255), default="General")
    content = Column(Text, nullable=False)

    pdf = relationship("PDFDocument", back_populates="chunks")
    chapter = relationship("Chapter", back_populates="chunks")


class Question(Base):
    __tablename__ = "questions"

    id = Column(Integer, primary_key=True, index=True)
    pdf_id = Column(Integer, ForeignKey("pdf_documents.id", ondelete="CASCADE"), nullable=False)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board", index=True)
    standard = Column(String(10), nullable=False, index=True)
    medium = Column(String(30), nullable=False, default="English", index=True)
    academic_year = Column(String(20), nullable=False, default="2025-26")
    subject = Column(String(100), nullable=False, index=True)
    chapter_number = Column(Integer, nullable=False, index=True)
    chapter_name = Column(String(255), nullable=False, default="")
    question_number = Column(String(30), nullable=False, default="")
    page_number = Column(Integer, nullable=False, default=1)
    is_math = Column(Boolean, default=False)
    topic = Column(String(255), default="General")
    question_type = Column(String(20), nullable=False, index=True)  # MCQ, fill_blank, true_false, 1_mark, 2_mark, 3_mark, 4_mark, 5_mark, 10_mark
    question_category = Column(String(30), nullable=False, default="textbook", index=True)  # textbook, exercise, important, previous_year
    difficulty = Column(String(20), nullable=False, default="medium", index=True)  # easy, medium, hard
    exam_year = Column(String(20), nullable=True, index=True)  # Only populated when explicitly verified
    marks = Column(Integer, nullable=False, default=1)
    question_text = Column(Text, nullable=False)
    original_question_text = Column(Text, nullable=False, default="")
    options = Column(JSON, nullable=True)
    correct_answer = Column(Text, nullable=False)
    marking_scheme = Column(Text, default="")
    keywords = Column(JSON, default=list)
    explanation = Column(Text, default="")
    answer_source = Column(String(255), nullable=False, default="pdf_answer_key")  # pdf_answer_key | external_source | textbook_rag | ai_rag | unavailable | SCERT Textbook citation
    answer_source_type = Column(String(40), nullable=False, default="unavailable")  # official_key | teacher_guide | educational_source | textbook_inline | ai_assisted | admin_manual | unavailable
    answer_source_url = Column(String(600), nullable=True)
    answer_source_name = Column(String(160), nullable=False, default="")
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    answer_classification = Column(String(50), nullable=False, default="Unverified")  # Verified Official | Verified Educational Source | AI-Assisted | Unverified
    evaluation_status = Column(String(30), nullable=False, default="auto")
    verification_status = Column(String(40), nullable=False, default="Unverified")  # Verified Official | Verified Educational Source | AI-Assisted | Unverified
    extraction_confidence = Column(Float, nullable=False, default=0.0)
    encoding_status = Column(String(40), nullable=False, default="valid")  # valid | converted_legacy | repaired_unicode | ocr_recovered | needs_review
    extraction_issues = Column(Text, nullable=False, default="")
    source_type = Column(String(30), nullable=False, default="pdf_extracted")
    # Nullable owner for private AI-generated questions; shared pool queries MUST filter IS NULL.
    generated_for_student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    pdf = relationship("PDFDocument", back_populates="questions")
    chapter = relationship("Chapter", back_populates="questions")
    answer_record = relationship("QuestionAnswer", back_populates="question", uselist=False, cascade="all, delete-orphan")


class ExternalResource(Base):
    __tablename__ = "external_resources"

    id = Column(Integer, primary_key=True, index=True)
    board = Column(String(50), nullable=False, index=True)
    standard = Column(String(10), nullable=False, index=True)
    medium = Column(String(30), nullable=False, default="English")
    academic_year = Column(String(20), nullable=False, default="2025-26")
    exam_year = Column(String(20), nullable=True)
    subject = Column(String(100), nullable=False)
    title = Column(String(300), nullable=False)
    source_domain = Column(String(120), nullable=False)
    source_url = Column(String(600), nullable=False)
    marking_scheme_url = Column(String(600), nullable=True)
    source_classification = Column(String(40), nullable=False, default="official")
    material_category = Column(String(40), nullable=False, default="textbook")
    resource_type = Column(String(40), default="syllabus_or_textbook")
    etag = Column(String(255), nullable=True)
    last_modified = Column(String(255), nullable=True)
    file_hash = Column(String(64), nullable=True)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    download_timestamp = Column(DateTime(timezone=True), nullable=True)
    validation_status = Column(String(30), nullable=False, default="discovered")  # discovered | verified | needs_review | rejected | unavailable
    review_reason = Column(Text, default="")
    approved_by_admin = Column(Boolean, default=False)
    imported_pdf_id = Column(Integer, ForeignKey("pdf_documents.id", ondelete="SET NULL"), nullable=True)
    discovered_at = Column(DateTime(timezone=True), default=utc_now)


class UploadedAnswerImage(Base):
    __tablename__ = "uploaded_answer_images"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String(255), nullable=False)
    stored_path = Column(String(500), nullable=False)
    mime_type = Column(String(60), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    page_number = Column(Integer, nullable=False, default=1)
    ocr_status = Column(String(30), nullable=False, default="pending")  # pending | completed | low_confidence | unavailable
    ocr_confidence = Column(Float, nullable=True)
    extracted_text = Column(Text, default="")
    uploaded_at = Column(DateTime(timezone=True), default=utc_now)


class ResourceFetchLog(Base):
    __tablename__ = "resource_fetch_logs"

    id = Column(Integer, primary_key=True, index=True)
    trigger_type = Column(String(30), nullable=False, default="manual")  # startup | scheduled | manual
    board = Column(String(50), nullable=False)
    status = Column(String(30), nullable=False)  # Success | Partial | Failed
    resources_found = Column(Integer, default=0)
    pdfs_imported = Column(Integer, default=0)
    details = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utc_now)


class ImportJob(Base):
    __tablename__ = "import_jobs"

    id = Column(Integer, primary_key=True, index=True)
    board = Column(String(50), nullable=False)
    standard = Column(String(20), nullable=False, default="all")
    medium = Column(String(30), nullable=False, default="English")
    subject = Column(String(100), nullable=False, default="all")
    category = Column(String(40), nullable=False, default="textbook")  # textbook | previous_year | sample_paper | syllabus | all
    status = Column(String(30), nullable=False, default="Pending")  # Pending | Discovering | Downloading | Processing | Completed | NoResults | Failed
    progress_percent = Column(Integer, default=0)
    current_step = Column(String(255), default="Pending")
    result_summary = Column(JSON, default=dict)
    total_found = Column(Integer, default=0)
    imported_count = Column(Integer, default=0)
    skipped_count = Column(Integer, default=0)
    error_message = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class MockTest(Base):
    __tablename__ = "mock_tests"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=True)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board", index=True)
    standard = Column(String(10), nullable=False, index=True)
    medium = Column(String(30), nullable=False, default="English", index=True)
    academic_year = Column(String(20), nullable=False, default="2025-26")
    subject = Column(String(100), nullable=False, index=True)
    test_mode = Column(String(20), nullable=False, default="chapter")
    exam_mode = Column(String(30), nullable=False, default="custom")  # board_pattern | custom
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True)
    chapter_name = Column(String(255), nullable=True)
    total_questions = Column(Integer, nullable=False)
    total_marks = Column(Float, nullable=False, default=0.0)
    duration_minutes = Column(Integer, nullable=False, default=30)
    duration_seconds = Column(Integer, nullable=True)
    ends_at = Column(DateTime(timezone=True), nullable=True)
    exam_scope = Column(String(30), nullable=False, default="full_syllabus")  # full_syllabus | selected_chapters | chapter_wise
    selected_chapters = Column(JSON, default=list)
    auto_saved_draft = Column(JSON, default=dict)
    auto_saved_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(20), nullable=False, default="in_progress")
    started_at = Column(DateTime(timezone=True), default=utc_now)
    submitted_at = Column(DateTime(timezone=True), nullable=True)

    student = relationship("Student", back_populates="mock_tests")
    test_questions = relationship(
        "MockTestQuestion",
        back_populates="mock_test",
        cascade="all, delete-orphan",
        order_by="MockTestQuestion.order_index",
    )
    responses = relationship("StudentResponse", back_populates="mock_test", cascade="all, delete-orphan")
    result = relationship("MockTestResult", back_populates="mock_test", uselist=False, cascade="all, delete-orphan")


class MockTestQuestion(Base):
    __tablename__ = "mock_test_questions"

    id = Column(Integer, primary_key=True, index=True)
    mock_test_id = Column(Integer, ForeignKey("mock_tests.id", ondelete="CASCADE"), nullable=False)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False)
    order_index = Column(Integer, nullable=False)

    mock_test = relationship("MockTest", back_populates="test_questions")
    question = relationship("Question")


class StudentResponse(Base):
    __tablename__ = "student_responses"

    id = Column(Integer, primary_key=True, index=True)
    mock_test_id = Column(Integer, ForeignKey("mock_tests.id", ondelete="CASCADE"), nullable=False)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False)
    student_answer = Column(Text, default="")
    answer_format = Column(String(30), default="text")  # text | math_latex | handwritten_image
    extracted_handwriting_text = Column(Text, default="")
    image_paths = Column(JSON, default=list)
    is_correct = Column(Boolean, default=False)
    marks_awarded = Column(Float, default=0.0)
    max_marks = Column(Float, default=1.0)
    evaluation_method = Column(String(40), default="mcq_exact")
    feedback = Column(Text, default="")
    missed_points = Column(JSON, default=list)
    correct_answer_snapshot = Column(Text, default="")
    explanation_snapshot = Column(Text, default="")
    answer_source_snapshot = Column(String(120), default="")
    answer_source_url_snapshot = Column(String(600), default="")
    verification_status_snapshot = Column(String(40), default="Unverified")
    extraction_confidence_snapshot = Column(Float, default=0.0)

    mock_test = relationship("MockTest", back_populates="responses")
    question = relationship("Question")


class MockTestResult(Base):
    __tablename__ = "mock_test_results"

    id = Column(Integer, primary_key=True, index=True)
    mock_test_id = Column(Integer, ForeignKey("mock_tests.id", ondelete="CASCADE"), unique=True, nullable=False)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=True)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board")
    standard = Column(String(10), nullable=False)
    medium = Column(String(30), nullable=False, default="English")
    subject = Column(String(100), nullable=False)
    total_marks = Column(Float, nullable=False)
    marks_obtained = Column(Float, nullable=False)
    percentage = Column(Float, nullable=False)
    correct_count = Column(Integer, nullable=False)
    incorrect_count = Column(Integer, nullable=False)
    unanswered_count = Column(Integer, nullable=False)
    time_taken_seconds = Column(Integer, default=0)
    ai_performance_feedback = Column(Text, default="")
    topic_breakdown = Column(JSON, default=dict)
    chapter_breakdown = Column(JSON, default=dict)
    evaluated_at = Column(DateTime(timezone=True), default=utc_now)

    mock_test = relationship("MockTest", back_populates="result")
    student = relationship("Student", back_populates="results")


class AgentRunEvent(Base):
    __tablename__ = "agent_run_events"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("import_jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    request_id = Column(String(64), nullable=False, index=True)
    agent_name = Column(String(80), nullable=False, index=True)
    status = Column(String(40), nullable=False, default="ok")  # ok | warning | error | skipped | timeout
    duration_ms = Column(Integer, nullable=False, default=0)
    source_domain = Column(String(120), nullable=True)
    error_kind = Column(String(60), nullable=True)
    message = Column(Text, default="")
    metadata_json = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class AIConversation(Base):
    __tablename__ = "ai_conversations"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board")
    standard = Column(String(10), nullable=False, default="12th")
    medium = Column(String(30), nullable=False, default="English")
    title = Column(String(200), nullable=False, default="Study Session")
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class AIMessage(Base):
    __tablename__ = "ai_messages"

    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(20), nullable=False)  # user | assistant | system
    content = Column(Text, nullable=False)
    metadata_json = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class AIUserMemory(Base):
    __tablename__ = "ai_user_memories"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    memory_key = Column(String(100), nullable=False, index=True)
    memory_value = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class StudyPlan(Base):
    __tablename__ = "study_plans"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    board = Column(String(50), nullable=False, default="Tamil Nadu State Board")
    standard = Column(String(10), nullable=False, default="12th")
    medium = Column(String(30), nullable=False, default="English")
    subject = Column(String(100), nullable=False)
    title = Column(String(200), nullable=False)
    plan_json = Column(JSON, default=dict)
    status = Column(String(30), nullable=False, default="active")
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class Achievement(Base):
    __tablename__ = "achievements"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(60), unique=True, nullable=False, index=True)
    title = Column(String(120), nullable=False)
    description = Column(String(255), nullable=False)
    icon = Column(String(40), nullable=False, default="trophy")
    color = Column(String(30), nullable=False, default="#f59e0b")
    criteria_type = Column(String(50), nullable=False, default="milestone")
    criteria_value = Column(Float, nullable=False, default=1.0)


class StudentAchievement(Base):
    __tablename__ = "student_achievements"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    achievement_id = Column(Integer, ForeignKey("achievements.id", ondelete="CASCADE"), nullable=False, index=True)
    mock_test_id = Column(Integer, ForeignKey("mock_tests.id", ondelete="SET NULL"), nullable=True)
    metadata_json = Column(JSON, default=dict)
    earned_at = Column(DateTime(timezone=True), default=utc_now)

    achievement = relationship("Achievement")


class AnswerReview(Base):
    __tablename__ = "answer_reviews"

    id = Column(Integer, primary_key=True, index=True)
    mock_test_id = Column(Integer, ForeignKey("mock_tests.id", ondelete="CASCADE"), nullable=False, index=True)
    student_response_id = Column(Integer, ForeignKey("student_responses.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(30), nullable=False, default="pending", index=True)  # pending | approved | overridden
    reason = Column(Text, default="")
    proposed_marks = Column(Float, nullable=False, default=0.0)
    final_marks = Column(Float, nullable=True)
    reviewer_notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utc_now)
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class QuestionAnswer(Base):
    """Dedicated 1:1 verified Question -> Answer mapping table with full source provenance."""
    __tablename__ = "question_answers"

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    answer_text = Column(Text, nullable=False, default="")
    explanation = Column(Text, default="")
    marking_scheme = Column(Text, default="")
    board = Column(String(50), nullable=False, index=True)
    standard = Column(String(10), nullable=False, index=True)
    medium = Column(String(30), nullable=False, default="English", index=True)
    subject = Column(String(100), nullable=False, index=True)
    chapter_number = Column(Integer, nullable=True)
    exam_year = Column(String(20), nullable=True)
    answer_source_type = Column(String(40), nullable=False, default="unavailable")  # official_key | teacher_guide | educational_source | textbook_inline | ai_assisted | admin_manual | unavailable
    answer_source_url = Column(String(600), nullable=True)
    answer_source_name = Column(String(160), nullable=False, default="")
    textbook_name = Column(String(255), nullable=False, default="")
    source_chapter_name = Column(String(255), nullable=False, default="")
    source_chapter_number = Column(Integer, nullable=True)
    source_page = Column(Integer, nullable=True)
    source_excerpt = Column(Text, nullable=False, default="")
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    answer_source_label = Column(String(200), default="")
    verification_status = Column(String(40), nullable=False, default="Unverified", index=True)  # Verified Official | Verified Educational Source | AI-Assisted | Unverified
    extraction_confidence = Column(Float, nullable=False, default=0.0)
    match_method = Column(String(60), default="")
    is_approved = Column(Boolean, nullable=True)  # None=unreviewed, True=approved, False=rejected
    reviewed_by = Column(String(120), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    question = relationship("Question", back_populates="answer_record")


class AnswerExtractionLog(Base):
    """Audit trail of every answer extraction, mismatch repair, or admin edit."""
    __tablename__ = "answer_extraction_logs"

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True)
    pdf_id = Column(Integer, ForeignKey("pdf_documents.id", ondelete="SET NULL"), nullable=True, index=True)
    strategy = Column(String(60), nullable=False, default="manual")
    status = Column(String(30), nullable=False, default="ok")  # ok | repaired | rejected | unavailable | manual_edit | approved
    confidence = Column(Float, default=0.0)
    source_url = Column(String(600), nullable=True)
    details = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utc_now)
