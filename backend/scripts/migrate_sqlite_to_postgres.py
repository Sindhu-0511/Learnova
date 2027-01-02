"""
Idempotent public-catalog migration from local SQLite (backend/data/smart_learning.db)
to PostgreSQL (e.g. Neon, Supabase, or Render Postgres) for online deployment.

Copies ONLY non-PII public educational catalog tables in foreign-key order:
  1. achievements
  2. pdf_documents
  3. external_resources
  4. chapters
  5. textbook_chunks
  6. questions (only rows where generated_for_student_id IS NULL)
  7. question_answers

Does NOT delete Neon data, reset tables, truncate values, or copy student/admin PII.

Usage (PowerShell):
  $env:TARGET_DATABASE_URL = "postgresql://..."
  cd backend
  .\\.venv\\Scripts\\python.exe scripts/migrate_sqlite_to_postgres.py
  .\\.venv\\Scripts\\python.exe scripts/migrate_sqlite_to_postgres.py --verify-only
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Integer,
    JSON,
    String,
    create_engine,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import DBAPIError

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database import Base, ensure_postgres_migrations  # noqa: E402
from app.models import PDFDocument  # noqa: E402
import app.models  # noqa: E402, F401  # Register all ORM tables on Base.metadata


CATALOG_TABLES = (
    "achievements",
    "pdf_documents",
    "external_resources",
    "chapters",
    "textbook_chunks",
    "questions",
    "question_answers",
)


def _normalize_url(url: str) -> str:
    u = (url or "").strip()
    if u.startswith("postgres://"):
        return "postgresql://" + u[len("postgres://"):]
    return u


def _redact_url(url: str) -> str:
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        _, host_part = rest.rsplit("@", 1)
        return f"{scheme}://***@{host_part}"
    return url


def _load_table_rows(src_conn, table_name: str, valid_question_ids: set[int]):
    table = Base.metadata.tables[table_name]
    stmt = select(table).order_by(table.c.id)
    if table_name == "questions":
        stmt = stmt.where(table.c.generated_for_student_id.is_(None))
    rows = src_conn.execute(stmt).mappings().all()
    if table_name == "question_answers" and valid_question_ids:
        rows = [r for r in rows if int(r["question_id"]) in valid_question_ids]
    return rows


def _report_db_error(exc: DBAPIError, table_name: str, batch_start: int, batch_end: int) -> None:
    """Print exact PostgreSQL SQLSTATE & diagnostic fields without dumping giant SQL params."""
    orig = getattr(exc, "orig", None)
    pgcode = getattr(orig, "pgcode", None)
    diag = getattr(orig, "diag", None)
    print(f"\nMIGRATION ERROR during table '{table_name}' batch [{batch_start}..{batch_end - 1}]:")
    print(f"  Exception : {type(orig).__name__ if orig else type(exc).__name__}")
    print(f"  SQLSTATE  : {pgcode or 'N/A'}")
    if diag is not None:
        if getattr(diag, "message_primary", None):
            print(f"  Message   : {diag.message_primary}")
        if getattr(diag, "message_detail", None):
            print(f"  Detail    : {diag.message_detail}")
        if getattr(diag, "table_name", None):
            print(f"  Table     : {diag.table_name}")
        if getattr(diag, "column_name", None):
            print(f"  Column    : {diag.column_name}")
        if getattr(diag, "constraint_name", None):
            print(f"  Constraint: {diag.constraint_name}")
    else:
        msg = str(orig or exc).splitlines()[0]
        print(f"  Message   : {msg[:400]}")


def _print_pg_column_check(conn, table_name: str, column_name: str) -> None:
    row = conn.execute(
        text(
            "SELECT data_type, character_maximum_length, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = :t AND column_name = :c"
        ),
        {"t": table_name, "c": column_name},
    ).fetchone()
    if row:
        print(f"  Target column {table_name}.{column_name}: type={row[0]}, max_len={row[1]}, nullable={row[2]}")


def _preflight_validate(src_conn, dst_conn, is_pg: bool) -> list[str]:
    """Validate types, VARCHAR widths, JSON, surrogates, NUL bytes, ranges, and FKs before writing."""
    issues: list[str] = []
    pg_lengths: dict[tuple[str, str], int] = {}
    if is_pg:
        res = dst_conn.execute(
            text(
                "SELECT table_name, column_name, character_maximum_length "
                "FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND character_maximum_length IS NOT NULL"
            )
        ).fetchall()
        pg_lengths = {(r[0], r[1]): int(r[2]) for r in res}

    valid_pdf_ids: set[int] = set()
    valid_chapter_ids: set[int] = set()
    valid_question_ids: set[int] = set()

    for table_name in CATALOG_TABLES:
        table = Base.metadata.tables[table_name]
        rows = _load_table_rows(src_conn, table_name, valid_question_ids)
        if table_name == "pdf_documents":
            valid_pdf_ids = {int(r["id"]) for r in rows}
        elif table_name == "chapters":
            valid_chapter_ids = {int(r["id"]) for r in rows}
        elif table_name == "questions":
            valid_question_ids = {int(r["id"]) for r in rows}

        for r in rows:
            rid = r["id"]
            if table_name == "chapters" and int(r["pdf_id"]) not in valid_pdf_ids:
                issues.append(f"chapters.id={rid}: missing pdf_id={r['pdf_id']}")
            elif table_name == "textbook_chunks":
                if int(r["pdf_id"]) not in valid_pdf_ids:
                    issues.append(f"textbook_chunks.id={rid}: missing pdf_id={r['pdf_id']}")
                if int(r["chapter_id"]) not in valid_chapter_ids:
                    issues.append(f"textbook_chunks.id={rid}: missing chapter_id={r['chapter_id']}")
            elif table_name == "questions":
                if int(r["pdf_id"]) not in valid_pdf_ids:
                    issues.append(f"questions.id={rid}: missing pdf_id={r['pdf_id']}")
                if int(r["chapter_id"]) not in valid_chapter_ids:
                    issues.append(f"questions.id={rid}: missing chapter_id={r['chapter_id']}")
            elif table_name == "question_answers" and int(r["question_id"]) not in valid_question_ids:
                issues.append(f"question_answers.id={rid}: missing question_id={r['question_id']}")

            for col in table.columns:
                val = r[col.name]
                if val is None:
                    if not col.nullable and not col.primary_key:
                        issues.append(f"{table_name}.id={rid} col={col.name}: NULL in NOT NULL column")
                    continue

                if isinstance(col.type, String):
                    if not isinstance(val, str):
                        issues.append(f"{table_name}.id={rid} col={col.name}: expected str, got {type(val).__name__}")
                        continue
                    if "\x00" in val:
                        issues.append(f"{table_name}.id={rid} col={col.name}: contains NUL byte (\\x00)")
                    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in val):
                        issues.append(f"{table_name}.id={rid} col={col.name}: contains lone UTF-16 surrogate")
                    max_len = pg_lengths.get((table_name, col.name))
                    if max_len is None and col.type.length:
                        max_len = col.type.length
                    if max_len is not None and len(val) > max_len:
                        issues.append(
                            f"{table_name}.id={rid} col={col.name}: length {len(val)} > VARCHAR({max_len})"
                        )
                elif isinstance(col.type, JSON):
                    try:
                        dumped = json.dumps(val, ensure_ascii=False, allow_nan=False)
                        if "\\u0000" in dumped or "\x00" in dumped:
                            issues.append(f"{table_name}.id={rid} col={col.name}: JSON contains NUL byte")
                        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in dumped):
                            issues.append(f"{table_name}.id={rid} col={col.name}: JSON contains lone surrogate")
                    except Exception as exc:
                        issues.append(f"{table_name}.id={rid} col={col.name}: invalid JSON ({exc})")
                elif isinstance(col.type, Integer):
                    if not isinstance(val, int) or isinstance(val, bool) or val > 2147483647 or val < -2147483648:
                        issues.append(f"{table_name}.id={rid} col={col.name}: out-of-range int ({val!r})")
                elif isinstance(col.type, Float):
                    if not isinstance(val, (int, float)) or math.isnan(val) or math.isinf(val):
                        issues.append(f"{table_name}.id={rid} col={col.name}: invalid float ({val!r})")
                elif isinstance(col.type, Boolean):
                    if not isinstance(val, bool):
                        issues.append(f"{table_name}.id={rid} col={col.name}: expected bool, got {type(val).__name__}")
                elif isinstance(col.type, DateTime):
                    if not isinstance(val, datetime):
                        issues.append(f"{table_name}.id={rid} col={col.name}: expected datetime, got {type(val).__name__}")
    return issues


def _print_textbook_filter_summary(dst_conn, label: str = "Target") -> None:
    pdf_t = PDFDocument.__table__
    active_tb = dst_conn.execute(
        select(func.count()).select_from(pdf_t).where(
            pdf_t.c.material_category.in_(["textbook", "syllabus"]),
            pdf_t.c.status == "Completed",
            pdf_t.c.validation_status != "rejected",
            pdf_t.c.archived == False,  # noqa: E712
        )
    ).scalar() or 0
    print(f"{label} active textbooks/syllabuses: {active_tb}")
    for std in ("10th", "11th", "12th"):
        for med in ("English", "Tamil"):
            cnt = dst_conn.execute(
                select(func.count()).select_from(pdf_t).where(
                    pdf_t.c.board == "Tamil Nadu State Board",
                    pdf_t.c.standard == std,
                    or_(
                        pdf_t.c.medium == med,
                        pdf_t.c.subject.in_(["Tamil", "English"]),
                    ),
                    pdf_t.c.material_category.in_(["textbook", "syllabus"]),
                    pdf_t.c.status == "Completed",
                    pdf_t.c.validation_status != "rejected",
                    pdf_t.c.archived == False,  # noqa: E712
                )
            ).scalar() or 0
            print(f"  /api/textbooks Tamil Nadu State Board | {std} | {med}: {cnt}")


def verify_target(source_path: Path, target_url: str) -> None:
    norm_target = _normalize_url(target_url)
    if not norm_target:
        raise ValueError("Provide TARGET_DATABASE_URL env var or --target argument.")

    src_engine = create_engine(f"sqlite:///{source_path.as_posix()}", future=True)
    dst_engine = create_engine(norm_target, future=True, pool_pre_ping=True)

    print(f"Source: {source_path}")
    print(f"Target: {_redact_url(norm_target)}")
    mismatches = 0
    with src_engine.connect() as src_conn, dst_engine.connect() as dst_conn:
        if norm_target.startswith("postgresql"):
            _print_pg_column_check(dst_conn, "questions", "answer_source")
        valid_qids: set[int] = set()
        for table_name in CATALOG_TABLES:
            table = Base.metadata.tables[table_name]
            src_rows = _load_table_rows(src_conn, table_name, valid_qids)
            if table_name == "questions":
                valid_qids = {int(r["id"]) for r in src_rows}
            src_count = len(src_rows)
            dst_count = dst_conn.execute(select(func.count()).select_from(table)).scalar() or 0
            status = "OK" if dst_count >= src_count else "MISSING"
            if dst_count < src_count:
                mismatches += 1
            print(f"  {table_name:20s} source={src_count:6d}  target={dst_count:6d}  [{status}]")
        _print_textbook_filter_summary(dst_conn, label="Target")
    if mismatches:
        raise SystemExit(f"Verification failed: {mismatches} table(s) have fewer rows than source.")
    print("Verification passed.")


def migrate(source_path: Path, target_url: str, batch_size: int = 500) -> None:
    if not source_path.exists():
        raise FileNotFoundError(f"Source SQLite database not found: {source_path}")

    norm_target = _normalize_url(target_url)
    if not norm_target:
        raise ValueError("Provide TARGET_DATABASE_URL env var or --target argument.")

    src_engine = create_engine(f"sqlite:///{source_path.as_posix()}", future=True)
    dst_kwargs = {"future": True, "pool_pre_ping": True}
    if norm_target.startswith("sqlite"):
        dst_kwargs["connect_args"] = {"check_same_thread": False}
    dst_engine = create_engine(norm_target, **dst_kwargs)

    is_pg = norm_target.startswith("postgresql")
    is_sqlite = norm_target.startswith("sqlite")

    print(f"Source: {source_path}")
    print(f"Target: {_redact_url(norm_target)}")

    Base.metadata.create_all(bind=dst_engine)
    if is_pg:
        ensure_postgres_migrations(dst_engine)

    with src_engine.connect() as src_conn, dst_engine.connect() as check_conn:
        if is_pg:
            _print_pg_column_check(check_conn, "questions", "answer_source")
        issues = _preflight_validate(src_conn, check_conn, is_pg=is_pg)
        if issues:
            print(f"PREFLIGHT FAILED with {len(issues)} issue(s):")
            for line in issues[:25]:
                print("  -", line)
            raise SystemExit("Aborting migration before writing any rows.")
        print("Preflight schema validation passed (0 issues across all 7 tables).")

    with src_engine.connect() as src_conn, dst_engine.begin() as dst_conn:
        valid_question_ids: set[int] = set()
        shortfalls = 0
        for table_name in CATALOG_TABLES:
            table = Base.metadata.tables[table_name]
            rows = _load_table_rows(src_conn, table_name, valid_question_ids)
            if table_name == "questions":
                valid_question_ids = {int(r["id"]) for r in rows}

            col_names = [c.name for c in table.columns]
            total = len(rows)
            written = 0
            for start in range(0, total, batch_size):
                end = min(start + batch_size, total)
                chunk = [{k: row[k] for k in col_names} for row in rows[start:end]]
                if not chunk:
                    continue
                try:
                    if is_pg:
                        ins = pg_insert(table).values(chunk).on_conflict_do_nothing()
                        dst_conn.execute(ins)
                    elif is_sqlite:
                        ins = sqlite_insert(table).values(chunk).on_conflict_do_nothing()
                        dst_conn.execute(ins)
                    else:
                        dst_conn.execute(table.insert(), chunk)
                except DBAPIError as exc:
                    _report_db_error(exc, table_name, start, end)
                    raise SystemExit(1)
                written += len(chunk)

            if is_pg:
                dst_conn.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), "
                        f"(SELECT COUNT(*) > 0 FROM {table_name}))"
                    )
                )

            dst_count = dst_conn.execute(select(func.count()).select_from(table)).scalar() or 0
            print(f"  {table_name:20s} source={total:6d}  processed={written:6d}  target_total={dst_count:6d}")
            if dst_count < total:
                shortfalls += 1

        if shortfalls:
            raise RuntimeError(f"Post-migration verification failed: {shortfalls} table(s) below source count.")
        _print_textbook_filter_summary(dst_conn, label="Target")

    print("Migration completed and verified successfully.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate Learnova public catalog from SQLite to PostgreSQL.")
    parser.add_argument(
        "--source",
        default=str(BACKEND_ROOT / "data" / "smart_learning.db"),
        help="Path to local smart_learning.db",
    )
    parser.add_argument(
        "--target",
        default=os.environ.get("TARGET_DATABASE_URL", ""),
        help="Target SQLAlchemy DB URL (or set TARGET_DATABASE_URL env var)",
    )
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--verify-only", action="store_true", help="Only verify target counts without writing.")
    args = parser.parse_args()
    if args.verify_only:
        verify_target(Path(args.source), args.target)
    else:
        migrate(Path(args.source), args.target, batch_size=args.batch_size)


if __name__ == "__main__":
    main()
