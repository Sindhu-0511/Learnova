"""
Idempotent public-catalog migration from local SQLite (backend/data/smart_learning.db)
to PostgreSQL (e.g. Supabase, Neon, or Render Postgres) for online deployment.

Copies ONLY non-PII public educational catalog tables in foreign-key order:
  1. achievements
  2. pdf_documents
  3. external_resources
  4. chapters
  5. textbook_chunks
  6. questions (only rows where generated_for_student_id IS NULL)
  7. question_answers

Does NOT copy student accounts, passwords, admin credentials, mock tests, or secrets.

Usage (PowerShell):
  $env:TARGET_DATABASE_URL = "postgresql://..."
  cd backend
  .\\.venv\\Scripts\\python.exe scripts/migrate_sqlite_to_postgres.py
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database import Base  # noqa: E402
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

    with src_engine.connect() as src_conn, dst_engine.begin() as dst_conn:
        valid_question_ids: set[int] = set()
        for table_name in CATALOG_TABLES:
            table = Base.metadata.tables[table_name]
            stmt = select(table).order_by(table.c.id)
            if table_name == "questions":
                stmt = stmt.where(table.c.generated_for_student_id.is_(None))

            rows = src_conn.execute(stmt).mappings().all()
            if table_name == "questions":
                valid_question_ids = {int(r["id"]) for r in rows}
            elif table_name == "question_answers" and valid_question_ids:
                rows = [r for r in rows if int(r["question_id"]) in valid_question_ids]

            col_names = [c.name for c in table.columns]
            total = len(rows)
            written = 0
            for start in range(0, total, batch_size):
                chunk = [{k: row[k] for k in col_names} for row in rows[start:start + batch_size]]
                if not chunk:
                    continue
                if is_pg:
                    ins = pg_insert(table).values(chunk).on_conflict_do_nothing()
                    dst_conn.execute(ins)
                elif is_sqlite:
                    ins = sqlite_insert(table).values(chunk).on_conflict_do_nothing()
                    dst_conn.execute(ins)
                else:
                    dst_conn.execute(table.insert(), chunk)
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

    print("Migration completed successfully.")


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
    args = parser.parse_args()
    migrate(Path(args.source), args.target, batch_size=args.batch_size)


if __name__ == "__main__":
    main()
